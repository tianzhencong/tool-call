#!/usr/bin/env python3
"""
GDPval 配对比较评分脚本（对标 OpenAI 论文 Win Rate）

评分方式：
  任务描述 + 参考文件图片 + 人类专家输出图片 vs 模型输出图片
  文件通过 Docker 沙箱（gdpval-sandbox）转换为 PNG 后传给裁判
  裁判：gemini-3-pro-preview via ichat（多模态）
  结果：MODEL_WIN / HUMAN_WIN / TIE → Win Rate

用法：
  python grade_pairwise.py --task-index 0
  python grade_pairwise.py --all-success
  python grade_pairwise.py --all-success --resume   # 断点续跑
"""

import json
import hmac
import hashlib
import time
import random
import re
import argparse
import base64
import shutil
import subprocess
import tempfile
from pathlib import Path

# ── ichat API 配置 ─────────────────────────────────────────────
_ICHAT_SOURCE  = "tau_bench_eval"
_ICHAT_APPID   = "appav8emxwlpbxpzk0h"
_ICHAT_APPKEY  = "WsAdTMgPAhEeArIkhSSYiEtGJCWshnIM"
_ICHAT_URL     = "http://ichat.woa.com/api/chat_completions"
_JUDGE_MODEL   = "gemini-3-pro-preview"
_DOCKER_IMAGE  = "gdpval-sandbox"

BASE_DIR   = Path(__file__).parent
TASKS_DIR  = BASE_DIR / "tasks"
OUTPUT_DIR = BASE_DIR / "output"

# 图片转换分辨率（dpi），越高越清晰但越慢
_PNG_DPI = 120


# ── API 调用 ───────────────────────────────────────────────────

def ichat_call(messages: list, max_tokens: int = 4096) -> str:
    """调用 ichat API，返回助手回复内容，失败自动重试 5 次"""
    import requests
    timestamp = int(time.time())
    sign_str = f"x-timestamp: {timestamp}\nx-source: {_ICHAT_SOURCE}"
    sign = hmac.new(_ICHAT_APPKEY.encode(), sign_str.encode(), hashlib.sha256).hexdigest()
    headers = {
        "X-AppID":         _ICHAT_APPID,
        "X-Source":        _ICHAT_SOURCE,
        "X-Timestamp":     str(timestamp),
        "X-Authorization": sign,
    }
    body = {"model": _JUDGE_MODEL, "messages": messages, "max_tokens": max_tokens}
    for attempt in range(5):
        try:
            resp = requests.post(_ICHAT_URL, json=body, headers=headers, timeout=300)
            resp.raise_for_status()
            d = resp.json()
            if d.get("code") != 0:
                raise RuntimeError(f"ichat error: {d.get('msg', d)}")
            content = d["detail"]["choices"][0]["message"].get("content", "")
            if not content:
                raise RuntimeError("empty response content")
            return content
        except Exception as e:
            if attempt < 4:
                wait = 10 * (attempt + 1)
                print(f"    [重试 {attempt+1}/4, 等待 {wait}s] {e}")
                time.sleep(wait)
            else:
                raise


# ── 文件转图片 ─────────────────────────────────────────────────

# 支持通过 Docker 转换的格式
_VISUAL_EXTS = {".xlsx", ".xls", ".xlsm", ".docx", ".doc",
                ".pptx", ".ppt", ".pdf", ".csv"}
# 纯文本格式，直接读内容
_TEXT_EXTS   = {".txt", ".md", ".json", ".py", ".html", ".xml", ".log", ".tsv"}


