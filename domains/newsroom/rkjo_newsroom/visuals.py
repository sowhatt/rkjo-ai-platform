"""Render post visuals (JPEG cards) and keep them in a media store.

TikTok photo posts use vertical 1080x1920 cards, Facebook uses 1080x1350.
Each card carries the brand, a Benin flag stripe and the source line, so a
screenshot shared out of context still says where the information comes from.
"""

from __future__ import annotations

import io
import os
import re
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from rkjo_newsroom.drafts import Platform, Slide

SIZES = {Platform.TIKTOK: (1080, 1920), Platform.FACEBOOK: (1080, 1350)}
GREEN, YELLOW, RED = (0, 135, 81), (252, 209, 22), (232, 17, 45)
INK, PAPER, MUTED = (245, 245, 240), (18, 24, 22), (170, 180, 175)

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
)
_MEDIA_NAME = re.compile(r"^[0-9a-f]{32}\.(jpg|mp4)$")
MEDIA_TYPES = {"jpg": "image/jpeg", "mp4": "video/mp4"}


def _font(size: int):
    from PIL import ImageFont

    for path in filter(None, (os.getenv("RKJO_NEWSROOM_FONT"), *_FONT_CANDIDATES)):
        if Path(path).is_file():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def _wrap(draw, text: str, font, width: int) -> list[str]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        current = ""
        for word in paragraph.split():
            candidate = f"{current} {word}".strip()
            if draw.textlength(candidate, font=font) <= width or not current:
                current = candidate
            else:
                lines.append(current)
                current = word
        lines.append(current)
    return lines


def render_card(
    slide: Slide,
    *,
    platform: Platform,
    brand: str,
    source_line: str,
    index: int,
    total: int,
) -> bytes:
    from PIL import Image, ImageDraw

    width, height = SIZES[Platform(platform)]
    margin = 90
    image = Image.new("RGB", (width, height), PAPER)
    draw = ImageDraw.Draw(image)
    third = width // 3
    for i, color in enumerate((GREEN, YELLOW, RED)):
        draw.rectangle([i * third, 0, (i + 1) * third, 18], fill=color)

    brand_font, heading_font, body_font, small_font = _font(42), _font(76), _font(50), _font(32)
    draw.text((margin, 70), brand.upper(), font=brand_font, fill=YELLOW)
    if total > 1:
        counter = f"{index}/{total}"
        draw.text((width - margin - draw.textlength(counter, font=brand_font), 70), counter, font=brand_font, fill=MUTED)

    # Lay the content out first, then centre it vertically (TikTok covers the
    # bottom of the screen with its own UI, so the centre sits a little higher).
    ops: list[tuple[str, object, int]] = []  # (kind, payload, height)
    for line in _wrap(draw, slide.heading, heading_font, width - 2 * margin)[:6]:
        ops.append(("heading", line, 92))
    ops.append(("rule", None, 100))
    for entry in slide.lines[:6]:
        wrapped = _wrap(draw, entry, body_font, width - 2 * margin - 50)[:4]
        for n, line in enumerate(wrapped):
            ops.append(("bullet" if n == 0 else "body", line, 66))
        ops.append(("gap", None, 26))
    total = sum(h for _, _, h in ops)
    top, bottom = 200, height - (420 if platform == Platform.TIKTOK else 220)
    y = max(top, top + (bottom - top - total) // 2)
    for kind, payload, step in ops:
        if y + step > bottom + 120:
            break
        if kind == "heading":
            draw.text((margin, y), payload, font=heading_font, fill=INK)
        elif kind == "rule":
            draw.rectangle([margin, y + 30, margin + 120, y + 38], fill=GREEN)
        elif kind in {"bullet", "body"}:
            if kind == "bullet":
                draw.ellipse([margin, y + 20, margin + 18, y + 38], fill=YELLOW)
            draw.text((margin + 50, y), payload, font=body_font, fill=INK)
        y += step

    footer = _wrap(draw, source_line, small_font, width - 2 * margin)[:3]
    fy = height - 90 - 44 * len(footer)
    for line in footer:
        draw.text((margin, fy), line, font=small_font, fill=MUTED)
        fy += 44

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=88, optimize=True)
    return buffer.getvalue()


def render_carousel(slides: tuple[Slide, ...], *, platform: Platform, brand: str, source_line: str) -> list[bytes]:
    return [
        render_card(slide, platform=platform, brand=brand, source_line=source_line, index=i, total=len(slides))
        for i, slide in enumerate(slides, start=1)
    ]


# ------------------------------------------------------------------ media
class MediaStore(Protocol):
    def put(self, content: bytes, extension: str = "jpg") -> str: ...
    def get(self, name: str) -> bytes | None: ...
    def public_url(self, name: str) -> str | None: ...


def _new_name(extension: str) -> str:
    if extension not in MEDIA_TYPES:
        raise ValueError(f"Unsupported media type '{extension}'.")
    return f"{uuid4().hex}.{extension}"


def media_type(name: str) -> str:
    return MEDIA_TYPES[name.rsplit(".", 1)[-1]]


def valid_media_name(name: str) -> bool:
    return bool(_MEDIA_NAME.match(name))


class InMemoryMediaStore:
    def __init__(self, base_url: str | None = None) -> None:
        self.items: dict[str, bytes] = {}
        self.base_url = base_url

    def put(self, content: bytes, extension: str = "jpg") -> str:
        name = _new_name(extension)
        self.items[name] = content
        return name

    def get(self, name: str) -> bytes | None:
        return self.items.get(name) if valid_media_name(name) else None

    def public_url(self, name: str) -> str | None:
        return f"{self.base_url.rstrip('/')}/{name}" if self.base_url else None


class FileMediaStore(InMemoryMediaStore):
    """Images on a local volume (single-process setups and local tests)."""

    def __init__(self, directory: str, base_url: str | None = None) -> None:
        super().__init__(base_url)
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def put(self, content: bytes, extension: str = "jpg") -> str:
        name = _new_name(extension)
        (self.directory / name).write_bytes(content)
        return name

    def get(self, name: str) -> bytes | None:
        if not valid_media_name(name):
            return None
        path = self.directory / name
        return path.read_bytes() if path.is_file() else None


class PostgresMediaStore(InMemoryMediaStore):
    """Cards as ``bytea`` rows, so the API can serve what the worker rendered."""

    def __init__(self, connect, base_url: str | None = None, *, ensure_schema: bool = True) -> None:
        super().__init__(base_url)
        self._connect = connect
        if ensure_schema:
            with self._connect() as conn:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS rkjo_newsroom_media ("
                    " name TEXT PRIMARY KEY, content BYTEA NOT NULL,"
                    " created_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                )

    def put(self, content: bytes, extension: str = "jpg") -> str:
        name = _new_name(extension)
        with self._connect() as conn:
            conn.execute("INSERT INTO rkjo_newsroom_media (name, content) VALUES (%s, %s)", (name, content))
        return name

    def get(self, name: str) -> bytes | None:
        if not valid_media_name(name):
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT content FROM rkjo_newsroom_media WHERE name = %s", (name,)).fetchone()
        return bytes(row[0]) if row else None
