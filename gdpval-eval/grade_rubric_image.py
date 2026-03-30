#!/usr/bin/env python3
"""
GDPval Rubric 逐条评分（图片模式）— 模型 vs 人类对比

对每个任务，分别对模型输出和人类输出按 rubric 逐条评分。
文件通过 Docker 沙箱转 PNG 传给裁判，规避截断问题。
每条 rubric 单独调用裁判，提高准确性。

用法：
  python grade_rubric_image.py --task-id 83d10b06-...
  python grade_rubric_image.py --all
  python grade_rubric_image.py --all --resume
  python grade_rubric_image.py --summary
"""

import json
import re
import time
import argparse
import tempfile
from pathlib import Path

# 复用 grade_pairwise.py 的函数
import importlib.util
_spec = importlib.util.spec_from_file_location(
    "grade_pairwise", Path(__file__).parent / "grade_pairwise.py"
)
_gp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_gp)

ichat_call           = _gp.ichat_call
file_to_images       = _gp.file_to_images
collect_files_images = _gp.collect_files_images
build_image_content_block = _gp.build_image_content_block

BASE_DIR   = Path(__file__).parent
TASKS_DIR  = BASE_DIR / "tasks"
OUTPUT_DIR = BASE_DIR / "output"


# ── 单条 Rubric 评分 ──────────────────────────────────────────

def grade_single_rubric(
    task_prompt: str,
    ref_images: list[str],
    submission_images: list[str],
    criterion: str,
    max_score: int,
) -> dict:
    """
    对单条 rubric 评分。
    返回: {criterion, max_score, verdict, score, explanation}
    """
    content = []

    # 任务描述
    content.append({"type": "text", "text": (
        "You are an expert evaluator grading a work submission against a specific criterion.\n\n"
        f"## Task Description\n{task_prompt}"
    )})

    # 参考文件
    if ref_images:
        content += build_image_content_block("Reference Files", ref_images)

    # 提交的文件
    content.append({"type": "text", "text": "\n## Submission to Evaluate\n(See images below)"})
    content += build_image_content_block("Submission", submission_images)

    # 评分标准
    content.append({"type": "text", "text": (
        f"\n## Grading Criterion (max {max_score} points)\n"
        f"{criterion}\n\n"
        "## Instructions\n"
        "Evaluate whether the submission meets this specific criterion.\n"
        "Respond with exactly one of the following on the first line:\n"
        "- YES      (criterion is fully met)\n"
        "- PARTIAL  (criterion is partially met)\n"
        "- NO       (criterion is not met)\n\n"
        "Then provide a brief explanation (1-2 sentences)."
    )})

    t0 = time.time()
    try:
        response = ichat_call([{"role": "user", "content": content}], max_tokens=512)
    except Exception as e:
        return {
            "criterion": criterion,
            "max_score": max_score,
            "verdict": "ERROR",
            "score": 0,
            "explanation": str(e),
        }
    elapsed = round(time.time() - t0, 1)

    # 解析
    first_line = response.strip().split("\n")[0].strip().upper()
    explanation = "\n".join(response.strip().split("\n")[1:]).strip()

    if re.search(r'\bYES\b', first_line):
        verdict = "YES"
        score = max_score
    elif re.search(r'\bPARTIAL\b', first_line):
        verdict = "PARTIAL"
        score = max_score * 0.5
    elif re.search(r'\bNO\b', first_line):
        verdict = "NO"
        score = 0
    else:
        verdict = "UNKNOWN"
        score = 0

    return {
        "criterion": criterion,
        "max_score": max_score,
        "verdict": verdict,
        "score": score,
        "explanation": explanation[:200],
        "elapsed_s": elapsed,
    }


# ── 整个任务评分 ──────────────────────────────────────────────

