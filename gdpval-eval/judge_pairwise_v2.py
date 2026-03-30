#!/usr/bin/env python3
"""
GDPval pairwise judging v2.

Uses v2 rubric summaries and programmatic failures to guide a more accurate
pairwise comparison, reducing over-weighting of superficial polish.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
from typing import Any

from prepare_task_bundle import build_task_bundle

_spec = importlib.util.spec_from_file_location(
    "grade_pairwise", Path(__file__).parent / "grade_pairwise.py"
)
_gp = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(_gp)

ichat_call = _gp.ichat_call
collect_files_images = _gp.collect_files_images
build_image_content_block = _gp.build_image_content_block

BASE_DIR = Path(__file__).parent
TASKS_DIR = BASE_DIR / "tasks"
OUTPUT_DIR = BASE_DIR / "output"


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _summarize_failures(rubric_result: dict[str, Any], side: str) -> list[str]:
    details = rubric_result.get(f"{side}_details", [])
    failures = []
    for item in details:
        if item.get("source") == "programmatic" and item.get("status") == "FAIL":
            failures.append(item.get("criterion", ""))
    return failures


def _select_visuals(bundle: dict[str, Any], side: str) -> list[str]:
    files = bundle.get(side, {}).get("artifacts", [])
    images = []
    for file_info in files[:2]:
        images.extend(file_info.get("rendered_pages", [])[:4])
    return images[:8]


def judge_pairwise_v2(task_id: str, model_name: str) -> dict[str, Any]:
    bundle = build_task_bundle(task_id=task_id, model_name=model_name, save=True)
    rubric_path = OUTPUT_DIR / model_name / "rubric_comparison_v2.json"
    if not rubric_path.exists():
        return {"task_id": task_id, "error": "missing rubric_comparison_v2.json; run grade_rubric_image.py first"}

    rubric_results = {
        item["task_id"]: item
        for item in _load_json(rubric_path)
        if "error" not in item
    }
    rubric_result = rubric_results.get(task_id)
    if not rubric_result:
        return {"task_id": task_id, "error": "task not found in rubric_comparison_v2.json"}

    model_failures = _summarize_failures(rubric_result, "model")
    human_failures = _summarize_failures(rubric_result, "human")

    model_images = _select_visuals(bundle, "model")
    human_images = _select_visuals(bundle, "human")
    ref_images = _select_visuals(bundle, "reference")

    content: list[dict[str, Any]] = []
    content.append({
        "type": "text",
        "text": (
            "You are an expert evaluator comparing two professional submissions.\n\n"
            "Prioritize instruction-following, correctness, and hard requirements over polish or verbosity.\n"
            "Missing required files, wrong file type, hard structural failures, or omitted required elements should outweigh superficial style advantages.\n\n"
            f"## Task Description\n{bundle['prompt']}\n"
        ),
    })

    if ref_images:
        content += build_image_content_block("Reference Files", ref_images)

    content.append({
        "type": "text",
        "text": (
            "## Structured scoring summary\n"
            f"Model rubric score: {rubric_result['model_score']:.1f}/{rubric_result['max_possible']} "
            f"({rubric_result['model_rate']*100:.1f}%)\n"
            f"Human rubric score: {rubric_result['human_score']:.1f}/{rubric_result['max_possible']} "
            f"({rubric_result['human_rate']*100:.1f}%)\n"
            f"Model hard failures: {model_failures if model_failures else 'none'}\n"
            f"Human hard failures: {human_failures if human_failures else 'none'}\n"
        ),
    })

    content.append({"type": "text", "text": "## Submission A (Model)\nSee images below."})
    content += build_image_content_block("Submission A", model_images)
    content.append({"type": "text", "text": "## Submission B (Human)\nSee images below."})
    content += build_image_content_block("Submission B", human_images)

    content.append({
        "type": "text",
        "text": (
            "## Instructions\n"
            "Compare the two submissions. Use the structured scoring summary as trusted evidence for hard structural requirements.\n"
            "Only call a tie when both are genuinely similar overall and neither has a major failure.\n\n"
            "Return valid JSON with keys:\n"
            "{\n"
            '  "winner": "MODEL_WIN" | "HUMAN_WIN" | "TIE",\n'
            '  "confidence": 0.0-1.0,\n'
            '  "reasoning_summary": ["...","..."],\n'
            '  "evidence": ["...","..."]\n'
            "}\n"
        ),
    })

    response = ichat_call([{"role": "user", "content": content}], max_tokens=2048)
    try:
        parsed = json.loads(response)
    except json.JSONDecodeError:
        winner = "TIE"
        upper = response.upper()
        if "MODEL_WIN" in upper:
            winner = "MODEL_WIN"
        elif "HUMAN_WIN" in upper:
            winner = "HUMAN_WIN"
        parsed = {
            "winner": winner,
            "confidence": 0.3,
            "reasoning_summary": [response[:300]],
            "evidence": [],
            "raw_response": response,
        }

    parsed["task_id"] = task_id
    parsed["model_name"] = model_name
    return parsed


def main() -> None:
    parser = argparse.ArgumentParser(description="GDPval pairwise judging v2")
    parser.add_argument("--model-name", default="80A3_0317_upsampling")
    parser.add_argument("--task-id", nargs="+")
    parser.add_argument("--output")
    args = parser.parse_args()

    if not args.task_id:
        raise SystemExit("Please specify --task-id ...")

    results = [judge_pairwise_v2(task_id, args.model_name) for task_id in args.task_id]
    out_path = Path(args.output or (OUTPUT_DIR / args.model_name / "pairwise_v2.json"))
    out_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Saved {len(results)} pairwise v2 results to: {out_path}")


if __name__ == "__main__":
    main()
