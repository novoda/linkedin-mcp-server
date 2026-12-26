"""Synthetic Sales Navigator interaction contracts. No external traffic."""

import asyncio
import os
from urllib.parse import parse_qs, urlsplit

import pytest
from patchright.async_api import async_playwright

from linkedin_mcp_server.linkedin.sales import SalesNavigator
from linkedin_mcp_server.linkedin.sales_inmail import SalesInMail
from linkedin_mcp_server.linkedin.sales_urls import sales_search
from linkedin_mcp_server.linkedin.session import PageSession

pytestmark = [pytest.mark.browser_dom, pytest.mark.xdist_group("browser_runtime")]


@pytest.fixture
async def surface(monkeypatch):
    monkeypatch.setenv("LINKEDIN_TRACE_MODE", "off")
    async with async_playwright() as driver:
        try:
            browser = await driver.chromium.launch(
                channel="chromium", executable_path=os.getenv("SALES_TEST_CHROME")
            )
        except Exception as exc:
            pytest.skip(f"Chromium unavailable: {exc}")
        try:
            page = await browser.new_page(service_workers="block")
            documents = {}

            async def serve(route):
                url = urlsplit(route.request.url)
                num = int(parse_qs(url.query).get("page", ["1"])[0])
                html = documents.get((url.path, num))
                if not html or url.hostname != "www.linkedin.com":
                    await route.abort()
                    return
                await route.fulfill(
                    content_type="text/html",
                    body='<!doctype html><html lang="en-US"><body>'
                    + html
                    + "</body></html>",
                )

            await page.route("**/*", serve)
            sales = SalesNavigator(PageSession(page))

            async def goto(url, **kwargs):
                await page.goto(url)

            monkeypatch.setattr(sales.navigator, "_navigate_to_page", goto)

            async def short_delay(self, seconds):
                await asyncio.sleep(0.04)

            monkeypatch.setattr(PageSession, "delay", short_delay)
            yield sales, documents, page
        finally:
            await browser.close()


async def test_account_pages_and_sidebars(surface):
    sales, docs, _ = surface
    for i in [1, 2]:
        docs["/sales/search/company", i] = f"""
        <main>
          <aside><li><a href="/sales/company/9">Sidebar</a></li></aside>
          <ol><li><a href="/sales/company/{i}?x=1">Account {i}</a><p>Company details</p></li></ol>
          <nav><button aria-current="page">{i}</button><button>{3 - i}</button></nav>
        </main>"""
    result = await sales.search(sales_search("account", None, "software", 1), 3, 90)
    assert result["pagination"]["reason"] == "complete"
    assert [r["url"] for r in result["references"]["search_results"]] == [
        "/sales/company/1",
        "/sales/company/2",
    ]
    assert result["sections"]["search_results"].count("Company details") == 2


async def test_scrolled_leads_include_late_mount(surface):
    sales, docs, _ = surface
    docs["/sales/search/people", 1] = """
    <main><ol style="overflow:auto;height:50px" onscroll="document.querySelector('#later').hidden=false">
    <li style="height:100px"><a href="/sales/lead/A,SEARCH,1">Ada</a></li>
    <li id="later" hidden><a href="/sales/lead/B">Bea</a></li></ol>
    <a href="?query=abc&page=2" rel="next">→</a></main>"""
    result = await sales.search(
        sales_search("lead", "/sales/search/people?query=abc", None, None), 1, 90
    )
    assert result["pagination"]["next_page"] == 2
    assert [r["value"] for r in result["references"]["search_results"]] == ["A", "B"]


async def test_alerts_keep_distinct_events_and_respect_scope(surface):
    sales, docs, _ = surface
    docs["/sales/home", 1] = """<main>
    <article><a href="/sales/company/1">Only account</a> News</article>
    <article><a href="/sales/lead/A">Ada</a> Hired</article>
    <article><a href="/sales/lead/A">Ada</a> Posted</article>
    <article><a href="/sales/lead/B">Bea</a> Later</article>
    </main>"""
    result = await sales.alerts("lead", 2)
    assert result["sections"]["alerts"] == "Ada Hired\n\nAda Posted"
    assert len(result["references"]["alerts"]) == 2


async def test_lead_detail(surface):
    sales, docs, _ = surface
    docs["/sales/lead/A", 1] = "<main><h1>Ada</h1><p>Role</p></main>"
    result = await sales.lead("/sales/lead/A")
    assert "Role" in result["sections"]["lead"]


def composer(*, recipient="A", draft="", receipt=True, credit=3):
    return f"""
    <main>
      <button data-action="compose-inmail" onclick="document.querySelector('dialog').showModal()">Compose</button>
      <dialog>
        <a href="/sales/lead/{recipient},INBOX,x">Recipient</a>
        <div>{credit} InMail credits remaining</div>
        <input name="subject" value="{draft}">
        <textarea name="body"></textarea>
        <button data-action="send" onclick="document.body.dataset.count=String(Number(document.body.dataset.count||0)+1);
          this.closest('dialog').close();document.querySelector('[role=status]').innerText='{"InMail sent" if receipt else "Closed"}'">Send</button>
      </dialog>
      <div role="status"></div>
    </main>
    """


