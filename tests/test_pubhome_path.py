#!/usr/bin/env python3
"""Publisher-home rules that name a nested folder, such as 'Matt Kindt/Mind MGMT'.

The user's case: 'Mind MGMT' lives inside the 'Matt Kindt' container, so no series
key names it and a one-word target could never match. A target with a slash is now
a path under the library, checked to exist and to stay inside it.

Temp dirs only. The real library is never touched.

Run:  python3 -m unittest discover tests
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths

gen = paths.load_generator()
srv = paths.load_serve_v2()


class NestedPublisherHome(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='pubhome_path_'))
        (self.tmp / 'Matt Kindt' / 'Mind MGMT').mkdir(parents=True)
        self.saved = (gen.DEST_DIR, dict(gen._PUBLISHER_HOME_CACHE))
        gen.DEST_DIR = self.tmp
        gen._PUBLISHER_HOME_CACHE.clear()
        gen._PUBLISHER_HOME_REPORTED.clear()

    def tearDown(self):
        gen.DEST_DIR = self.saved[0]
        gen._PUBLISHER_HOME_CACHE.clear()
        gen._PUBLISHER_HOME_CACHE.update(self.saved[1])
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_rule(self, target):
        (self.tmp / '.comic_matching_rules.md').write_text(
            "# Rules\n\n## Publisher home (1)\n\n- Mind MGMT => " + target + "\n",
            encoding='utf-8')

    def test_nested_target_matches_the_path(self):
        self.write_rule('Matt Kindt/Mind MGMT')
        hit = gen.find_publisher_home_match('Mind MGMT', {})
        self.assertIsNotNone(hit)
        self.assertEqual(hit[1]['folders'], ['Matt Kindt/Mind MGMT'])

    def test_trailing_slash_is_the_same_target(self):
        self.write_rule('/Matt Kindt/Mind MGMT/')
        hit = gen.find_publisher_home_match('Mind MGMT', {})
        self.assertEqual(hit[1]['folders'], ['Matt Kindt/Mind MGMT'])

    def test_missing_nested_folder_is_ignored(self):
        self.write_rule('Matt Kindt/No Such Folder')
        self.assertIsNone(gen.find_publisher_home_match('Mind MGMT', {}))

    def test_path_out_of_library_is_ignored(self):
        self.write_rule('../outside')
        self.assertIsNone(gen.find_publisher_home_match('Mind MGMT', {}))

    def test_flat_name_still_uses_the_series_map(self):
        self.write_rule('Matt Kindt')
        dest_map = {'Matt Kindt': {'folders': ['Matt Kindt'], 'files_in_folders': [], 'loose_files': []}}
        hit = gen.find_publisher_home_match('Mind MGMT', dest_map)
        self.assertEqual(hit[0], 'Matt Kindt')


class SaveTarget(unittest.TestCase):
    def test_accepts_nested_path(self):
        self.assertEqual(srv.clean_rule_target('/Matt Kindt/Mind MGMT/'), 'Matt Kindt/Mind MGMT')

    def test_refuses_dots_and_empty_parts(self):
        for bad in ('../x', 'a/../b', 'a//b', './a', 'a\\b', 'a\nb', ''):
            with self.assertRaises(ValueError, msg=repr(bad)):
                srv.clean_rule_target(bad)

    def test_container_rules_still_refuse_paths(self):
        with self.assertRaises(ValueError):
            srv.clean_rule_folder('Matt Kindt/Mind MGMT')


class FullPathOverride(unittest.TestCase):
    """The mover reads a typed full path as the library, not as a folder under it."""

    def setUp(self):
        self.mover = paths.load_mover()
        self.tmp = Path(tempfile.mkdtemp(prefix='fullpath_'))
        (self.tmp / 'Matt Kindt' / 'Mind MGMT').mkdir(parents=True)
        self.saved = self.mover.DEST_DIR
        self.mover.DEST_DIR = self.tmp

    def tearDown(self):
        self.mover.DEST_DIR = self.saved
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_full_path_is_the_library_folder(self):
        got = self.mover.resolve_under_dest(str(self.tmp) + '/Matt Kindt/Mind MGMT/')
        self.assertEqual(got, (self.tmp / 'Matt Kindt' / 'Mind MGMT').resolve())

    def test_full_path_to_the_root_is_the_root(self):
        self.assertEqual(self.mover.resolve_under_dest(str(self.tmp) + '/'), self.tmp.resolve())

    def test_relative_path_unchanged(self):
        got = self.mover.resolve_under_dest('/Matt Kindt/Mind MGMT/')
        self.assertEqual(got, (self.tmp / 'Matt Kindt' / 'Mind MGMT').resolve())

    def test_absolute_path_elsewhere_stays_library_relative(self):
        got = self.mover.resolve_under_dest('/etc/cron.d')
        self.assertEqual(got, (self.tmp / 'etc' / 'cron.d').resolve())

    def test_sibling_with_the_root_as_a_prefix_is_not_under_the_root(self):
        sibling = str(self.tmp) + 'Old/x'
        got = self.mover.resolve_under_dest(sibling)
        # Read as library-relative (the root's text is not a prefix with '/'), so it
        # lands inside the library, never at the sibling.
        self.assertIsNotNone(got)
        self.assertTrue(str(got).startswith(str(self.tmp.resolve()) + os.sep))

    def test_escape_still_refused(self):
        self.assertIsNone(self.mover.resolve_under_dest('../../../tmp/pwned'))


class FullPathRule(unittest.TestCase):
    def test_full_path_saves_as_the_library_part(self):
        self.assertEqual(
            srv.clean_rule_target('/mnt/extramedia/Comics/Matt Kindt/Mind MGMT/'),
            'Matt Kindt/Mind MGMT')

    def test_nested_match_lists_its_comic_files(self):
        tmp = Path(tempfile.mkdtemp(prefix='nested_files_'))
        try:
            d = tmp / 'Matt Kindt' / 'Mind MGMT'
            d.mkdir(parents=True)
            (d / 'Mind MGMT 001 (2014).cbz').write_text('x')
            (d / 'notes.txt').write_text('x')
            gen = paths.load_generator()
            saved = (gen.DEST_DIR, dict(gen._PUBLISHER_HOME_CACHE))
            try:
                gen.DEST_DIR = tmp
                gen._PUBLISHER_HOME_CACHE.clear()
                (tmp / '.comic_matching_rules.md').write_text(
                    "## Publisher home (1)\n\n- Mind MGMT => Matt Kindt/Mind MGMT\n", encoding='utf-8')
                hit = gen.find_publisher_home_match('Mind MGMT', {})
                self.assertEqual(hit[1]['files_in_folders'], ['Mind MGMT 001 (2014).cbz'])
            finally:
                gen.DEST_DIR = saved[0]
                gen._PUBLISHER_HOME_CACHE.clear()
                gen._PUBLISHER_HOME_CACHE.update(saved[1])
        finally:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
