#!/usr/bin/env python3
"""Inspect, lint, and select SVG drafts, with an optional HTML comparison gallery."""

import argparse
import base64
from datetime import datetime, timezone
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import re
import secrets
import sys
import tempfile
import threading
import unicodedata
import xml.etree.ElementTree as ET


TEMPLATE = Path(__file__).resolve().parents[1] / "assets" / "ui-selection.html"
SVG_NS = "{http://www.w3.org/2000/svg}"
MAX_NOTE_LENGTH = 1000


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


def parse_viewbox(root, path):
    box = [float(part) for part in re.split(r"[\s,]+", root.get("viewBox", "").strip()) if part]
    if len(box) != 4 or not all(math.isfinite(n) for n in box) or min(box[2:]) <= 0:
        raise ValueError(f"{path}: expected a positive viewBox")
    return box


def validate_svg(raw, path):
    text = raw.decode("utf-8")
    if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", text, re.I):
        raise ValueError(f"{path}: XML entities and doctypes are unsupported")
    root = ET.fromstring(raw)
    if root.tag != SVG_NS + "svg":
        raise ValueError(f"{path}: expected an SVG root with its namespace")
    parse_viewbox(root, path)
    for tag in ("title", "desc"):
        node = root.find(SVG_NS + tag)
        if node is None or not "".join(node.itertext()).strip():
            raise ValueError(f"{path}: missing {tag}")
    seen_ids = set()
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag in {"script", "foreignObject"}:
            raise ValueError(f"{path}: scripts and embedded HTML are unsupported")
        node_id = node.get("id")
        if node_id is not None:
            cleaned_id = node_id.strip()
            if not cleaned_id or cleaned_id in seen_ids:
                raise ValueError(f"{path}: duplicate or empty id '{node_id}'")
            seen_ids.add(cleaned_id)
        for attr, value in node.attrib.items():
            attr = attr.rsplit("}", 1)[-1]
            if attr.lower().startswith("on"):
                raise ValueError(f"{path}: event handlers are unsupported")
            if attr in {"href", "src", "base"} and not value.startswith("#"):
                raise ValueError(f"{path}: references must be local SVG fragments")
        css = " ".join(node.attrib.values())
        if tag == "style":
            css += " " + "".join(node.itertext())
        if "@import" in css.lower() or any(
            not ref.strip(" \t\r\n\"'").startswith("#")
            for ref in re.findall(r"url\s*\((.*?)\)", css, re.I | re.S)
        ):
            raise ValueError(f"{path}: external CSS resources are unsupported")


def _parse_number(raw, default=0.0):
    if raw is None:
        return default
    match = re.match(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+))", str(raw))
    return float(match.group(1)) if match else default


def _parse_translate(transform_str):
    if not transform_str:
        return 0.0, 0.0
    tx, ty = 0.0, 0.0
    for match in re.finditer(r"translate\s*\(\s*([+-]?(?:\d+\.?\d*|\.\d+))(?:[\s,]+([+-]?(?:\d+\.?\d*|\.\d+)))?\s*\)", transform_str):
        tx += float(match.group(1))
        if match.group(2) is not None:
            ty += float(match.group(2))
    return tx, ty


def _parse_css_rules(style_text):
    cleaned = re.sub(r"/\*.*?\*/", "", style_text, flags=re.S)
    # Strip @media blocks before extracting base typography rules so dark-mode overrides don't break parsing.
    without_media = re.sub(r"@media[^{]+\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", cleaned, flags=re.S)
    rules = []
    for selector_group, body in re.findall(r"([^{}]+)\{([^{}]*)\}", without_media):
        props = {}
        for decl in body.split(";"):
            if ":" in decl:
                key, val = decl.split(":", 1)
                props[key.strip().lower()] = val.strip()
        if not props:
            continue
        for selector in selector_group.split(","):
            sel = selector.strip()
            if sel and not sel.startswith("@") and not sel.startswith(":"):
                rules.append((sel, props))
    return rules


def _parse_inline_style(style_attr):
    props = {}
    if not style_attr:
        return props
    for decl in style_attr.split(";"):
        if ":" in decl:
            key, val = decl.split(":", 1)
            props[key.strip().lower()] = val.strip()
    return props


