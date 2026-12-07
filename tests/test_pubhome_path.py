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


class TypedFolderEndpoints(unittest.TestCase):
    """The dialog's typed folder: a check before Save, and Save refuses a missing folder."""

    def setUp(self):
        import threading
        import urllib.request
        from http.server import ThreadingHTTPServer
        self.urlreq = urllib.request
        self.tmp = Path(tempfile.mkdtemp(prefix='typed_folder_'))
        (self.tmp / 'Matt Kindt' / 'Mind MGMT').mkdir(parents=True)
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), srv.ComicOrganizerV2Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def post(self, path, body):
        import json
        req = self.urlreq.Request(
            f'http://127.0.0.1:{self.httpd.server_address[1]}{path}',
            json.dumps({'dest_dir': str(self.tmp), **body}).encode(),
            {'Content-Type': 'application/json'})
        try:
            with self.urlreq.urlopen(req, timeout=10) as r:
                return r.status, json.load(r)
        except self.urlreq.HTTPError as e:
            return e.code, None

    def test_check_names_a_relative_folder(self):
        status, ans = self.post('/api/publisher-home-check', {'typed_folder': 'Matt Kindt/Mind MGMT'})
        self.assertEqual((status, ans), (200, {'folder': 'Matt Kindt/Mind MGMT', 'error': None}))

    def test_check_accepts_the_full_path_of_this_library(self):
        full = str(self.tmp) + '/Matt Kindt/Mind MGMT/'
        status, ans = self.post('/api/publisher-home-check', {'typed_folder': full})
        self.assertEqual(ans['folder'], 'Matt Kindt/Mind MGMT')

    def test_check_refuses_a_missing_folder(self):
        status, ans = self.post('/api/publisher-home-check', {'typed_folder': 'Matt Kindt/No Such'})
        self.assertEqual(status, 200)
        self.assertIsNone(ans['folder'])
        self.assertIn('no folder', ans['error'])

    def test_check_writes_nothing(self):
        self.post('/api/publisher-home-check', {'typed_folder': 'Matt Kindt/Mind MGMT'})
        self.assertFalse((self.tmp / '.comic_matching_rules.md').exists())

    def test_save_with_a_typed_folder_writes_that_path(self):
        status, ans = self.post('/api/save-publisher-home', {
            'series': 'Mind MGMT', 'file': 'Mind MGMT 001 (2014).cbz', 'typed_folder': 'Matt Kindt/Mind MGMT'})
        self.assertEqual(status, 200)
        text = (self.tmp / '.comic_matching_rules.md').read_text(encoding='utf-8')
        self.assertIn('- Mind MGMT => Matt Kindt/Mind MGMT', text)

    def test_save_refuses_a_missing_typed_folder_and_writes_nothing(self):
        status, _ = self.post('/api/save-publisher-home', {
            'series': 'Mind MGMT', 'file': 'x', 'typed_folder': 'Matt Kindt/No Such'})
        self.assertEqual(status, 400)
        self.assertFalse((self.tmp / '.comic_matching_rules.md').exists())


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
