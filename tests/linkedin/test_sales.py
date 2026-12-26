from unittest.mock import AsyncMock, MagicMock

import pytest

from linkedin_mcp_server.core.exceptions import PageReadError, RateLimitError
from linkedin_mcp_server.linkedin.sales import SalesNavigator
from linkedin_mcp_server.linkedin.sales_urls import sales_search

QUERY = sales_search("lead", "/sales/search/people?query=abc", None, None)


def snapshot(page, *ids, more=True, end=True):
    return dict(
        url=QUERY.url(page),
        currentPage=page,
        end=end,
        busy=False,
        more=more,
        rows=[
            dict(
                id=None,
                text="Person " + key,
                links=[dict(href="/sales/lead/" + key, text=key)],
            )
            for key in ids
        ],
    )


def reader(*frames):
    session = MagicMock()
    session.monotonic.return_value = 0
    session.delay = AsyncMock()
    session.page.url = QUERY.url(1)
    session.run_on_linkedin = AsyncMock(side_effect=frames)
    sales = SalesNavigator(session)
    sales.navigator._navigate_to_page = AsyncMock()
    return sales


async def test_virtual_rows_survive_and_pagination_deduplicates():
    sales = reader(
        snapshot(1, "a", end=False),
        *[snapshot(1, "b")] * 3,
        *[snapshot(2, "b", "c")] * 3,
    )
    result = await sales.search(QUERY, 2, 90)
    assert result["sections"]["search_results"] == "Person a\n\nPerson b\n\nPerson c"
    assert result["pagination"] == dict(
        page=1, pages_fetched=2, next_page=3, reason="max_pages"
    )
    assert [x.args[0] for x in sales.navigator._navigate_to_page.await_args_list] == [
        QUERY.url(1),
        QUERY.url(2),
    ]


async def test_repeating_page_stops_before_third_request():
    sales = reader(*[snapshot(1, "a")] * 3, *[snapshot(2, "a")] * 3)
    result = await sales.search(QUERY, 4, 90)
    assert result["pagination"]["reason"] == "no_new_ids"
    assert result["pagination"]["next_page"] is None
    assert sales.navigator._navigate_to_page.await_count == 2


async def test_filters_lost_after_first_page_keep_only_verified_results():
    sales = reader(
        *[snapshot(1, "a")] * 3,
        {**snapshot(2, "b"), "url": QUERY.url(2).replace("abc", "other")},
    )
    result = await sales.search(QUERY, 2, 90)
    assert result["sections"]["search_results"] == "Person a"
    assert result["section_errors"]["search_results"]["error_type"] == "list_incomplete"
    assert result["pagination"]["next_page"] is None


async def test_time_budget_keeps_continuation():
    sales = reader(*[snapshot(1, "a")] * 3)
    sales.session.monotonic.side_effect = [0, 1, 2, 3, 79]
    result = await sales.search(QUERY, 2, 100)
    assert result["pagination"]["reason"] == "time_budget"
    assert result["pagination"]["next_page"] == 2


async def test_auth_redirect_is_not_an_empty_search():
    sales = reader({**snapshot(1), "url": "https://www.linkedin.com/sales/upgrade"})
    with pytest.raises(PageReadError):
        await sales.search(QUERY, 1, 90)


async def test_throttle_never_fetches_another_page(monkeypatch):
    sales = reader(*[snapshot(1, "a")] * 3)
    monkeypatch.setattr(
        "linkedin_mcp_server.linkedin.sales.throttle_evidence", lambda: "HTTP 429"
    )
    with pytest.raises(RateLimitError):
        await sales.search(QUERY, 2, 90)
    sales.navigator._navigate_to_page.assert_not_awaited()