def _resolve_node_style(node, css_rules, inherited):
    tag = node.tag.rsplit("}", 1)[-1]
    classes = set((node.get("class") or "").split())
    node_id = node.get("id")
    resolved = dict(inherited)
    for specificity in (0, 1, 2):
        for sel, props in css_rules:
            matched = (
                (specificity == 0 and sel == tag)
                or (specificity == 1 and sel.startswith(".") and sel[1:] in classes)
                or (specificity == 1 and "." in sel and not sel.startswith(".") and sel.split(".", 1)[0] == tag and sel.split(".", 1)[1] in classes)
                or (specificity == 2 and node_id and sel == f"#{node_id}")
            )
            if matched:
                for key in ("font-size", "text-anchor", "font-weight", "display", "visibility"):
                    if key in props:
                        resolved[key] = props[key]
    for attr in ("font-size", "text-anchor", "font-weight", "display", "visibility"):
        if node.get(attr) is not None:
            resolved[attr] = node.get(attr)
    inline = _parse_inline_style(node.get("style"))
    for key in ("font-size", "text-anchor", "font-weight", "display", "visibility"):
        if key in inline:
            resolved[key] = inline[key]
    return resolved


def _estimate_text_width(content, font_size, is_bold=False):
    width = 0.0
    for ch in content:
        if ch.isspace():
            width += 0.30 * font_size
            continue
        east_asian = unicodedata.east_asian_width(ch)
        if east_asian in ("W", "F"):
            width += 0.94 * font_size
        elif ch in "ijlI1|.,:;!'`()[]{}":
            width += 0.32 * font_size
        elif ch in "mwMW@%&":
            width += 0.82 * font_size
        elif ch.isupper():
            width += 0.64 * font_size
        else:
            width += 0.54 * font_size
    if is_bold:
        width *= 1.04
    return width


