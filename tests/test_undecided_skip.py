#!/usr/bin/env python3
"""An undecided duplicate is skipped; the rest of the batch still moves.

Before this, one file already in the destination with no skip/keep answer made the
mover refuse the whole execute, so nothing moved. Now that file is left in the
source folder and everything else goes ahead.

Temp dirs only. The real library and the real rollback log are never touched.

Run:  python3 -m unittest discover tests
"""
import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths

mover = paths.load_mover()

HEADER = ['Left Panel File', 'Action Type', 'Suggested Folder Name', 'Existing Copies',
          'Series Name', 'Left Folder', 'Right Panel Matches (Count)']


class UndecidedIsSkipped(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='undecided_skip_'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = self.tmp / 'src'
        self.dest = self.tmp / 'dest'
        self.src.mkdir()
        self.dest.mkdir()
        # The library already holds the duplicate; the new one is in the source.
        (self.src / 'Dupe 001.cbz').write_bytes(b'incoming copy')
        (self.dest / 'Dupe 001.cbz').write_bytes(b'already in the library')
        (self.src / 'New 001.cbz').write_bytes(b'a new book')
        with open(self.src / 'matching_analysis_consolidated.csv', 'w', newline='', encoding='utf-8') as f:
            import csv
            w = csv.DictWriter(f, fieldnames=HEADER)
            w.writeheader()
            w.writerow({'Left Panel File': 'Dupe 001.cbz', 'Action Type': 'COPY_TO_BASE',
                        'Suggested Folder Name': '/', 'Existing Copies': 'Dupe 001.cbz => Dupe 001.cbz',
                        'Series Name': 'Dupe', 'Left Folder': '', 'Right Panel Matches (Count)': '0'})
            w.writerow({'Left Panel File': 'New 001.cbz', 'Action Type': 'COPY_TO_BASE',
                        'Suggested Folder Name': '/', 'Existing Copies': '',
                        'Series Name': 'New', 'Left Folder': '', 'Right Panel Matches (Count)': '0'})
        self._saved = (mover.CSV_FILE, mover.SRC_DIR, mover.DEST_DIR, mover.LOG_DIR,
                       mover.ROLLBACK_FILE, mover.check_csv_destination, dict(mover.DUPLICATE_DECISIONS))
        mover.LOG_DIR = self.tmp / 'logs'
        mover.ROLLBACK_FILE = mover.LOG_DIR / 'last_execution.json'
        mover.check_csv_destination = lambda rows: None   # the library-match check is not under test
        self.addCleanup(self._restore)

    def _restore(self):
        (mover.CSV_FILE, mover.SRC_DIR, mover.DEST_DIR, mover.LOG_DIR,
         mover.ROLLBACK_FILE, mover.check_csv_destination, decisions) = self._saved
        mover.DUPLICATE_DECISIONS.clear()
        mover.DUPLICATE_DECISIONS.update(decisions)

    def run_main(self, *extra):
        argv = ['comic_mover.py', '--src', str(self.src), '--dest', str(self.dest),
                '--no-confirm', *extra]
        old = sys.argv
        sys.argv = argv
        out = io.StringIO()
        try:
            with contextlib.redirect_stdout(out):
                mover.main()
        except SystemExit as e:
            self.exit_code = e.code
        finally:
            sys.argv = old
        return out.getvalue()

    def test_execute_moves_the_rest_and_leaves_the_duplicate(self):
        text = self.run_main('--execute')
        self.assertTrue((self.dest / 'New 001.cbz').exists(), text)
        self.assertFalse((self.src / 'New 001.cbz').exists())
        # The duplicate is left where it was, and the library copy is untouched.
        self.assertEqual((self.src / 'Dupe 001.cbz').read_bytes(), b'incoming copy')
        self.assertEqual((self.dest / 'Dupe 001.cbz').read_bytes(), b'already in the library')
        self.assertIn('skipped', text)
        self.assertNotIn('Refusing to execute', text)

    def test_dry_run_reports_the_same_skip(self):
        text = self.run_main('--dry-run')
        self.assertIn('skipped (left in the source folder)', text)
        self.assertFalse((self.dest / 'New 001.cbz').exists())


@unittest.skipUnless(shutil.which('node'), 'node not installed')
class StrategyLabelFollowsTheFolder(unittest.TestCase):
    """Once a folder is chosen, the label must not still say 'base Comics folder'."""

    def label(self, row):
        import json
        from test_pubhome_fixes import page_functions, node
        js = (page_functions('shownStrategy') + r"""
const r = %s;
console.log(JSON.stringify(shownStrategy(r)));
""" % json.dumps(row))
        return node(js)

    BASE = 'Copy left file to base Comics folder (no matching series found)'

    def test_a_chosen_folder_replaces_the_base_sentence(self):
        self.assertEqual(self.label({'strategy': self.BASE, 'destOverride': '/Matt Kindt/Mind MGMT/'}),
                         'Copy left file to the folder you chose')

    def test_no_override_keeps_the_scan_sentence(self):
        self.assertEqual(self.label({'strategy': self.BASE, 'destOverride': None}), self.BASE)

    def test_other_strategies_are_untouched(self):
        self.assertEqual(self.label({'strategy': 'Consolidate into existing folder', 'destOverride': '/X/'}),
                         'Consolidate into existing folder')


if __name__ == '__main__':
    unittest.main()
