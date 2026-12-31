from html import escape
import json
import unittest

from newswire import hub_diff


ROW = {
    "repo": {"id": "demo/Model", "sha": "a" * 40, "private": False, "disabled": False, "gated": False},
    "sha": "a" * 40,
    "date": "2026-01-01T00:00:00Z",
    "id": "demo/Model@" + "a" * 40,
}


def page(*, blank=False, declared_additions=1):
    url = hub_diff.target(ROW)
    data = json.dumps({"viewMode": "split", "query": {}, "stats": {
        "files": 1, "additions": declared_additions, "deletions": 0}}, separators=(",", ":"))
    line = '<div data-line="1" data-line-type="change-addition"><span>hello</span></div>'
    if blank:
        line += '<div data-line="2" data-line-type="change-addition"><span>\n</span></div>'
    return (f'<link rel="canonical" href="{url}"><time title="Thu, 01 Jan 2026 00:00:00 GMT"></time>'
            f'<div data-target="DiffToolbar" data-props="{escape(data, quote=True)}"></div>'
            f'<details open><pre><code>{line}</code></pre></details>'
            '<div><button class="diff-file-copy" data-path="README.md"></button></div>')


class HubDiffTest(unittest.TestCase):
    def test_file_body_is_bound_after_header_and_blank_line_is_safe(self):
        value = hub_diff.validate(page(blank=True, declared_additions=2).encode(), ROW)
        self.assertEqual(value["visible"], {"files": 1, "additions": 2, "deletions": 0})
        self.assertEqual(value["edits"]["README.md"][1][-1], "")

    def test_page_count_difference_is_explicit(self):
        value = hub_diff.validate(page(declared_additions=2).encode(), ROW)
        self.assertLess(value["visible"]["additions"], value["stats"]["additions"])

    def test_bad_revision_clock_is_rejected(self):
        with self.assertRaises(ValueError):
            hub_diff.validate(page().replace("Thu, 01 Jan 2026", "Thu, 2 Jan 2026").encode(), ROW)
