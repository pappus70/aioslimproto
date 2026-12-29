"""
Text in the bitmap fonts that are drawn for low resolution displays.

The outlines of a truetype font lose their shape on a display of 32 pixels high,
a bitmap font has every pixel placed by hand.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from itertools import groupby
from pathlib import Path
import unicodedata

from PIL import Image, ImageDraw, ImageFont

FONTDIR = Path(__file__).parent / "font"
# height of the capitals of DejaVu Sans, relative to its size
_FALLBACK_CAP_HEIGHT = 0.729
# an outline font can not be read in a smaller size
_FALLBACK_MIN_SIZE = 11


@dataclass(frozen=True, slots=True)
class Glyph:
    """A character of a bitmap font."""

    advance: int
    left: int
    # row of the first pixels, relative to the baseline
    top: int
    image: Image.Image


class BitmapFont:
    """A font in the BDF format, with a truetype font for what it does not have."""

    def __init__(self, name: str, fallback: str) -> None:
        """Load the font."""
        self.glyphs = _load_glyphs(FONTDIR / f"{name}.bdf")
        # let the capitals of both fonts have the same height if they can be read
        size = round(self.glyphs["H"].image.height / _FALLBACK_CAP_HEIGHT)
        size = max(size, _FALLBACK_MIN_SIZE)
        self.fallback = ImageFont.truetype(str(FONTDIR / f"{fallback}.ttf"), size)

    def length(self, text: str) -> int:
        """Return the width of this text in pixels."""
        return self._draw(ImageDraw.Draw(Image.new("1", (1, 1))), text, 0)

    def render(self, text: str, width: int, height: int, baseline: int) -> Image.Image:
        """Return an image with this text, cut off where it does not fit."""
        image = Image.new("1", (width, height))
        self._draw(ImageDraw.Draw(image), text, baseline)
        return image

    def _draw(self, draw: ImageDraw.ImageDraw, text: str, baseline: int) -> int:
        """Draw the text and return the column where it ends."""
        # the fonts have no separate accents, only the composed characters
        text = unicodedata.normalize("NFC", text)
        text = "".join(" " if char.isspace() else char for char in text)
        column = 0
        for known, chars in groupby(text, self.glyphs.__contains__):
            if known:
                for glyph in map(self.glyphs.__getitem__, chars):
                    position = (column + glyph.left, baseline + glyph.top)
                    draw.bitmap(position, glyph.image, fill=1)
                    column += glyph.advance
            else:
                part = "".join(chars)
                draw.text(
                    (column, baseline), part, font=self.fallback, fill=1, anchor="ls"
                )
                column += round(draw.textlength(part, font=self.fallback))
        return column


@cache
def get_bitmap_font(name: str, fallback: str) -> BitmapFont:
    """Return a font, which is loaded only once."""
    return BitmapFont(name, fallback)


def _load_glyphs(path: Path) -> dict[str, Glyph]:
    """Return the characters in a BDF file."""
    glyphs: dict[str, Glyph] = {}
    encoding = advance = 0
    box = (0, 0, 0, 0)
    lines = iter(path.read_text(encoding="latin-1").splitlines())
    for line in lines:
        keyword, *values = line.split()
        if keyword == "ENCODING":
            encoding = int(values[0])
        elif keyword == "DWIDTH":
            advance = int(values[0])
        elif keyword == "BBX":
            width, height, left, bottom = map(int, values)
            box = (width, height, left, bottom)
        elif keyword == "BITMAP" and encoding >= 0:
            width, height, left, bottom = box
            # one line for each row, padded to whole bytes just like Pillow does
            data = bytes.fromhex("".join(next(lines) for _ in range(height)))
            image = Image.frombytes("1", (width, height), data)
            glyphs[chr(encoding)] = Glyph(advance, left, -bottom - height, image)
    return glyphs