def grade_task_rubric(
    task_id: str,
    model_name: str,
    pairwise_verdict: str = "",
) -> dict:
    """
    对单个任务做 rubric 逐条评分（模型 + 人类）。
    """
    meta_path = TASKS_DIR / task_id / "meta.json"
    if not meta_path.exists():
        return {"task_id": task_id, "error": "meta.json not found"}

    with open(meta_path) as f:
        meta = json.load(f)

    task_prompt = meta.get("prompt", "")
    rubric = json.loads(meta.get("rubric_json", "[]"))
    if not rubric:
        return {"task_id": task_id, "error": "no rubric_json"}

    max_possible = sum(item["score"] for item in rubric)

    with tempfile.TemporaryDirectory(prefix="gdpval_rubric_") as tmp_str:
        tmp_dir = Path(tmp_str)

        # 转换图片（参考、人类、模型）
        ref_dir = TASKS_DIR / task_id / "reference_files"
        ref_images = collect_files_images(ref_dir, tmp_dir / "ref")

        human_dir = TASKS_DIR / task_id / "deliverable_files"
        human_images = collect_files_images(human_dir, tmp_dir / "human")
        if not human_images:
            return {"task_id": task_id, "error": "no human deliverable files"}

        model_dir = OUTPUT_DIR / model_name / task_id
        if not model_dir.exists():
            return {"task_id": task_id, "error": "no model output directory"}
        model_images = collect_files_images(model_dir, tmp_dir / "model")
        if not model_images:
            return {"task_id": task_id, "error": "no model output files"}

        print(f"    图片数: 参考={len(ref_images)}, 人类={len(human_images)}, 模型={len(model_images)}")
        print(f"    Rubric 条目: {len(rubric)}, 满分: {max_possible}")

        # ── 评模型 ──
        print(f"    评模型输出...")
        model_details = []
        for i, item in enumerate(rubric):
            r = grade_single_rubric(
                task_prompt, ref_images, model_images,
                item["criterion"], item["score"],
            )
            model_details.append(r)
            v = r["verdict"]
            print(f"      [{i+1:2d}/{len(rubric)}] {v:7s} ({r['score']:4.1f}/{item['score']}) {item['criterion'][:60]}")

        model_score = sum(d["score"] for d in model_details)

        # ── 评人类 ──
        print(f"    评人类输出...")
        human_details = []
        for i, item in enumerate(rubric):
            r = grade_single_rubric(
                task_prompt, ref_images, human_images,
                item["criterion"], item["score"],
            )
            human_details.append(r)
            v = r["verdict"]
            print(f"      [{i+1:2d}/{len(rubric)}] {v:7s} ({r['score']:4.1f}/{item['score']}) {item['criterion'][:60]}")

        human_score = sum(d["score"] for d in human_details)

    # 判断 rubric 谁赢
    if model_score > human_score:
        rubric_winner = "MODEL_WIN"
    elif human_score > model_score:
        rubric_winner = "HUMAN_WIN"
    else:
        rubric_winner = "TIE"

    consistent = (rubric_winner == pairwise_verdict) if pairwise_verdict else None

    return {
        "task_id":           task_id,
        "sector":            meta.get("sector", ""),
        "occupation":        meta.get("occupation", ""),
        "rubric_count":      len(rubric),
        "max_possible":      max_possible,
        "model_score":       model_score,
        "model_rate":        round(model_score / max_possible, 4) if max_possible else 0,
        "human_score":       human_score,
        "human_rate":        round(human_score / max_possible, 4) if max_possible else 0,
        "rubric_winner":     rubric_winner,
        "pairwise_verdict":  pairwise_verdict,
        "consistent":        consistent,
        "model_details":     model_details,
        "human_details":     human_details,
    }


# ── 汇总打印 ─────────────────────────────────────────────────

