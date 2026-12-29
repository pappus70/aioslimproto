"""Tests for the display of a SlimProto player."""

import asyncio
import struct
import unicodedata
from unittest.mock import AsyncMock, Mock, patch

import pytest

from aioslimproto.bitmap_font import FONTDIR, get_bitmap_font
from aioslimproto.client import SlimClient
from aioslimproto.display import BOOM_LINE_ONE_FONT, BOOM_LINE_TWO_FONTS
from aioslimproto.models import VisualisationType

_BOOM = 10
# device ids of the other players LMS or squeezelite connects with
_OTHERS = (2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 100, 101)
_HEADER_SIZE = 4  # offset, transition and param of a grfe frame


async def _connect(dev_id: int) -> SlimClient:
    """Return a client that received the HELO of a player with this device id."""
    reader = asyncio.StreamReader()
    reader.feed_eof()
    writer = Mock()
    writer.drain = AsyncMock()
    writer.is_closing.return_value = False
    client = SlimClient(reader, writer, Mock())
    await client._process_helo(  # noqa: SLF001
        struct.pack("BB6s", dev_id, 0, bytes(6)) + bytes(28)
    )
    client.send_frame = AsyncMock()
    return client


def _payloads(client: SlimClient, command: bytes) -> list[bytes]:
    """Return the payloads of the frames sent with this command."""
    return [
        call.args[1]
        for call in client.send_frame.await_args_list
        if call.args[0] == command
    ]


def _lit_columns(frame: bytes) -> list[int]:
    """Return the columns of a grfe frame that have at least one pixel lit."""
    count = (len(frame) - _HEADER_SIZE) // 4
    columns = struct.unpack(f"!{count}I", frame[_HEADER_SIZE:])
    return [index for index, column in enumerate(columns) if column]


class TestDisplayWidth:
    """The Boom has 160 columns and does not report them."""

    @pytest.mark.parametrize(
        "lines",
        [
            {"line_one": "W" * 40, "line_two": "short"},
            {"line_one": "short", "line_two": "W" * 40},
            {"fullscreen": "W" * 40},
        ],
    )
    async def test_text_reaches_the_last_columns_of_a_boom(
        self, lines: dict[str, str]
    ) -> None:
        """Every kind of text uses the full width."""
        client = await _connect(_BOOM)
        await client.display_control.set_lines(**lines)
        (frame,) = _payloads(client, b"grfe")
        assert len(frame) == _HEADER_SIZE + 160 * 4
        assert max(_lit_columns(frame)) > 150

    async def test_clearing_a_boom_blanks_every_column(self) -> None:
        """A clear before any text was shown covers the full width too."""
        client = await _connect(_BOOM)
        await client.display_control.clear()
        (frame,) = _payloads(client, b"grfe")
        assert len(frame) == _HEADER_SIZE + 160 * 4
        assert not _lit_columns(frame)

    @pytest.mark.parametrize("dev_id", _OTHERS)
    async def test_other_players_keep_their_width(self, dev_id: int) -> None:
        """Only the Boom gets another width."""
        client = await _connect(dev_id)
        await client.display_control.set_lines("one", "two")
        (frame,) = _payloads(client, b"grfe")
        assert len(frame) == _HEADER_SIZE + 128 * 4

    @pytest.mark.parametrize(("powered", "brightness"), [(True, 4), (False, 1)])
    async def test_brightness_of_a_boom(self, powered: bool, brightness: int) -> None:  # noqa: FBT001
        """The brightness levels do not depend on the width."""
        client = await _connect(_BOOM)
        client._powered = powered  # noqa: SLF001
        await client.configure_display()
        assert _payloads(client, b"grfb") == [struct.pack("!H", brightness)]


class TestSpectrumAnalyser:
    """The spectrum analyser has to fit the display."""

    @staticmethod
    async def _spectrum(dev_id: int) -> tuple[int, ...]:
        """Return the parameters of the spectrum analyser sent to a player."""
        client = await _connect(dev_id)
        client.display_control.visualisation_type = VisualisationType.SPECTRUM_ANALYZER
        await client.display_control.set_visualization(True)
        (data,) = _payloads(client, b"visu")
        assert data[:2] == bytes((2, 19))
        return struct.unpack("!19I", data[2:])

    async def test_a_boom_gets_the_layout_of_lms(self) -> None:
        """Both channels are on the display, 80 pixels each."""
        assert await self._spectrum(_BOOM) == (
            *(0, 0, 0x10000),
            *(0, 80, 0, 3, 1, 1, 1, 1),
            *(81, 80, 1, 3, 1, 1, 1, 1),
        )

    @pytest.mark.parametrize("dev_id", [4, 5])
    async def test_other_players_keep_their_layout(self, dev_id: int) -> None:
        """A display of 320 pixels has 160 for each channel."""
        assert await self._spectrum(dev_id) == (
            *(0, 0, 0x10000),
            *(0, 160, 0, 4, 1, 1, 1, 3),
            *(160, 160, 0, 4, 1, 1, 1, 3),
        )