async def test_preview_has_no_draft_or_send(surface):
    sales, docs, page = surface
    docs["/sales/lead/A", 1] = composer()
    result = await SalesInMail(sales).send("/sales/lead/A", "Hello", "Text", False)
    assert result["status"] == "preview" and result["credits"] == 3
    assert await page.locator("input").input_value() == ""
    assert await page.locator("textarea").input_value() == ""
    assert not await page.locator("body").get_attribute("data-count")


@pytest.mark.parametrize(
    ("html", "expected"),
    [
        (composer(recipient="B"), "recipient_mismatch"),
        (composer(draft="existing"), "existing_draft"),
        (composer(credit=0), "insufficient_credits"),
        (composer().replace("<textarea", '<textarea maxlength="2"'), "too_long"),
        (
            composer().replace(
                "<textarea",
                "<textarea onchange=\"document.querySelector('a').href='/sales/lead/B'\"",
            ),
            "recipient_mismatch",
        ),
        (
            composer().replace(
                "<textarea", "<textarea onchange=\"this.value='different'\""
            ),
            "not_submitted",
        ),
        (
            composer().replace(
                '<div role="status"></div>', '<div role="status">InMail sent</div>'
            ),
            "not_submitted",
        ),
    ],
)
async def test_inmail_refusals(surface, html, expected):
    sales, docs, page = surface
    docs["/sales/lead/A", 1] = html
    result = await SalesInMail(sales).send("/sales/lead/A", "Hello", "Text", True)
    assert result["status"] == expected
    assert not await page.locator("body").get_attribute("data-count")


@pytest.mark.parametrize("receipt", [True, False])
async def test_send_once_and_require_receipt(surface, receipt):
    sales, docs, page = surface
    docs["/sales/lead/A", 1] = composer(receipt=receipt)
    result = await SalesInMail(sales).send("/sales/lead/A", "Hello", "One\nTwo", True)
    assert await page.locator("body").get_attribute("data-count") == "1"
    assert await page.locator("textarea").input_value() == "One\nTwo"
    assert result["status"] == ("sent" if receipt else "outcome_unknown")
    assert result["retry_safe"] is False


async def test_credit_count_is_scoped_to_inbox_header(surface):
    sales, docs, _ = surface
    docs["/sales/inbox", 1] = (
        "<header>InMail credits: 12</header><article>99 InMail credits</article>"
    )
    assert (await SalesInMail(sales).credits())["credits"] == 12


async def test_alerts_rank_by_observed_timestamp_before_limiting(surface):
    sales, docs, _ = surface
    docs["/sales/home", 1] = """<main>
    <ul><li><a href="/sales/lead/C">Sidebar</a></li></ul>
    <div role="feed">
    <article><a href="/sales/lead/A">Older</a><time datetime="2025-12-10"></time></article>
    <article><a href="/sales/lead/B">Newer</a><time datetime="2026-04-01"></time></article>
    </div></main>"""
    result = await sales.alerts("all", 1)
    assert result["order"] == "newest_loaded"
    assert result["sections"]["alerts"] == "Newer"
    assert (await sales.alerts("all", 1, latest=False))["sections"]["alerts"] == "Older"


async def test_explicit_empty_search(surface):
    sales, docs, _ = surface
    docs["/sales/search/people", 1] = "<main><h2>No results found</h2></main>"
    result = await sales.search(sales_search("lead", None, "unusual", 1), 2, 90)
    assert result["pagination"]["reason"] == "complete"
    assert result["references"]["search_results"] == []


async def test_credit_unavailable_is_not_zero(surface):
    sales, docs, _ = surface
    docs["/sales/inbox", 1] = "<article>22 InMail credits</article>"
    result = await SalesInMail(sales).credits()
    assert result["credits"] is None
    assert "credits" in result["section_errors"]


async def test_preview_will_not_submit_a_form_to_open_composer(surface):
    sales, docs, page = surface
    docs["/sales/lead/A", 1] = (
        '<main><form onsubmit="document.body.dataset.submitted=1;return false"><button>Message</button></form></main>'
    )
    result = await SalesInMail(sales).send("/sales/lead/A", "Hello", "Test", False)
    assert result["status"] == "unavailable"
    assert not await page.locator("body").get_attribute("data-submitted")


