"""Tests for the display of a SlimProto player."""

import asyncio
import struct
from unittest.mock import AsyncMock, Mock

import pytest

from aioslimproto.client import SlimClient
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
