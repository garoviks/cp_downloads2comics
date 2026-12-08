#!/usr/bin/env python3
"""'Remember' a typed destination as a rule, and family rules such as 'Mind MGMT - *'.

Temp folders only. The real library, rules file and CSV are never touched.

Run:  python3 -m unittest discover tests
"""
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths

gen = paths.load_generator()
srv = paths.load_serve_v2()

MINDS = ['MIND MGMT - Secret Files', 'Mind MGMT - Bootleg',
         'Mind MGMT - New & Improved', 'Mind MGMT - Team Building']


def write_rules(root, *lines):
    (root / '.comic_matching_rules.md').write_text(
        '# Rules\n\n## Publisher home (1)\n\n' + '\n'.join(lines) + '\n', encoding='utf-8')


class FamilyRules(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='family_'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / 'Matt Kindt' / 'Mind MGMT').mkdir(parents=True)
        (self.tmp / 'Other').mkdir()
        self.saved = (gen.DEST_DIR, dict(gen._PUBLISHER_HOME_CACHE))
        gen.DEST_DIR = self.tmp
        gen._PUBLISHER_HOME_CACHE.clear()
        gen._PUBLISHER_HOME_REPORTED.clear()
        self.addCleanup(self._restore)

    def _restore(self):
        gen.DEST_DIR = self.saved[0]
        gen._PUBLISHER_HOME_CACHE.clear()
        gen._PUBLISHER_HOME_CACHE.update(self.saved[1])

    def test_family_rule_matches_every_variant(self):
        write_rules(self.tmp, '- Mind MGMT - * => Matt Kindt/Mind MGMT')
        for name in MINDS:
            hit = gen.find_publisher_home_match(name, {})
            self.assertIsNotNone(hit, name)
            self.assertEqual(hit[1]['folders'], ['Matt Kindt/Mind MGMT'], name)

    def test_base_name_and_similar_words_do_not_match(self):
        write_rules(self.tmp, '- Mind MGMT - * => Matt Kindt/Mind MGMT')
        self.assertIsNone(gen.find_publisher_home_match('Mind MGMT', {}))
        self.assertIsNone(gen.find_publisher_home_match('Mindset', {}))

    def test_exact_rule_beats_family(self):
        (self.tmp / 'Other').mkdir(exist_ok=True)
        write_rules(self.tmp, '- Mind MGMT - * => Matt Kindt/Mind MGMT',
                    '- Mind MGMT - Bootleg => Other')
        dest_map = {'Other': {'folders': ['Other'], 'files_in_folders': [], 'loose_files': []}}
        hit = gen.find_publisher_home_match('Mind MGMT - Bootleg', dest_map)
        self.assertEqual(hit[1]['folders'], ['Other'])

    def test_longer_prefix_wins(self):
        (self.tmp / 'Short').mkdir()
        write_rules(self.tmp, '- Mind - * => Short', '- Mind MGMT - * => Matt Kindt/Mind MGMT')
        hit = gen.find_publisher_home_match('Mind MGMT - Bootleg', {})
        self.assertEqual(hit[1]['folders'], ['Matt Kindt/Mind MGMT'])

    def test_family_naming_a_missing_folder_is_ignored(self):
        write_rules(self.tmp, '- Mind MGMT - * => Matt Kindt/No Such')
        self.assertIsNone(gen.find_publisher_home_match('Mind MGMT - Bootleg', {}))


