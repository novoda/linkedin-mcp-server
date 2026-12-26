import pytest
from linkedin_mcp_server.linkedin.sales_activity import classify_activity


@pytest.mark.parametrize(
    "headline,expected",
    [
        ("Ada changed jobs", "job_change"),
        ("Ada was promoted to director", "promotion"),
        ("Ada posted about buyer intent", "post"),
        ("Ada commented on a post about hiring", "comment"),
        ("Company news", "company_news"),
        ("Example is hiring", "hiring"),
        ("Headcount growth", "headcount_growth"),
        ("Buyer intent increased", "buyer_intent"),
        ("A new development", "unknown"),
    ],
)
def test_activity_headlines(headline, expected):
    assert classify_activity("en-GB", headline, None) == expected


def test_unrecognised_locale_uses_only_structural_signals():
    assert classify_activity("fr", "Ada posted", None) == "unknown"
    assert classify_activity("fr", "Ada posted", "comment") == "comment"