def _rows(frame: bytes, first: int, last: int) -> list[str]:
    """Return these rows of a grfe frame, with a # for every lit pixel."""
    columns = struct.unpack(f"!{(len(frame) - _HEADER_SIZE) // 4}I", frame[4:])
    return [
        "".join("#" if column >> (31 - row) & 1 else "." for column in columns)
        for row in range(first, last + 1)
    ]


async def _shown(dev_id: int, *lines: str, fullscreen: str = "") -> bytes:
    """Return the frame a player gets for these lines."""
    client = await _connect(dev_id)
    await client.display_control.set_lines(*lines, fullscreen=fullscreen)
    (frame,) = _payloads(client, b"grfe")
    return frame


class TestBoomFont:
    """The Boom shows text in bitmap fonts."""

    async def test_text_is_drawn_as_in_the_font(self) -> None:
        """Every pixel of a character is where the font has it."""
        rows = _rows(await _shown(_BOOM, "Hi"), 0, 13)
        assert [row[:12].rstrip(".") for row in rows] == [
            *[""] * 3,
            ".#....#.#",
            ".#....#",
            ".#....#.#",
            ".######.#",
            *[".#....#.#"] * 4,
            *[""] * 3,
        ]

    @pytest.mark.parametrize("text", ["ÄÖÜäöüß", "Óscar Çelik Åse", "Łódź Dvořák €"])
    def test_accents_are_in_the_font(self, text: str) -> None:
        """No other font is needed for the languages that use the latin script."""
        for name, fallback in (BOOM_LINE_ONE_FONT, *BOOM_LINE_TWO_FONTS):
            assert set(text) <= set(get_bitmap_font(name, fallback).glyphs)

    async def test_separate_accents_are_composed(self) -> None:
        """Tags written on a Mac can have the accent as a character of its own."""
        text = "Die Ärzte"
        decomposed = unicodedata.normalize("NFD", text)
        assert decomposed != text
        assert await _shown(_BOOM, text, text) == await _shown(
            _BOOM, decomposed, decomposed
        )

    async def test_other_characters_come_from_the_fallback(self) -> None:
        """A text can use both fonts, on the same baseline."""
        font = get_bitmap_font(*BOOM_LINE_ONE_FONT)
        assert "Ж" not in font.glyphs
        image = font.render("HЖH", 160, 14, 11)
        assert image.getbbox()[3] == 11
        middle = image.crop((font.length("H"), 0, font.length("HЖ"), 14))
        assert middle.getbbox() is not None
        assert font.length("HЖH") > font.length("HH")

    @pytest.mark.parametrize("text", ["", "one\ntwo", "a\tb", "\x00", "音楽", "🎵"])
    async def test_any_text_can_be_shown(self, text: str) -> None:
        """Tags can have anything in them."""
        for lines in ({"line_one": text, "line_two": text}, {"fullscreen": text}):
            client = await _connect(_BOOM)
            await client.display_control.set_lines(**lines)
            assert len(_payloads(client, b"grfe")) == 1

    async def test_a_long_title_gets_a_smaller_font(self) -> None:
        """The largest font that shows the whole title is used."""
        long = "Wassermusik: Suite Nr. 1 F-Dur, Ouvertüre"
        heights = []
        for title in ("Schweine", long):
            rows = _rows(await _shown(_BOOM, "", title), 14, 31)
            lit = [row for row in rows if "#" in row]
            heights.append(len(lit))
            assert all(row.endswith("..") for row in lit)
        assert heights[1] < heights[0]

    @pytest.mark.parametrize("text", ["VOLUME 100", "PAUSED", "17:35"])
    async def test_fullscreen_text_fits(self, text: str) -> None:
        """What the client shows on the whole display is not cut off."""
        assert max(_lit_columns(await _shown(_BOOM, fullscreen=text))) < 159

    @pytest.mark.parametrize("dev_id", _OTHERS)
    async def test_other_players_keep_their_font(self, dev_id: int) -> None:
        """Only the Boom uses the bitmap fonts."""
        with patch("aioslimproto.display.get_bitmap_font") as bitmap_font:
            await _shown(dev_id, "Artist", "Title")
            await _shown(dev_id, fullscreen="17:35")
        bitmap_font.assert_not_called()

    def test_the_license_is_included(self) -> None:
        """The permission notice has to be distributed with the fonts."""
        notice = (FONTDIR / "adobe-75dpi" / "COPYING").read_text(encoding="utf-8")
        assert "Permission to use, copy, modify, distribute and sell" in notice
