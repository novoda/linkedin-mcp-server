"""Classify the event heading, leaving unfamiliar wording and locales unknown."""

import re
from typing import Literal, cast, get_args

ActivityType = Literal[
    "job_change",
    "promotion",
    "post",
    "comment",
    "company_news",
    "hiring",
    "headcount_growth",
    "buyer_intent",
    "unknown",
]

_ENGLISH: dict[ActivityType, str] = {
    "comment": r"commented on|left a comment|new comment",
    "post": r"posted|published a post|shared (?:a |an )?(?:new )?(?:post|update|article)|new post",
    "promotion": r"was promoted|has been promoted|promoted to|promotion",
    "job_change": r"changed jobs?|job change|started (?:a )?new (?:role|position|job)|joined as",
    "company_news": r"company news|in the news|mentioned in the news",
    "headcount_growth": r"headcount (?:growth|grew|increased)|grew (?:its |their )?headcount",
    "hiring": r"is hiring|are hiring|hiring (?:activity|alert)|new job openings?",
    "buyer_intent": r"buyer intent|buying intent",
}
_PATTERNS = {
    lang: _ENGLISH for lang in ("en", "en-us", "en-gb", "en-ca", "en-au", "en-in")
}


def classify_activity(lang: str, heading: str, signal: str | None) -> ActivityType:
    if signal in get_args(ActivityType):
        return cast(ActivityType, signal)
    rules = _PATTERNS.get(lang.lower(), {})
    for line in heading.splitlines()[:2]:
        matches = [
            (m.start(), kind)
            for kind, pattern in rules.items()
            if (m := re.search(r"\b(?:" + pattern + r")\b", line, re.IGNORECASE))
        ]
        if matches:
            return min(matches)[1]
    return "unknown"
