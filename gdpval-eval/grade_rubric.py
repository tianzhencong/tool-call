#!/usr/bin/env python3
"""
GDPval Rubric 绝对评分脚本
使用 ichat + gemini-3-pro-preview 作为裁判模型
对每个 rubric 条目判断模型输出是否满足标准
"""

import os
import json
import hmac
import hashlib
import time
import requests
import argparse
import subprocess
import tempfile
from pathlib import Path

# ── ichat API 配置 ────────────────────────────────────────────
_ICHAT_SOURCE = "tau_bench_eval"
_ICHAT_APPID  = "appav8emxwlpbxpzk0h"
_ICHAT_APPKEY = "WsAdTMgPAhEeArIkhSSYiEtGJCWshnIM"
_ICHAT_URL    = "http://ichat.woa.com/api/chat_completions"
_JUDGE_MODEL  = "gemini-3-pro-preview"

BASE_DIR     = Path(__file__).parent
TASKS_DIR    = BASE_DIR / "tasks"
OUTPUT_DIR   = BASE_DIR / "output"


def ichat_call(messages: list, model: str = _JUDGE_MODEL, max_tokens: int = 131072) -> str:
    """调用 ichat API，返回助手回复内容"""
    timestamp = int(time.time())
    sign_str = f"x-timestamp: {timestamp}\nx-source: {_ICHAT_SOURCE}"
    sign = hmac.new(_ICHAT_APPKEY.encode(), sign_str.encode(), hashlib.sha256).hexdigest()
    headers = {
        "X-AppID": _ICHAT_APPID,
        "X-Source": _ICHAT_SOURCE,
        "X-Timestamp": str(timestamp),
        "X-Authorization": sign,
    }
    body = {"model": model, "messages": messages, "max_tokens": max_tokens}
    for attempt in range(5):
        try:
            resp = requests.post(_ICHAT_URL, json=body, headers=headers, timeout=120)
            resp.raise_for_status()
            d = resp.json()
            if d.get("code") != 0:
                raise RuntimeError(f"ichat error: {d.get('msg', d)}")
            return d["detail"]["choices"][0]["message"]["content"]
        except Exception as e:
            if attempt < 4:
                time.sleep(5 * (attempt + 1))
            else:
                raise


def read_file_content(file_path: Path) -> str:
    """读取文件内容，支持文本和二进制（转 base64 或提示）"""
    suffix = file_path.suffix.lower()
    text_exts = {".txt", ".csv", ".json", ".md", ".py", ".html", ".xml", ".log"}
    
    if suffix in text_exts:
        try:
            return file_path.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return f"[读取失败: {e}]"
    
    elif suffix in {".xlsx", ".xls", ".xlsm"}:
        try:
            import openpyxl
            wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
            parts = []
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                parts.append(f"=== Sheet: {sheet_name} ===")
                rows = []
                for row in ws.iter_rows(values_only=True):
                    rows.append("\t".join(str(c) if c is not None else "" for c in row))
                parts.append("\n".join(rows[:500]))  # 最多500行
            return "\n\n".join(parts)
        except Exception as e:
            return f"[Excel 读取失败: {e}]"
    
    elif suffix in {".docx"}:
        try:
            from docx import Document
            doc = Document(file_path)
            return "\n".join(p.text for p in doc.paragraphs)
        except Exception as e:
            return f"[Word 读取失败: {e}]"
    
    elif suffix == ".pdf":
        try:
            result = subprocess.run(
                ["pdftotext", str(file_path), "-"],
                capture_output=True, text=True, timeout=30
            )
            if result.returncode == 0:
                return result.stdout[:10000]
        except Exception:
            pass
        return f"[PDF 文件，无法文本化: {file_path.name}]"
    
    else:
        return f"[二进制文件: {file_path.name}, 大小: {file_path.stat().st_size} bytes]"


