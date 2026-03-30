#!/usr/bin/env python3
"""
Artifact parsing helpers for GDPval local evaluation v2.

This module extracts:
- lightweight structural metadata
- text content when possible
- basic renderability / file type information

The goal is not perfect reconstruction. It is to give downstream judges
reliable, structured evidence so they do not have to infer metadata from
rendered screenshots alone.
"""

from __future__ import annotations

import csv
import json
import math
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Any


TEXT_EXTS = {".txt", ".md", ".json", ".py", ".html", ".xml", ".log", ".tsv", ".csv"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tiff"}
SPREADSHEET_EXTS = {".xlsx", ".xls", ".xlsm", ".csv"}
DOC_EXTS = {".docx", ".doc"}
PRESENTATION_EXTS = {".pptx", ".ppt"}
PDF_EXTS = {".pdf"}


def _safe_text_read(path: Path, limit_chars: int = 20000) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")[:limit_chars]
    except Exception:
        return ""


def _normalize_name(value: str) -> str:
    return value.strip().lower()


def _cell_value_to_str(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        if math.isfinite(value) and value.is_integer():
            return str(int(value))
    return str(value)


@dataclass
class ParsedArtifact:
    file_name: str
    basename: str
    ext: str
    artifact_type: str
    size_bytes: int
    metadata: dict[str, Any]
    text_extract: str
    parser_notes: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def detect_artifact_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in SPREADSHEET_EXTS:
        return "spreadsheet"
    if ext in DOC_EXTS:
        return "document"
    if ext in PRESENTATION_EXTS:
        return "presentation"
    if ext in PDF_EXTS:
        return "pdf"
    if ext in IMAGE_EXTS:
        return "image"
    if ext in TEXT_EXTS:
        return "text"
    return "binary"


def parse_csv(path: Path) -> ParsedArtifact:
    headers: list[str] = []
    sample_rows: list[list[str]] = []
    parser_notes: list[str] = []
    try:
        with path.open("r", encoding="utf-8", errors="replace", newline="") as f:
            reader = csv.reader(f)
            for idx, row in enumerate(reader):
                if idx == 0:
                    headers = [_cell_value_to_str(c) for c in row]
                if idx < 20:
                    sample_rows.append([_cell_value_to_str(c) for c in row])
                else:
                    break
    except Exception as exc:
        parser_notes.append(f"csv_parse_failed: {exc}")

    text_extract = _safe_text_read(path)
    return ParsedArtifact(
        file_name=path.name,
        basename=path.stem,
        ext=path.suffix.lower(),
        artifact_type="spreadsheet",
        size_bytes=path.stat().st_size,
        metadata={
            "sheet_count": 1,
            "sheet_names": ["Sheet1"],
            "sheet_names_normalized": ["sheet1"],
            "first_sheet_name": "Sheet1",
            "headers": {"Sheet1": headers},
            "sample_rows": {"Sheet1": sample_rows},
        },
        text_extract=text_extract,
        parser_notes=parser_notes,
    )


def parse_spreadsheet(path: Path) -> ParsedArtifact:
    if path.suffix.lower() == ".csv":
        return parse_csv(path)

    parser_notes: list[str] = []
    metadata: dict[str, Any] = {
        "sheet_count": 0,
        "sheet_names": [],
        "sheet_names_normalized": [],
        "first_sheet_name": None,
        "headers": {},
        "sample_rows": {},
        "dimensions": {},
        "formula_cells": {},
        "formula_error_cells": {},
        "merged_ranges": {},
    }
    text_parts: list[str] = []

    try:
        import openpyxl

        wb_data = openpyxl.load_workbook(path, read_only=True, data_only=True)
        wb_formula = openpyxl.load_workbook(path, read_only=False, data_only=False)

        sheet_names = list(wb_data.sheetnames)
        metadata["sheet_count"] = len(sheet_names)
        metadata["sheet_names"] = sheet_names
        metadata["sheet_names_normalized"] = [_normalize_name(x) for x in sheet_names]
        metadata["first_sheet_name"] = sheet_names[0] if sheet_names else None

        for sheet_name in sheet_names:
            ws_data = wb_data[sheet_name]
            ws_formula = wb_formula[sheet_name]

            headers: list[str] = []
            sample_rows: list[list[str]] = []
            formula_cells: list[str] = []
            formula_error_cells: list[dict[str, str]] = []

            try:
                max_row = ws_formula.max_row or 0
                max_col = ws_formula.max_column or 0
            except Exception:
                max_row = 0
                max_col = 0
            metadata["dimensions"][sheet_name] = {"rows": max_row, "cols": max_col}

            for row_idx, row in enumerate(ws_data.iter_rows(values_only=True), start=1):
                row_values = [_cell_value_to_str(c) for c in row]
                if row_idx == 1:
                    headers = row_values
                if row_idx <= 20:
                    sample_rows.append(row_values)
                if row_idx > 200:
                    break

            # Formula / error inspection from non-data_only workbook.
            for row in ws_formula.iter_rows():
                for cell in row:
                    if cell.value is None:
                        continue
                    if isinstance(cell.value, str) and cell.value.startswith("="):
                        formula_cells.append(cell.coordinate)
                    if isinstance(cell.value, str) and cell.value.startswith("#"):
                        formula_error_cells.append({
                            "cell": cell.coordinate,
                            "value": cell.value,
                        })
                if len(formula_cells) > 500:
                    break

            merged_ranges = []
            try:
                merged_ranges = [str(rng) for rng in ws_formula.merged_cells.ranges]
            except Exception:
                pass

            metadata["headers"][sheet_name] = headers
            metadata["sample_rows"][sheet_name] = sample_rows
            metadata["formula_cells"][sheet_name] = formula_cells[:500]
            metadata["formula_error_cells"][sheet_name] = formula_error_cells[:200]
            metadata["merged_ranges"][sheet_name] = merged_ranges[:200]

            if sample_rows:
                text_parts.append(f"=== Sheet: {sheet_name} ===")
                text_parts.extend("\t".join(r) for r in sample_rows)
    except Exception as exc:
        parser_notes.append(f"spreadsheet_parse_failed: {exc}")

    return ParsedArtifact(
        file_name=path.name,
        basename=path.stem,
        ext=path.suffix.lower(),
        artifact_type="spreadsheet",
        size_bytes=path.stat().st_size,
        metadata=metadata,
        text_extract="\n".join(text_parts)[:50000],
        parser_notes=parser_notes,
    )


def parse_docx(path: Path) -> ParsedArtifact:
    parser_notes: list[str] = []
    text_extract = ""
    metadata: dict[str, Any] = {
        "paragraph_count": 0,
        "table_count": 0,
        "heading_like_paragraphs": [],
    }
    try:
        from docx import Document

        doc = Document(path)
        paragraphs = [p.text.strip() for p in doc.paragraphs if p.text and p.text.strip()]
        metadata["paragraph_count"] = len(doc.paragraphs)
        metadata["table_count"] = len(doc.tables)
        metadata["heading_like_paragraphs"] = paragraphs[:20]
        text_extract = "\n".join(paragraphs)[:50000]
    except Exception as exc:
        parser_notes.append(f"docx_parse_failed: {exc}")

    return ParsedArtifact(
        file_name=path.name,
        basename=path.stem,
        ext=path.suffix.lower(),
        artifact_type="document",
        size_bytes=path.stat().st_size,
        metadata=metadata,
        text_extract=text_extract,
        parser_notes=parser_notes,
    )


def parse_pptx(path: Path) -> ParsedArtifact:
    parser_notes: list[str] = []
    metadata: dict[str, Any] = {
        "slide_count": 0,
        "slide_titles": [],
        "slide_text_samples": [],
    }
    text_extract = ""
    try:
        from pptx import Presentation

        prs = Presentation(path)
        metadata["slide_count"] = len(prs.slides)
        text_parts: list[str] = []
        slide_titles: list[str] = []
        slide_samples: list[dict[str, Any]] = []
        for idx, slide in enumerate(prs.slides, start=1):
            texts = []
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text:
                    texts.append(shape.text.strip())
            title = texts[0] if texts else ""
            slide_titles.append(title)
            slide_samples.append({"slide": idx, "texts": texts[:10]})
            text_parts.append(f"=== Slide {idx} ===")
            text_parts.extend(texts[:20])

        metadata["slide_titles"] = slide_titles[:200]
        metadata["slide_text_samples"] = slide_samples[:50]
        text_extract = "\n".join(text_parts)[:50000]
    except Exception as exc:
        parser_notes.append(f"pptx_parse_failed: {exc}")

    return ParsedArtifact(
        file_name=path.name,
        basename=path.stem,
        ext=path.suffix.lower(),
        artifact_type="presentation",
        size_bytes=path.stat().st_size,
        metadata=metadata,
        text_extract=text_extract,
        parser_notes=parser_notes,
    )


def parse_pdf(path: Path) -> ParsedArtifact:
    parser_notes: list[str] = []
    metadata: dict[str, Any] = {"page_count": None}
    text_extract = ""
    try:
        import fitz

        doc = fitz.open(path)
        metadata["page_count"] = doc.page_count
        text_parts = []
        for i, page in enumerate(doc, start=1):
            if i > 20:
                break
            text_parts.append(f"=== Page {i} ===")
            text_parts.append(page.get_text())
        text_extract = "\n".join(text_parts)[:50000]
    except Exception as exc:
        parser_notes.append(f"pymupdf_parse_failed: {exc}")
        try:
            result = subprocess.run(
                ["pdftotext", str(path), "-"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if result.returncode == 0:
                text_extract = result.stdout[:50000]
            else:
                parser_notes.append("pdftotext_nonzero_exit")
        except Exception as sub_exc:
            parser_notes.append(f"pdftotext_failed: {sub_exc}")

    return ParsedArtifact(
        file_name=path.name,
        basename=path.stem,
        ext=path.suffix.lower(),
        artifact_type="pdf",
        size_bytes=path.stat().st_size,
        metadata=metadata,
        text_extract=text_extract,
        parser_notes=parser_notes,
    )


def parse_text_file(path: Path) -> ParsedArtifact:
    text_extract = _safe_text_read(path)
    metadata: dict[str, Any] = {}
    if path.suffix.lower() == ".json":
        try:
            parsed = json.loads(text_extract)
            metadata["json_top_level_type"] = type(parsed).__name__
        except Exception:
            metadata["json_top_level_type"] = None

    return ParsedArtifact(
        file_name=path.name,
        basename=path.stem,
        ext=path.suffix.lower(),
        artifact_type="text",
        size_bytes=path.stat().st_size,
        metadata=metadata,
        text_extract=text_extract,
        parser_notes=[],
    )


def parse_image(path: Path) -> ParsedArtifact:
    metadata: dict[str, Any] = {}
    parser_notes: list[str] = []
    try:
        from PIL import Image

        with Image.open(path) as img:
            metadata = {
                "width": img.width,
                "height": img.height,
                "mode": img.mode,
                "format": img.format,
            }
    except Exception as exc:
        parser_notes.append(f"image_parse_failed: {exc}")

    return ParsedArtifact(
        file_name=path.name,
        basename=path.stem,
        ext=path.suffix.lower(),
        artifact_type="image",
        size_bytes=path.stat().st_size,
        metadata=metadata,
        text_extract="",
        parser_notes=parser_notes,
    )


def parse_binary(path: Path) -> ParsedArtifact:
    return ParsedArtifact(
        file_name=path.name,
        basename=path.stem,
        ext=path.suffix.lower(),
        artifact_type=detect_artifact_type(path),
        size_bytes=path.stat().st_size,
        metadata={},
        text_extract="",
        parser_notes=["binary_unparsed"],
    )


def parse_artifact(path: str | Path) -> ParsedArtifact:
    path = Path(path)
    artifact_type = detect_artifact_type(path)
    if artifact_type == "spreadsheet":
        return parse_spreadsheet(path)
    if artifact_type == "document":
        return parse_docx(path)
    if artifact_type == "presentation":
        return parse_pptx(path)
    if artifact_type == "pdf":
        return parse_pdf(path)
    if artifact_type == "text":
        return parse_text_file(path)
    if artifact_type == "image":
        return parse_image(path)
    return parse_binary(path)


def parse_path(path: str | Path) -> dict[str, Any]:
    """Compatibility helper returning a parsed artifact as a plain dict."""
    return parse_artifact(path).to_dict()


def parse_directory(directory: str | Path) -> dict[str, Any]:
    directory = Path(directory)
    files = []
    if not directory.exists():
        return {"exists": False, "files": []}

    for file_path in sorted(p for p in directory.rglob("*") if p.is_file()):
        parsed = parse_artifact(file_path)
        item = parsed.to_dict()
        item["relative_path"] = str(file_path.relative_to(directory))
        files.append(item)

    return {"exists": True, "files": files}
