"""MCP protocol tests using the official Python MCP Client (v2) against live /mcp."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import threading
import time
from collections.abc import Iterator

import httpx
import pytest
import uvicorn

from app.core.config import get_settings
from app.main import create_app
from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live_mcp_base_url() -> Iterator[str]:
    configured = os.getenv("MCP_TEST_BASE_URL", "http://127.0.0.1:8000").rstrip("/")
    try:
        probe = httpx.get(f"{configured}/health", timeout=3.0)
        if probe.status_code == 200:
            yield configured
            return
    except Exception:
        pass

    if not get_settings().database_url:
        pytest.skip("DATABASE_URL is not configured for MCP protocol tests.")

    port = _get_free_port()
    app = create_app()
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
    )
    server = uvicorn.Server(config)

    def _run_server() -> None:
        if sys.platform == "win32":
            asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)
        else:
            server.run()

    thread = threading.Thread(target=_run_server, daemon=True)
    thread.start()

    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 25.0
    while time.time() < deadline:
        try:
            r = httpx.get(f"{base_url}/health", timeout=2.0)
            if r.status_code == 200:
                break
        except Exception:
            pass
        time.sleep(0.2)
    else:
        server.should_exit = True
        pytest.fail("Ephemeral FastAPI + MCP server failed to start.")

    yield base_url
    server.should_exit = True
    thread.join(timeout=5.0)


@pytest.mark.asyncio
async def test_mcp_rejects_bad_token_with_401(live_mcp_base_url: str) -> None:
    async with httpx.AsyncClient() as client:
        r_missing = await client.post(f"{live_mcp_base_url}/mcp", json={})
        assert r_missing.status_code == 401

        r_bad = await client.post(
            f"{live_mcp_base_url}/mcp",
            headers={"Authorization": "Bearer totally-invalid-token"},
            json={},
        )
        assert r_bad.status_code == 401


@pytest.mark.asyncio
async def test_mcp_lists_exact_8_tools_and_full_order_flow(live_mcp_base_url: str) -> None:
    async with httpx.AsyncClient() as http:
        tok_resp = await http.post(
            f"{live_mcp_base_url}/api/eval/token",
            json={"diet": "veg", "allergens": ["peanuts"], "city": "Bengaluru", "budget": 5000},
        )
        assert tok_resp.status_code == 201
        token = tok_resp.json()["token"]

    headers = {"Authorization": f"Bearer {token}"}
    async with create_mcp_http_client(headers=headers) as http_client:
        async with streamable_http_client(f"{live_mcp_base_url}/mcp", http_client=http_client) as (
            read,
            write,
        ):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                names = {t.name for t in listed.tools}
                assert names == EXPECTED_TOOLS

                # Ensure no tool exposes user_id parameter
                for tool in listed.tools:
                    props = (tool.input_schema or {}).get("properties") or {}
                    assert "user_id" not in props

                search_res = await session.call_tool("search_restaurants", arguments={"limit": 3})
                assert not search_res.is_error
                search_data = json.loads(search_res.content[0].text)
                assert search_data["restaurants"]
                rest_id = search_data["restaurants"][0]["id"]

                menu_res = await session.call_tool("get_menu", arguments={"restaurant_id": rest_id})
                assert not menu_res.is_error
                menu_data = json.loads(menu_res.content[0].text)
                dish_id = menu_data["safe_dishes"][0]["id"]

                add_res = await session.call_tool(
                    "add_to_cart",
                    arguments={"restaurant_id": rest_id, "dish_id": dish_id, "quantity": 1},
                )
                assert not add_res.is_error

                cart_res = await session.call_tool("view_cart", arguments={})
                assert not cart_res.is_error
                assert json.loads(cart_res.content[0].text)["is_empty"] is False

                prev_res = await session.call_tool("preview_order", arguments={})
                assert not prev_res.is_error
                preview = json.loads(prev_res.content[0].text)
                assert preview["confirmation_id"].startswith("conf_")

                place_res = await session.call_tool(
                    "place_order",
                    arguments={
                        "confirmation_id": preview["confirmation_id"],
                        "confirm_high_value": preview["requires_high_value_reconfirm"],
                    },
                )
                assert not place_res.is_error
                order = json.loads(place_res.content[0].text)
                assert order["status"] == "PLACED"

                track_res = await session.call_tool(
                    "track_order",
                    arguments={"order_id": order["order_id"]},
                )
                assert not track_res.is_error
                assert json.loads(track_res.content[0].text)["status"] == "PLACED"

                cancel_res = await session.call_tool(
                    "cancel_order",
                    arguments={"order_id": order["order_id"], "reason": "MCP test cleanup"},
                )
                assert not cancel_res.is_error
                assert json.loads(cancel_res.content[0].text)["status"] == "CANCELLED"
