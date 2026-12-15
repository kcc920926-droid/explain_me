"""Zero-dependency SVG security, portability, geometry, and WCAG contrast linter."""

import math
from pathlib import Path
import re
import unicodedata
import xml.etree.ElementTree as ET


SVG_NS = "{http://www.w3.org/2000/svg}"

NAMED_COLORS = {
    "black": (0, 0, 0),
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "green": (0, 128, 0),
    "blue": (0, 0, 255),
    "gray": (128, 128, 128),
    "grey": (128, 128, 128),
    "navy": (0, 0, 128),
    "teal": (0, 128, 128),
    "silver": (192, 192, 192),
    "maroon": (128, 0, 0),
    "olive": (128, 128, 0),
    "purple": (128, 0, 128),
    "aqua": (0, 255, 255),
    "fuchsia": (255, 0, 255),
    "lime": (0, 255, 0),
    "yellow": (255, 255, 0),
}


def parse_viewbox(root, path="<svg>"):
    box = [float(part) for part in re.split(r"[\s,]+", root.get("viewBox", "").strip()) if part]
    if len(box) != 4 or not all(math.isfinite(n) for n in box) or min(box[2:]) <= 0:
        raise ValueError(f"{path}: expected a positive viewBox")
    return box


def validate_svg(raw, path="<svg>"):
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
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


def parse_color(value, variables=None, _depth=0):
    """Parse hex, rgb(), named colors, or var(--token) into an (R, G, B) tuple (0..255) or None."""
    if not value or _depth > 6:
        return None
    raw = value.strip()
    low = raw.lower()
    if low in {"none", "transparent", "currentcolor", "inherit"}:
        return None
    var_match = re.match(r"^var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*([^)]+))?\)$", raw, flags=re.I)
    if var_match:
        token, fallback = var_match.group(1), var_match.group(2)
        if variables and token in variables:
            resolved = parse_color(variables[token], variables, _depth + 1)
            if resolved is not None:
                return resolved
        return parse_color(fallback, variables, _depth + 1) if fallback else None
    if low in NAMED_COLORS:
        return NAMED_COLORS[low]
    if low.startswith("#"):
        hex_part = low[1:]
        if len(hex_part) in (3, 4):
            if len(hex_part) == 4 and int(hex_part[3] * 2, 16) < 128:
                return None
            return tuple(int(ch * 2, 16) for ch in hex_part[:3])
        if len(hex_part) in (6, 8):
            if len(hex_part) == 8 and int(hex_part[6:8], 16) < 128:
                return None
            return (int(hex_part[0:2], 16), int(hex_part[2:4], 16), int(hex_part[4:6], 16))
        return None
    rgb_match = re.match(r"^rgba?\(\s*([0-9.]+%?)\s*[\s,]\s*([0-9.]+%?)\s*[\s,]\s*([0-9.]+%?)(?:\s*[,/]\s*([0-9.]+%?))?\s*\)$", low)
    if rgb_match:
        alpha_raw = rgb_match.group(4)
        if alpha_raw is not None:
            alpha = float(alpha_raw[:-1]) / 100.0 if alpha_raw.endswith("%") else float(alpha_raw)
            if alpha < 0.5:
                return None
        channels = []
        for idx in (1, 2, 3):
            comp = rgb_match.group(idx)
            val = round(float(comp[:-1]) * 2.55) if comp.endswith("%") else round(float(comp))
            channels.append(max(0, min(255, val)))
        return tuple(channels)
    return None


def relative_luminance(rgb):
    def linearize(channel):
        srgb = channel / 255.0
        return srgb / 12.92 if srgb <= 0.04045 else ((srgb + 0.055) / 1.055) ** 2.4

    r, g, b = (linearize(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg_rgb, bg_rgb):
    lum1 = relative_luminance(fg_rgb)
    lum2 = relative_luminance(bg_rgb)
    lighter, darker = max(lum1, lum2), min(lum1, lum2)
    return (lighter + 0.05) / (darker + 0.05)


def _parse_number(raw, default=0.0):
    if raw is None:
        return default
    match = re.match(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+))", str(raw))
    return float(match.group(1)) if match else default


