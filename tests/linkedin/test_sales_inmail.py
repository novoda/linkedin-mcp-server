from unittest.mock import AsyncMock, MagicMock

import pytest

from linkedin_mcp_server.core.exceptions import InvalidReferenceError
from linkedin_mcp_server.linkedin.sales_inmail import SalesInMail, inmail_text


@pytest.mark.parametrize(
    "subject,body",
    [
        ("", "valid"),
        ("Title", " "),
        ("Line\nbreak", "body"),
        ("title", "one\x00two"),
        ("a" * 201, "b"),
        ("title", "b" * 1901),
        ("title", "😀" * 951),
    ],
)
def test_reject_invalid_inmail(subject, body):
    with pytest.raises(InvalidReferenceError):
        inmail_text(subject, body)


def test_normalize_approved_line_breaks():
    assert inmail_text(" Title ", "One\r\nTwo") == ("Title", "One\nTwo")


async def test_disconnect_after_submit_evaluation_is_never_retried():
    sales = MagicMock()
    sales.open = AsyncMock()
    sales.session.delay = AsyncMock()
    evaluate = sales.session.run_on_linkedin = AsyncMock(
        side_effect=[
            {"status": "opened"},
            {"status": "preview"},
            {"status": "filled"},
            TimeoutError(),
        ]
    )
    result = await SalesInMail(sales).send("/sales/lead/A", "Title", "Text", True)
    assert result["status"] == "outcome_unknown"
    assert not result["retry_safe"]
    assert [call.args[1]["step"] for call in evaluate.await_args_list] == [
        "open",
        "inspect",
        "fill",
        "submit",
    ]
