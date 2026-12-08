#!/usr/bin/env python3
"""The page's Remember helpers: the family base, the rule key, and the 'typed' label.

Runs the real page functions in node. Temp data only.

Run:  python3 -m unittest discover tests
"""
import json
import os
import shutil
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_pubhome_fixes import page_functions, node, HAVE_NODE


@unittest.skipUnless(HAVE_NODE, 'node not installed')
class RememberHelpers(unittest.TestCase):

    def run_js(self, names, body):
        js = page_functions(*names) + '\n' + body
        return node(js)

    def test_base_is_the_part_before_the_first_dash(self):
        got = self.run_js(['rememberBase'], """
console.log(JSON.stringify([rememberBase('MIND MGMT - Secret Files'), rememberBase('Mind MGMT'),
  rememberBase('Mind MGMT - New & Improved')]));""")
        self.assertEqual(got, ['MIND MGMT', None, 'Mind MGMT'])

    def test_the_rule_key_is_family_or_exact(self):
        body = """
const family = { checked: true };
const exact = { checked: false };
const data = [{ id: 7, series: 'Mind MGMT - Bootleg' }];
const _editId = 7;
const document = { querySelector: () => family };
const a = rememberSeriesKey();
document.querySelector = () => exact;
const b = rememberSeriesKey();
const data2 = [{ id: 8, series: 'Mind MGMT' }];
console.log(JSON.stringify([a, b]));"""
        got = self.run_js(['rememberBase', 'rememberSeriesKey'], body)
        self.assertEqual(got, ['Mind MGMT - *', 'Mind MGMT - Bootleg'])

    def test_the_cell_says_typed_and_whether_it_will_remember(self):
        got = self.run_js(['destSourceHtml'], """
console.log(JSON.stringify([
  destSourceHtml({ destOverride: null }),
  destSourceHtml({ destOverride: '/X/', remember: null }),
  destSourceHtml({ destOverride: '/X/', remember: { series: 'A - *', folder: 'X', replace: false } })]));""")
        self.assertEqual(got[0], '')
        self.assertIn('>typed<', got[1])
        self.assertNotIn('will remember', got[1])
        self.assertIn('typed · will remember', got[2])


class ServesItsOwnPage(unittest.TestCase):
    """A server started from a checkout must serve that checkout's page and log folder."""

    def test_the_page_and_log_folder_are_this_checkout(self):
        import pathlib
        import comic_mover
        import serve_v2
        here = pathlib.Path(__file__).resolve().parent.parent
        self.assertEqual(serve_v2.HTML_FILE.resolve(), (here / 'comic_organizer_v2.html').resolve())
        self.assertEqual(comic_mover.LOG_DIR.resolve(), (here / '.logs').resolve())


if __name__ == '__main__':
    unittest.main()
