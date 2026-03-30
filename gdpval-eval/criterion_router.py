#!/usr/bin/env python3
"""
Route rubric criteria to the most reliable evaluation mode.

This is intentionally heuristic-based. The goal is to avoid asking an LLM
to infer hard structural facts from rendered images when we can verify them
programmatically.
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Literal

CriterionRoute = Literal["programmatic", "hybrid", "textual", "visual"]


class RouteType(str, Enum):
    PROGRAMMATIC = "programmatic"
    HYBRID = "hybrid"
    TEXTUAL = "textual"
    VISUAL = "visual"


PROGRAMMATIC_PATTERNS = [
    r"\bbasename\b",
    r"\bfile\b.*\bformat\b",
    r"\b\.xlsx\b|\b\.xls\b|\b\.xlsm\b|\b\.docx\b|\b\.pptx\b|\b\.pdf\b",
    r"\bworksheet named\b",
    r"\bfirst worksheet\b",
    r"\bcolumn [A-Z]\b",
    r"\bno cells?\b.*\bexcel errors?\b",
    r"\bpage[s]?\b.*\bor fewer\b",
    r"\bslide[s]?\b.*\bor fewer\b",
    r"\bexactly\b.*\bnamed\b",
]

HYBRID_PATTERNS = [
    r"\bcontains at least one\b",
    r"\bfor each distinct\b",
    r"\bequals\b",
    r"\bsum of 1s\b",
    r"\btotal\b",
    r"\bcoverage\b",
    r"\bcorrespond\b",
    r"\bexactly match\b",
    r"\bvariance\b",
    r"\bformula\b",
    r"\bthreshold\b",
    r"\bif any rows\b",
]

VISUAL_PATTERNS = [
    r"\bformatting\b",
    r"\bstyle\b",
    r"\bprofessional\b",
    r"\beasily identifiable\b",
    r"\bclear\b",
    r"\breadable\b",
    r"\bwell[- ]organized\b",
    r"\blayout\b",
    r"\baesthetic\b",
]

TEXTUAL_PATTERNS = [
    r"\bincludes\b.*\bsection\b",
    r"\blabeled subsection\b",
    r"\bdescribes\b",
    r"\bmentions\b",
    r"\baddresses\b",
    r"\backnowledges\b",
    r"\boutlines\b",
    r"\bidentifies\b",
]


def _matches_any(patterns: list[str], text: str) -> bool:
    return any(re.search(pattern, text, flags=re.IGNORECASE) for pattern in patterns)


def route_criterion(criterion: str) -> CriterionRoute:
    """
    Choose an evaluation route for a rubric criterion.

    Priority:
    1. programmatic for hard structural / metadata checks
    2. hybrid for value / coverage / comparison checks
    3. visual for presentation/formatting checks
    4. textual for semantic section/content checks
    """
    normalized = criterion.strip()

    if _matches_any(PROGRAMMATIC_PATTERNS, normalized):
        return "programmatic"
    if _matches_any(HYBRID_PATTERNS, normalized):
        return "hybrid"
    if _matches_any(VISUAL_PATTERNS, normalized):
        return "visual"
    if _matches_any(TEXTUAL_PATTERNS, normalized):
        return "textual"
    return "hybrid"


def route_rubric_items(rubric_items: list[dict]) -> list[dict]:
    """Annotate rubric items with route information."""
    routed = []
    for item in rubric_items:
        new_item = dict(item)
        new_item["route"] = route_criterion(item.get("criterion", ""))
        routed.append(new_item)
    return routed
