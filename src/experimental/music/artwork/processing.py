"""Turn a downloaded cover into a 32×32 LED image."""

from __future__ import annotations

from io import BytesIO

from PIL import Image, UnidentifiedImageError

MAX_BYTES = 512 * 1024
MAX_EDGE = 2000


def fit_artwork(data: bytes, size: int = 32) -> Image.Image | None:
    if not data or len(data) > MAX_BYTES:
        return None
    try:
        image = Image.open(BytesIO(data))
        image.load()
    except (UnidentifiedImageError, OSError, ValueError):
        return None
    if image.width > MAX_EDGE or image.height > MAX_EDGE or image.width < 1 or image.height < 1:
        return None
    image = image.convert("RGBA")
    background = Image.new("RGB", image.size, (0, 0, 0))
    background.paste(image, mask=image.getchannel("A"))
    background.thumbnail((size, size), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (size, size), (0, 0, 0))
    left = (size - background.width) // 2
    top = (size - background.height) // 2
    canvas.paste(background, (left, top))
    return canvas