def _parse_translate(transform_str):
    if not transform_str:
        return 0.0, 0.0
    tx, ty = 0.0, 0.0
    for match in re.finditer(
        r"translate\s*\(\s*([+-]?(?:\d+\.?\d*|\.\d+))(?:[\s,]+([+-]?(?:\d+\.?\d*|\.\d+)))?\s*\)",
        transform_str,
    ):
        tx += float(match.group(1))
        if match.group(2) is not None:
            ty += float(match.group(2))
    return tx, ty


def _extract_declarations(block_body):
    props = {}
    for decl in block_body.split(";"):
        if ":" in decl:
            key, val = decl.split(":", 1)
            props[key.strip()] = val.strip()
    return props


def _parse_stylesheet(style_text):
    cleaned = re.sub(r"/\*.*?\*/", "", style_text, flags=re.S)
    dark_blocks = []

    def collect_media(match):
        header, inner = match.group(1), match.group(2)
        if "prefers-color-scheme" in header.lower() and "dark" in header.lower():
            dark_blocks.append(inner)
        return ""

    base_css = re.sub(
        r"(@media[^{]+)\{((?:[^{}]*\{[^{}]*\})*[^}]*)\}",
        collect_media,
        cleaned,
        flags=re.S,
    )

    light_vars = {}
    base_rules = []
    for selector_group, body in re.findall(r"([^{}]+)\{([^{}]*)\}", base_css):
        decls = _extract_declarations(body)
        if not decls:
            continue
        lower_props = {}
        for k, v in decls.items():
            if k.startswith("--"):
                light_vars[k] = v
            else:
                lower_props[k.lower()] = v
        for selector in selector_group.split(","):
            sel = selector.strip()
            if sel and not sel.startswith("@") and not sel.startswith(":") and lower_props:
                base_rules.append((sel, lower_props))

    dark_vars = dict(light_vars)
    dark_rules = list(base_rules)
    for block in dark_blocks:
        for selector_group, body in re.findall(r"([^{}]+)\{([^{}]*)\}", block):
            decls = _extract_declarations(body)
            lower_props = {}
            for k, v in decls.items():
                if k.startswith("--"):
                    dark_vars[k] = v
                else:
                    lower_props[k.lower()] = v
            for selector in selector_group.split(","):
                sel = selector.strip()
                if sel and not sel.startswith("@") and not sel.startswith(":") and lower_props:
                    dark_rules.append((sel, lower_props))

    return base_rules, dark_rules, light_vars, dark_vars, bool(dark_blocks)


def _parse_inline_style(style_attr):
    props = {}
    if not style_attr:
        return props
    for decl in style_attr.split(";"):
        if ":" in decl:
            key, val = decl.split(":", 1)
            props[key.strip().lower()] = val.strip()
    return props


