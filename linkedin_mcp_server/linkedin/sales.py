"""Sales Navigator reads from the visible document, including virtual lists."""

from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

from linkedin_mcp_server.core.auth import raise_if_auth_route
from linkedin_mcp_server.core.exceptions import (
    InvalidReferenceError,
    NetworkError,
    OffLinkedInLandingError,
    PageReadError,
    RateLimitError,
)
from linkedin_mcp_server.core.throttle import throttle_evidence
from linkedin_mcp_server.linkedin.contracts import list_incomplete_section_error
from linkedin_mcp_server.linkedin.navigation import PageNavigator
from linkedin_mcp_server.linkedin.sales_activity import ActivityType, classify_activity
from linkedin_mcp_server.linkedin.sales_urls import (
    SALES_ROOT,
    SalesKind,
    SalesSearch,
    activity_target,
    sales_entity,
)
from linkedin_mcp_server.linkedin.session import NAV_DELAY, PageSession

# Read a viewport before advancing it. Lazy lists may recycle the very same
# elements for different leads on the next frame.
_CARDS = r"""({mode, page, advance}) => {
    const main = document.querySelector('main, [role="main"]') || document.body;
    const visible = e => !e.closest('[hidden],[aria-hidden="true"],aside,nav,[role="dialog"]')
        && e.getClientRects().length > 0;
    const scope = mode === 'alerts' ? '/sales/' : mode === 'lead' ? '/sales/lead/' : '/sales/company/';
    const cards = new Map();
    const lang = document.documentElement.lang.toLowerCase();
    const activity = mode === 'activity';
    const feed = (mode === 'alerts' || activity) ? main.querySelector('[role="feed"]') : null;
    const itemSelector = 'article,[role="article"],[data-alert-id],li,[role="listitem"]';
    if (activity) {
        const headings = new Map(['en','en-us','en-gb','en-ca','en-au','en-in'].map(locale =>
            [locale,/^(?:(?:recent|lead|account|linkedin|recent linkedin) )?(?:activity|activities|alerts|posts|updates)$/i])).get(lang);
        const regions = Array.from(main.querySelectorAll('section,[role="region"]')).filter(region => {
            const h = region.querySelector('h2,h3,[role="heading"]');
            return visible(region) && h && headings?.test(h.innerText.trim()) &&
                h.closest('section,[role="region"]') === region;
        });
        if (!regions.length && feed && visible(feed)) regions.push(feed);
        for (const region of regions) {
            for (const row of region.querySelectorAll(itemSelector)) {
                if (!visible(row) || region.contains(row.parentElement?.closest(itemSelector))) continue;
                const links=Array.from(row.querySelectorAll('a[href]')).filter(visible)
                    .map(a=>({href:a.href,text:a.innerText.trim()}));
                cards.set(row,links);
            }
        }
    } else {
        for (const a of (feed || main).querySelectorAll('a[href]')) {
            if (!visible(a) || !a.pathname.startsWith(scope)) continue;
            if (!/^\/sales\/(lead|company)\//.test(a.pathname)) continue;
            const row = a.closest('[data-alert-id],article,[role="article"]') ||
                a.closest('li,[role="listitem"]');
            if (!row || !main.contains(row)) continue;
            if (!cards.has(row)) cards.set(row, []);
            cards.get(row).push({href:a.href, text:a.innerText.trim()});
        }
    }
    const rows = [];
    for (const [row, links] of cards) {
        const text = row.innerText.trim();
        const time = row.querySelector('time[datetime]')?.getAttribute('datetime');
        const timestamp = time && Number.isFinite(Date.parse(time)) ? Date.parse(time) : null;
        const heading = row.querySelector('h2,h3,h4,[role="heading"]')?.innerText || text;
        if (text) rows.push({text,links,id:row.getAttribute('data-alert-id'),timestamp,
            heading, signal:row.getAttribute('data-alert-type') || row.getAttribute('data-activity-type')});
    }
    let more = null;
    const current = Array.from(main.querySelectorAll('[aria-current="page"], [aria-current="true"], button[aria-pressed="true"]'))
        .find(e => /^\d+$/.test(e.innerText.trim()));
    const pager = current?.closest('nav,[role="navigation"],ul,ol') || current?.parentElement;
    const currentPage = Number(current?.innerText.trim()) || null;
    const numbers = Array.from(pager?.querySelectorAll('a,button') || [])
        .filter(e => !e.disabled && !e.hasAttribute('aria-disabled'))
        .map(e => Number(e.innerText.trim())).filter(n=>Number.isInteger(n) && n>0);
    const next = main.querySelector('[rel="next"]');
    if (next) more = !(next.disabled || next.hasAttribute('aria-disabled'));
    else if (numbers.includes(page+1) || Array.from(main.querySelectorAll('a[href]')).some(a =>
        a.pathname === location.pathname && new URL(a.href).searchParams.get('page') === String(page+1))) more = true;
    else if (currentPage === page && pager && numbers.length && Math.max(...numbers) <= page
            && !pager.innerText.includes('…') && !pager.innerText.includes('...')) more = false;
    let box = cards.keys().next().value?.parentElement;
    while (box && box !== document.body && !(box.scrollHeight > box.clientHeight + 2 &&
           /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
    if (!box || box === document.body) box = document.scrollingElement;
    const end = !box || box.scrollTop + box.clientHeight >= box.scrollHeight - 2;
    if (advance && rows.length && !end)
        box.scrollTop += Math.max(1, Math.floor(box.clientHeight * 0.8));
    const noResults = new Map(['en','en-us','en-gb','en-ca','en-au','en-in'].map(lang =>
        [lang,/^(?:no (?:search )?results(?: found)?|0 results)[.!]?$/i])).get(document.documentElement.lang.toLowerCase());
    const empty = !rows.length && !!noResults && Array.from(main.querySelectorAll('h1,h2,[role="status"]'))
        .some(e => visible(e) && noResults.test(e.innerText.trim()));
    return {url:location.href,lang,rows,more,currentPage,end,empty,busy:!!main.querySelector('[aria-busy="true"],[role="progressbar"]')};
}"""

