"""Tests for the menu on the display of a player."""

import asyncio
from collections.abc import AsyncIterator
import struct
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest

from aioslimproto.client import SlimClient
from aioslimproto.models import (
    ButtonCode,
    EventType,
    MediaDetails,
    MenuItem,
    PlayerState,
    RemoteCode,
)
from aioslimproto.visualisation import NoVisualisation

# ruff: noqa: SLF001

_BOOM = 10
_KNOB_LEFT = 0x1005A
_KNOB_RIGHT = 0x1005B
_ITEMS = [
    MenuItem("a", "Take over from", "Kitchen"),
    MenuItem("b", "Take over from", "Office"),
    MenuItem("c", "Own music", "Resume here"),
]
_FIRST = ("Take over from  1/3", "Kitchen")
_SECOND = ("Take over from  2/3", "Office")
_THIRD = ("Own music  3/3", "Resume here")


@pytest.fixture
async def client() -> AsyncIterator[SlimClient]:
    """Return a client of a Boom that is powered on."""
    reader = asyncio.StreamReader()
    reader.feed_eof()
    writer = Mock()
    writer.drain = AsyncMock()
    writer.is_closing.return_value = False
    boom = SlimClient(reader, writer, Mock())
    await boom._process_helo(struct.pack("BB6s", _BOOM, 0, bytes(6)) + bytes(28))
    boom._powered = True
    boom.send_frame = AsyncMock()
    yield boom
    boom._drop_menu()


async def _press(client: SlimClient, *codes: int) -> None:
    """Send button codes of the player and let their tasks finish."""
    for code in codes:
        client._process_butn(struct.pack("!LL", 1000, code))
    await _settle()


async def _settle() -> None:
    """Let all other tasks finish."""
    while tasks := asyncio.all_tasks() - {asyncio.current_task()}:
        await asyncio.wait(tasks)


def _shown(client: SlimClient) -> tuple[str, str] | str:
    """Return the lines on the display, or the text that uses all of it."""
    display = client.display_control
    return display.last_fullscreen_line or (
        display.last_line_one,
        display.last_line_two,
    )


def _events(client: SlimClient, event_type: EventType) -> list[Any]:
    """Return the data of the events of this type."""
    return [
        event.args[2]
        for event in client.callback.call_args_list
        if event.args[1] == event_type
    ]


def _selected(client: SlimClient) -> list[str]:
    """Return the ids of the entries that were selected."""
    return [data["id"] for data in _events(client, EventType.PLAYER_MENU_SELECT)]


def _forwarded(client: SlimClient) -> list[int]:
    """Return the button codes the host got."""
    return [data["button"] for data in _events(client, EventType.PLAYER_BTN_EVENT)]


def _visualizations(client: SlimClient) -> list[bool]:
    """Return for each visualization that was set whether it shows something."""
    return [
        frame.args[1] != NoVisualisation().pack()
        for frame in client.send_frame.await_args_list
        if frame.args[0] == b"visu"
    ]


async def test_knob_goes_through_the_entries(client: SlimClient) -> None:
    """The knob stops at both ends and leaves the volume alone until the menu closes."""
    await client.show_menu(_ITEMS)
    assert _shown(client) == _FIRST
    for code, shown in (
        (_KNOB_LEFT, _FIRST),
        (_KNOB_RIGHT, _SECOND),
        (_KNOB_RIGHT, _THIRD),
        (_KNOB_RIGHT, _THIRD),
        (_KNOB_LEFT, _SECOND),
    ):
        await _press(client, code)
        assert _shown(client) == shown
    assert client.volume_level == 50

    await _press(client, ButtonCode.BACK, _KNOB_RIGHT)

    assert client.volume_level == 51


async def test_a_single_entry_has_no_position(client: SlimClient) -> None:
    """There is nothing to go through."""
    await client.show_menu(_ITEMS[:1])
    assert _shown(client) == ("Take over from", "Kitchen")


@pytest.mark.parametrize(
    ("selected", "shown"), [(1, _SECOND), (9, _THIRD), (-1, _FIRST)]
)
async def test_the_menu_opens_at_the_selected_entry(
    client: SlimClient, selected: int, shown: tuple[str, str]
) -> None:
    """An index that does not exist is moved to the nearest one."""
    await client.show_menu(_ITEMS, selected=selected)
    assert _shown(client) == shown


@pytest.mark.parametrize("key", [ButtonCode.OK, ButtonCode.PLAY, ButtonCode.ADD])
async def test_a_key_selects_the_shown_entry_once(
    client: SlimClient, key: ButtonCode
) -> None:
    """The press before the release neither selects nor closes."""
    client.forward_play_key = True
    await client.show_menu(_ITEMS)
    await _press(client, _KNOB_RIGHT, key - 0x10000)
    assert client.menu_open
    assert _selected(client) == []

    await _press(client, key)

    assert not client.menu_open
    assert _events(client, EventType.PLAYER_MENU_SELECT) == [{"id": "b", "button": key}]
    assert _forwarded(client) == []


async def test_the_add_key_goes_to_the_host_without_a_menu(client: SlimClient) -> None:
    """The host can open a menu with it."""
    await _press(client, ButtonCode.ADD)
    assert _forwarded(client) == [ButtonCode.ADD]


async def test_back_closes_the_menu(client: SlimClient) -> None:
    """The host does not get the key."""
    await client.show_menu(_ITEMS)
    await _press(client, ButtonCode.BACK)
    assert not client.menu_open
    assert _selected(client) == _forwarded(client) == []
    assert _shown(client) not in (_FIRST, _SECOND, _THIRD)


