"""Multi-draft SVG manifest validation, comparison gallery builder, and selection server."""

import base64
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import tempfile
import threading
import xml.etree.ElementTree as ET

from .svg_linter import validate_svg


PACKAGE_TEMPLATE = Path(__file__).resolve().parent / "assets" / "ui-selection.html"
REPO_TEMPLATE = Path(__file__).resolve().parents[2] / "assets" / "ui-selection.html"
TEMPLATE = PACKAGE_TEMPLATE if PACKAGE_TEMPLATE.exists() else REPO_TEMPLATE
MAX_NOTE_LENGTH = 1000

STARTER_ARCHETYPES = [
    ("01-layered.svg", "계층형 개요", "핵심 구성요소와 경계를 상하 계층으로 정리합니다."),
    ("02-flow.svg", "단계·흐름 중심", "입력부터 처리 단계와 분기, 결과까지 순서대로 따라갑니다."),
    ("03-comparison.svg", "기준별 대조", "공통 기준 위에서 선택지별 차이와 한계를 나란히 비교합니다."),
    ("04-hub.svg", "중심 관계도", "핵심 개념을 가운데 두고 주변 의존성과 영향을 연결합니다."),
]


def read_json(path):
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def required_text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be non-empty text")
    return value.strip()


def optional_note(value):
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError("note must be text")
    cleaned = value.strip()
    if len(cleaned) > MAX_NOTE_LENGTH:
        raise ValueError(f"note must be at most {MAX_NOTE_LENGTH} characters")
    return cleaned or None


def init_workspace(target_dir, title="Visual explanation · UI 시안 선택", count=3):
    """Scaffold a starter manifest.json and WCAG-compliant themed SVG drafts."""
    if not 1 <= count <= 8:
        raise ValueError("count must be between 1 and 8")
    out_dir = Path(target_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "manifest.json"
    if manifest_path.exists():
        raise ValueError(f"{manifest_path} already exists")

    options = []
    for idx in range(1, count + 1):
        if idx <= len(STARTER_ARCHETYPES):
            filename, name, desc = STARTER_ARCHETYPES[idx - 1]
        else:
            filename = f"{idx:02d}-draft.svg"
            name = f"시안 {idx}"
            desc = f"대안 구성 {idx}"
        svg_content = (
            '<?xml version="1.0" encoding="utf-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 460" role="img" '
            f'aria-labelledby="t-{idx} d-{idx}">\n'
            f'  <title id="t-{idx}">{name}</title>\n'
            f'  <desc id="d-{idx}">{desc}</desc>\n'
            "  <style>\n"
            "    :root { color-scheme: light dark; --bg:#f8fafc; --card:#ffffff; --ink:#162b3c; --muted:#465f72; --line:#b1c2cf; --accent:#096b70; }\n"
            "    @media (prefers-color-scheme: dark) { :root { --bg:#111f2a; --card:#192d3b; --ink:#eef5fa; --muted:#beced9; --line:#607b8d; --accent:#73d9cf; } }\n"
            "    text { font-family: -apple-system, BlinkMacSystemFont, 'Malgun Gothic', sans-serif; fill: var(--ink); font-size: 16px; }\n"
            "    .heading { font-size: 24px; font-weight: 700; }\n"
            "    .sub { fill: var(--muted); font-size: 15px; }\n"
            "  </style>\n"
            '  <rect width="800" height="460" rx="14" fill="var(--bg)"/>\n'
            '  <rect x="36" y="36" width="728" height="388" rx="12" fill="var(--card)" stroke="var(--line)"/>\n'
            f'  <text x="64" y="88" class="heading">{idx}. {name}</text>\n'
            f'  <text x="64" y="122" class="sub">{desc}</text>\n'
            "</svg>\n"
        )
        (out_dir / filename).write_text(svg_content, encoding="utf-8")
        options.append({"id": idx, "name": name, "description": desc, "svg": filename})

    manifest_data = {"title": required_text(title, "title"), "options": options}
    manifest_path.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"manifest": str(manifest_path), "created_options": len(options)}


