"""explain_me: SVG static layout/contrast linter, draft comparison gallery, and MCP server."""

from .gallery import (
    MAX_NOTE_LENGTH,
    create_server,
    handle_http_request,
    init_workspace,
    load_gallery,
    render_gallery,
    save_choice,
    selection_state,
    validate_choice,
)
from .mcp_server import MCPServer
from .svg_linter import (
    SVG_NS,
    contrast_ratio,
    inspect_target_lint,
    lint_svg,
    parse_color,
    parse_viewbox,
    validate_svg,
)

__version__ = "0.2.0"

__all__ = [
    "__version__",
    "MAX_NOTE_LENGTH",
    "MCPServer",
    "SVG_NS",
    "contrast_ratio",
    "create_server",
    "handle_http_request",
    "init_workspace",
    "inspect_target_lint",
    "lint_svg",
    "load_gallery",
    "parse_color",
    "parse_viewbox",
    "render_gallery",
    "save_choice",
    "selection_state",
    "validate_choice",
    "validate_svg",
]