class WriteRule(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='write_rule_'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.rules = self.tmp / '.comic_matching_rules.md'

    def test_family_line_is_written(self):
        srv.save_publisher_home(self.rules, 'Mind MGMT - *', 'Matt Kindt/Mind MGMT', replace=False)
        self.assertIn('- Mind MGMT - * => Matt Kindt/Mind MGMT', self.rules.read_text(encoding='utf-8'))

    def test_same_line_twice_is_skipped(self):
        srv.save_publisher_home(self.rules, 'Mind MGMT - *', 'Matt Kindt/Mind MGMT', replace=False)
        msg = srv.save_publisher_home(self.rules, 'Mind MGMT - *', 'Matt Kindt/Mind MGMT', replace=False)
        self.assertIn('already remembered', msg)
        self.assertEqual(self.rules.read_text(encoding='utf-8').count('Mind MGMT - *'), 1)

    def test_different_folder_is_refused_unless_replace(self):
        srv.save_publisher_home(self.rules, 'Mind MGMT - *', 'Matt Kindt/Mind MGMT', replace=False)
        with self.assertRaises(ValueError) as cm:
            srv.save_publisher_home(self.rules, 'Mind MGMT - *', 'Other', replace=False)
        self.assertIn('replaces your rule', str(cm.exception))
        self.assertIn('Matt Kindt/Mind MGMT', self.rules.read_text(encoding='utf-8'))

    def test_replace_true_replaces(self):
        srv.save_publisher_home(self.rules, 'Mind MGMT - *', 'Matt Kindt/Mind MGMT', replace=False)
        srv.save_publisher_home(self.rules, 'Mind MGMT - *', 'Other', replace=True)
        text = self.rules.read_text(encoding='utf-8')
        self.assertIn('- Mind MGMT - * => Other', text)
        self.assertNotIn('Matt Kindt/Mind MGMT', text)

    def test_a_malformed_family_name_is_refused(self):
        for bad in ('Mind MGMT*', '*', ' - *'):
            with self.assertRaises(ValueError, msg=bad):
                srv.save_publisher_home(self.rules, bad, 'Other', replace=False)


class RememberOnTheRealRun(unittest.TestCase):
    """The Consolidate call writes the ticked rules before it runs the mover."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='remember_run_'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = self.tmp / 'src'
        self.dest = self.tmp / 'dest'
        self.src.mkdir()
        (self.dest / 'Matt Kindt' / 'Mind MGMT').mkdir(parents=True)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), srv.ComicOrganizerV2Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self._stop)

    def _stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def consolidate(self, remember):
        body = {'src_dir': str(self.src), 'dest_dir': str(self.dest), 'overrides': [],
                'selected_ids': [], 'duplicate_decisions': {}, 'remember': remember}
        req = urllib.request.Request(
            f'http://127.0.0.1:{self.httpd.server_address[1]}/api/consolidate',
            json.dumps(body).encode(), {'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.read().decode('utf-8', 'replace')

    def test_ticked_family_rule_is_written(self):
        out = self.consolidate([{'series': 'Mind MGMT - *', 'folder': 'Matt Kindt/Mind MGMT',
                                 'replace': False}])
        rules = (self.dest / '.comic_matching_rules.md').read_text(encoding='utf-8')
        self.assertIn('- Mind MGMT - * => Matt Kindt/Mind MGMT', rules)
        self.assertIn('Publisher home: Mind MGMT - * => Matt Kindt/Mind MGMT', out)

    def test_a_missing_folder_is_not_remembered(self):
        out = self.consolidate([{'series': 'Mind MGMT - *', 'folder': 'Matt Kindt/No Such',
                                 'replace': False}])
        self.assertFalse((self.dest / '.comic_matching_rules.md').exists())
        self.assertIn('Not remembered', out)

    def test_no_remember_means_no_rules_file(self):
        self.consolidate([])
        self.assertFalse((self.dest / '.comic_matching_rules.md').exists())


class RememberCheck(unittest.TestCase):
    """The dialog asks before the tick: new, already remembered, or replaces a rule."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='remember_check_'))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        (self.tmp / 'Matt Kindt' / 'Mind MGMT').mkdir(parents=True)
        (self.tmp / 'Other').mkdir()
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), srv.ComicOrganizerV2Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(lambda: (self.httpd.shutdown(), self.httpd.server_close()))

    def check(self, series, folder):
        body = {'dest_dir': str(self.tmp), 'series': series, 'folder': folder}
        req = urllib.request.Request(
            f'http://127.0.0.1:{self.httpd.server_address[1]}/api/remember-check',
            json.dumps(body).encode(), {'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)

    def test_new_when_no_rule(self):
        self.assertEqual(self.check('Mind MGMT - *', 'Matt Kindt/Mind MGMT')['state'], 'new')
        self.assertFalse((self.tmp / '.comic_matching_rules.md').exists())

    def test_same_when_the_rule_already_says_this(self):
        write_rules(self.tmp, '- Mind MGMT - * => Matt Kindt/Mind MGMT')
        self.assertEqual(self.check('Mind MGMT - *', 'Matt Kindt/Mind MGMT')['state'], 'same')

    def test_replaces_when_a_different_folder_is_there(self):
        write_rules(self.tmp, '- Mind MGMT - * => Matt Kindt/Mind MGMT')
        ans = self.check('Mind MGMT - *', 'Other')
        self.assertEqual((ans['state'], ans['existing']), ('replaces', 'Matt Kindt/Mind MGMT'))

    def test_a_missing_folder_is_an_error_not_a_state(self):
        ans = self.check('Mind MGMT - *', 'Matt Kindt/No Such')
        self.assertIsNone(ans['state'])
        self.assertIn('no folder', ans['error'])


if __name__ == '__main__':
    unittest.main()
