#!/usr/bin/env python3
"""
Programmatic checks for hard-constraint rubric items.

v2 goal:
- remove easy-to-check metadata/structural items from the LLM judge path
- emit structured evidence for downstream hybrid/pairwise judging
"""

from __future__ import annotations

import re
from typing import Any


def _normalized_sheet_names(artifact: dict[str, Any]) -> list[str]:
    return artifact.get("metadata", {}).get("sheet_names_normalized", [])


def _raw_sheet_names(artifact: dict[str, Any]) -> list[str]:
    return artifact.get("metadata", {}).get("sheet_names", [])


def _first_sheet_name(artifact: dict[str, Any]) -> str | None:
    return artifact.get("metadata", {}).get("first_sheet_name")


def _header_map(artifact: dict[str, Any]) -> dict[str, list[str]]:
    return artifact.get("metadata", {}).get("headers", {})


def _column_letters(artifact: dict[str, Any]) -> dict[str, list[str]]:
    cols = artifact.get("metadata", {}).get("sheet_column_letters")
    if cols:
        return cols
    derived: dict[str, list[str]] = {}
    headers = _header_map(artifact)
    for sheet_name, sheet_headers in headers.items():
        letters = []
        for idx, _ in enumerate(sheet_headers, start=1):
            n = idx
            col = ""
            while n > 0:
                n, rem = divmod(n - 1, 26)
                col = chr(65 + rem) + col
            letters.append(col)
        derived[sheet_name] = letters
    return derived


def _formula_errors(artifact: dict[str, Any]) -> list[dict[str, Any]]:
    errors = artifact.get("metadata", {}).get("formula_errors")
    if errors:
        return errors
    merged = []
    per_sheet = artifact.get("metadata", {}).get("formula_error_cells", {})
    for sheet_name, items in per_sheet.items():
        for item in items:
            merged.append({"sheet": sheet_name, **item})
    return merged


def _basename(artifact: dict[str, Any]) -> str:
    return artifact.get("basename", "")


def _ext(artifact: dict[str, Any]) -> str:
    return artifact.get("ext", "")


def _page_count(artifact: dict[str, Any]) -> int | None:
    return artifact.get("metadata", {}).get("page_count")


def _slide_count(artifact: dict[str, Any]) -> int | None:
    return artifact.get("metadata", {}).get("slide_count")


def _artifact_count(files: list[dict[str, Any]]) -> int:
    return len(files)


def _check_single_docx(bundle: dict[str, Any]) -> dict[str, Any]:
    files = bundle.get("files", [])
    passed = len(files) == 1 and files[0].get("ext") == ".docx"
    return {
        "status": "PASS" if passed else "FAIL",
        "score_fraction": 1.0 if passed else 0.0,
        "evidence": {
            "file_count": _artifact_count(files),
            "extensions": [f.get("ext") for f in files],
        },
    }


def _check_xlsx_extension(bundle: dict[str, Any], allowed_exts: set[str]) -> dict[str, Any]:
    files = bundle.get("files", [])
    if len(files) != 1:
        return {
            "status": "FAIL",
            "score_fraction": 0.0,
            "evidence": {
                "file_count": _artifact_count(files),
                "extensions": [f.get("ext") for f in files],
            },
        }

    ext = files[0].get("ext")
    passed = ext in allowed_exts
    return {
        "status": "PASS" if passed else "FAIL",
        "score_fraction": 1.0 if passed else 0.0,
        "evidence": {
            "extension": ext,
            "allowed_extensions": sorted(allowed_exts),
        },
    }


def _check_basename_equals(artifact: dict[str, Any], expected: str) -> dict[str, Any]:
    basename = _basename(artifact).strip()
    passed = basename.lower() == expected.strip().lower()
    return {
        "status": "PASS" if passed else "FAIL",
        "score_fraction": 1.0 if passed else 0.0,
        "evidence": {
            "basename": basename,
            "expected": expected,
        },
    }


def _check_sheet_exists(artifact: dict[str, Any], expected: str) -> dict[str, Any]:
    normalized = _normalized_sheet_names(artifact)
    raw = _raw_sheet_names(artifact)
    expected_norm = expected.strip().lower()
    passed = expected_norm in normalized
    return {
        "status": "PASS" if passed else "FAIL",
        "score_fraction": 1.0 if passed else 0.0,
        "evidence": {
            "sheet_names": raw,
            "sheet_names_normalized": normalized,
            "expected": expected,
        },
    }


