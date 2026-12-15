"""Zero-dependency Model Context Protocol (MCP) stdio server for explain-me."""

import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from .gallery import init_workspace, load_gallery, render_gallery, save_choice, selection_state
from .svg_linter import inspect_target_lint, lint_svg


SERVER_NAME = "explain-me"
SERVER_VERSION = "0.2.0"
PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "lint_svg",
        "description": (
            "Validate and lint an SVG file, raw SVG XML string, or manifest.json for security, "
            "unique IDs, >=11px typography, CJK-aware container/viewBox overflow, text overlap, "
            "dark-theme support, and WCAG AA light/dark contrast."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Path to a .svg file or manifest.json"},
                "svg_xml": {"type": "string", "description": "Raw SVG XML string (alternative to path)"},
            },
        },
    },
    {
        "name": "init_drafts",
        "description": "Scaffold a new multi-draft comparison directory with manifest.json and themed SVG skeletons.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "directory": {"type": "string", "description": "Target directory to create"},
                "title": {"type": "string", "description": "Comparison title"},
                "count": {"type": "integer", "minimum": 1, "maximum": 8, "default": 3},
            },
            "required": ["directory"],
        },
    },
    {
        "name": "inspect_drafts",
        "description": "Validate manifest.json and its SVG drafts, returning fingerprint, options, and per-draft lint warnings.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "manifest": {"type": "string", "description": "Path to manifest.json"},
            },
            "required": ["manifest"],
        },
    },
    {
        "name": "build_gallery",
        "description": "Build a self-contained compare.html gallery (2-up comparison, light/dark preview, note input) next to manifest.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "manifest": {"type": "string", "description": "Path to manifest.json"},
            },
            "required": ["manifest"],
        },
    },
    {
        "name": "record_selection",
        "description": "Record an explicit user draft choice (and optional revision note) into selection.json.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "manifest": {"type": "string", "description": "Path to manifest.json"},
                "selected_id": {"type": "integer", "minimum": 1, "description": "Chosen draft option ID"},
                "note": {"type": "string", "description": "Optional user revision note (<= 1000 chars)"},
            },
            "required": ["manifest", "selected_id"],
        },
    },
    {
        "name": "get_selection_status",
        "description": "Return whether selection.json is pending, selected, or stale for the current drafts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "manifest": {"type": "string", "description": "Path to manifest.json"},
            },
            "required": ["manifest"],
        },
    },
]


class MCPServer:
    """Standard JSON-RPC 2.0 MCP server supporting newline-delimited and Content-Length stdio framing."""

    def handle_message(self, message):
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return self._error(None, -32600, "Invalid JSON-RPC 2.0 message")

        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}

        # Notifications carry no id and expect no response.
        if "id" not in message:
            return None

        if method == "initialize":
            client_version = params.get("protocolVersion") or PROTOCOL_VERSION
            return self._result(msg_id, {
                "protocolVersion": client_version if isinstance(client_version, str) else PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            })

        if method == "ping":
            return self._result(msg_id, {})

        if method == "tools/list":
            return self._result(msg_id, {"tools": TOOLS})

        if method == "tools/call":
            return self._call_tool(msg_id, params)

        return self._error(msg_id, -32601, f"Method not found: {method}")

    def _call_tool(self, msg_id, params):
        if not isinstance(params, dict):
            return self._error(msg_id, -32602, "Invalid tool call params")
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return self._error(msg_id, -32602, "Tool arguments must be an object")

        try:
            payload = self._dispatch_tool(name, args)
            return self._result(msg_id, {
                "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                "isError": False,
            })
        except KeyError:
            return self._error(msg_id, -32602, f"Unknown tool: {name}")
        except (OSError, ValueError, TypeError, ET.ParseError) as exc:
            return self._result(msg_id, {
                "content": [{"type": "text", "text": json.dumps({"error": str(exc)}, ensure_ascii=False)}],
                "isError": True,
            })

    def _dispatch_tool(self, name, args):
        if name == "lint_svg":
            svg_xml = args.get("svg_xml")
            path = args.get("path")
            if svg_xml:
                warnings = lint_svg(svg_xml, "<inline.svg>")
                return {"ok": len(warnings) == 0, "warning_count": len(warnings), "warnings": warnings}
            if path:
                return inspect_target_lint(Path(path), load_gallery_fn=load_gallery)
            raise ValueError("Provide either 'path' or 'svg_xml'")

        if name == "init_drafts":
            directory = args.get("directory")
            if not directory:
                raise ValueError("'directory' is required")
            title = args.get("title") or "Visual explanation · UI 시안 선택"
            count = args.get("count", 3)
            if type(count) is not int:
                raise ValueError("'count' must be an integer")
            return init_workspace(directory, title=title, count=count)

        if name == "inspect_drafts":
            manifest = Path(self._require_str(args, "manifest")).resolve()
            gallery = load_gallery(manifest)
            options_out = []
            total = 0
            for opt in gallery["options"]:
                warnings = lint_svg((manifest.parent / opt["svg"]).read_bytes(), opt["svg"])
                total += len(warnings)
                entry = {k: v for k, v in opt.items() if k != "image"}
                entry["warnings"] = warnings
                options_out.append(entry)
            return {
                "title": gallery["title"],
                "fingerprint": gallery["fingerprint"],
                "warning_count": total,
                "options": options_out,
            }

        if name == "build_gallery":
            manifest = Path(self._require_str(args, "manifest")).resolve()
            gallery = load_gallery(manifest)
            output = manifest.with_name("compare.html")
            output.write_text(render_gallery(manifest, gallery), encoding="utf-8")
            return {"compare_html": str(output), "fingerprint": gallery["fingerprint"], "option_count": len(gallery["options"])}

        if name == "record_selection":
            manifest = Path(self._require_str(args, "manifest")).resolve()
            selected_id = args.get("selected_id")
            if type(selected_id) is not int:
                raise ValueError("'selected_id' must be an integer")
            gallery = load_gallery(manifest)
            choice = {"fingerprint": gallery["fingerprint"], "selected_id": selected_id}
            if args.get("note") is not None:
                choice["note"] = args.get("note")
            return save_choice(manifest, gallery, choice)

        if name == "get_selection_status":
            manifest = Path(self._require_str(args, "manifest")).resolve()
            gallery = load_gallery(manifest)
            return selection_state(manifest, gallery)

        raise KeyError(name)

    @staticmethod
    def _require_str(args, key):
        val = args.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(f"'{key}' must be a non-empty string")
        return val.strip()

    @staticmethod
    def _result(msg_id, result):
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    @staticmethod
    def _error(msg_id, code, message):
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}

    def serve_stdio(self, instream=None, outstream=None):
        inp = instream or sys.stdin.buffer
        out = outstream or sys.stdout.buffer
        while True:
            first_line = inp.readline()
            if not first_line:
                break
            stripped = first_line.strip()
            if not stripped:
                continue
            use_headers = False
            if stripped.lower().startswith(b"content-length:"):
                use_headers = True
                length = int(stripped.split(b":", 1)[1].strip())
                while True:
                    hdr = inp.readline()
                    if not hdr or hdr in (b"\r\n", b"\n"):
                        break
                raw_body = inp.read(length)
            else:
                raw_body = stripped

            try:
                parsed = json.loads(raw_body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                response = self._error(None, -32700, "Parse error")
            else:
                response = self.handle_message(parsed)

            if response is not None:
                encoded = json.dumps(response, ensure_ascii=False).encode("utf-8")
                if use_headers:
                    out.write(f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii") + encoded)
                else:
                    out.write(encoded + b"\n")
                out.flush()
