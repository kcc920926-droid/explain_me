"""Command-line interface for explain-me."""

import argparse
import json
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from . import __version__
from . import gallery as gallery_mod
from .mcp_server import MCPServer
from .svg_linter import inspect_target_lint, lint_svg


def build_parser():
    parser = argparse.ArgumentParser(
        prog="explain-me",
        description="SVG layout/WCAG-contrast linter, multi-draft comparison gallery, and MCP server.",
    )
    parser.add_argument("--version", action="version", version=f"explain-me {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    init_cmd = commands.add_parser("init", help="Scaffold a starter draft comparison directory")
    init_cmd.add_argument("directory", type=Path)
    init_cmd.add_argument("--title", type=str, default="Visual explanation · UI 시안 선택")
    init_cmd.add_argument("--count", type=int, default=3)

    lint_cmd = commands.add_parser("lint", help="Run static security, geometry, and WCAG contrast checks")
    lint_cmd.add_argument("target", type=Path, help="Path to manifest.json or a standalone .svg file")
    lint_cmd.add_argument("--strict", action="store_true", help="Exit 1 when warnings exist")

    for name in ("inspect", "build", "serve", "choose", "import", "status"):
        cmd = commands.add_parser(name)
        cmd.add_argument("manifest", type=Path)
        if name == "serve":
            cmd.add_argument("--port", type=int, default=0)
            cmd.add_argument("--once", action="store_true", help="Shut down automatically after saving one selection")
        elif name == "choose":
            cmd.add_argument("id", type=int)
            cmd.add_argument("--note", type=str, default=None, help="Optional revision request attached to the selection")
        elif name == "import":
            cmd.add_argument("selection", type=Path)

    commands.add_parser("mcp", help="Run the standard JSON-RPC 2.0 MCP server over stdio")
    return parser


def main(argv=None, template_path=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "mcp":
            MCPServer().serve_stdio()
            return 0

        if args.command == "init":
            created = gallery_mod.init_workspace(args.directory, title=args.title, count=args.count)
            print(json.dumps(created, ensure_ascii=False, indent=2))
            return 0

        if args.command == "lint":
            report = inspect_target_lint(args.target, load_gallery_fn=gallery_mod.load_gallery)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 1 if (args.strict and not report["ok"]) else 0

        gallery = gallery_mod.load_gallery(args.manifest)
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
            output.write_text(
                gallery_mod.render_gallery(args.manifest, gallery, template_path=template_path),
                encoding="utf-8",
            )
            print(output)
        elif args.command == "serve":
            selected_holder = []
            try:
                server = gallery_mod.create_server(
                    args.manifest,
                    args.port,
                    once=args.once,
                    on_selected=selected_holder.append,
                    template_path=template_path,
                )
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
            print(json.dumps(gallery_mod.save_choice(args.manifest, gallery, payload), ensure_ascii=False))
        elif args.command == "import":
            print(
                json.dumps(
                    gallery_mod.save_choice(args.manifest, gallery, gallery_mod.read_json(args.selection)),
                    ensure_ascii=False,
                )
            )
        else:
            result = gallery_mod.selection_state(args.manifest, gallery)
            print(json.dumps(result, ensure_ascii=False))
            return 0 if result["state"] == "selected" else 2
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, ET.ParseError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0