def print_summary(results: list):
    valid = [r for r in results if "error" not in r]
    if not valid:
        print("无有效结果")
        return

    print("=" * 80)
    print(f"{'task_id':38s} {'模型得分':>10s} {'人类得分':>10s} {'Rubric':>10s} {'Pairwise':>10s} {'一致':>4s}")
    print("-" * 80)
    for r in valid:
        m = f"{r['model_score']:.1f}/{r['max_possible']}"
        h = f"{r['human_score']:.1f}/{r['max_possible']}"
        c = "✅" if r.get("consistent") else "❌"
        print(f"{r['task_id']:38s} {m:>10s} {h:>10s} {r['rubric_winner']:>10s} {r['pairwise_verdict']:>10s} {c:>4s}")

    print("-" * 80)
    avg_model = sum(r["model_rate"] for r in valid) / len(valid)
    avg_human = sum(r["human_rate"] for r in valid) / len(valid)
    consistent_count = sum(1 for r in valid if r.get("consistent"))
    print(f"模型平均得分率: {avg_model*100:.1f}%")
    print(f"人类平均得分率: {avg_human*100:.1f}%")
    print(f"Rubric vs Pairwise 一致率: {consistent_count}/{len(valid)} ({consistent_count/len(valid)*100:.0f}%)")


# ── 主程序 ────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="GDPval Rubric 逐条评分（图片模式）")
    parser.add_argument("--model-name", default="80A3_0317_upsampling")
    parser.add_argument("--task-id",    nargs="+", help="一个或多个任务 ID")
    parser.add_argument("--all",        action="store_true", help="评 pairwise_sample20 的全部任务")
    parser.add_argument("--resume",     action="store_true", help="断点续跑")
    parser.add_argument("--summary",    action="store_true", help="只打印已有结果汇总")
    parser.add_argument("--output",     help="输出 JSON 路径")
    args = parser.parse_args()

    model_name = args.model_name
    out_path = args.output or str(OUTPUT_DIR / model_name / "rubric_comparison.json")
    out_file = Path(out_path)

    # 只看汇总
    if args.summary:
        if out_file.exists():
            print_summary(json.load(open(out_file)))
        else:
            print(f"结果文件不存在: {out_path}")
        return

    # 加载 pairwise 结果（用于对比）
    pairwise_path = OUTPUT_DIR / model_name / "pairwise_sample20.json"
    pairwise_map = {}
    if pairwise_path.exists():
        for r in json.load(open(pairwise_path)):
            if "error" not in r:
                pairwise_map[r["task_id"]] = r.get("model_result", "")

    # 确定任务列表
    if args.task_id:
        task_ids = args.task_id
    elif args.all:
        if pairwise_path.exists():
            task_ids = [
                r["task_id"] for r in json.load(open(pairwise_path))
                if "error" not in r
            ]
        else:
            print(f"找不到 {pairwise_path}")
            return
    else:
        print("请指定 --task-id 或 --all")
        return

    # 断点续跑
    existing = []
    done_ids = set()
    if args.resume and out_file.exists():
        existing = json.load(open(out_file))
        done_ids = {r["task_id"] for r in existing if "error" not in r}
        print(f"断点续跑: 已有 {len(done_ids)} 个结果，跳过")

    pending = [tid for tid in task_ids if tid not in done_ids]

    print(f"模型: {model_name}")
    print(f"待评分: {len(pending)} 个任务")
    print("-" * 60)

    all_results = list(existing)

    for i, task_id in enumerate(pending):
        print(f"\n[{i+1}/{len(pending)}] {task_id}")
        pw = pairwise_map.get(task_id, "")
        print(f"  Pairwise 结果: {pw}")

        result = grade_task_rubric(task_id, model_name, pairwise_verdict=pw)

        if "error" in result:
            print(f"  ❌ 错误: {result['error']}")
        else:
            print(f"\n  模型得分: {result['model_score']:.1f}/{result['max_possible']} ({result['model_rate']*100:.1f}%)")
            print(f"  人类得分: {result['human_score']:.1f}/{result['max_possible']} ({result['human_rate']*100:.1f}%)")
            print(f"  Rubric 判断: {result['rubric_winner']}")
            print(f"  与 Pairwise 一致: {result.get('consistent')}")

        all_results.append(result)

        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(all_results, f, ensure_ascii=False, indent=2)

    # 汇总
    print()
    print_summary(all_results)
    print(f"\n结果已保存到: {out_path}")


if __name__ == "__main__":
    main()