def lint_svg(raw, path="<svg>"):
    """Perform zero-dependency static readability, theme, and layout checks on an SVG."""
    validate_svg(raw, path)
    root = ET.fromstring(raw)
    vx, vy, vw, vh = parse_viewbox(root, path)
    vb_right, vb_bottom = vx + vw, vy + vh

    full_style_text = "\n".join("".join(node.itertext()) for node in root.iter(SVG_NS + "style"))
    css_rules = _parse_css_rules(full_style_text)
    warnings = []

    if "prefers-color-scheme" not in full_style_text.lower() and "light-dark(" not in raw.decode("utf-8").lower():
        warnings.append({
            "code": "missing_dark_theme",
            "message": "SVG has no dark-theme adaptation (@media (prefers-color-scheme: dark) or light-dark()).",
        })

    card_rects = []
    text_boxes = []
    non_render_tags = {"defs", "clipPath", "mask", "marker", "pattern", "symbol", "metadata", "title", "desc", "style"}

    def walk(node, tx, ty, inherited):
        tag = node.tag.rsplit("}", 1)[-1]
        if tag in non_render_tags:
            return
        dx_t, dy_t = _parse_translate(node.get("transform"))
        cur_tx, cur_ty = tx + dx_t, ty + dy_t
        style = _resolve_node_style(node, css_rules, inherited)
        if style.get("display") == "none" or style.get("visibility") == "hidden":
            return

        if tag == "rect":
            rx = cur_tx + _parse_number(node.get("x"), 0.0)
            ry = cur_ty + _parse_number(node.get("y"), 0.0)
            rw = _parse_number(node.get("width"), 0.0)
            rh = _parse_number(node.get("height"), 0.0)
            if rw > 0 and rh > 0:
                if rx < vx - 2 or ry < vy - 2 or rx + rw > vb_right + 2 or ry + rh > vb_bottom + 2:
                    warnings.append({
                        "code": "viewbox_overflow",
                        "message": f"rect ({rx:.0f},{ry:.0f} {rw:.0f}x{rh:.0f}) extends outside viewBox.",
                    })
                # Keep card-sized rects (exclude full-canvas backgrounds and tiny icon squares).
                if (rw * rh) < 0.85 * (vw * vh) and rw >= 60 and rh >= 32:
                    card_rects.append((rx, ry, rx + rw, ry + rh))
            return

        if tag == "text":
            base_x = cur_tx + _parse_number(node.get("x"), 0.0)
            base_y = cur_ty + _parse_number(node.get("y"), 0.0)
            tspans = [child for child in node if child.tag.rsplit("}", 1)[-1] == "tspan"]
            if tspans:
                cursor_x, cursor_y = base_x, base_y
                for tspan in tspans:
                    t_style = _resolve_node_style(tspan, css_rules, style)
                    fs = _parse_number(t_style.get("font-size"), 16.0)
                    if tspan.get("x") is not None:
                        cursor_x = cur_tx + _parse_number(tspan.get("x"), base_x - cur_tx)
                    if tspan.get("y") is not None:
                        cursor_y = cur_ty + _parse_number(tspan.get("y"), base_y - cur_ty)
                    cursor_x += _parse_number(tspan.get("dx"), 0.0)
                    cursor_y += _parse_number(tspan.get("dy"), 0.0)
                    content = re.sub(r"\s+", " ", "".join(tspan.itertext())).strip()
                    if content:
                        _record_text_line(content, cursor_x, cursor_y, fs, t_style)
                        if tspan.get("x") is None:
                            cursor_x += _estimate_text_width(content, fs)
            else:
                fs = _parse_number(style.get("font-size"), 16.0)
                content = re.sub(r"\s+", " ", "".join(node.itertext())).strip()
                if content:
                    _record_text_line(content, base_x, base_y, fs, style)
            return

        for child in node:
            walk(child, cur_tx, cur_ty, style)

    def _record_text_line(content, anchor_x, baseline_y, fs, style):
        if fs < 11.0:
            warnings.append({
                "code": "small_font",
                "message": f"Text '{content[:32]}' uses font-size {fs:g}px (< 11px minimum).",
            })
        weight = str(style.get("font-weight", "400")).lower()
        is_bold = weight in {"bold", "bolder", "600", "700", "800", "900"}
        est_w = _estimate_text_width(content, fs, is_bold=is_bold)
        anchor = style.get("text-anchor", "start")
        if anchor == "middle":
            x1, x2 = anchor_x - est_w / 2.0, anchor_x + est_w / 2.0
        elif anchor == "end":
            x1, x2 = anchor_x - est_w, anchor_x
        else:
            x1, x2 = anchor_x, anchor_x + est_w
        y1 = baseline_y - 0.80 * fs
        y2 = baseline_y + 0.20 * fs
        text_boxes.append((x1, y1, x2, y2, fs, content, anchor_x, baseline_y))

        if x1 < vx - 4 or y1 < vy - 4 or x2 > vb_right + 8 or y2 > vb_bottom + 6:
            warnings.append({
                "code": "viewbox_overflow",
                "message": f"Text '{content[:36]}' (est. x={x1:.0f}..{x2:.0f}, y={y1:.0f}..{y2:.0f}) overflows viewBox ({vx:g}..{vb_right:g}, {vy:g}..{vb_bottom:g}).",
            })

    walk(root, 0.0, 0.0, {"font-size": "16", "text-anchor": "start", "font-weight": "400"})

    # Check text spilling out of its enclosing card rect (pick smallest containing rect).
    for x1, y1, x2, y2, _fs, content, ax, by in text_boxes:
        containing = [
            r for r in card_rects
            if r[0] <= ax <= r[2] and r[1] <= by <= r[3]
        ]
        if not containing:
            continue
        rx1, ry1, rx2, ry2 = min(containing, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
        if x1 < rx1 - 6 or x2 > rx2 + 10 or y2 > ry2 + 6:
            warnings.append({
                "code": "container_overflow",
                "message": f"Text '{content[:36]}' (est. width {x2 - x1:.0f}px) spills outside enclosing card rect ({rx1:.0f}..{rx2:.0f}).",
            })

    # Check pairwise text bounding-box collisions.
    for idx, (ax1, ay1, ax2, ay2, afs, a_txt, _, _) in enumerate(text_boxes):
        for bx1, by1, bx2, by2, bfs, b_txt, _, _ in text_boxes[idx + 1:]:
            pad_y = 0.14 * min(afs, bfs)
            inter_w = min(ax2, bx2) - max(ax1, bx1)
            inter_h = min(ay2 - pad_y, by2 - pad_y) - max(ay1 + pad_y, by1 + pad_y)
            if inter_w > 4.0 and inter_h > 2.0:
                warnings.append({
                    "code": "text_overlap",
                    "message": f"Text '{a_txt[:24]}' overlaps with '{b_txt[:24]}'.",
                })

    return warnings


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
    # Include raw manifest metadata too: a changed comparison needs a fresh choice.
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


def render_gallery(manifest, gallery, token=None):
    payload = {
        **gallery,
        "saved": selection_state(manifest, gallery),
        "token": token,
    }
    # The JSON lives in a script element; never allow manifest text to close it.
    encoded = json.dumps(payload, ensure_ascii=False).replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    template = TEMPLATE.read_text(encoding="utf-8").replace("__OPTION_COUNT__", str(len(gallery["options"])))
    return template.replace("/*__GALLERY_DATA__*/", encoded)


def handle_http_request(manifest, token, method, path, headers=None, body=b"", expected_origin=None):
    """Pure HTTP routing helper so request logic can be tested even in socket-restricted sandboxes."""
    headers = {k.lower(): v for k, v in (headers or {}).items()}
    if method == "GET":
        try:
            if path == "/":
                html = render_gallery(manifest, load_gallery(manifest), token)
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


def create_server(manifest, port=0, once=False, on_selected=None):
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
            status, payload, ctype, _ = handle_http_request(manifest, token, "GET", self.path, dict(self.headers))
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
                manifest, token, "POST", self.path, dict(self.headers), raw_body, expected_origin=expected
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


def inspect_target_lint(target):
    target = Path(target).resolve()
    if target.suffix.lower() == ".svg":
        warnings = lint_svg(target.read_bytes(), target.name)
        return {
            "ok": len(warnings) == 0,
            "warning_count": len(warnings),
            "files": [{"svg": target.name, "warnings": warnings}],
        }
    gallery = load_gallery(target)
    files = []
    total = 0
    for option in gallery["options"]:
        svg_path = (target.parent / option["svg"]).resolve()
        warnings = lint_svg(svg_path.read_bytes(), option["svg"])
        total += len(warnings)
        files.append({"id": option["id"], "name": option["name"], "svg": option["svg"], "warnings": warnings})
    return {"ok": total == 0, "warning_count": total, "files": files}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("inspect", "build", "serve", "choose", "import", "status", "lint"):
        command = commands.add_parser(name)
        if name == "lint":
            command.add_argument("target", type=Path, help="Path to manifest.json or a standalone .svg file")
            command.add_argument("--strict", action="store_true", help="Exit 1 when layout/readability warnings exist")
        else:
            command.add_argument("manifest", type=Path)
        if name == "serve":
            command.add_argument("--port", type=int, default=0)
            command.add_argument("--once", action="store_true", help="Shut down automatically after saving one selection")
        elif name == "choose":
            command.add_argument("id", type=int)
            command.add_argument("--note", type=str, default=None, help="Optional revision request attached to the selection")
        elif name == "import":
            command.add_argument("selection", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "lint":
            report = inspect_target_lint(args.target)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 1 if (args.strict and not report["ok"]) else 0

        gallery = load_gallery(args.manifest)
        if args.command == "inspect":
            manifest_dir = args.manifest.resolve().parent
            result = {key: gallery[key] for key in ("title", "fingerprint")}
            options_out = []
            total_warnings = 0
            for option in gallery["options"]:
                entry = {key: value for key, value in option.items() if key != "image"}
                warnings = lint_svg((manifest_dir / option["svg"]).read_bytes(), option["svg"])
                entry["warnings"] = warnings
                total_warnings += len(warnings)
                options_out.append(entry)
            result["warning_count"] = total_warnings
            result["options"] = options_out
            print(json.dumps(result, ensure_ascii=False, indent=2))
        elif args.command == "build":
            output = args.manifest.resolve().with_name("compare.html")
            output.write_text(render_gallery(args.manifest, gallery), encoding="utf-8")
            print(output)
        elif args.command == "serve":
            selected_holder = []
            try:
                server = create_server(args.manifest, args.port, once=args.once, on_selected=selected_holder.append)
            except PermissionError as exc:
                print(
                    f"error: local loopback socket blocked ({exc}); use 'build' for standalone compare.html or 'inspect'/'choose' instead",
                    file=sys.stderr,
                )
                return 1
            with server:
                print(f"http://127.0.0.1:{server.server_port}/", flush=True)
                server.serve_forever()
            if args.once and selected_holder:
                print(json.dumps(selected_holder[-1], ensure_ascii=False), flush=True)
        elif args.command == "choose":
            payload = {"fingerprint": gallery["fingerprint"], "selected_id": args.id}
            if args.note is not None:
                payload["note"] = args.note
            print(json.dumps(save_choice(args.manifest, gallery, payload), ensure_ascii=False))
        elif args.command == "import":
            print(json.dumps(save_choice(args.manifest, gallery, read_json(args.selection)), ensure_ascii=False))
        else:
            result = selection_state(args.manifest, gallery)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["state"] == "selected" else 2
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, ET.ParseError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
