"""Public Sales Navigator routes. Keep opaque search filter values byte-for-byte."""

from dataclasses import dataclass
import re
from typing import Literal
from urllib.parse import parse_qs, quote, unquote, unquote_plus, urlsplit

from linkedin_mcp_server.core.exceptions import InvalidReferenceError, PageReadError

SalesKind = Literal["lead", "account"]
SALES_ROOT = "https://www.linkedin.com/sales"
_SEARCH = {"lead": "people", "account": "company"}
_ENTITY = {"lead": "lead", "account": "company"}
_ID = re.compile(r"[A-Za-z0-9_-]+")
_PAGE = re.compile(r"[1-9][0-9]{0,4}")


def _parts(url: str):
    if url.startswith("/sales/"):
        url = "https://www.linkedin.com" + url
    try:
        parts = urlsplit(url)
    except ValueError:
        raise InvalidReferenceError("Invalid Sales Navigator URL.") from None
    if (
        parts.scheme != "https"
        or parts.netloc.lower() not in ("www.linkedin.com", "linkedin.com")
        or "\\" in url
        or any(ord(c) < 32 or ord(c) == 127 for c in url)
        or parts.fragment
    ):
        raise InvalidReferenceError("Expected an HTTPS LinkedIn Sales Navigator URL.")
    return parts


def sales_entity(url: str, kind: SalesKind) -> tuple[str, str]:
    """Return the canonical route and stable ID without tracking parameters."""
    path = unquote(_parts(url).path).removesuffix("/")
    prefix = f"/sales/{_ENTITY[kind]}/"
    values = path.removeprefix(prefix).split(",")
    if (
        not path.startswith(prefix)
        or not _ID.fullmatch(values[0])
        or any(v and not _ID.fullmatch(v) for v in values[1:])
    ):
        raise InvalidReferenceError(f"Expected a Sales Navigator {kind} URL.")
    return "https://www.linkedin.com" + path, values[0]


def activity_target(url: str) -> tuple[str, SalesKind, str]:
    kind: SalesKind = (
        "account" if _parts(url).path.startswith("/sales/company/") else "lead"
    )
    target, key = sales_entity(url, kind)
    return target, kind, key


@dataclass(frozen=True)
class SalesSearch:
    kind: SalesKind
    query: str
    page: int

    def url(self, page: int) -> str:
        return f"{SALES_ROOT}/search/{_SEARCH[self.kind]}?{self.query}&page={page}"

    def verify(self, landed: str, page: int) -> None:
        try:
            actual = sales_search(self.kind, landed, None, None)
        except InvalidReferenceError:
            raise PageReadError(
                "Sales search unavailable. Check your Sales Navigator seat and search URL."
            ) from None
        if actual.page != page:
            raise PageReadError("Sales Navigator did not open the requested page.")
        wanted = parse_qs(self.query)
        received = parse_qs(actual.query)
        for key in ("query", "savedSearchId", "keywords"):
            if key in wanted and received.get(key) != wanted[key]:
                raise PageReadError(
                    "Sales Navigator changed the requested search filters."
                )


def sales_search(
    kind: SalesKind, search_url: str | None, keywords: str | None, page: int | None
) -> SalesSearch:
    if (search_url is None) == (keywords is None):
        raise InvalidReferenceError("Provide exactly one of search_url or keywords.")
    if page is not None and not 1 <= page <= 99999:
        raise InvalidReferenceError("Invalid page number.")
    if keywords is not None:
        if not keywords.strip() or any(ord(c) < 32 for c in keywords):
            raise InvalidReferenceError(
                "Enter non-empty search keywords without control characters."
            )
        # Encode reserved characters inside the keyword before encoding the outer query.
        term = quote(keywords.strip(), safe="")
        query = quote(f"(keywords:{term},spellCorrectionEnabled:true)", safe="()")
        return SalesSearch(kind, "query=" + query, page or 1)
    assert search_url is not None
    parts = _parts(search_url)
    if parts.path.removesuffix("/") != f"/sales/search/{_SEARCH[kind]}":
        raise InvalidReferenceError(f"Expected a Sales Navigator {kind} search URL.")
    args = parse_qs(parts.query, keep_blank_values=True)
    if (
        not any(
            args.get(key, [""])[0].strip()
            for key in ("query", "savedSearchId", "keywords")
        )
        or any(
            len(args.get(key, [])) > 1
            for key in ("query", "savedSearchId", "keywords", "page")
        )
        or not _PAGE.fullmatch(args.get("page", ["1"])[0])
    ):
        raise InvalidReferenceError(
            "Expected a filtered Sales Navigator search with a valid page."
        )
    query = "&".join(
        pair
        for pair in parts.query.split("&")
        if pair and unquote_plus(pair.partition("=")[0]) != "page"
    )
    return SalesSearch(kind, query, page or int(args.get("page", ["1"])[0]))
