from functools import lru_cache
from io import BytesIO
from pathlib import Path
import re
from typing import Any

from PIL import Image, ImageDraw, ImageFont

# Paleta ANSI padrao do PuTTY (16 cores: 0..7 normais, 8..15 brilhantes)
# Manter sincronizada com VGA_PALETTE em frontend/src/App.jsx
VGA_PALETTE: list[str] = [
    "#000000",  # 0  Black
    "#0000BB",  # 1  Blue (fundo classico Melinux)
    "#00BB00",  # 2  Green
    "#00BBBB",  # 3  Cyan (janelas/barras Melinux)
    "#BB0000",  # 4  Red (alertas/erros)
    "#BB00BB",  # 5  Magenta
    "#BBBB00",  # 6  Yellow (PuTTY padrao)
    "#BBBBBB",  # 7  White/Light Gray
    "#555555",  # 8  Dark Gray
    "#5555FF",  # 9  Light Blue
    "#55FF55",  # 10 Light Green
    "#55FFFF",  # 11 Light Cyan
    "#FF5555",  # 12 Light Red
    "#FF55FF",  # 13 Light Magenta
    "#FFFF55",  # 14 Yellow Bright
    "#FFFFFF",  # 15 Bright White
]


def _hex_to_rgb(hx: str) -> tuple[int, int, int]:
    h = hx.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


VGA_PALETTE_RGB: list[tuple[int, int, int]] = [_hex_to_rgb(c) for c in VGA_PALETTE]

_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]+")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\ufeff]+")

# Padrao unico de segredo (exige ':' ou '=' explicito — nunca ponto '.' solto)
SECRET_PATTERN_RE = re.compile(
    r"(?i)(?:otma_[A-Za-z0-9_\-]{8,}|gh[opusr]_[A-Za-z0-9_]{8,}|github_pat_[A-Za-z0-9_]{8,}|"
    r"\b(?:bearer|basic)\s+[A-Za-z0-9._\-+/=]{6,}|"
    r"\b[\"']?(?:senha|password|passwd|pwd|token|api[_-]?key|client_?secret|secret|x-otma-key)[\"']?\s*\.*[:=]+\s*[\"']?[^\s\"',;}]+)"
)

_FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeMono.ttf",
]


def _clean_text_chars(txt: str) -> str:
    txt = _ZERO_WIDTH_RE.sub("", txt)
    txt = _CTRL_RE.sub(" ", txt)
    return txt


@lru_cache(maxsize=4)
def _load_mono_font(size: int = 15) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in _FONT_CANDIDATES:
        if Path(path).is_file():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _safe_int(val: Any, default: int) -> int:
    if isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def sanitize_screen_rle(raw: Any, sanitize_fn) -> dict[str, Any] | None:
    """Valida limites anti-DoS (incluindo largura acumulada em cols) e sanitiza segredos cross-run."""
    if not isinstance(raw, dict):
        return None
    raw_lines = raw.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        return None

    rows = max(1, min(_safe_int(raw.get("rows"), len(raw_lines)), 40))
    cols = max(1, min(_safe_int(raw.get("cols"), 80), 120))

    out_lines: list[list[list[Any]]] = []
    for line in raw_lines[:rows]:
        if not isinstance(line, list):
            out_lines.append([[16, " " * cols]])
            continue

        clean_runs: list[list[Any]] = []
        joined = ""
        remaining = cols
        for run in line[:60]:
            if remaining <= 0:
                break
            if not isinstance(run, (list, tuple)) or len(run) != 2:
                continue
            if not isinstance(run[1], str):
                continue
            attr = _safe_int(run[0], 7) & 0xFF
            txt = _clean_text_chars(run[1])[:remaining]
            if not txt:
                continue
            remaining -= len(txt)
            joined += txt
            clean_runs.append([attr, txt])

        # Testa segredo na linha unida ANTES de mascarar cada run (evita falso-negativo cross-run)
        if SECRET_PATTERN_RE.search(joined):
            msg = " [linha sensivel omitida] ".ljust(cols)[:cols]
            out_lines.append([[78, msg]])  # amarelo sobre vermelho (4*16+14=78)
        elif clean_runs:
            san_runs = [[a, sanitize_fn(t)[:cols]] for a, t in clean_runs]
            out_lines.append(san_runs)
        else:
            out_lines.append([[16, " " * cols]])

    return {"rows": len(out_lines), "cols": cols, "lines": out_lines}


def render_putty_png(screen_rle: dict[str, Any], title: str = "MeLinux - Terminal 80x25") -> bytes:
    """Renderiza imagem PNG fiel ao terminal PuTTY 16 cores (com corte estrito em cols/rows)."""
    raw_lines = screen_rle.get("lines")
    lines = raw_lines if isinstance(raw_lines, list) else []
    cols = max(1, min(_safe_int(screen_rle.get("cols"), 80), 120))
    rows = max(1, min(len(lines), 40))

    font = _load_mono_font(15)
    bbox = font.getbbox("M")
    cell_w = min(24, max(8, int(round(font.getlength("M"))) if hasattr(font, "getlength") else (bbox[2] - bbox[0])))
    if hasattr(font, "getmetrics"):
        ascent, descent = font.getmetrics()
        cell_h = min(40, max(16, ascent + descent + 1))
        y_offset = 0
    else:
        cell_h = min(40, max(16, (bbox[3] - bbox[1]) + 4))
        y_offset = max(1, -bbox[1] + 2)

    pad_x = 10
    pad_y = 8
    title_bar_h = 28

    width = (cols * cell_w) + (pad_x * 2)
    height = title_bar_h + (rows * cell_h) + (pad_y * 2)

    img = Image.new("RGB", (width, height), (0, 0, 0))
    draw = ImageDraw.Draw(img)

    safe_title = _clean_text_chars(str(title or "MeLinux"))[:64]
    draw.rectangle([0, 0, width - 1, title_bar_h - 1], fill=(32, 36, 44))
    draw.line([(0, title_bar_h - 1), (width - 1, title_bar_h - 1)], fill=(60, 68, 82))
    for i, color in enumerate([(224, 90, 90), (229, 185, 80), (88, 190, 110)]):
        cx = 16 + (i * 18)
        draw.ellipse([cx - 5, 9, cx + 5, 19], fill=color)
    tb = font.getbbox(safe_title)
    ty = max(2, (title_bar_h - (tb[3] - tb[1])) // 2 - tb[1])
    draw.text((76, ty), safe_title, fill=(215, 222, 232), font=font)

    y = title_bar_h + pad_y
    for row_runs in lines[:rows]:
        if not isinstance(row_runs, list):
            y += cell_h
            continue
        x = pad_x
        col_pos = 0
        for run in row_runs:
            if col_pos >= cols:
                break
            if not isinstance(run, (list, tuple)) or len(run) != 2 or not isinstance(run[1], str):
                continue
            attr = _safe_int(run[0], 7) & 0xFF
            fg_rgb = VGA_PALETTE_RGB[attr & 0x0F]
            bg_rgb = VGA_PALETTE_RGB[(attr >> 4) & 0x0F]
            txt = run[1][: cols - col_pos]
            if not txt:
                continue
            run_w = len(txt) * cell_w
            draw.rectangle([x, y, x + run_w - 1, y + cell_h - 1], fill=bg_rgb)
            cx = x
            for ch in txt:
                if ch != " ":
                    draw.text((cx, y + y_offset), ch, fill=fg_rgb, font=font)
                cx += cell_w
            x += run_w
            col_pos += len(txt)
        y += cell_h

    buf = BytesIO()
    img.save(buf, format="PNG", compress_level=4)
    return buf.getvalue()