_LEAD = """() => {
    const main = document.querySelector('main,[role="main"]');
    return {url: location.href, text: main?.innerText.trim(),
        ready: !!main?.querySelector('h1,[data-anonymize="person-name"]')};
}"""


def _check_throttle() -> None:
    if reason := throttle_evidence():
        raise RateLimitError(reason)


def _references(links: list[dict[str, str]]) -> list[dict[str, str]]:
    refs: dict[tuple[str, str], dict[str, str]] = {}
    for link in links:
        kind: SalesKind = "lead" if "/sales/lead/" in link["href"] else "account"
        try:
            url, key = sales_entity(link["href"], kind)
        except InvalidReferenceError:
            continue
        ref = refs.setdefault(
            (kind, key),
            {"kind": "sales_" + kind, "value": key, "url": urlsplit(url).path},
        )
        if link["text"] and "text" not in ref:
            ref["text"] = link["text"]
    return list(refs.values())


@dataclass(frozen=True)
class _Card:
    text: str
    refs: list[dict[str, str]]
    timestamp: int | None
    category: ActivityType = "unknown"


def _pack(url: str, section: str, cards: list[_Card]) -> dict[str, Any]:
    return {
        "url": url,
        "sections": {section: "\n\n".join(card.text for card in cards)},
        "references": {
            section: [
                {**ref, "context": card.text} for card in cards for ref in card.refs
            ]
        },
    }


