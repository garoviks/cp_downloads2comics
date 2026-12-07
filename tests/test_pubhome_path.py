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


if __name__ == '__main__':
    unittest.main()