def find_model_output_files(task_id: str, model_name: str) -> list[tuple[str, str]]:
    """找到模型输出目录中的所有文件，返回 [(filename, content), ...]"""
    out_dir = OUTPUT_DIR / model_name / task_id
    if not out_dir.exists():
        return []
    files = []
    for f in sorted(out_dir.iterdir()):
        if f.is_file():
            content = read_file_content(f)
            files.append((f.name, content))
    return files


def find_deliverable_files(task_id: str) -> list[tuple[str, str]]:
    """找到人类专家答案文件，返回 [(filename, content), ...]"""
    # deliverable_files 路径结构: tasks/{task_id}/deliverable_files/deliverable_files/{hash}/files
    base = TASKS_DIR / task_id / "deliverable_files"
    if not base.exists():
        return []
    files = []
    for f in sorted(base.rglob("*")):
        if f.is_file():
            content = read_file_content(f)
            files.append((f.name, content))
    return files


def grade_task_rubric(task_id: str, model_name: str) -> dict:
    """
    对单个任务做 Rubric 绝对评分
    返回: {task_id, total_score, max_score, score_rate, items: [...]}
    """
    # 读取 meta
    meta_path = TASKS_DIR / task_id / "meta.json"
    if not meta_path.exists():
        return {"task_id": task_id, "error": "meta.json not found"}
    
    with open(meta_path) as f:
        meta = json.load(f)
    
    prompt = meta.get("prompt", "")
    rubric_items = json.loads(meta.get("rubric_json", "[]"))
    
    if not rubric_items:
        return {"task_id": task_id, "error": "no rubric items"}
    
    # 读取模型输出文件
    model_files = find_model_output_files(task_id, model_name)
    if not model_files:
        return {"task_id": task_id, "error": "no model output files"}

    # 文件名列表
    file_names_text = "\n".join(f"- {fname}" for fname, _ in model_files)

    # 构造模型输出内容（每个文件标注文件名，总量限制）
    model_output_text = ""
    for fname, content in model_files:
        model_output_text += f"\n\n--- File: {fname} ---\n{content[:10000]}"
    model_output_text = model_output_text[:50000]

    # 构造所有 rubric 条目的编号列表
    rubric_list = ""
    for i, item in enumerate(rubric_items, 1):
        rubric_list += f"{i}. {item.get('criterion', '')}\n"

    # 一次调用评所有条目
    judge_prompt = f"""You are a grader for a professional work task evaluation.

## Task Description
{prompt}

## Submitted File Names
{file_names_text}

## File Contents
{model_output_text}

## Rubric Criteria
Evaluate each criterion below. For each one, answer YES, NO, or PARTIAL.

{rubric_list}
## Instructions
For each numbered criterion above, output one line in this exact format:
<number>. VERDICT: <YES|NO|PARTIAL> | REASON: <one sentence>

Output all {len(rubric_items)} lines, one per criterion, nothing else."""

    results = []
    total_score = 0
    max_score = sum(item.get("score", 1) for item in rubric_items)

    try:
        response = ichat_call([{"role": "user", "content": judge_prompt}], max_tokens=32768)

        # 解析每行结果
        verdict_map = {}
        reason_map = {}
        for line in response.strip().split("\n"):
            line = line.strip()
            if not line:
                continue
            # 匹配 "1. VERDICT: YES | REASON: ..."
            import re
            m = re.match(r'^(\d+)\.\s*VERDICT:\s*(YES|NO|PARTIAL)\s*\|?\s*REASON:\s*(.*)', line, re.IGNORECASE)
            if m:
                idx = int(m.group(1))
                verdict_map[idx] = m.group(2).upper()
                reason_map[idx] = m.group(3).strip()

        for i, item in enumerate(rubric_items, 1):
            criterion = item.get("criterion", "")
            item_score = item.get("score", 1)
            rubric_item_id = item.get("rubric_item_id", "")
            verdict = verdict_map.get(i, "NO")
            reason = reason_map.get(i, "(not parsed)")
            earned = item_score if verdict == "YES" else (item_score * 0.5 if verdict == "PARTIAL" else 0)
            total_score += earned
            results.append({
                "rubric_item_id": rubric_item_id,
                "criterion": criterion,
                "max_score": item_score,
                "earned_score": earned,
                "verdict": verdict,
                "reason": reason,
            })
    except Exception as e:
        for item in rubric_items:
            results.append({
                "rubric_item_id": item.get("rubric_item_id", ""),
                "criterion": item.get("criterion", ""),
                "max_score": item.get("score", 1),
                "earned_score": 0,
                "verdict": "ERROR",
                "reason": str(e),
            })

    score_rate = total_score / max_score if max_score > 0 else 0
    
    return {
        "task_id": task_id,
        "sector": meta.get("sector", ""),
        "occupation": meta.get("occupation", ""),
        "total_score": total_score,
        "max_score": max_score,
        "score_rate": round(score_rate, 4),
        "rubric_items_count": len(rubric_items),
        "items": results,
    }


