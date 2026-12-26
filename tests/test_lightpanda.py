import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastmcp import Client

from linkedin_mcp_server import lightpanda
from linkedin_mcp_server.config import load_config
from linkedin_mcp_server.config.schema import ConfigurationError
from linkedin_mcp_server.core.exceptions import AuthenticationError
from linkedin_mcp_server.server import create_mcp_server


@pytest.mark.parametrize(
    "endpoint",
    [
        "ws://example.org:9222",
        "ws://127.0.0.1:9222@evil.org:9222",
        "ws://localhost:99999",
    ],
)
def test_refuses_nonlocal_or_invalid_endpoint(monkeypatch, endpoint):
    monkeypatch.setenv("BROWSER_ENGINE", "lightpanda")
    monkeypatch.setenv("LIGHTPANDA_CDP_URL", endpoint)
    with pytest.raises(ConfigurationError, match="LIGHTPANDA_CDP_URL"):
        load_config([])


def test_cookie_scope_and_expiry(tmp_path):
    path = tmp_path / "cookies.json"
    auth = dict(name="li_at", value="example", domain=".www.linkedin.com", path="/")
    path.write_text(
        json.dumps([{**auth, "expires": 1}, {**auth, "domain": "notlinkedin.com"}])
    )
    with pytest.raises(AuthenticationError):
        lightpanda.read_cookies(path)
    path.write_text(
        json.dumps(
            {
                "cookies": [
                    auth,
                    {**auth, "domain": "example.org"},
                    {**auth, "expires": 1},
                ]
            }
        )
    )
    assert lightpanda.read_cookies(path) == [auth]


async def test_warm_context_and_mcp_cleanup(monkeypatch, tmp_path):
    path = tmp_path / "session.json"
    cookie = dict(name="li_at", value="example", domain=".linkedin.com", path="/")
    path.write_text(json.dumps([cookie]))
    monkeypatch.setenv("BROWSER_ENGINE", "lightpanda")
    monkeypatch.setenv("LIGHTPANDA_COOKIE_FILE", str(path))
    monkeypatch.setenv("LIGHTPANDA_CDP_URL", "ws://localhost:9444")
    monkeypatch.setenv("LINKEDIN_MCP_CHECK_FOR_UPDATES", "false")
    driver = MagicMock()
    browser = MagicMock()
    context = AsyncMock()
    page = MagicMock()
    page.context.browser = browser
    page.is_closed.return_value = False
    context.new_page.return_value = page
    browser.new_context = AsyncMock(return_value=context)
    browser.close = AsyncMock()
    connect = driver.__aenter__.return_value.chromium.connect_over_cdp = AsyncMock(
        return_value=browser
    )
    monkeypatch.setattr(lightpanda, "async_playwright", lambda: driver)
    async with Client(create_mcp_server()) as client:
        assert "open_login" not in {t.name for t in await client.list_tools()}
        await lightpanda.session.page()
        await lightpanda.session.page()
        connect.assert_awaited_once_with("ws://localhost:9444", timeout=10000)
        context.add_cookies.assert_awaited_once_with([cookie])
        await client.call_tool("close_session", {})
        context.close.assert_awaited_once()
        browser.close.assert_awaited_once()
        path.unlink()
        result = await client.call_tool("get_my_profile", {}, raise_on_error=False)
        assert result.is_error
        assert "LIGHTPANDA_COOKIE_FILE" in str(result.content)
        connect.assert_awaited_once()