def _check_first_sheet_name(artifact: dict[str, Any], expected: str) -> dict[str, Any]:
    first = _first_sheet_name(artifact)
    passed = bool(first and first.strip().lower() == expected.strip().lower())
    return {
        "status": "PASS" if passed else "FAIL",
        "score_fraction": 1.0 if passed else 0.0,
        "evidence": {
            "first_sheet_name": first,
            "expected": expected,
        },
    }


def _check_column_exists(artifact: dict[str, Any], col_letter: str) -> dict[str, Any]:
    cols = _column_letters(artifact)
    found = any(col_letter.upper() in letters for letters in cols.values())
    return {
        "status": "PASS" if found else "FAIL",
        "score_fraction": 1.0 if found else 0.0,
        "evidence": {
            "column_letter": col_letter.upper(),
            "sheet_column_letters": cols,
        },
    }


def _check_no_formula_errors(artifact: dict[str, Any], col_letter: str | None = None) -> dict[str, Any]:
    errors = _formula_errors(artifact)
    if col_letter:
        errors = [e for e in errors if str(e.get("cell", "")).upper().startswith(col_letter.upper())]
    passed = len(errors) == 0
    return {
        "status": "PASS" if passed else "FAIL",
        "score_fraction": 1.0 if passed else 0.0,
        "evidence": {
            "column_filter": col_letter,
            "formula_errors": errors,
        },
    }


def _check_page_limit(artifact: dict[str, Any], max_pages: int) -> dict[str, Any]:
    page_count = _page_count(artifact)
    if page_count is None:
        return {
            "status": "INSUFFICIENT_EVIDENCE",
            "score_fraction": None,
            "evidence": {"page_count": None, "max_pages": max_pages},
        }
    passed = page_count <= max_pages
    return {
        "status": "PASS" if passed else "FAIL",
        "score_fraction": 1.0 if passed else 0.0,
        "evidence": {"page_count": page_count, "max_pages": max_pages},
    }


def _check_slide_limit(artifact: dict[str, Any], max_slides: int) -> dict[str, Any]:
    slide_count = _slide_count(artifact)
    if slide_count is None:
        return {
            "status": "INSUFFICIENT_EVIDENCE",
            "score_fraction": None,
            "evidence": {"slide_count": None, "max_slides": max_slides},
        }
    passed = slide_count <= max_slides
    return {
        "status": "PASS" if passed else "FAIL",
        "score_fraction": 1.0 if passed else 0.0,
        "evidence": {"slide_count": slide_count, "max_slides": max_slides},
    }


def evaluate_programmatic_criterion(
    bundle: dict[str, Any],
    criterion_text: str,
    submission_role: str,
) -> dict[str, Any] | None:
    """
    Return a structured result for rubric items that can be judged reliably
    with metadata / deterministic checks. Return None if not handled here.
    """
    text = criterion_text.strip()
    lowered = text.lower()
    submission_bundle = bundle.get(submission_role, {})
    files = submission_bundle.get("files", [])
    artifact = files[0] if files else {}

    if "single word document in .docx format" in lowered:
        return _check_single_docx(submission_bundle)

    if "excel workbook" in lowered and "accept .xlsx, .xls, or .xlsm" in lowered:
        return _check_xlsx_extension(submission_bundle, {".xlsx", ".xls", ".xlsm"})

    basename_match = re.search(r"basename is '([^']+)'", text, re.IGNORECASE)
    if basename_match and artifact:
        return _check_basename_equals(artifact, basename_match.group(1))

    sheet_match = re.search(r"worksheet named exactly '([^']+)'", text, re.IGNORECASE)
    if sheet_match and artifact:
        return _check_sheet_exists(artifact, sheet_match.group(1))

    first_sheet_match = re.search(r"first worksheet is named '([^']+)'", text, re.IGNORECASE)
    if first_sheet_match and artifact:
        return _check_first_sheet_name(artifact, first_sheet_match.group(1))

    col_exists_match = re.search(r"column ([A-Z]) exists", text, re.IGNORECASE)
    if col_exists_match and artifact:
        return _check_column_exists(artifact, col_exists_match.group(1))

    if "display excel errors" in lowered or "formula errors" in lowered:
        col_match = re.search(r"column ([A-Z])", text, re.IGNORECASE)
        return _check_no_formula_errors(artifact, col_match.group(1) if col_match else None)

    page_limit_match = re.search(r"(\d+) pages or fewer", lowered)
    if page_limit_match and artifact:
        return _check_page_limit(artifact, int(page_limit_match.group(1)))

    slide_limit_match = re.search(r"(\d+) slides? or fewer", lowered)
    if slide_limit_match and artifact:
        return _check_slide_limit(artifact, int(slide_limit_match.group(1)))

    return None