async def test_mcp_search_to_preview_uses_returned_reference(surface, monkeypatch):
    from fastmcp import Client, FastMCP
    from linkedin_mcp_server.tools import sales as tools

    sales, docs, page = surface
    docs["/sales/search/people", 1] = (
        '<main><li><a href="/sales/lead/A?trk=search">Ada</a></li><a rel="next" href="?page=2">→</a></main>'
    )
    docs["/sales/search/people", 2] = (
        '<main><li><a href="/sales/lead/B">Bea</a></li></main>'
    )
    docs["/sales/search/company", 1] = (
        '<main><li><a href="/sales/company/4">Example</a></li></main>'
    )
    docs["/sales/home", 1] = (
        '<main><article><a href="/sales/lead/A">Ada</a> changed jobs</article></main>'
    )
    docs["/sales/inbox", 1] = "<header>4 InMail credits</header>"
    docs["/sales/lead/A", 1] = composer().replace("<main>", "<main><h1>Ada</h1>")

    async def ready(ctx, name):
        return sales

    monkeypatch.setattr(tools, "_ready", ready)
    server = FastMCP()
    tools.register_sales_tools(server)
    async with Client(server) as client:
        first = (
            await client.call_tool("search_sales_leads", {"keywords": "test"})
        ).data
        link = first["references"]["search_results"][0]["url"]
        second = (
            await client.call_tool(
                "search_sales_leads",
                {"keywords": "test", "page": first["pagination"]["next_page"]},
            )
        ).data
        assert second["sections"]["search_results"] == "Bea"
        assert (
            await client.call_tool("search_sales_accounts", {"keywords": "test"})
        ).data["sections"]["search_results"] == "Example"
        assert (
            "changed jobs"
            in (await client.call_tool("get_sales_alerts", {})).data["sections"][
                "alerts"
            ]
        )
        assert (await client.call_tool("get_inmail_credits", {})).data["credits"] == 4
        assert (
            "Ada"
            in (await client.call_tool("get_sales_lead", {"lead_url": link})).data[
                "sections"
            ]["lead"]
        )
        preview = await client.call_tool(
            "send_inmail", {"lead_url": link, "subject": "Title", "message": "Test"}
        )
        assert preview.data["status"] == "preview"
        assert not await page.locator("body").get_attribute("data-count")


@pytest.mark.parametrize(
    "recipient_html",
    [
        '<div role="log"><a href="/sales/lead/A">Quoted lead</a></div>',
        '<a href="/sales/lead/A">Ada</a><a href="/sales/lead/B">Bea</a>',
        '<a href="/sales/lead/B">Bea</a>',
    ],
)
async def test_unverified_recipient_never_receives_draft_text(surface, recipient_html):
    sales, docs, page = surface
    docs["/sales/lead/A", 1] = composer().replace(
        '<a href="/sales/lead/A,INBOX,x">Recipient</a>', recipient_html
    )
    result = await SalesInMail(sales).send(
        "/sales/lead/A", "Private", "Confidential", True
    )
    assert result["status"] in ("unavailable", "recipient_mismatch")
    assert await page.locator("input").input_value() == ""
    assert await page.locator("textarea").input_value() == ""
    assert not await page.locator("body").get_attribute("data-count")


async def test_homepage_category_before_limit(surface):
    sales, docs, _ = surface
    docs["/sales/home", 1] = """<main>
    <article><a href="/sales/lead/A">Ann</a> posted</article>
    <article><a href="/sales/lead/B">Ben</a> changed jobs</article></main>"""
    result = await sales.alerts("all", 1, activity_type="job_change")
    assert result["sections"]["alerts"] == "Ben changed jobs"
    assert result["activities"][0]["type"] == "job_change"
    assert result["activities"][0]["references"][0]["value"] == "B"


@pytest.mark.parametrize("path", ["/sales/lead/A", "/sales/company/123"])
async def test_entity_activity_scoped_to_activity_region(surface, path):
    sales, docs, _ = surface
    docs[
        path, 1
    ] = """<main><section><h2>Similar profiles</h2><li>Unrelated</li></section>
    <section><h2>Recent activity</h2><ul>
    <li><h3>Company news</h3><time datetime="2025-01-01"></time></li>
    <li><h3>New post</h3><time datetime="2026-01-01"></time>Hiring activity</li>
    </ul></section></main>"""
    result = await sales.activity(path, 2)
    assert [item["type"] for item in result["activities"]] == ["post", "company_news"]
    assert result["activities"][0]["timestamp_ms"] == 1767225600000
    assert "Unrelated" not in result["sections"]["activity"]
    assert result["order"] == "newest_loaded"


async def test_activity_refuses_different_entity(surface):
    from linkedin_mcp_server.core.exceptions import PageReadError

    sales, docs, _ = surface
    docs[
        "/sales/lead/A", 1
    ] = """<main><div role="feed"><article>Wrong person</article></div>
    <script>history.replaceState({},'', '/sales/lead/B')</script></main>"""
    with pytest.raises(PageReadError, match="different activity target"):
        await sales.activity("/sales/lead/A", 2)


async def test_sales_login_waits_for_rendered_home(surface):
    from linkedin_mcp_server.setup import _SALES_HOME_READY

    _, docs, page = surface
    links = '<a href="/sales/inbox">Inbox</a><a href="/sales/search/people">Search</a>'
    docs["/sales/login", 1] = links
    docs["/sales/home", 1] = links + '<input type="password">'
    await page.goto("https://www.linkedin.com/sales/login")
    assert not await page.evaluate(_SALES_HOME_READY)
    await page.goto("https://www.linkedin.com/sales/home")
    assert not await page.evaluate(_SALES_HOME_READY)
    await page.set_content("<main></main>")
    assert not await page.evaluate(_SALES_HOME_READY)
    await page.set_content(links)
    assert await page.evaluate(_SALES_HOME_READY)