@pytest.mark.parametrize(
    ("code", "forwarded"),
    [
        (0x20011, ButtonCode.FORWARD),
        (0x20010, ButtonCode.REWIND),
        (0x20023, ButtonCode.PRESET_1),
        (0x20028, ButtonCode.PRESET_6),
    ],
)
async def test_other_keys_close_the_menu_and_do_their_work(
    client: SlimClient, code: int, forwarded: ButtonCode
) -> None:
    """The press that comes first leaves the menu open."""
    await client.show_menu(_ITEMS)
    await _press(client, code - 0x10000)
    assert client.menu_open
    assert _forwarded(client) == []

    await _press(client, code)

    assert not client.menu_open
    assert _forwarded(client) == [forwarded]


async def test_power_closes_the_menu(client: SlimClient) -> None:
    """The player is switched off."""
    await client.show_menu(_ITEMS)
    await _press(client, ButtonCode.POWER)
    assert not client.menu_open
    assert not client.powered


async def test_pause_closes_the_menu_and_resumes(client: SlimClient) -> None:
    """Pause resumes a paused player, as it does without a menu."""
    client._state = PlayerState.PAUSED
    await client.show_menu(_ITEMS)
    await _press(client, ButtonCode.PAUSE)
    assert not client.menu_open
    assert client.state == PlayerState.PLAYING


@pytest.mark.parametrize(("code", "volume"), [(0x10019, 55), (0x1001A, 45)])
async def test_volume_keys_leave_the_menu_open(
    client: SlimClient, code: int, volume: int
) -> None:
    """The volume is shown until the next update of the display."""
    await client.show_menu(_ITEMS)
    await _press(client, code, code + 0x10000)
    assert client.volume_level == volume
    assert _shown(client) == f"VOLUME {volume}"

    await client._render_display()

    assert _shown(client) == _FIRST


@pytest.mark.parametrize("code", [RemoteCode.POWER, RemoteCode.PLAY, RemoteCode.PAUSE])
async def test_the_remote_closes_the_menu(client: SlimClient, code: RemoteCode) -> None:
    """The remote does not select an entry."""
    await client.show_menu(_ITEMS)
    client._process_ir(struct.pack("!LxxL", 1000, code))
    await _settle()
    assert not client.menu_open
    assert _selected(client) == []


async def test_the_menu_closes_after_a_time_without_a_key(client: SlimClient) -> None:
    """Each key starts the time over."""
    await client.show_menu(_ITEMS, close_after=0.3)
    for code in (_KNOB_RIGHT, 0x10019, _KNOB_LEFT):
        await asyncio.sleep(0.15)
        await _press(client, code)
        assert client.menu_open

    await asyncio.sleep(0.4)
    await _settle()

    assert not client.menu_open
    assert _selected(client) == []
    assert _shown(client) not in (_FIRST, _SECOND, _THIRD)


async def test_updates_of_the_display_keep_the_menu(client: SlimClient) -> None:
    """What the display has without the menu comes back when it closes."""
    client._state = PlayerState.PLAYING
    metadata = {"artist": "Artist", "title": "Title"}
    client._current_media = MediaDetails("http://host/a.mp3", metadata=dict(metadata))
    await client.show_menu(_ITEMS)

    await client._render_display()
    await client.update_metadata({"artist": "Artist", "title": "Next"})
    await client._render_display("playback_stop")

    assert _shown(client) == _FIRST
    await client.close_menu()
    assert _shown(client) == ("Artist", "Next")


@pytest.mark.parametrize(
    ("before", "during", "after"),
    [
        ("playback_start", None, [False, True]),
        ("playback_stop", None, [False]),
        ("playback_start", "playback_stop", [False]),
        ("playback_stop", "playback_start", [False, True]),
    ],
)
async def test_the_visualization_is_hidden_by_the_menu(
    client: SlimClient, before: str, during: str | None, after: list[bool]
) -> None:
    """It comes back with the last entry gone if there is playback by then."""
    await client._render_display(before)
    client.send_frame.reset_mock()

    await client.show_menu(_ITEMS)
    if during:
        await client._render_display(during)
    assert _visualizations(client) == [False]
    await client.close_menu()

    assert _visualizations(client) == after


async def test_the_menu_can_be_read_while_powered_off(client: SlimClient) -> None:
    """The display is dimmed again afterwards."""
    client._powered = False
    await client._render_display()
    await client.show_menu(_ITEMS)
    assert client.display_control.last_brightness == 4
    await client.close_menu()
    assert client.display_control.last_brightness == 1


async def test_no_menu_without_a_display_or_entries(client: SlimClient) -> None:
    """The keys keep working if there is nothing to see."""
    await client.show_menu([])
    assert not client.menu_open

    await client.show_menu(_ITEMS)
    await client.configure_display(disabled=True)
    assert not client.menu_open

    await client.show_menu(_ITEMS)
    assert not client.menu_open


async def test_a_lost_connection_ends_the_menu(client: SlimClient) -> None:
    """No timer is left behind."""
    client._connected = True
    client._heartbeat_task = None
    await client.show_menu(_ITEMS)
    timer = client._menu_timer
    client.disconnect()
    assert not client.menu_open
    assert timer is not None
    assert timer.cancelled()


@pytest.mark.parametrize("forward", [True, False])
async def test_play_on_a_paused_player_can_be_left_to_the_host(
    client: SlimClient,
    forward: bool,  # noqa: FBT001
) -> None:
    """The player resumes by itself unless the host asked for the key."""
    client._state = PlayerState.PAUSED
    client.forward_play_key = forward

    await _press(client, ButtonCode.PLAY)

    assert _forwarded(client) == ([ButtonCode.PLAY] if forward else [])
    assert client.state == (PlayerState.PAUSED if forward else PlayerState.PLAYING)
