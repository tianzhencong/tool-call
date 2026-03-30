#!/usr/bin/env python3
"""
Build a structured task bundle for GDPval scoring.

This v2 layer sits between raw artifacts and judges. It parses task metadata,
reference files, model submission files, and human deliverables into one
evidence bundle that downstream scorers can consume.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from artifact_parsers import parse_directory, parse_path

BASE_DIR = Path(__file__).parent
TASKS_DIR = BASE_DIR / "tasks"
OUTPUT_DIR = BASE_DIR / "output"


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _load_rubric(meta: dict[str, Any]) -> list[dict[str, Any]]:
    rubric_json = meta.get("rubric_json", "[]")
    if isinstance(rubric_json, list):
        return rubric_json
    return json.loads(rubric_json or "[]")


def _task_paths(task_id: str, model_name: str) -> dict[str, Path]:
    task_dir = TASKS_DIR / task_id
    model_dir = OUTPUT_DIR / model_name / task_id
    return {
        "task_dir": task_dir,
        "meta": task_dir / "meta.json",
        "reference_dir": task_dir / "reference_files",
        "human_dir": task_dir / "deliverable_files",
        "model_dir": model_dir,
        "bundle": model_dir / "task_bundle.json",
    }


def _parse_model_submission(model_dir: Path) -> dict[str, Any]:
    """
    Parse files in a model output directory.

    We intentionally ignore generated bundle/score jsons and only parse likely
    submission artifacts.
    """
    ignored_names = {
        "task_bundle.json",
        "rubric_v2.json",
        "pairwise_v2.json",
        "run_meta.json",
    }
    files = []
    if model_dir.exists():
        for path in sorted(model_dir.iterdir()):
            if not path.is_file():
                continue
            if path.name in ignored_names or path.suffix.lower() == ".json":
                continue
            files.append(parse_path(path))
    return {"exists": model_dir.exists(), "files": files}


def build_task_bundle(task_id: str, model_name: str, save: bool = True) -> dict[str, Any]:
    paths = _task_paths(task_id, model_name)
    if not paths["meta"].exists():
        raise FileNotFoundError(f"meta.json not found for task {task_id}")

    meta = _load_json(paths["meta"])
    rubric = _load_rubric(meta)

    bundle = {
        "task_id": task_id,
        "model_name": model_name,
        "sector": meta.get("sector", ""),
        "occupation": meta.get("occupation", ""),
        "prompt": meta.get("prompt", ""),
        "task_prompt": meta.get("prompt", ""),
        "rubric": rubric,
        "rubric_items": rubric,
        "reference": parse_directory(paths["reference_dir"]),
        "human": parse_directory(paths["human_dir"]),
        "model": _parse_model_submission(paths["model_dir"]),
        "source_paths": {
            "meta": str(paths["meta"]),
            "reference_dir": str(paths["reference_dir"]),
            "human_dir": str(paths["human_dir"]),
            "model_dir": str(paths["model_dir"]),
        },
    }

    if save:
        paths["model_dir"].mkdir(parents=True, exist_ok=True)
        bundle["_bundle_path"] = str(paths["bundle"])
        paths["bundle"].write_text(
            json.dumps(bundle, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    else:
        bundle["_bundle_path"] = str(paths["bundle"])
    return bundle


def ensure_task_bundle(task_id: str, model_name: str, model_dir: Path | None = None) -> dict[str, Any]:
    """Load existing task bundle if present, otherwise build it."""
    paths = _task_paths(task_id, model_name)
    if model_dir is not None:
        paths["model_dir"] = model_dir / task_id
        paths["bundle"] = paths["model_dir"] / "task_bundle.json"

    if paths["bundle"].exists():
        bundle = _load_json(paths["bundle"])
        bundle["_bundle_path"] = str(paths["bundle"])
        return bundle
    return build_task_bundle(task_id=task_id, model_name=model_name, save=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build GDPval task bundle")
    parser.add_argument("--task-id", required=True)
    parser.add_argument("--model-name", default="80A3_0317_upsampling")
    args = parser.parse_args()

    bundle = build_task_bundle(args.task_id, args.model_name, save=True)
    print(
        f"Built bundle for {bundle['task_id']} -> "
        f"{OUTPUT_DIR / args.model_name / args.task_id / 'task_bundle.json'}"
    )


if __name__ == "__main__":
    main()
