import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import unittest.mock


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

import explain_me  # noqa: E402
from explain_me.cli import main as cli_main  # noqa: E402
from explain_me.mcp_server import MCPServer  # noqa: E402


class PackageAndMcpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)

    def test_bundled_html_asset_matches_repo_asset_byte_for_byte(self):
        repo_html = (ROOT / "assets" / "ui-selection.html").read_bytes()
        pkg_html = (ROOT / "src" / "explain_me" / "assets" / "ui-selection.html").read_bytes()
        self.assertEqual(repo_html, pkg_html)

    def test_wcag_contrast_linter_checks_both_light_and_dark_themes(self):
        self.assertAlmostEqual(explain_me.contrast_ratio((0, 0, 0), (255, 255, 255)), 21.0, places=2)
        self.assertAlmostEqual(explain_me.contrast_ratio((255, 255, 255), (255, 255, 255)), 1.0, places=2)

        # Good in light (#111 on #fff), broken in dark (#2a2f36 on #14181e -> < 2:1 contrast).
        dark_broken_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 500 220">'
            "<title>Contrast test</title><desc>Dark mode contrast check.</desc>"
            "<style>"
            ":root{color-scheme:light dark;--bg:#ffffff;--ink:#111111}"
            "@media(prefers-color-scheme:dark){:root{--bg:#14181e;--ink:#2a2f36}}"
            "text{font-size:16px;fill:var(--ink)}"
            "</style>"
            '<rect width="500" height="220" fill="var(--bg)"/>'
            '<text x="32" y="80">다크 모드에서 글자 명암비가 깨지는 예시</text>'
            "</svg>"
        )
        warnings = explain_me.lint_svg(dark_broken_svg)
        codes = [w["code"] for w in warnings]
        self.assertIn("low_contrast", codes)
        self.assertTrue(any("dark-theme contrast" in w["message"] for w in warnings))

        # Large heading (>=24px) passes at ~3.5:1 while normal body (15px) fails at ~3.5:1.
        threshold_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 500 220">'
            "<title>Threshold</title><desc>Large vs small WCAG AA.</desc>"
            "<style>"
            ":root{color-scheme:light dark;--bg:#ffffff;--accent:#8a8a8a}"
            "@media(prefers-color-scheme:dark){:root{--bg:#111111;--accent:#828282}}"
            "</style>"
            '<rect width="500" height="220" fill="var(--bg)"/>'
            '<text x="32" y="70" font-size="28" fill="var(--accent)">Large heading</text>'
            '<text x="32" y="130" font-size="15" fill="var(--accent)">Small body text</text>'
            "</svg>"
        )
        t_warnings = explain_me.lint_svg(threshold_svg)
        low_msgs = [w["message"] for w in t_warnings if w["code"] == "low_contrast"]
        self.assertTrue(any("Small body text" in m for m in low_msgs))
        self.assertFalse(any("Large heading" in m for m in low_msgs))

    def test_cli_init_scaffolds_strict_lint_clean_workspace(self):
        workspace = self.directory / "drafts"
        buf = io.StringIO()
        err = io.StringIO()
        with unittest.mock.patch("sys.stdout", buf), unittest.mock.patch("sys.stderr", err):
            self.assertEqual(cli_main(["init", str(workspace), "--title", "캐시 동작 원리", "--count", "4"]), 0)
            manifest = workspace / "manifest.json"
            self.assertTrue(manifest.exists())
            self.assertEqual(cli_main(["lint", "--strict", str(manifest)]), 0)
            self.assertEqual(cli_main(["init", str(workspace)]), 1)

    def test_mcp_server_end_to_end_newline_and_content_length_framing(self):
        server = MCPServer()
        target_dir = self.directory / "mcp_work"
        manifest_path = target_dir / "manifest.json"

        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "ping"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "init_drafts", "arguments": {"directory": str(target_dir), "count": 3}},
            },
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "inspect_drafts", "arguments": {"manifest": str(manifest_path)}},
            },
            {
                "jsonrpc": "2.0",
                "id": 6,
                "method": "tools/call",
                "params": {"name": "build_gallery", "arguments": {"manifest": str(manifest_path)}},
            },
            {
                "jsonrpc": "2.0",
                "id": 7,
                "method": "tools/call",
                "params": {
                    "name": "record_selection",
                    "arguments": {"manifest": str(manifest_path), "selected_id": 2, "note": "흐름 화살표 굵게"},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 8,
                "method": "tools/call",
                "params": {"name": "get_selection_status", "arguments": {"manifest": str(manifest_path)}},
            },
            {
                "jsonrpc": "2.0",
                "id": 9,
                "method": "tools/call",
                "params": {"name": "lint_svg", "arguments": {"svg_xml": "<svg>invalid</svg>"}},
            },
            {"jsonrpc": "2.0", "id": 10, "method": "unknown/method"},
        ]

        in_buf = io.BytesIO(("\n".join(json.dumps(r) for r in requests) + "\n").encode("utf-8"))
        out_buf = io.BytesIO()
        server.serve_stdio(in_buf, out_buf)

        responses = [json.loads(line) for line in out_buf.getvalue().decode("utf-8").splitlines() if line.strip()]
        # Notification produces no response -> 10 responses for 11 messages.
        self.assertEqual(len(responses), 10)
        by_id = {resp["id"]: resp for resp in responses}

        self.assertEqual(by_id[1]["result"]["serverInfo"]["name"], "explain-me")
        self.assertEqual(by_id[2]["result"], {})
        tool_names = {t["name"] for t in by_id[3]["result"]["tools"]}
        self.assertEqual(
            tool_names,
            {"lint_svg", "init_drafts", "inspect_drafts", "build_gallery", "record_selection", "get_selection_status"},
        )
        self.assertFalse(by_id[4]["result"]["isError"])
        inspected = json.loads(by_id[5]["result"]["content"][0]["text"])
        self.assertEqual(inspected["warning_count"], 0)
        built = json.loads(by_id[6]["result"]["content"][0]["text"])
        self.assertTrue(Path(built["compare_html"]).exists())
        status = json.loads(by_id[8]["result"]["content"][0]["text"])
        self.assertEqual((status["state"], status["selection"]["selected_id"], status["selection"]["note"]), ("selected", 2, "흐름 화살표 굵게"))
        self.assertTrue(by_id[9]["result"]["isError"])
        self.assertEqual(by_id[10]["error"]["code"], -32601)

        # Also verify Content-Length LSP-style framing works cleanly.
        ping_bytes = json.dumps({"jsonrpc": "2.0", "id": 99, "method": "ping"}).encode("utf-8")
        framed_in = io.BytesIO(f"Content-Length: {len(ping_bytes)}\r\n\r\n".encode("ascii") + ping_bytes)
        framed_out = io.BytesIO()
        server.serve_stdio(framed_in, framed_out)
        raw_reply = framed_out.getvalue().decode("utf-8")
        self.assertTrue(raw_reply.startswith("Content-Length:"))
        self.assertEqual(json.loads(raw_reply.split("\r\n\r\n", 1)[1])["id"], 99)


if __name__ == "__main__":
    unittest.main()
