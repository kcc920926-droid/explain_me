#!/usr/bin/env python3
"""Skill-bundle entrypoint wrapping the `explain_me` Python package without installation."""

from pathlib import Path
import sys


REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_DIR = REPO_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from explain_me import cli as _cli  # noqa: E402
from explain_me import gallery as _gallery  # noqa: E402
from explain_me.gallery import (  # noqa: E402
    MAX_NOTE_LENGTH,
    init_workspace,
    load_gallery,
    optional_note,
    read_json,
    required_text,
    save_choice,
    selection_state,
    validate_choice,
)
from explain_me.svg_linter import (  # noqa: E402
    SVG_NS,
    contrast_ratio,
    inspect_target_lint,
    lint_svg,
    parse_color,
    parse_viewbox,
    validate_svg,
)

TEMPLATE = REPO_ROOT / "assets" / "ui-selection.html"


def render_gallery(manifest, gallery, token=None):
    return _gallery.render_gallery(manifest, gallery, token=token, template_path=TEMPLATE)


def handle_http_request(manifest, token, method, path, headers=None, body=b"", expected_origin=None):
    return _gallery.handle_http_request(
        manifest,
        token,
        method,
        path,
        headers=headers,
        body=body,
        expected_origin=expected_origin,
        template_path=TEMPLATE,
    )


def create_server(manifest, port=0, once=False, on_selected=None):
    return _gallery.create_server(
        manifest,
        port=port,
        once=once,
        on_selected=on_selected,
        template_path=TEMPLATE,
    )


def main(argv=None):
    return _cli.main(argv, template_path=TEMPLATE)


if __name__ == "__main__":
    sys.exit(main())