class SalesNavigator:
    def __init__(self, session: PageSession):
        self.session = session
        self.navigator = PageNavigator(session)

    async def open(self, url: str, deadline: float | None = None) -> None:
        _check_throttle()
        await self.navigator._navigate_to_page(url, deadline=deadline)
        _check_throttle()
        raise_if_auth_route(self.session.page.url)

    async def _collect(
        self,
        *,
        search: SalesSearch | None,
        page: int,
        deadline: float,
        scope: str = "all",
        limit: int = 100,
        latest: bool = False,
        entity: tuple[SalesKind, str] | None = None,
        activity_type: ActivityType | None = None,
    ) -> tuple[dict[str, _Card], bool | None, bool]:
        cards: dict[str, _Card] = {}
        mode = search.kind if search else ("activity" if entity else "alerts")
        more = None
        stable = 0
        for step in range(32):
            if self.session.monotonic() >= deadline:
                break
            _check_throttle()
            snap = await self.session.run_on_linkedin(
                _CARDS, {"mode": mode, "page": page, "advance": step < 31}
            )
            raise_if_auth_route(snap["url"])
            if search:
                search.verify(snap["url"], page)
                if snap["currentPage"] not in (None, page):
                    raise PageReadError(
                        "The Sales Navigator pager shows a different page."
                    )
            elif entity:
                try:
                    _, kind, identifier = activity_target(snap["url"])
                except InvalidReferenceError:
                    raise PageReadError(
                        "Sales Navigator activity unavailable."
                    ) from None
                if (kind, identifier) != entity:
                    raise PageReadError(
                        "Sales Navigator opened a different activity target."
                    )
            elif snap["url"].partition("?")[0].rstrip("/") != SALES_ROOT + "/home":
                raise PageReadError(
                    "Sales Navigator home unavailable. Check your subscription."
                )
            previous = len(cards)
            for row in snap["rows"]:
                refs = _references(row["links"])
                if not refs and not entity:
                    continue
                category: ActivityType = "unknown"
                if search:
                    if len(refs) != 1 or refs[0]["kind"] != "sales_" + search.kind:
                        continue
                    key = refs[0]["value"]
                else:
                    if scope != "all" and not any(
                        r["kind"] == "sales_" + scope for r in refs
                    ):
                        continue
                    category = classify_activity(
                        snap["lang"], row["heading"], row["signal"]
                    )
                    if activity_type is not None and category != activity_type:
                        continue
                    key = row["id"] or repr(
                        (row["text"], row.get("timestamp"), [r["url"] for r in refs])
                    )
                cards[key] = _Card(row["text"], refs, row.get("timestamp"), category)
                if not search and not latest and len(cards) >= limit:
                    return cards, None, True
            if not search and latest and len(cards) >= limit:
                return cards, None, True
            if snap.get("empty") and not cards and not snap["busy"] and search:
                stable += 1
                if stable >= 3:
                    return cards, False, True
                await self.session.delay(0.35)
                continue
            if snap["more"] is not None:
                more = snap["more"]
            if (
                snap["end"]
                and snap["rows"]
                and not snap["busy"]
                and len(cards) == previous
            ):
                stable += 1
                if stable >= 2:
                    return cards, more, True
            else:
                stable = 0
            await self.session.delay(0.35)
        return cards, more, False

    async def search(
        self, query: SalesSearch, max_pages: int, timeout: float
    ) -> dict[str, Any]:
        deadline = self.session.monotonic() + min(timeout * 0.8, 120.0)
        start = query.page
        seen: dict[str, _Card] = {}
        fetched = 0
        next_page = None
        error = None
        reason = "max_pages"
        for number in range(start, start + max_pages):
            if fetched:
                if self.session.monotonic() + NAV_DELAY + 1 >= deadline:
                    reason = "time_budget"
                    break
                await self.session.delay(NAV_DELAY)
            try:
                await self.open(query.url(number), deadline)
                rows, more, complete = await self._collect(
                    search=query, page=number, deadline=deadline
                )
                if not rows and not complete:
                    raise PageReadError(
                        "No identifiable Sales Navigator results. The search may be empty or the layout unsupported."
                    )
            except OffLinkedInLandingError:
                raise
            except (PageReadError, NetworkError, RateLimitError) as exc:
                if not seen:
                    raise
                reason = "error"
                error = list_incomplete_section_error(str(exc))
                next_page = None
                break
            fetched += 1
            new = rows.keys() - seen.keys()
            seen.update((key, row) for key, row in rows.items() if key in new)
            next_page = None
            if not complete:
                reason = "incomplete"
                error = list_incomplete_section_error("The result list did not settle.")
                next_page = number
                break
            if not new:
                reason = "no_new_ids" if rows else "complete"
                break
            if more is not True or number == 99999:
                reason = "complete" if more is False else "pagination_unknown"
                break
            next_page = number + 1
        result = _pack(query.url(start), "search_results", list(seen.values()))
        result["pagination"] = {
            "page": start,
            "pages_fetched": fetched,
            "next_page": next_page,
            "reason": reason,
        }
        if error:
            result["section_errors"] = {"search_results": error}
        return result

    async def alerts(
        self,
        scope: Literal["all", "lead", "account"],
        limit: int,
        latest: bool = True,
        activity_type: ActivityType | None = None,
    ) -> dict[str, Any]:
        return await self._activity_result(
            SALES_ROOT + "/home", "alerts", scope, limit, latest, activity_type
        )

    async def activity(
        self,
        entity_url: str,
        limit: int,
        latest: bool = True,
        activity_type: ActivityType | None = None,
    ) -> dict[str, Any]:
        url, kind, key = activity_target(entity_url)
        return await self._activity_result(
            url, "activity", "all", limit, latest, activity_type, (kind, key)
        )

    async def _activity_result(
        self,
        url: str,
        section: str,
        scope: str,
        limit: int,
        latest: bool,
        activity_type: ActivityType | None,
        entity: tuple[SalesKind, str] | None = None,
    ) -> dict[str, Any]:
        await self.open(url)
        cards, _, complete = await self._collect(
            search=None,
            page=1,
            deadline=self.session.monotonic() + 14,
            scope=scope,
            limit=limit,
            latest=latest,
            entity=entity,
            activity_type=activity_type,
        )
        if not cards and not complete:
            raise PageReadError("Could not identify the Sales Navigator activity list.")
        ordered = list(cards.values())
        chronological = (
            latest
            and bool(ordered)
            and all(card.timestamp is not None for card in ordered)
        )
        if chronological:
            ordered.sort(key=lambda card: card.timestamp or 0, reverse=True)
        result = _pack(url, section, ordered[:limit])
        result["activities"] = [
            {
                "type": card.category,
                "text": card.text,
                "timestamp_ms": card.timestamp,
                "references": card.refs,
            }
            for card in ordered[:limit]
        ]
        result["order"] = "newest_loaded" if chronological else "displayed"
        if not complete:
            result["section_errors"] = {
                section: list_incomplete_section_error(
                    "The activity list did not settle."
                )
            }
        return result

    async def lead(self, url: str) -> dict[str, Any]:
        target, key = sales_entity(url, "lead")
        await self.open(target)
        for _ in range(20):
            _check_throttle()
            state = await self.session.run_on_linkedin(_LEAD)
            raise_if_auth_route(state["url"])
            try:
                _, actual = sales_entity(state["url"], "lead")
            except InvalidReferenceError:
                raise PageReadError("Sales Navigator lead unavailable.") from None
            if key != actual:
                raise PageReadError("Sales Navigator opened a different lead.")
            if state["ready"] and state["text"]:
                return {"url": target, "sections": {"lead": state["text"]}}
            await self.session.delay(0.3)
        raise PageReadError("Sales Navigator lead details did not load.")
