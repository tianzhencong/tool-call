#!/usr/bin/env python3
"""
GDPval Rubric 逐条评分（v2）

v2 评分流程：
1. 为任务构建 task bundle（结构化元信息 + 文本抽取 + 预览图片）
2. 对每条 rubric 进行路由：
   - PROGRAMMATIC：直接程序检查
   - HYBRID / TEXTUAL / VISUAL：由多模态裁判评分
3. 分别对模型输出和人类输出进行打分
4. 对比 rubric winner 与 pairwise verdict
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import time
from pathlib import Path
from typing import Any

from criterion_router import route_criterion
from prepare_task_bundle import build_task_bundle
from programmatic_checks import evaluate_programmatic_criterion

# 复用 grade_pairwise.py 的 API 与图片工具
_spec = importlib.util.spec_from_file_location(
    "grade_pairwise", Path(__file__).parent / "grade_pairwise.py"
)
_gp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_gp)

ichat_call = _gp.ichat_call
build_image_content_block = _gp.build_image_content_block

BASE_DIR = Path(__file__).parent
OUTPUT_DIR = BASE_DIR / "output"


def _truncate(text: str, limit: int = 4000) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _collect_rendered_images_from_bundle(bundle: dict[str, Any], role: str) -> list[str]:
    images: list[str] = []
    files = bundle.get(role, {}).get("files", [])
    # v2 currently reuses on-demand rendering from grade_pairwise rather than
    # storing previews inside the bundle. Keep this helper for future expansion.
    for artifact in files:
        previews = artifact.get("rendered_previews", [])
        images.extend(previews[:4])
    return images[:12]


def _collect_text_summary_from_bundle(bundle: dict[str, Any], role: str) -> str:
    parts: list[str] = []
    for artifact in bundle.get(role, {}).get("files", []):
        meta = artifact.get("metadata", {})
        parts.append(
            "\n".join(
                [
                    f"File: {artifact.get('relative_path', artifact.get('file_name', 'unknown'))}",
                    f"Type: {artifact.get('artifact_type', 'unknown')}",
                    f"Basename: {artifact.get('basename', '')}",
                    f"Ext: {artifact.get('ext', '')}",
                    f"Metadata: {json.dumps(meta, ensure_ascii=False)}",
                    f"Text extract:\n{_truncate(artifact.get('text_extract', ''))}",
                ]
            )
        )
    return "\n\n".join(parts)


def _judge_rubric_with_llm(
    task_prompt: str,
    criterion: str,
    max_score: float,
    bundle: dict[str, Any],
    submission_role: str,
) -> dict[str, Any]:
    """
    对单条 rubric 用多模态 judge 评分。
    支持 PASS / PARTIAL / FAIL / INSUFFICIENT_EVIDENCE。
    """
    ref_images = []
    submission_images = []
    submission_text = _collect_text_summary_from_bundle(bundle, submission_role)
    ref_text = _collect_text_summary_from_bundle(bundle, "reference")

    content: list[dict[str, Any]] = []
    content.append(
        {
            "type": "text",
            "text": (
                "You are an expert evaluator grading a work submission against a single rubric criterion.\n\n"
                "Prioritize explicit requirements, structural correctness, and factual/task correctness over polish.\n"
                "If evidence is not sufficient to determine the answer, output INSUFFICIENT_EVIDENCE instead of guessing.\n\n"
                f"## Task Description\n{task_prompt}\n\n"
                f"## Rubric Criterion (max {max_score} points)\n{criterion}\n\n"
                f"## Structured Reference Summary\n{_truncate(ref_text, 6000)}\n\n"
                f"## Structured Submission Summary\n{_truncate(submission_text, 8000)}"
            ),
        }
    )

    if ref_images:
        content += build_image_content_block("Reference Files", ref_images)
    if submission_images:
        content += build_image_content_block("Submission Files", submission_images)

    content.append(
        {
            "type": "text",
            "text": (
                "\n## Instructions\n"
                "Evaluate whether the submission satisfies the rubric criterion.\n"
                "On the first line, respond with exactly one token:\n"
                "- PASS\n"
                "- PARTIAL\n"
                "- FAIL\n"
                "- INSUFFICIENT_EVIDENCE\n\n"
                "Then explain briefly in 1-3 sentences with concrete evidence."
            ),
        }
    )

    start = time.time()
    try:
        response = ichat_call([{"role": "user", "content": content}], max_tokens=768)
    except Exception as exc:
        return {
            "status": "ERROR",
            "score": 0.0,
            "source": "llm_judge",
            "confidence": 0.0,
            "explanation": str(exc),
            "elapsed_s": round(time.time() - start, 1),
        }

    elapsed = round(time.time() - start, 1)
    first_line = response.strip().split("\n")[0].strip().upper()
    explanation = "\n".join(response.strip().split("\n")[1:]).strip()

    if "INSUFFICIENT_EVIDENCE" in first_line:
        status = "INSUFFICIENT_EVIDENCE"
        score = 0.0
    elif re.search(r"\bPASS\b", first_line):
        status = "PASS"
        score = float(max_score)
    elif re.search(r"\bPARTIAL\b", first_line):
        status = "PARTIAL"
        score = float(max_score) * 0.5
    elif re.search(r"\bFAIL\b", first_line):
        status = "FAIL"
        score = 0.0
    else:
        status = "UNKNOWN"
        score = 0.0

    return {
        "status": status,
        "score": score,
        "source": "llm_judge",
        "confidence": 0.6 if status not in {"UNKNOWN", "INSUFFICIENT_EVIDENCE"} else 0.2,
        "explanation": explanation[:500],
        "elapsed_s": elapsed,
    }


def _score_submission_for_rubric_item(
    bundle: dict[str, Any],
    item: dict[str, Any],
    submission_role: str,
) -> dict[str, Any]:
    criterion = item.get("criterion", "")
    max_score = float(item.get("score", 0))
    route = route_criterion(criterion)

    if route == "programmatic":
        result = evaluate_programmatic_criterion(bundle, criterion, submission_role)
        if result is not None:
            result["route"] = route
            return {
                "criterion": criterion,
                "max_score": max_score,
                **result,
            }
        # If routing thought this was programmatic but no concrete checker
        # exists yet, degrade gracefully into hybrid LLM judging.
        route = "hybrid"

    llm_result = _judge_rubric_with_llm(
        task_prompt=bundle.get("task_prompt", ""),
        criterion=criterion,
        max_score=max_score,
        bundle=bundle,
        submission_role=submission_role,
    )
    llm_result["route"] = route
    return {
        "criterion": criterion,
        "max_score": max_score,
        **llm_result,
    }


def _score_submission(bundle: dict[str, Any], rubric: list[dict[str, Any]], submission_role: str) -> list[dict[str, Any]]:
    details: list[dict[str, Any]] = []
    for item in rubric:
        details.append(_score_submission_for_rubric_item(bundle, item, submission_role))
    return details


def grade_task_rubric(task_id: str, model_name: str, pairwise_verdict: str = "") -> dict[str, Any]:
    """
    对单个任务做 rubric 逐条评分（模型 + 人类）v2。
    """
    try:
        bundle = build_task_bundle(task_id=task_id, model_name=model_name)
    except Exception as exc:
        return {"task_id": task_id, "error": f"bundle build failed: {exc}"}

    rubric = bundle.get("rubric", [])
    if not rubric:
        return {"task_id": task_id, "error": "no rubric items"}

    max_possible = float(sum(item.get("score", 0) for item in rubric))
    print(f"    Rubric 条目: {len(rubric)}, 满分: {max_possible}")

    print("    评模型输出...")
    model_details = _score_submission(bundle, rubric, "model")
    for idx, detail in enumerate(model_details, 1):
        print(
            f"      [{idx:2d}/{len(model_details)}] "
            f"{detail.get('status','?'):22s} "
            f"({detail.get('score',0):4.1f}/{detail.get('max_score',0)}) "
            f"[{detail.get('route','?')}] {detail.get('criterion','')[:50]}"
        )

    print("    评人类输出...")
    human_details = _score_submission(bundle, rubric, "human")
    for idx, detail in enumerate(human_details, 1):
        print(
            f"      [{idx:2d}/{len(human_details)}] "
            f"{detail.get('status','?'):22s} "
            f"({detail.get('score',0):4.1f}/{detail.get('max_score',0)}) "
            f"[{detail.get('route','?')}] {detail.get('criterion','')[:50]}"
        )

    model_score = float(sum(d.get("score", 0.0) for d in model_details))
    human_score = float(sum(d.get("score", 0.0) for d in human_details))

    if model_score > human_score:
        rubric_winner = "MODEL_WIN"
    elif human_score > model_score:
        rubric_winner = "HUMAN_WIN"
    else:
        rubric_winner = "TIE"

    consistent = (rubric_winner == pairwise_verdict) if pairwise_verdict else None

    return {
        "task_id": task_id,
        "sector": bundle.get("sector", ""),
        "occupation": bundle.get("occupation", ""),
        "rubric_count": len(rubric),
        "max_possible": max_possible,
        "model_score": model_score,
        "model_rate": round(model_score / max_possible, 4) if max_possible else 0,
        "human_score": human_score,
        "human_rate": round(human_score / max_possible, 4) if max_possible else 0,
        "rubric_winner": rubric_winner,
        "pairwise_verdict": pairwise_verdict,
        "consistent": consistent,
        "model_details": model_details,
        "human_details": human_details,
        "bundle_path": bundle.get("_bundle_path"),
    }


def print_summary(results: list[dict[str, Any]]) -> None:
    valid = [r for r in results if "error" not in r]
    if not valid:
        print("无有效结果")
        return

    print("=" * 100)
    print(f"{'task_id':38s} {'模型得分':>12s} {'人类得分':>12s} {'Rubric':>10s} {'Pairwise':>10s} {'一致':>4s}")
    print("-" * 100)
    for r in valid:
        model_str = f"{r['model_score']:.1f}/{r['max_possible']:.1f}"
        human_str = f"{r['human_score']:.1f}/{r['max_possible']:.1f}"
        mark = "✅" if r.get("consistent") else "❌"
        print(
            f"{r['task_id']:38s} {model_str:>12s} {human_str:>12s} "
            f"{r['rubric_winner']:>10s} {r['pairwise_verdict']:>10s} {mark:>4s}"
        )

    avg_model = sum(r["model_rate"] for r in valid) / len(valid)
    avg_human = sum(r["human_rate"] for r in valid) / len(valid)
    consistent_count = sum(1 for r in valid if r.get("consistent"))
    print("-" * 100)
    print(f"模型平均得分率: {avg_model*100:.1f}%")
    print(f"人类平均得分率: {avg_human*100:.1f}%")
    print(f"Rubric vs Pairwise 一致率: {consistent_count}/{len(valid)} ({consistent_count/len(valid)*100:.0f}%)")


def main() -> None:
    parser = argparse.ArgumentParser(description="GDPval Rubric 逐条评分（v2）")
    parser.add_argument("--model-name", default="80A3_0317_upsampling")
    parser.add_argument("--task-id", nargs="+", help="一个或多个任务 ID")
    parser.add_argument("--all", action="store_true", help="评 pairwise_sample20 的全部任务")
    parser.add_argument("--resume", action="store_true", help="断点续跑")
    parser.add_argument("--summary", action="store_true", help="只打印已有结果汇总")
    parser.add_argument("--output", help="输出 JSON 路径")
    args = parser.parse_args()

    model_name = args.model_name
    out_path = args.output or str(OUTPUT_DIR / model_name / "rubric_comparison_v2.json")
    out_file = Path(out_path)

    if args.summary:
        if out_file.exists():
            print_summary(json.load(open(out_file)))
        else:
            print(f"结果文件不存在: {out_path}")
        return

    pairwise_path = OUTPUT_DIR / model_name / "pairwise_sample20.json"
    pairwise_map: dict[str, str] = {}
    if pairwise_path.exists():
        for record in json.load(open(pairwise_path)):
            if "error" not in record:
                pairwise_map[record["task_id"]] = record.get("model_result", "")

    if args.task_id:
        task_ids = args.task_id
    elif args.all:
        if pairwise_path.exists():
            task_ids = [r["task_id"] for r in json.load(open(pairwise_path)) if "error" not in r]
        else:
            print(f"找不到 {pairwise_path}")
            return
    else:
        print("请指定 --task-id 或 --all")
        return

    existing: list[dict[str, Any]] = []
    done_ids: set[str] = set()
    if args.resume and out_file.exists():
        existing = json.load(open(out_file))
        done_ids = {r["task_id"] for r in existing if "error" not in r}
        print(f"断点续跑: 已有 {len(done_ids)} 个结果，跳过")

    pending = [task_id for task_id in task_ids if task_id not in done_ids]
    print(f"模型: {model_name}")
    print(f"待评分: {len(pending)} 个任务")
    print("-" * 60)

    all_results = list(existing)
    for index, task_id in enumerate(pending, 1):
        print(f"\n[{index}/{len(pending)}] {task_id}")
        pairwise_verdict = pairwise_map.get(task_id, "")
        print(f"  Pairwise 结果: {pairwise_verdict}")
        result = grade_task_rubric(task_id, model_name, pairwise_verdict=pairwise_verdict)
        if "error" in result:
            print(f"  ❌ 错误: {result['error']}")
        else:
            print(
                f"\n  模型得分: {result['model_score']:.1f}/{result['max_possible']:.1f} "
                f"({result['model_rate']*100:.1f}%)"
            )
            print(
                f"  人类得分: {result['human_score']:.1f}/{result['max_possible']:.1f} "
                f"({result['human_rate']*100:.1f}%)"
            )
            print(f"  Rubric 判断: {result['rubric_winner']}")
            print(f"  与 Pairwise 一致: {result.get('consistent')}")

        all_results.append(result)
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(all_results, f, ensure_ascii=False, indent=2)

    print()
    print_summary(all_results)
    print(f"\n结果已保存到: {out_path}")


if __name__ == "__main__":
    main()