def main():
    parser = argparse.ArgumentParser(description="GDPval Rubric 绝对评分")
    parser.add_argument("--model-name", default="80A3_0317_upsampling", help="模型名称（output 目录名）")
    parser.add_argument("--task-id", help="评分单个任务 ID")
    parser.add_argument("--task-index", type=int, help="评分任务索引（0-based）")
    parser.add_argument("--all-success", action="store_true", help="评分所有成功的任务")
    parser.add_argument("--output", help="评分结果输出 JSON 文件路径")
    args = parser.parse_args()

    model_name = args.model_name
    results_path = OUTPUT_DIR / model_name / "results.json"
    
    if not results_path.exists():
        print(f"找不到 {results_path}")
        return
    
    with open(results_path) as f:
        eval_results = json.load(f)
    
    success_tasks = [r for r in eval_results if r.get("success")]
    
    # 确定要评分的任务
    if args.task_id:
        tasks_to_grade = [t for t in success_tasks if t["task_id"] == args.task_id]
        if not tasks_to_grade:
            print(f"任务 {args.task_id} 不存在或未成功")
            return
    elif args.task_index is not None:
        if args.task_index >= len(success_tasks):
            print(f"索引 {args.task_index} 超出范围（共 {len(success_tasks)} 个成功任务）")
            return
        tasks_to_grade = [success_tasks[args.task_index]]
    elif args.all_success:
        tasks_to_grade = success_tasks
    else:
        # 默认跑第一个
        tasks_to_grade = [success_tasks[0]]
        print(f"未指定任务，默认评分第一个成功任务: {tasks_to_grade[0]['task_id']}")
    
    print(f"模型: {model_name}")
    print(f"裁判: {_JUDGE_MODEL} via ichat")
    print(f"待评分: {len(tasks_to_grade)} 个任务")
    print("-" * 60)
    
    all_grade_results = []
    
    for i, task in enumerate(tasks_to_grade):
        task_id = task["task_id"]
        print(f"[{i+1}/{len(tasks_to_grade)}] 评分任务: {task_id}")
        print(f"  职业: {task.get('occupation', 'N/A')}")
        
        grade = grade_task_rubric(task_id, model_name)
        
        if "error" in grade:
            print(f"  ❌ 错误: {grade['error']}")
        else:
            print(f"  ✅ 得分: {grade['total_score']:.1f}/{grade['max_score']} ({grade['score_rate']*100:.1f}%)")
            print(f"  条目数: {grade['rubric_items_count']}")
        
        all_grade_results.append(grade)
    
    # 汇总
    valid = [g for g in all_grade_results if "error" not in g]
    if valid:
        avg_rate = sum(g["score_rate"] for g in valid) / len(valid)
        print("\n" + "=" * 60)
        print(f"评分完成: {len(valid)}/{len(all_grade_results)} 个成功")
        print(f"平均得分率: {avg_rate*100:.1f}%")
    
    # 保存结果
    out_path = args.output or str(OUTPUT_DIR / model_name / "rubric_grades.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(all_grade_results, f, ensure_ascii=False, indent=2)
    print(f"结果已保存到: {out_path}")


if __name__ == "__main__":
    main()
