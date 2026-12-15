import contextlib
import http.client
import importlib.util
import io
import json
from pathlib import Path
import re
import tempfile
import threading
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("ui_harness", ROOT / "scripts" / "ui_harness.py")
harness = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(harness)

THEMED_STYLE = (
    "<style>:root{color-scheme:light dark;--bg:#fff;--ink:#111}"
    "@media(prefers-color-scheme:dark){:root{--bg:#111;--ink:#eee}}"
    "text{font-size:18px;fill:var(--ink)}</style>"
)


class SelectionHarnessTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.manifest = self.directory / "manifest.json"
        self.data = {"title": "테스트 architecture", "options": []}
        self.set_options(range(1, 5))

    def set_options(self, ids):
        self.data["options"] = []
        for number in ids:
            filename = f"{number:02}.svg"
            (self.directory / filename).write_text(
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 736 440">'
                f"<title>Draft {number}</title><desc>A test architecture map.</desc>"
                f"{THEMED_STYLE}"
                f'<rect width="736" height="440" fill="var(--bg)"/>'
                f'<text x="40" y="80" font-size="28">Layout {number}</text></svg>',
                encoding="utf-8",
            )
            self.data["options"].append({
                "id": number,
                "name": f"시안 {number}",
                "description": f"구성 {number}",
                "svg": filename,
            })
        self.write_manifest()

    def write_manifest(self):
        self.manifest.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")

    def run_cli(self, *args):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = harness.main(list(args))
        return code, stdout.getvalue(), stderr.getvalue()

    def test_portable_gallery_embeds_options_and_escapes_manifest_text(self):
        self.data["title"] = '</script><script>alert("title")</script> __OPTION_COUNT__'
        self.write_manifest()
        code, output, error = self.run_cli("build", str(self.manifest))
        self.assertEqual((code, error), (0, ""))
        html = Path(output.strip()).read_text(encoding="utf-8")
        payload = re.search(r'<script id="gallery-data" type="application/json">(.*?)</script>', html, re.S)[1]
        data = json.loads(payload)
        self.assertEqual(data["title"], self.data["title"])
        self.assertEqual(len(data["options"]), len(self.data["options"]))
        self.assertTrue(all(option["image"].startswith("data:image/svg+xml;base64,") for option in data["options"]))
        self.assertNotIn("<script>", payload)
        self.assertIsNone(data["token"])
        self.assertEqual(data["saved"]["state"], "pending")

    def test_gallery_template_avoids_ui_slop_and_supports_compare_and_theme(self):
        template = (ROOT / "assets" / "ui-selection.html").read_text(encoding="utf-8")
        self.assertNotRegex(template, r'https?://')
        self.assertNotIn("eyebrow", template)
        self.assertNotIn("uppercase", template.lower())
        for feature_id in ('id="theme-toggle"', 'id="compare-dialog"', 'id="revision-note"'):
            self.assertIn(feature_id, template)
        declared_px = [float(val) for val in re.findall(r"font(?:-size)?\s*:\s*(\d+(?:\.\d+)?)px", template)]
        self.assertTrue(declared_px)
        self.assertTrue(all(px >= 13.0 for px in declared_px), f"Found sub-13px font sizes: {declared_px}")

    def test_variable_counts_and_sparse_ids_can_build_choose_and_resume(self):
        cases = [list(range(1, count + 1)) for count in (1, 3, 6, 8, 12)]
        cases.append([19, 2, 7])
        for ids in cases:
            with self.subTest(ids=ids):
                self.set_options(ids)
                code, output, error = self.run_cli("build", str(self.manifest))
                self.assertEqual((code, error), (0, ""))
                html = Path(output.strip()).read_text(encoding="utf-8")
                payload = json.loads(re.search(r'<script id="gallery-data" type="application/json">(.*?)</script>', html, re.S)[1])
                self.assertEqual([option["id"] for option in payload["options"]], sorted(ids))
                self.assertIn(f'aria-label="UI 시안 {len(ids)}개"', html)
                self.assertIn(f"같은 분석, {len(ids)}가지 표현.", html)
                selected_id = max(ids)
                self.assertEqual(self.run_cli("choose", str(self.manifest), str(selected_id))[0], 0)
                code, output, _ = self.run_cli("status", str(self.manifest))
                self.assertEqual(code, 0)
                selection = json.loads(output)["selection"]
                self.assertEqual(
                    (selection["selected_id"], selection["svg"]),
                    (selected_id, f"{selected_id:02}.svg"),
                )
                self.assertEqual(self.run_cli("choose", str(self.manifest), str(selected_id + 1))[0], 1)

    def test_native_inspect_choose_with_note_and_resume_need_no_html_template(self):
        self.set_options([2, 7, 19])
        with patch.object(harness, "TEMPLATE", self.directory / "no-template.html"):
            code, output, error = self.run_cli("inspect", str(self.manifest))
            self.assertEqual((code, error), (0, ""))
            data = json.loads(output)
            self.assertEqual(data["title"], self.data["title"])
            self.assertEqual(data["warning_count"], 0)
            self.assertEqual([option["id"] for option in data["options"]], [2, 7, 19])
            self.assertEqual(data["options"][-1]["svg"], "19.svg")
            self.assertEqual(data["options"][-1]["warnings"], [])
            self.assertTrue(data["fingerprint"])
            self.assertNotIn("data:image/", output)
            self.assertFalse((self.directory / "compare.html").exists())
            self.assertFalse((self.directory / "selection.json").exists())
            self.assertEqual(
                self.run_cli("choose", str(self.manifest), "19", "--note", "오른쪽 예시를 표로 정리")[0],
                0,
            )
            code, output, _ = self.run_cli("status", str(self.manifest))
            self.assertEqual(code, 0)
            saved = json.loads(output)["selection"]
            self.assertEqual(saved["selected_id"], 19)
            self.assertEqual(saved["note"], "오른쪽 예시를 표로 정리")
            self.assertEqual(
                self.run_cli("choose", str(self.manifest), "19", "--note", "x" * 1001)[0],
                1,
            )

    def test_rejects_missing_duplicate_and_noninteger_options(self):
        originals = self.data["options"][:]
        invalid = [[], None, "not a list", [None], originals + [originals[0]]]
        invalid.extend(
            [{**originals[0], "id": value}] + originals[1:]
            for value in (True, 0, -1, "1", 1.5)
        )
        for options in invalid:
            with self.subTest(options=options):
                self.data["options"] = options
                self.write_manifest()
                with self.assertRaises(ValueError):
                    harness.load_gallery(self.manifest)
        self.data["options"] = originals
        self.write_manifest()
        (self.directory / "02.svg").write_bytes((self.directory / "01.svg").read_bytes())
        with self.assertRaisesRegex(ValueError, "different content"):
            harness.load_gallery(self.manifest)

    def test_svg_must_be_portable_accessible_and_have_unique_ids(self):
        path = self.directory / "01.svg"
        original = path.read_text(encoding="utf-8")
        invalid = (
            original.replace('viewBox="0 0 736 440"', 'viewBox="0 0 0 440"'),
            original.replace("<title>Draft 1</title>", ""),
            original.replace("</svg>", '<image href="https://example.com/image.png"/></svg>'),
            original.replace("</svg>", "<style>rect{fill:url(https://example.com/x)}</style></svg>"),
            original.replace("</svg>", "<script>alert(1)</script></svg>"),
            original.replace("</svg>", '<g id="dup"/><g id="dup"/></svg>'),
            '<!DOCTYPE svg [<!ENTITY x "hello">]>' + original,
        )
        for svg in invalid:
            with self.subTest(svg=svg):
                path.write_text(svg, encoding="utf-8")
                with self.assertRaises(ValueError):
                    harness.load_gallery(self.manifest)

    def test_svg_layout_linter_catches_font_overflow_overlap_and_passes_repo_docs(self):
        # 1. Production overview SVGs must pass with zero warnings.
        for doc_svg in ("overview.svg", "overview-mobile.svg"):
            code, output, error = self.run_cli("lint", "--strict", str(ROOT / "docs" / doc_svg))
            self.assertEqual((code, error), (0, ""), f"{doc_svg} failed strict lint: {output}")
            self.assertEqual(json.loads(output)["warning_count"], 0)

        # 2. Flawed SVG must trigger small_font, container_overflow, viewbox_overflow, text_overlap, missing_dark_theme.
        flawed = self.directory / "flawed.svg"
        flawed.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 240">'
            "<title>Flawed</title><desc>Layout lint checks.</desc>"
            '<rect width="400" height="240" fill="#fff"/>'
            '<rect x="20" y="30" width="120" height="60" fill="#eee"/>'
            '<text x="28" y="60" font-size="18">한글 텍스트가 카드 가로폭을 훨씬 넘어갑니다</text>'
            '<text x="340" y="120" font-size="18">뷰포트 바깥으로 잘리는 문구</text>'
            '<text x="30" y="170" font-size="9">너무 작은 캡션</text>'
            '<text x="30" y="210" font-size="18">겹치는 첫 번째 줄</text>'
            '<text x="35" y="212" font-size="18">겹치는 두 번째 줄</text>'
            "</svg>",
            encoding="utf-8",
        )
        code, output, _ = self.run_cli("lint", "--strict", str(flawed))
        self.assertEqual(code, 1)
        report = json.loads(output)
        codes = {w["code"] for w in report["files"][0]["warnings"]}
        self.assertEqual(
            codes,
            {"missing_dark_theme", "container_overflow", "viewbox_overflow", "small_font", "text_overlap"},
        )

    def test_svg_path_cannot_escape_output_directory(self):
        for path in ("../outside.svg", str(self.directory / "01.svg")):
            with self.subTest(path=path):
                self.data["options"][0]["svg"] = path
                self.write_manifest()
                with self.assertRaisesRegex(ValueError, "within"):
                    harness.load_gallery(self.manifest)

    def test_selection_resumes_and_any_changed_draft_invalidates_it(self):
        self.set_options(range(1, 7))
        self.assertEqual(self.run_cli("status", str(self.manifest))[0], 2)
        self.assertEqual(self.run_cli("choose", str(self.manifest), "3")[0], 0)
        code, output, _ = self.run_cli("status", str(self.manifest))
        self.assertEqual(code, 0)
        selection = json.loads(output)["selection"]
        self.assertEqual((selection["selected_id"], selection["svg"]), (3, "03.svg"))
        self.assertTrue(selection["selected_at"])
        path = self.directory / "06.svg"
        path.write_text(path.read_text(encoding="utf-8").replace("Layout 6", "New layout"), encoding="utf-8")
        code, output, _ = self.run_cli("status", str(self.manifest))
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output)["state"], "stale")

    def test_changing_option_count_requires_a_new_choice(self):
        self.set_options(range(1, 7))
        self.assertEqual(self.run_cli("choose", str(self.manifest), "3")[0], 0)
        self.data["options"] = self.data["options"][:3]
        self.write_manifest()
        code, output, _ = self.run_cli("status", str(self.manifest))
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output)["state"], "stale")
        self.assertEqual(self.run_cli("choose", str(self.manifest), "2")[0], 0)
        self.assertEqual(self.run_cli("status", str(self.manifest))[0], 0)

    def test_downloaded_choice_import_and_invalid_import_preserves_choice(self):
        self.set_options(range(1, 7))
        gallery = harness.load_gallery(self.manifest)
        download = self.directory / "download.json"
        download.write_text(
            json.dumps({"fingerprint": gallery["fingerprint"], "selected_id": 6, "note": "색상 대비 강화"}),
            encoding="utf-8",
        )
        self.assertEqual(self.run_cli("import", str(self.manifest), str(download))[0], 0)
        saved = harness.selection_state(self.manifest, gallery)["selection"]
        self.assertEqual((saved["selected_id"], saved["note"]), (6, "색상 대비 강화"))
        for choice in (
            {"fingerprint": "old", "selected_id": 1},
            {"fingerprint": gallery["fingerprint"], "selected_id": True},
            {"fingerprint": gallery["fingerprint"], "selected_id": 1, "note": 123},
            [],
            None,
        ):
            with self.subTest(choice=choice):
                download.write_text(json.dumps(choice), encoding="utf-8")
                self.assertEqual(self.run_cli("import", str(self.manifest), str(download))[0], 1)
                self.assertEqual(harness.selection_state(self.manifest, gallery)["selection"]["selected_id"], 6)

    def test_http_handler_and_browser_server_save_reselect_and_block_stale_saves(self):
        self.set_options([2, 7, 19])
        # Always verify pure HTTP routing directly (works in network-disabled agent sandboxes too).
        token = "test_token_123"
        expected_origin = "http://127.0.0.1:9999"
        status, html, _, _ = harness.handle_http_request(self.manifest, token, "GET", "/")
        self.assertEqual(status, 200)
        payload = json.loads(re.search(r'<script id="gallery-data" type="application/json">(.*?)</script>', html, re.S)[1])
        choice = {"fingerprint": payload["fingerprint"], "selected_id": 7, "note": "타임라인 강조"}
        raw_choice = json.dumps(choice).encode("utf-8")
        self.assertEqual(
            harness.handle_http_request(self.manifest, token, "POST", "/select", {}, raw_choice, expected_origin)[0],
            403,
        )
        self.assertEqual(
            harness.handle_http_request(
                self.manifest,
                token,
                "POST",
                "/select",
                {"X-Selection-Token": token, "Origin": "https://evil.example"},
                raw_choice,
                expected_origin,
            )[0],
            403,
        )
        self.assertFalse((self.directory / "selection.json").exists())
        status, _, _, saved = harness.handle_http_request(
            self.manifest,
            token,
            "POST",
            "/select",
            {"X-Selection-Token": token, "Origin": expected_origin},
            raw_choice,
            expected_origin,
        )
        self.assertEqual(status, 200)
        self.assertEqual((saved["selection"]["selected_id"], saved["selection"]["note"]), (7, "타임라인 강조"))
        self.data["title"] = "Revised comparison"
        self.write_manifest()
        self.assertEqual(
            harness.handle_http_request(
                self.manifest,
                token,
                "POST",
                "/select",
                {"X-Selection-Token": token},
                raw_choice,
                expected_origin,
            )[0],
            409,
        )
        self.assertEqual(harness.handle_http_request(self.manifest, token, "GET", "/selection")[1]["state"], "stale")

        # Also test live ThreadingHTTPServer + --once shutdown whenever loopback sockets are permitted.
        self.data["title"] = "Live socket comparison"
        self.write_manifest()
        try:
            server = harness.create_server(self.manifest, once=True)
        except PermissionError:
            with patch.object(harness, "create_server", side_effect=PermissionError("sandbox blocked")):
                code, _, err = self.run_cli("serve", str(self.manifest))
                self.assertEqual(code, 1)
                self.assertIn("build", err)
            return

        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)

        def request(method, route, body_obj=None, tok=None):
            connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            headers = {"Content-Type": "application/json"}
            if tok:
                headers["X-Selection-Token"] = tok
            connection.request(method, route, body=json.dumps(body_obj) if body_obj is not None else None, headers=headers)
            response = connection.getresponse()
            res = response.status, response.read().decode("utf-8")
            connection.close()
            return res

        try:
            status, live_html = request("GET", "/")
        except PermissionError:
            server.shutdown()
            worker.join(timeout=2)
            return
        live_payload = json.loads(re.search(r'<script id="gallery-data" type="application/json">(.*?)</script>', live_html, re.S)[1])
        live_choice = {"fingerprint": live_payload["fingerprint"], "selected_id": 19}
        self.assertEqual(request("POST", "/select", live_choice)[0], 403)
        self.assertEqual(request("POST", "/select", live_choice, live_payload["token"])[0], 200)
        # Because once=True, server.serve_forever() must exit automatically without manual shutdown!
        worker.join(timeout=3)
        self.assertFalse(worker.is_alive(), "serve --once did not shut down automatically after selection")


    def test_skill_package_metadata_and_frontmatter_contracts(self):
        skill_text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(skill_text.startswith("---\n"))
        end = skill_text.find("\n---\n", 4)
        self.assertGreater(end, 0)
        header = skill_text[4:end]
        self.assertIn("name: explain-me", header)
        self.assertIn("description:", header)
        openai_yaml = (ROOT / "agents" / "openai.yaml").read_text(encoding="utf-8")
        self.assertIn('display_name: "explain_me"', openai_yaml)
        self.assertTrue((ROOT / "LICENSE").exists())


if __name__ == "__main__":
    unittest.main()