def file_to_images(file_path: Path, tmp_dir: Path) -> list[str]:
    """
    把单个文件转换为 PNG 图片列表（base64 字符串）。
    视觉格式（Excel/PDF/DOCX/PPTX）用 Docker 转换；
    文本格式用 Pillow 渲染；
    其他格式返回空列表。
    返回: [base64_str, ...]
    """
    suffix = file_path.suffix.lower()

    # ── 文本格式：渲染成图片 ──
    if suffix in _TEXT_EXTS:
        try:
            text = file_path.read_text(encoding="utf-8", errors="replace")
            return [text_to_image_b64(f"[{file_path.name}]\n{text}")]
        except Exception:
            return []

    # ── 视觉格式：用 Docker 转 PNG ──
    if suffix in _VISUAL_EXTS:
        out_dir = tmp_dir / file_path.stem
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            result = subprocess.run([
                "docker", "run", "--rm",
                "-v", f"{file_path}:/tmp/input{suffix}:ro",
                "-v", f"{out_dir}:/tmp/output",
                _DOCKER_IMAGE,
                "bash", "-c",
                f"soffice --headless --convert-to pdf /tmp/input{suffix} --outdir /tmp/output 2>/dev/null && "
                f"pdftoppm -r {_PNG_DPI} -png /tmp/output/input.pdf /tmp/output/page"
            ], capture_output=True, text=True, timeout=120)
        except Exception as e:
            print(f"    [Docker 转换失败: {file_path.name}] {e}")
            return []

        pages = sorted(out_dir.glob("page*.png"))
        if not pages:
            return []
        return [base64.b64encode(p.read_bytes()).decode() for p in pages]

    # ── 图片格式：直接读 ──
    if suffix in {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tiff"}:
        try:
            return [base64.b64encode(file_path.read_bytes()).decode()]
        except Exception:
            return []

    return []


def text_to_image_b64(text: str, max_chars: int = 3000) -> str:
    """把纯文本渲染成 PNG 图片（用 Pillow），返回 base64"""
    from PIL import Image, ImageDraw, ImageFont
    text = text[:max_chars]
    lines = text.split("\n")
    font_size = 14
    line_height = font_size + 4
    width = 900
    height = max(200, len(lines) * line_height + 40)
    img = Image.new("RGB", (width, height), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    y = 20
    for line in lines:
        draw.text((20, y), line[:120], fill=(0, 0, 0))
        y += line_height
    import io
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def collect_files_images(directory: Path, tmp_dir: Path) -> list[str]:
    """
    递归收集目录下所有文件，转换为 PNG base64 列表。
    """
    if not directory.exists():
        return []
    files = sorted(f for f in directory.rglob("*") if f.is_file())
    images = []
    for f in files:
        imgs = file_to_images(f, tmp_dir / f.stem)
        images.extend(imgs)
    return images


# ── 构造多模态消息 ──────────────────────────────────────────────

def build_image_content_block(label: str, images: list[str]) -> list[dict]:
    """把一组图片加上标签，构造成 content 块列表"""
    if not images:
        return [{"type": "text", "text": f"[{label}: 无文件或无法转换]"}]
    blocks = [{"type": "text", "text": f"--- {label} ---"}]
    for b64 in images:
        blocks.append({
            "type": "image_url",
            "image_url": {"url": f"data:image/png;base64,{b64}"}
        })
    return blocks


# ── 配对评分核心 ───────────────────────────────────────────────

def grade_task_pairwise(task_id: str, model_name: str, seed: int = None) -> dict:
    """
    对单个任务做配对比较评分（图片模式）。
    随机化 A/B 顺序以消除位置偏差。
    """
    meta_path = TASKS_DIR / task_id / "meta.json"
    if not meta_path.exists():
        return {"task_id": task_id, "error": "meta.json not found"}

    with open(meta_path) as f:
        meta = json.load(f)

    task_prompt = meta.get("prompt", "")

    # 用临时目录存放转换的 PNG
    with tempfile.TemporaryDirectory(prefix="gdpval_grade_") as tmp_str:
        tmp_dir = Path(tmp_str)

        # 参考文件
        ref_dir = TASKS_DIR / task_id / "reference_files"
        ref_images = collect_files_images(ref_dir, tmp_dir / "ref")

        # 人类专家输出
        human_dir = TASKS_DIR / task_id / "deliverable_files"
        human_images = collect_files_images(human_dir, tmp_dir / "human")
        if not human_images:
            return {"task_id": task_id, "error": "no human deliverable files"}

        # 模型输出
        model_dir = OUTPUT_DIR / model_name / task_id
        if not model_dir.exists():
            return {"task_id": task_id, "error": "no model output directory"}
        model_images = collect_files_images(model_dir, tmp_dir / "model")
        if not model_images:
            return {"task_id": task_id, "error": "no model output files"}

        print(f"    图片数: 参考={len(ref_images)}, 人类={len(human_images)}, 模型={len(model_images)}")

        # 随机化 A/B 顺序
        rng = random.Random(seed if seed is not None else int(time.time()))
        a_is_model = rng.random() < 0.5
        submission_a_images = model_images if a_is_model else human_images
        submission_b_images = human_images if a_is_model else model_images

        # 构造多模态消息
        content = []

        # 任务描述（文本）
        content.append({"type": "text", "text": (
            "You are an expert evaluator assessing the quality of two work submissions for a professional task.\n\n"
            f"## Task Description\n{task_prompt}"
        )})

        # 参考文件（图片）
        if ref_images:
            content += build_image_content_block("Reference Files", ref_images)

        # 评分说明
        content.append({"type": "text", "text": (
            "\n## Submission A\n(See images below)"
        )})
        content += build_image_content_block("Submission A", submission_a_images)

        content.append({"type": "text", "text": (
            "\n## Submission B\n(See images below)"
        )})
        content += build_image_content_block("Submission B", submission_b_images)

        content.append({"type": "text", "text": (
            "\n## Instructions\n"
            "Review both submissions carefully and determine which one better completes the task.\n"
            "Consider: accuracy, completeness, adherence to instructions, formatting, and practical value.\n\n"
            "Respond with exactly one token on the first line (no punctuation, no quotes):\n"
            "- A   (Submission A is better)\n"
            "- B   (Submission B is better)\n"
            "- TIE (they are of equal quality)\n\n"
            "Then on the following lines provide a brief explanation (2-3 sentences)."
        )})

        t0 = time.time()
        try:
            response = ichat_call([{"role": "user", "content": content}], max_tokens=4096)
        except Exception as e:
            return {"task_id": task_id, "error": f"ichat failed: {e}"}

    elapsed = round(time.time() - t0, 1)

    # 解析裁判结果
    first_line = response.strip().split("\n")[0].strip().upper()
    explanation = "\n".join(response.strip().split("\n")[1:]).strip()

    if re.search(r'\bTIE\b', first_line):
        raw_verdict = "TIE"
    elif re.match(r'^A\b', first_line):
        raw_verdict = "A"
    elif re.match(r'^B\b', first_line):
        raw_verdict = "B"
    else:
        raw_verdict = "UNKNOWN"

    if raw_verdict == "TIE":
        model_result = "TIE"
    elif raw_verdict == "A":
        model_result = "MODEL_WIN" if a_is_model else "HUMAN_WIN"
    elif raw_verdict == "B":
        model_result = "HUMAN_WIN" if a_is_model else "MODEL_WIN"
    else:
        model_result = "UNKNOWN"

    return {
        "task_id":      task_id,
        "sector":       meta.get("sector", ""),
        "occupation":   meta.get("occupation", ""),
        "a_is_model":   a_is_model,
        "raw_verdict":  raw_verdict,
        "model_result": model_result,
        "explanation":  explanation,
        "elapsed_s":    elapsed,
        "image_counts": {
            "ref": len(ref_images),
            "human": len(human_images),
            "model": len(model_images),
        },
    }


# ── Win Rate 汇总 ──────────────────────────────────────────────

def compute_win_rate(results: list) -> dict:
    """Win Rate = (MODEL_WIN + 0.5 * TIE) / total  (OpenAI 论文定义)"""
    valid = [r for r in results if r.get("model_result") in ("MODEL_WIN", "HUMAN_WIN", "TIE")]
    if not valid:
        return {}
    total      = len(valid)
    model_wins = sum(1 for r in valid if r["model_result"] == "MODEL_WIN")
    ties       = sum(1 for r in valid if r["model_result"] == "TIE")
    human_wins = sum(1 for r in valid if r["model_result"] == "HUMAN_WIN")
    win_rate   = (model_wins + 0.5 * ties) / total
    return {
        "total": total, "model_wins": model_wins,
        "ties": ties,   "human_wins": human_wins,
        "win_rate": round(win_rate, 4),
    }


# ── 主程序 ─────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="GDPval 配对比较评分（图片模式）")
    parser.add_argument("--model-name",  default="80A3_0317_upsampling")
    parser.add_argument("--task-id",     help="评单个任务 ID")
    parser.add_argument("--task-index",  type=int, help="评任务索引（0-based）")
    parser.add_argument("--all-success", action="store_true", help="评所有成功且有人类答案的任务")
    parser.add_argument("--resume",      action="store_true", help="断点续跑（跳过已完成任务）")
    parser.add_argument("--output",      help="输出 JSON 文件路径")
    parser.add_argument("--seed",        type=int, default=42, help="随机种子（控制 A/B 顺序）")
    args = parser.parse_args()

    model_name   = args.model_name
    results_path = OUTPUT_DIR / model_name / "results.json"

    if not results_path.exists():
        print(f"找不到 {results_path}")
        return

    with open(results_path) as f:
        eval_results = json.load(f)

    success_tasks = [r for r in eval_results if r.get("success")]

    # 过滤：只保留有人类答案的任务
    tasks_with_human = []
    for t in success_tasks:
        tid = t["task_id"]
        human_dir = TASKS_DIR / tid / "deliverable_files"
        has_human = any(True for f in human_dir.rglob("*") if f.is_file()) if human_dir.exists() else False
        if has_human:
            tasks_with_human.append(t)

    print(f"成功任务: {len(success_tasks)}，其中有人类答案: {len(tasks_with_human)}")

    # 确定要评的任务
    if args.task_id:
        tasks_to_grade = [t for t in tasks_with_human if t["task_id"] == args.task_id]
        if not tasks_to_grade:
            print(f"任务 {args.task_id} 不存在、未成功或无人类答案")
            return
    elif args.task_index is not None:
        if args.task_index >= len(tasks_with_human):
            print(f"索引超出范围（共 {len(tasks_with_human)} 个）")
            return
        tasks_to_grade = [tasks_with_human[args.task_index]]
    elif args.all_success:
        tasks_to_grade = tasks_with_human
    else:
        tasks_to_grade = [tasks_with_human[0]]
        print(f"未指定任务，默认评第一个: {tasks_to_grade[0]['task_id']}")

    # 输出路径
    out_path = args.output or str(OUTPUT_DIR / model_name / "pairwise_grades.json")
    out_file = Path(out_path)

    # 断点续跑
    existing_results = []
    done_ids = set()
    if args.resume and out_file.exists():
        with open(out_file) as f:
            existing_results = json.load(f)
        done_ids = {r["task_id"] for r in existing_results if "error" not in r}
        print(f"断点续跑：已有 {len(done_ids)} 个结果，跳过")

    pending = [t for t in tasks_to_grade if t["task_id"] not in done_ids]

    print(f"模型: {model_name}")
    print(f"裁判: {_JUDGE_MODEL} via ichat (图片模式)")
    print(f"待评分: {len(pending)} 个任务")
    print("-" * 60)

    all_results = list(existing_results)

    for i, task in enumerate(pending):
        task_id = task["task_id"]
        print(f"[{i+1}/{len(pending)}] {task_id}")
        print(f"  职业: {task.get('occupation', 'N/A')}")

        result = grade_task_pairwise(task_id, model_name, seed=args.seed + i)

        if "error" in result:
            print(f"  ❌ 错误: {result['error']}")
        else:
            icon = "✅" if result["model_result"] == "MODEL_WIN" else ("🤝" if result["model_result"] == "TIE" else "❌")
            print(f"  {icon} {result['model_result']}  ({result['elapsed_s']}s)")
            print(f"  {result['explanation'][:150]}")

        all_results.append(result)

        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(all_results, f, ensure_ascii=False, indent=2)

    # 汇总
    stats = compute_win_rate(all_results)
    if stats:
        print("\n" + "=" * 60)
        print(f"模型: {model_name}")
        print(f"裁判: {_JUDGE_MODEL} (图片模式)")
        print(f"评分任务总数: {stats['total']}")
        print(f"  MODEL_WIN:  {stats['model_wins']} ({stats['model_wins']/stats['total']*100:.1f}%)")
        print(f"  TIE:        {stats['ties']}  ({stats['ties']/stats['total']*100:.1f}%)")
        print(f"  HUMAN_WIN:  {stats['human_wins']} ({stats['human_wins']/stats['total']*100:.1f}%)")
        print(f"Win Rate: {stats['win_rate']*100:.1f}%")
        print()
        print("对标 OpenAI 论文（裁判不同，仅供参考）:")
        print("  Claude Opus 4.1: 47.6%  |  GPT-5: 39.0%  |  o3: 35.2%")
        print("  o4-mini: 29.1%          |  GPT-4o: 12.5%")

    print(f"\n结果已保存到: {out_path}")


if __name__ == "__main__":
    main()
