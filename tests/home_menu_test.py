"""Tests for the home menu of a player that draws its own menus."""

import asyncio
import logging
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest

from aioslimproto.cli import CometDClient, SlimCLICommand, SlimProtoCLI
from aioslimproto.client import SlimClient
from aioslimproto.models import EventType, Preset, SlimEvent
from aioslimproto.server import SlimServer

# ruff: noqa: SLF001

_PLAYER_ID = "00:04:20:00:00:01"
_ITEM = {
    "id": "extra",
    "node": "home",
    "text": "Extra",
    "actions": {"go": {"player": 0, "cmd": ["extra"]}},
}


@pytest.fixture
async def client() -> SlimClient:
    """Return a client of a player without a connection."""
    reader = asyncio.StreamReader()
    reader.feed_eof()
    radio = SlimClient(reader, Mock(), Mock())
    radio._player_id = _PLAYER_ID
    return radio


def _cli(client: SlimClient, handler: Any = None) -> SlimProtoCLI:
    """Return the CLI of a server with this player."""
    server = SimpleNamespace(
        name="testserver",
        logger=logging.getLogger(),
        players=[client],
        get_player={_PLAYER_ID: client}.get,
    )
    return SlimProtoCLI(cast("SlimServer", server), command_handler=handler)


async def test_the_home_menu_has_the_items_of_the_application(
    client: SlimClient,
) -> None:
    """They are passed on unchanged, next to all presets."""
    client.presets = [Preset(f"uri{i}", f"Preset {i}", "") for i in range(9)]
    client.home_menu_items = [_ITEM, {**_ITEM, "id": "more"}]

    menu = await _cli(client)._handle_command((_PLAYER_ID, ["menu", 0, 100]))

    assert menu["item_loop"][0] == _ITEM
    assert menu["count"] == len(menu["item_loop"]) == 11


async def test_a_change_of_the_items_reaches_a_connected_player(
    client: SlimClient,
) -> None:
    """The player gets the whole menu, also when it asked for it before."""
    cli = _cli(client)
    jive = CometDClient(client_id="c1", player_id=_PLAYER_ID)
    jive.slim_subscriptions[f"/c1/slim/menustatus/{_PLAYER_ID}"] = {
        "id": 1,
        "data": {"response": f"/c1/slim/menustatus/{_PLAYER_ID}"},
    }
    cli._cometd_clients["c1"] = jive
    client.presets = [Preset(f"uri{i}", f"Preset {i}", "") for i in range(9)]
    client.callback.reset_mock()

    client.home_menu_items = [_ITEM, {**_ITEM, "id": "more"}]

    client.callback.assert_called_once_with(client, EventType.PLAYER_PRESETS_UPDATED)
    await cli._on_player_event(
        SlimEvent(EventType.PLAYER_PRESETS_UPDATED, _PLAYER_ID, None)
    )
    _player_id, items, directive, _for_player = jive.queue.get_nowait()["data"]
    assert [item["id"] for item in items[:2]] == ["extra", "more"]
    assert len(items) == 11
    assert directive == "replace"


async def test_the_application_answers_the_command_of_its_item(
    client: SlimClient,
) -> None:
    """SqueezePlay adds the range and the params of the action to the command."""
    received: list[SlimCLICommand] = []
    answer = {"count": 0, "window": {"textarea": "Nothing"}}

    def handle(command: SlimCLICommand) -> dict[str, Any]:
        received.append(command)
        return answer

    cli = _cli(client, handle)
    request = ["extra", "from", "source:pl12", "useContextMenu:1"]

    assert await cli._handle_command((_PLAYER_ID, request)) == answer
    assert received[0].args == ["from"]
    assert received[0].kwargs["source"] == "pl12"