def load_gallery(manifest):
    manifest = Path(manifest).resolve()
    data = read_json(manifest)
    if not isinstance(data, dict):
        raise ValueError("manifest must be a JSON object")
    title = required_text(data.get("title"), "title")
    options = data.get("options")
    if not isinstance(options, list) or not options:
        raise ValueError("provide at least one option")
    if any(not isinstance(option, dict) for option in options):
        raise ValueError("each option must be an object")
    ids = [option.get("id") for option in options]
    if any(type(value) is not int or value < 1 for value in ids) or len(set(ids)) != len(ids):
        raise ValueError("option IDs must be unique positive integers")
    gallery = {"title": title, "options": []}
    seen = set()
    for option in sorted(options, key=lambda item: item["id"]):
        relative = required_text(option.get("svg"), "svg")
        path = (manifest.parent / relative).resolve()
        if Path(relative).is_absolute() or not path.is_relative_to(manifest.parent):
            raise ValueError("SVG paths must stay within the manifest directory")
        if path.suffix.lower() != ".svg":
            raise ValueError(f"{relative}: expected an .svg file")
        raw = path.read_bytes()
        validate_svg(raw, relative)
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen:
            raise ValueError("all SVG drafts must have different content")
        seen.add(digest)
        gallery["options"].append({
            "id": option["id"],
            "name": required_text(option.get("name"), "name"),
            "description": required_text(option.get("description"), "description"),
            "svg": path.relative_to(manifest.parent).as_posix(),
            "image": "data:image/svg+xml;base64," + base64.b64encode(raw).decode("ascii"),
        })
    canonical = json.dumps({"manifest": data, "gallery": gallery}, sort_keys=True, ensure_ascii=False)
    gallery["fingerprint"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return gallery


def validate_choice(gallery, choice):
    if not isinstance(choice, dict) or choice.get("fingerprint") != gallery["fingerprint"]:
        raise ValueError("comparison changed; present the current drafts and choose again")
    selected_id = choice.get("selected_id")
    if type(selected_id) is int:
        for option in gallery["options"]:
            if option["id"] == selected_id:
                return option
    available = ", ".join(str(option["id"]) for option in gallery["options"])
    raise ValueError(f"selected_id must match a current option ID: {available}")


def selection_state(manifest, gallery):
    path = Path(manifest).resolve().with_name("selection.json")
    if not path.exists():
        return {"state": "pending"}
    try:
        choice = read_json(path)
        option = validate_choice(gallery, choice)
        if choice.get("svg") != option["svg"] or choice.get("selected_name") != option["name"]:
            raise ValueError("saved option metadata does not match the comparison")
        optional_note(choice.get("note"))
    except (ValueError, TypeError) as exc:
        return {"state": "stale", "message": str(exc)}
    return {"state": "selected", "selection": choice}


def save_choice(manifest, gallery, choice):
    option = validate_choice(gallery, choice)
    note = optional_note(choice.get("note"))
    selection = {
        "schema_version": 1,
        "fingerprint": gallery["fingerprint"],
        "selected_id": option["id"],
        "selected_name": option["name"],
        "svg": option["svg"],
        "selected_at": datetime.now(timezone.utc).isoformat(),
    }
    if note is not None:
        selection["note"] = note
    path = Path(manifest).resolve().with_name("selection.json")
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temp_path = Path(handle.name)
            json.dump(selection, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temp_path, path)
    finally:
        if temp_path and temp_path.exists():
            temp_path.unlink()
    return {"state": "selected", "selection": selection}


def render_gallery(manifest, gallery, token=None, template_path=None):
    payload = {
        **gallery,
        "saved": selection_state(manifest, gallery),
        "token": token,
    }
    encoded = json.dumps(payload, ensure_ascii=False).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    tpl = Path(template_path) if template_path is not None else TEMPLATE
    template = tpl.read_text(encoding="utf-8").replace("__OPTION_COUNT__", str(len(gallery["options"])))
    return template.replace("/*__GALLERY_DATA__*/", encoded)


def handle_http_request(manifest, token, method, path, headers=None, body=b"", expected_origin=None, template_path=None):
    headers = {k.lower(): v for k, v in (headers or {}).items()}
    if method == "GET":
        try:
            if path == "/":
                html = render_gallery(manifest, load_gallery(manifest), token, template_path=template_path)
                return 200, html, "text/html; charset=utf-8", None
            if path == "/selection":
                return 200, selection_state(manifest, load_gallery(manifest)), "application/json; charset=utf-8", None
            return 404, {"error": "not found"}, "application/json; charset=utf-8", None
        except (OSError, ValueError, ET.ParseError) as exc:
            return 400, {"error": str(exc)}, "application/json; charset=utf-8", None

    if method == "POST":
        if path != "/select":
            return 404, {"error": "not found"}, "application/json; charset=utf-8", None
        origin = headers.get("origin")
        if headers.get("x-selection-token") != token or (origin and expected_origin and origin != expected_origin):
            return 403, {"error": "open the local gallery to make a selection"}, "application/json; charset=utf-8", None
        try:
            if not 0 < len(body) <= 8192:
                raise ValueError("invalid selection request size")
            choice = json.loads(body.decode("utf-8"))
            result = save_choice(manifest, load_gallery(manifest), choice)
            return 200, result, "application/json; charset=utf-8", result
        except (OSError, ValueError, ET.ParseError, UnicodeDecodeError) as exc:
            return 409, {"error": str(exc)}, "application/json; charset=utf-8", None

    return 405, {"error": "method not allowed"}, "application/json; charset=utf-8", None


def create_server(manifest, port=0, once=False, on_selected=None, template_path=None):
    manifest = Path(manifest).resolve()
    load_gallery(manifest)
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def respond(self, status, data, content_type="application/json; charset=utf-8"):
            body = data.encode("utf-8") if isinstance(data, str) else json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            status, payload, ctype, _ = handle_http_request(
                manifest, token, "GET", self.path, dict(self.headers), template_path=template_path
            )
            self.respond(status, payload, ctype)

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self.respond(409, {"error": "invalid Content-Length"})
                return
            raw_body = self.rfile.read(min(max(length, 0), 8193)) if length > 0 else b""
            expected = f"http://127.0.0.1:{self.server.server_port}"
            status, payload, ctype, saved = handle_http_request(
                manifest,
                token,
                "POST",
                self.path,
                dict(self.headers),
                raw_body,
                expected_origin=expected,
                template_path=template_path,
            )
            self.respond(status, payload, ctype)
            if saved is not None:
                if on_selected is not None:
                    on_selected(saved)
                if once:
                    threading.Thread(target=self.server.shutdown, daemon=True).start()

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.selection_token = token
    return server