STYLE_KEYS = ("font-size", "text-anchor", "font-weight", "display", "visibility", "fill", "opacity")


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
                or (
                    specificity == 1
                    and "." in sel
                    and not sel.startswith(".")
                    and sel.split(".", 1)[0] == tag
                    and sel.split(".", 1)[1] in classes
                )
                or (specificity == 2 and node_id and sel == f"#{node_id}")
            )
            if matched:
                for key in STYLE_KEYS:
                    if key in props:
                        resolved[key] = props[key]
    for attr in STYLE_KEYS:
        if node.get(attr) is not None:
            resolved[attr] = node.get(attr)
    inline = _parse_inline_style(node.get("style"))
    for key in STYLE_KEYS:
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
    """Perform zero-dependency static readability, theme, WCAG contrast, and layout checks on an SVG."""
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    validate_svg(raw, path)
    root = ET.fromstring(raw)
    vx, vy, vw, vh = parse_viewbox(root, path)
    vb_right, vb_bottom = vx + vw, vy + vh

    full_style_text = "\n".join("".join(node.itertext()) for node in root.iter(SVG_NS + "style"))
    base_rules, dark_rules, light_vars, dark_vars, has_dark_media = _parse_stylesheet(full_style_text)
    has_dark_support = has_dark_media or ("light-dark(" in raw.decode("utf-8").lower())
    warnings = []

    if not has_dark_support:
        warnings.append({
            "code": "missing_dark_theme",
            "message": "SVG has no dark-theme adaptation (@media (prefers-color-scheme: dark) or light-dark()).",
        })

    all_rects = []
    card_rects = []
    text_boxes = []
    non_render_tags = {"defs", "clipPath", "mask", "marker", "pattern", "symbol", "metadata", "title", "desc", "style"}

    def walk(node, tx, ty, light_inh, dark_inh):
        tag = node.tag.rsplit("}", 1)[-1]
        if tag in non_render_tags:
            return
        dx_t, dy_t = _parse_translate(node.get("transform"))
        cur_tx, cur_ty = tx + dx_t, ty + dy_t
        l_style = _resolve_node_style(node, base_rules, light_inh)
        d_style = _resolve_node_style(node, dark_rules, dark_inh)
        if l_style.get("display") == "none" or l_style.get("visibility") == "hidden":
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
                all_rects.append((rx, ry, rx + rw, ry + rh, l_style.get("fill"), d_style.get("fill")))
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
                    tl_style = _resolve_node_style(tspan, base_rules, l_style)
                    td_style = _resolve_node_style(tspan, dark_rules, d_style)
                    fs = _parse_number(tl_style.get("font-size"), 16.0)
                    if tspan.get("x") is not None:
                        cursor_x = cur_tx + _parse_number(tspan.get("x"), base_x - cur_tx)
                    if tspan.get("y") is not None:
                        cursor_y = cur_ty + _parse_number(tspan.get("y"), base_y - cur_ty)
                    cursor_x += _parse_number(tspan.get("dx"), 0.0)
                    cursor_y += _parse_number(tspan.get("dy"), 0.0)
                    content = re.sub(r"\s+", " ", "".join(tspan.itertext())).strip()
                    if content:
                        _record_text_line(content, cursor_x, cursor_y, fs, tl_style, td_style)
                        if tspan.get("x") is None:
                            cursor_x += _estimate_text_width(content, fs)
            else:
                fs = _parse_number(l_style.get("font-size"), 16.0)
                content = re.sub(r"\s+", " ", "".join(node.itertext())).strip()
                if content:
                    _record_text_line(content, base_x, base_y, fs, l_style, d_style)
            return

        for child in node:
            walk(child, cur_tx, cur_ty, l_style, d_style)

    def _record_text_line(content, anchor_x, baseline_y, fs, l_style, d_style):
        if fs < 11.0:
            warnings.append({
                "code": "small_font",
                "message": f"Text '{content[:32]}' uses font-size {fs:g}px (< 11px minimum).",
            })
        weight = str(l_style.get("font-weight", "400")).lower()
        is_bold = weight in {"bold", "bolder", "600", "700", "800", "900"}
        est_w = _estimate_text_width(content, fs, is_bold=is_bold)
        anchor = l_style.get("text-anchor", "start")
        if anchor == "middle":
            x1, x2 = anchor_x - est_w / 2.0, anchor_x + est_w / 2.0
        elif anchor == "end":
            x1, x2 = anchor_x - est_w, anchor_x
        else:
            x1, x2 = anchor_x, anchor_x + est_w
        y1 = baseline_y - 0.80 * fs
        y2 = baseline_y + 0.20 * fs
        text_boxes.append((x1, y1, x2, y2, fs, is_bold, content, anchor_x, baseline_y, l_style, d_style))

        if x1 < vx - 4 or y1 < vy - 4 or x2 > vb_right + 8 or y2 > vb_bottom + 6:
            warnings.append({
                "code": "viewbox_overflow",
                "message": (
                    f"Text '{content[:36]}' (est. x={x1:.0f}..{x2:.0f}, y={y1:.0f}..{y2:.0f}) "
                    f"overflows viewBox ({vx:g}..{vb_right:g}, {vy:g}..{vb_bottom:g})."
                ),
            })

    default_inh = {"font-size": "16", "text-anchor": "start", "font-weight": "400", "fill": "#000000"}
    walk(root, 0.0, 0.0, default_inh, default_inh)

    # Check container overflow and WCAG AA contrast (light & dark themes) against enclosing surface rect.
    palettes = [("light", light_vars)]
    if has_dark_media:
        palettes.append(("dark", dark_vars))

    for x1, y1, x2, y2, fs, is_bold, content, ax, by, l_style, d_style in text_boxes:
        containing_cards = [r for r in card_rects if r[0] <= ax <= r[2] and r[1] <= by <= r[3]]
        if containing_cards:
            rx1, ry1, rx2, ry2 = min(containing_cards, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
            if x1 < rx1 - 6 or x2 > rx2 + 10 or y2 > ry2 + 6:
                warnings.append({
                    "code": "container_overflow",
                    "message": (
                        f"Text '{content[:36]}' (est. width {x2 - x1:.0f}px) "
                        f"spills outside enclosing card rect ({rx1:.0f}..{rx2:.0f})."
                    ),
                })

        # WCAG AA threshold: 3.0 for large text (>= 24px or >= 18.66px bold), 4.5 for normal text.
        min_ratio = 3.0 if (fs >= 24.0 or (is_bold and fs >= 18.66)) else 4.5
        mid_x, mid_y = (x1 + x2) / 2.0, (y1 + y2) / 2.0
        enclosing_surfaces = [
            r for r in all_rects if r[0] <= mid_x <= r[2] and r[1] <= mid_y <= r[3]
        ]
        for theme_name, theme_vars in palettes:
            t_style = l_style if theme_name == "light" else d_style
            fg_rgb = parse_color(t_style.get("fill"), theme_vars)
            if fg_rgb is None:
                continue
            bg_rgb = None
            # Last painted opaque rect covering the text midpoint wins (painter's algorithm).
            for rect in reversed(enclosing_surfaces):
                fill_raw = rect[4] if theme_name == "light" else rect[5]
                parsed_bg = parse_color(fill_raw, theme_vars)
                if parsed_bg is not None:
                    bg_rgb = parsed_bg
                    break
            if bg_rgb is None:
                continue
            ratio = contrast_ratio(fg_rgb, bg_rgb)
            if ratio + 1e-6 < min_ratio:
                warnings.append({
                    "code": "low_contrast",
                    "message": (
                        f"Text '{content[:32]}' has {theme_name}-theme contrast {ratio:.2f}:1 "
                        f"(< {min_ratio:g}:1 WCAG AA threshold)."
                    ),
                })

    # Check pairwise text bounding-box collisions.
    for idx, (ax1, ay1, ax2, ay2, afs, _, a_txt, _, _, _, _) in enumerate(text_boxes):
        for bx1, by1, bx2, by2, bfs, _, b_txt, _, _, _, _ in text_boxes[idx + 1:]:
            pad_y = 0.14 * min(afs, bfs)
            inter_w = min(ax2, bx2) - max(ax1, bx1)
            inter_h = min(ay2 - pad_y, by2 - pad_y) - max(ay1 + pad_y, by1 + pad_y)
            if inter_w > 4.0 and inter_h > 2.0:
                warnings.append({
                    "code": "text_overlap",
                    "message": f"Text '{a_txt[:24]}' overlaps with '{b_txt[:24]}'.",
                })

    return warnings


def inspect_target_lint(target, load_gallery_fn=None):
    target = Path(target).resolve()
    if target.suffix.lower() == ".svg":
        warnings = lint_svg(target.read_bytes(), target.name)
        return {
            "ok": len(warnings) == 0,
            "warning_count": len(warnings),
            "files": [{"svg": target.name, "warnings": warnings}],
        }
    if load_gallery_fn is None:
        from .gallery import load_gallery as load_gallery_fn
    gallery = load_gallery_fn(target)
    files = []
    total = 0
    for option in gallery["options"]:
        svg_path = (target.parent / option["svg"]).resolve()
        warnings = lint_svg(svg_path.read_bytes(), option["svg"])
        total += len(warnings)
        files.append({"id": option["id"], "name": option["name"], "svg": option["svg"], "warnings": warnings})
    return {"ok": total == 0, "warning_count": total, "files": files}
