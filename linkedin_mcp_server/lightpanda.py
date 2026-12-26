"""One isolated CDP context per direct MCP server, serialized by tool middleware."""

import json
import time
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from patchright.async_api import Page, async_playwright

from linkedin_mcp_server.config import get_config
from linkedin_mcp_server.core.browser import BrowserManager
from linkedin_mcp_server.core.exceptions import AuthenticationError
from linkedin_mcp_server.core.throttle import watch_responses
from linkedin_mcp_server.exceptions import BrowserUnavailableError


def enabled() -> bool:
    return get_config().server.browser_engine == "lightpanda"


def cookie_path() -> Path:
    config = get_config()
    if config.server.lightpanda_cookie_file:
        return Path(config.server.lightpanda_cookie_file).expanduser()
    root = Path(config.browser.user_data_dir).expanduser().resolve().parent
    portable = root / "cookies.json"
    return portable if portable.exists() else root / "session.json"


def read_cookies(path: Path) -> list[Any]:
    try:
        data = json.loads(path.read_text())
        if isinstance(data, dict):
            data = data.get("cookies")
        if isinstance(data, list):
            now = time.time()
            cookies = [
                item
                for item in data
                if BrowserManager._is_linkedin_cookie(item)
                and "url" not in item
                and isinstance(item.get("value"), str)
                and (item.get("expires", -1) == -1 or item["expires"] > now)
            ]
            if BrowserManager._has_usable_li_at(cookies):
                return cookies
    except (OSError, ValueError, TypeError):
        pass
    raise AuthenticationError("Missing or invalid Lightpanda cookie file")


class LightpandaSession:
    def __init__(self) -> None:
        self._resources = AsyncExitStack()
        self._page: Page | None = None

    def connected(self) -> bool:
        if self._page is None or self._page.is_closed():
            return False
        browser = self._page.context.browser
        return browser is not None and browser.is_connected()

    def status(self) -> dict[str, Any]:
        return {
            "scope": "serving_process",
            "browser": {"engine": "lightpanda", "connected": self.connected()},
            "session": {"cookies": cookie_path().is_file(), "profile": False},
        }

    async def close(self) -> None:
        self._page = None
        await self._resources.aclose()

    async def page(self) -> Page:
        if self._page is not None and self.connected():
            return self._page
        await self.close()
        cookies = read_cookies(cookie_path())
        async with AsyncExitStack() as stack:
            try:
                driver = await stack.enter_async_context(async_playwright())
                browser = await driver.chromium.connect_over_cdp(
                    get_config().server.lightpanda_cdp_url, timeout=10000
                )
                stack.push_async_callback(browser.close)
                context = await browser.new_context()
                stack.push_async_callback(context.close)
                await context.add_cookies(cookies)
                page = await context.new_page()
                watch_responses(page)
            except Exception:
                raise BrowserUnavailableError(
                    "Could not initialize Lightpanda. Check the local CDP server and cookie file."
                ) from None
            self._resources = stack.pop_all()
            self._page = page
            return page


session = LightpandaSession()
