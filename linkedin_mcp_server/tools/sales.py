"""Opt-in Sales Navigator tools sharing the server's authenticated page."""

from typing import Annotated, Any, Literal

from fastmcp import Context, FastMCP
from pydantic import Field, StrictBool

from linkedin_mcp_server.config.schema import DEFAULT_TOOL_TIMEOUT_SECONDS
from linkedin_mcp_server.dependencies import get_ready_page, tool_errors
from linkedin_mcp_server.linkedin.sales import SalesNavigator
from linkedin_mcp_server.linkedin.sales_activity import ActivityType
from linkedin_mcp_server.linkedin.sales_inmail import SalesInMail, inmail_text
from linkedin_mcp_server.linkedin.sales_urls import (
    activity_target,
    sales_entity,
    sales_search,
)
from linkedin_mcp_server.linkedin.session import PageSession

PageNumber = Annotated[int, Field(ge=1, le=99999)]
PageCount = Annotated[int, Field(ge=1, le=5)]


async def _ready(ctx: Context, name: str) -> SalesNavigator:
    return SalesNavigator(PageSession(await get_ready_page(ctx, tool_name=name)))


def register_sales_tools(
    mcp: FastMCP, *, tool_timeout: float = DEFAULT_TOOL_TIMEOUT_SECONDS
) -> None:
    read = {"readOnlyHint": True, "openWorldHint": True}
    tags = {"sales_navigator"}

    @mcp.tool(
        timeout=tool_timeout,
        title="Search Sales Navigator Leads",
        annotations=read,
        tags=tags,
    )
    @tool_errors
    async def search_sales_leads(
        ctx: Context,
        keywords: str | None = None,
        search_url: str | None = None,
        page: PageNumber | None = None,
        max_pages: PageCount = 1,
    ) -> dict[str, Any]:
        """Search Sales Navigator leads. Supply keywords OR a filtered /sales/search/people URL.

        Page defaults to the URL's page or 1. Fetch 1–5 pages. Reuse the input with
        pagination.next_page to continue. Results include sections.search_results
        and references.search_results with Sales lead URLs for get_sales_lead or send_inmail.
        Check pagination.reason and section_errors for incomplete results.
        """
        query = sales_search("lead", search_url, keywords, page)
        sales = await _ready(ctx, "search_sales_leads")
        return await sales.search(query, max_pages, tool_timeout)

    @mcp.tool(
        timeout=tool_timeout,
        title="Search Sales Navigator Accounts",
        annotations=read,
        tags=tags,
    )
    @tool_errors
    async def search_sales_accounts(
        ctx: Context,
        keywords: str | None = None,
        search_url: str | None = None,
        page: PageNumber | None = None,
        max_pages: PageCount = 1,
    ) -> dict[str, Any]:
        """Search companies by keywords OR a filtered Sales Navigator /sales/search/company URL.

        Page defaults to the URL's page or 1. Fetch 1–5 pages. Repeat with pagination.next_page
        and the same search to continue. Inspect references.search_results and section_errors.
        """
        query = sales_search("account", search_url, keywords, page)
        sales = await _ready(ctx, "search_sales_accounts")
        return await sales.search(query, max_pages, tool_timeout)

    @mcp.tool(
        timeout=tool_timeout,
        title="Get Sales Navigator Alerts",
        annotations=read,
        tags=tags,
    )
    @tool_errors
    async def get_sales_alerts(
        ctx: Context,
        scope: Literal["all", "lead", "account"] = "all",
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
        latest: bool = True,
        activity_type: ActivityType | None = None,
    ) -> dict[str, Any]:
        """Read recent Sales Navigator homepage cards without changing preferences.

        Filter by linked entity type. An alert referencing both types can appear in either scope.
        With latest=true, sort loaded cards by timestamp when all have one. Otherwise keep homepage order.
        Filter by activity_type before limiting. Inspect activities, order, sections.alerts and references.alerts. The homepage may omit activity.
        """
        sales = await _ready(ctx, "get_sales_alerts")
        return await sales.alerts(scope, limit, latest, activity_type)

    @mcp.tool(
        timeout=tool_timeout,
        title="Get Sales Navigator Activity",
        annotations=read,
        tags=tags,
    )
    @tool_errors
    async def get_sales_activity(
        ctx: Context,
        entity_url: str,
        limit: Annotated[int, Field(ge=1, le=50)] = 10,
        latest: bool = True,
        activity_type: ActivityType | None = None,
    ) -> dict[str, Any]:
        """Read activity displayed on one Sales Navigator lead or account page.

        Supply a /sales/lead/ or /sales/company/ URL from search or alerts.
        Filter by activity_type before limiting. Set latest=false for display order.
        Inspect activities, sections.activity and order. Unknown timestamps keep display order.
        """
        url, _, _ = activity_target(entity_url)
        sales = await _ready(ctx, "get_sales_activity")
        return await sales.activity(url, limit, latest, activity_type)

    @mcp.tool(
        timeout=tool_timeout,
        title="Get Sales Navigator Lead",
        annotations=read,
        tags=tags,
    )
    @tool_errors
    async def get_sales_lead(ctx: Context, lead_url: str) -> dict[str, Any]:
        """Read visible Sales Navigator lead details from a /sales/lead/ URL. Returns sections.lead."""
        url, _ = sales_entity(lead_url, "lead")
        sales = await _ready(ctx, "get_sales_lead")
        return await sales.lead(url)

    @mcp.tool(
        timeout=tool_timeout,
        title="Get Sales Navigator InMail Credits",
        annotations=read,
        tags=tags,
    )
    @tool_errors
    async def get_inmail_credits(ctx: Context) -> dict[str, Any]:
        """Read the visible Sales Navigator inbox credit balance. Null means unknown, not zero."""
        sales = await _ready(ctx, "get_inmail_credits")
        return await SalesInMail(sales).credits()

    @mcp.tool(
        timeout=tool_timeout,
        title="Send Sales Navigator InMail",
        annotations={
            "readOnlyHint": False,
            "openWorldHint": True,
            "destructiveHint": True,
            "idempotentHint": False,
        },
        tags=tags,
    )
    @tool_errors
    async def send_inmail(
        ctx: Context,
        lead_url: str,
        subject: str,
        message: str,
        confirm_send: StrictBool = False,
    ) -> dict[str, Any]:
        """Preview one InMail for a Sales Navigator lead. May spend one credit when confirmed.

        Give a /sales/lead/ URL, a single-line subject (up to 200 characters) and body
        (up to 1900). Preview opens the composer without filling or sending. Only set
        confirm_send=true after the user approves that recipient and text. Never retry
        outcome_unknown automatically. Check the Sales Navigator inbox before any retry.
        """
        url, _ = sales_entity(lead_url, "lead")
        subject, message = inmail_text(subject, message)
        sales = await _ready(ctx, "send_inmail")
        return await SalesInMail(sales).send(url, subject, message, confirm_send)
