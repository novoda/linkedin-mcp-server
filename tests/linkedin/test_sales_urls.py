from urllib.parse import parse_qs, urlsplit

import pytest

from linkedin_mcp_server.core.exceptions import InvalidReferenceError, PageReadError
from linkedin_mcp_server.linkedin.sales_urls import sales_entity, sales_search


def test_resume_preserves_opaque_filters():
    query = "query=(filters%3AList((id%3A12%252C3)))&sessionId=a%2Bb"
    search = sales_search("lead", "/sales/search/people?page=4&" + query, None, None)
    assert search.page == 4
    assert (
        search.url(5)
        == "https://www.linkedin.com/sales/search/people?" + query + "&page=5"
    )
    search.verify(search.url(5), 5)
    with pytest.raises(PageReadError):
        search.verify(search.url(1), 5)
    with pytest.raises(PageReadError):
        search.verify(search.url(5).replace("12", "14"), 5)


def test_keywords_cannot_inject_filters():
    url = sales_search("account", None, "x),filters:List(&page=5", 2).url(2)
    assert urlsplit(url).path == "/sales/search/company"
    args = parse_qs(urlsplit(url).query)
    assert args["page"] == ["2"]
    assert ",filters:" not in args["query"][0]
    assert "%26page%3D5" in args["query"][0]


@pytest.mark.parametrize(
    "url",
    [
        "https://www.linkedin.com@evil.test/sales/lead/abc",
        "//evil.test/sales/lead/abc",
        "/sales/lead/abc%2F..%2Fadmin",
        "/sales/lead/abc%5Cabc",
        "/in/abc",
        "/sales/company/abc",
        "/sales/lead/",
        "/sales/lead/..",
    ],
)
def test_reject_foreign_or_ambiguous_recipient(url):
    with pytest.raises(InvalidReferenceError):
        sales_entity(url, "lead")


def test_identity_is_independent_of_tracking():
    assert sales_entity("/sales/lead/AC-w_1%2CNAME_SEARCH%2Cx?trk=foo", "lead") == (
        "https://www.linkedin.com/sales/lead/AC-w_1,NAME_SEARCH,x",
        "AC-w_1",
    )


@pytest.mark.parametrize(
    "url",
    [
        "/sales/search/company?query=abc",
        "/sales/search/people?query=x&page=0",
        "/sales/search/people?query=x&page=2&page=3",
        "/sales/search/people?query=",
        "https://evil.linkedin.com/sales/search/people?query=x",
    ],
)
def test_bad_search(url):
    with pytest.raises(InvalidReferenceError):
        sales_search("lead", url, None, None)
