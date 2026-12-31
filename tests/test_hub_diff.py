from contextlib import redirect_stdout
from datetime import datetime, timezone
from html import escape
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import json
import unittest

from newswire import author_capture, hub_diff, hub_history, quote_http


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
            '<template shadowrootmode="open">'
            f'<details open><summary><slot name="header-0"></slot></summary><pre>{line}</pre></details>'
            '</template><div slot="header-0" class="diff-file-header">'
            '<button class="diff-file-copy" data-path="README.md"></button></div>')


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

    def test_non_text_panel_cannot_steal_lines_from_next_file(self):
        html = (page(declared_additions=2).replace('&quot;files&quot;:1', '&quot;files&quot;:3')
                .replace('</template>', '<details><slot name="header-1"></slot><slot name="body-1"></slot>'
                         '</details><details><slot name="header-2"></slot><pre><div data-line="1" '
                         'data-line-type="change-addition"><span>next &lt; 2</span></div></pre>'
                         '</details></template>'))
        image = ('<div slot="header-1" class="diff-file-header">'
                 '<button class="diff-file-copy" data-path="image.png"></button></div>')
        code = ('<div slot="header-2" class="diff-file-header">'
                '<button class="diff-file-copy" data-path="model.py"></button></div>')
        for extra in (image + code, code + image):
            out = hub_diff.validate((html + extra).encode(), ROW)
            self.assertEqual(out["edits"]["image.png"], [])
            self.assertEqual(out["edits"]["model.py"], [("+", 1, "next < 2")])
            self.assertEqual(out["edits"]["README.md"], [("+", 1, "hello")])

    def test_unknown_slots_repeated_headers_and_unscoped_text_fail(self):
        for html in (page().replace('slot="header-0"', 'slot="header-1"'),
                     page().replace('name="header-0"', 'name="header-2"'),
                     page().replace('data-line="1"', 'data-line="0"'),
                     page().replace('</template>', ''),
                     page().replace('hello', 'first\nsecond'),
                     page().replace('hello', 'first<script></script>'),
                     page() + '<div data-line="1" data-line-type="change-addition">test</div>',
                     page() + '<div slot="header-0" class="diff-file-header"></div>'):
            with self.assertRaises(ValueError):
                hub_diff.validate(html.encode(), ROW)

    def test_committed_pointer_and_template_do_not_prove_model_change(self):
        records = [("+", 2, "oid sha256:" + "8"*64), ("+", 3, "size 650000000")]
        self.assertEqual(hub_diff.category("example.gguf", records), "lfs_pointer")
        self.assertEqual(hub_diff.category("example.gguf", []), "artifact_path")
        self.assertEqual(hub_diff.category("chat_template.jinja", []), "template")

    def test_snapshot_to_details_cli_offline(self):
        d = Path(self.enterContext(TemporaryDirectory()))
        at = datetime(2026, 1, 1, 3, tzinfo=timezone.utc)
        cutoff = "2026-01-01T04:00:00Z"
        policy = b"User-agent: *\nAllow: /\n", "text/plain", ""
        row = dict(ROW["repo"], createdAt=ROW["date"], lastModified=ROW["date"])
        commit = dict(id=ROW["sha"], title="Update", date=ROW["date"])
        def body(item):
            return json.dumps([item]).encode(), "application/json", ""
        self.enterContext(patch.object(author_capture, "now", return_value=at))
        self.enterContext(patch.object(author_capture.time, "sleep"))
        get = self.enterContext(patch.object(quote_http, "_get_checked",
            side_effect=[policy, body(row), policy, body(commit), policy, (page().encode(), "text/html", "")]))

        def invoke(mod, args):
            with redirect_stdout(StringIO()) as buf:
                mod.main(args)
            return json.loads(buf.getvalue())

        pin = author_capture.capture(d/"cat", ["demo"], cutoff)["manifest_sha256"]
        base = [str(d/"cat"), "--pin", pin, "--since", ROW["date"], "--cutoff", cutoff]
        history = invoke(hub_history, [*base, "--live", str(d/"hist")])
        args = [*base, "--commits", str(d/"hist"), "--commit-pin", history["commit_pin"],
                "--ref", history["index"][0]["id"]]
        self.assertEqual(invoke(hub_diff, args)["targets"], [hub_diff.target(ROW)])
        self.assertEqual(get.call_count, 4)
        captured = invoke(hub_diff, [*args, "--live", str(d/"diff")])
        saved = [*args, "--saved", str(d/"diff"), "--diff-pin", captured["diff_pin"], "--show", ROW["id"]]
        result = invoke(hub_diff, saved)
        self.assertEqual(get.call_count, 6)
        self.assertEqual(result["partial"], 0)
        self.assertFalse(result["inference_tested"])
        self.assertFalse(result["file_download_tested"])
        self.assertEqual(result["detail"]["excerpt"][0]["text"], "hello")
        (d/"diff"/"0.html").write_text(page() + "edited")
        with self.assertRaises(SystemExit), patch("sys.stderr", new=StringIO()):
            invoke(hub_diff, saved)
        self.assertEqual(get.call_count, 6)
