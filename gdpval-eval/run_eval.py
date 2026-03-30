#!/usr/bin/env python3
"""
GDPval-AA 评估主脚本
使用 Stirrup 框架 + Docker 后端执行 GDPval 任务评估

参数配置对齐 Artificial Analysis 官方方法论:
https://artificialanalysis.ai/methodology/intelligence-benchmarking

- max_turns=100（官方: 100轮，第80轮起警告）
- temperature=0（非推理模型）
- max_output_tokens=16384（非推理模型）
- context_summarization_cutoff=0.7（70%上下文使用时触发总结）
- max_retries=30（API 失败最多重试30次）
"""

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from stirrup import Agent
from stirrup.clients.chat_completions_client import ChatCompletionsClient
from stirrup.tools.code_backends.docker import DockerCodeExecToolProvider
from stirrup.tools.web import WebToolProvider
from stirrup.tools.view_image import ViewImageToolProvider

# ============================================================
# 路径常量
# ============================================================
PROJECT_DIR = Path(__file__).parent
TASKS_DIR = PROJECT_DIR / "tasks"
OUTPUT_DIR = PROJECT_DIR / "output"
DOCKERFILE_PATH = PROJECT_DIR / "Dockerfile"
TASK_INDEX_FILE = TASKS_DIR / "task_index.json"

# 多模态文件后缀
MULTIMODAL_EXTS = {
    '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp', '.psd', '.tiff',  # 图片
    '.wav', '.mp3', '.m4a', '.flac', '.ogg', '.aac',                    # 音频
    '.mp4', '.mov', '.avi', '.mkv', '.webm',                            # 视频
    '.step', '.stl', '.dwg',                                            # CAD
}

# ============================================================
# GDPval 评估专用系统提示
# ============================================================
GDPVAL_SYSTEM_PROMPT = """\
You are an expert professional assistant completing real-world work tasks.
You have access to a fully-equipped Linux environment with:
- Python 3.12 with pandas, numpy, openpyxl, python-docx, python-pptx, matplotlib, and many more libraries
- LibreOffice for document conversion
- Tesseract OCR for image text recognition
- FFmpeg for audio/video processing
- Standard shell utilities (wget, curl, jq, etc.)

Instructions:
1. Carefully read the task description and examine all input files
2. Plan your approach before executing
3. Write and execute code to complete the task
4. Save ALL output/deliverable files to /workspace
5. Call the finish tool with the paths to all created files

Important:
- Examine input files first (e.g., use python to read Excel/CSV, use libreoffice to convert documents)
- If creating Excel files, use openpyxl; for Word docs, use python-docx; for PowerPoint, use python-pptx
- Ensure all output files are properly saved and accessible
- Double-check your work before calling finish
"""


def get_model_dir(model_name: str) -> Path:
    """获取模型专属输出目录"""
    # 将模型名中的特殊字符替换为安全字符
    safe_name = model_name.replace("/", "__").replace(":", "_")
    return OUTPUT_DIR / safe_name


def get_results_file(model_name: str) -> Path:
    """获取模型专属结果文件路径"""
    return get_model_dir(model_name) / "results.json"


def load_task_index() -> list[dict]:
    """加载任务索引"""
    if not TASK_INDEX_FILE.exists():
        print(f"❌ 任务索引文件不存在: {TASK_INDEX_FILE}")
        print("请先运行 download_dataset.py 下载数据集")
        sys.exit(1)
    return json.loads(TASK_INDEX_FILE.read_text())


def get_completed_tasks(model_name: str) -> set[str]:
    """获取指定模型已完成的任务 ID 列表（仅 success=True）"""
    results_file = get_results_file(model_name)
    if not results_file.exists():
        return set()
    results = json.loads(results_file.read_text())
    return {r["task_id"] for r in results if r.get("success")}


def get_all_recorded_tasks(model_name: str) -> set[str]:
    """获取指定模型所有已记录的任务 ID（包括失败的）"""
    results_file = get_results_file(model_name)
    if not results_file.exists():
        return set()
    results = json.loads(results_file.read_text())
    return {r["task_id"] for r in results}


def get_multimodal_task_ids() -> set[str]:
    """获取涉及多模态内容的任务 ID 集合"""
    if not TASK_INDEX_FILE.exists():
        return set()
    index = json.loads(TASK_INDEX_FILE.read_text())
    multimodal_ids = set()
    for task in index:
        meta_path = TASKS_DIR / task["task_id"] / "meta.json"
        if not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text())
        ref_exts = {Path(f).suffix.lower() for f in (meta.get("reference_files") or [])}
        deliv_exts = {Path(f).suffix.lower() for f in (meta.get("deliverable_files") or [])}
        if (ref_exts | deliv_exts) & MULTIMODAL_EXTS:
            multimodal_ids.add(task["task_id"])
    return multimodal_ids


def save_result(model_name: str, result: dict):
    """保存单个任务结果到模型专属文件"""
    results_file = get_results_file(model_name)
    results_file.parent.mkdir(parents=True, exist_ok=True)

    results = []
    if results_file.exists():
        results = json.loads(results_file.read_text())

    # 更新或追加
    existing_ids = {r["task_id"]: i for i, r in enumerate(results)}
    if result["task_id"] in existing_ids:
        results[existing_ids[result["task_id"]]] = result
    else:
        results.append(result)

    results_file.write_text(json.dumps(results, ensure_ascii=False, indent=2, default=str))


async def run_single_task(
    task: dict,
    client: ChatCompletionsClient,
    model_name: str,
    max_turns: int,
    context_cutoff: float = 0.7,
    turns_warning: int = 80,
) -> dict:
    """运行单个 GDPval 任务"""
    task_id = task["task_id"]
    model_dir = get_model_dir(model_name)
    task_output_dir = model_dir / task_id
    task_output_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n{'='*60}")
    print(f"📋 任务: {task_id}")
    print(f"   行业: {task['sector']}")
    print(f"   职业: {task['occupation']}")
    print(f"   参考文件: {len(task.get('reference_file_paths', []))} 个")
    print(f"{'='*60}")

    # 创建 Docker 执行环境
    docker_exec = DockerCodeExecToolProvider.from_dockerfile(DOCKERFILE_PATH)

    # 创建 Agent
    agent = Agent(
        client=client,
        name=f"gdpval_{task_id[:8]}",
        tools=[
            docker_exec,
            WebToolProvider(),
            ViewImageToolProvider(),
        ],
        max_turns=max_turns,
        system_prompt=GDPVAL_SYSTEM_PROMPT,
        context_summarization_cutoff=context_cutoff,
        turns_remaining_warning_threshold=turns_warning,
    )

    start_time = time.time()
    result = {
        "task_id": task_id,
        "model": model_name,
        "sector": task["sector"],
        "occupation": task["occupation"],
        "success": False,
        "reason": "",
        "output_files": [],
        "duration_seconds": 0,
        "metadata": {},
    }

    try:
        # 运行 Agent
        async with agent.session(
            output_dir=str(task_output_dir),
            input_files=task.get("reference_file_paths", []),
        ) as session:
            finish_params, history, metadata = await session.run(task["prompt"])

        elapsed = time.time() - start_time

        if finish_params is not None:
            result["success"] = True
            result["reason"] = finish_params.reason
            result["output_files"] = finish_params.paths
        else:
            result["reason"] = "max_turns_reached"

        result["duration_seconds"] = round(elapsed, 2)
        result["metadata"] = {
            "token_usage": metadata.get("token_usage", {}),
        }

        status = "✅ 成功" if result["success"] else "⚠ 未完成"
        print(f"\n{status} | 耗时: {elapsed:.1f}s | 输出文件: {len(result['output_files'])} 个")

    except Exception as e:
        elapsed = time.time() - start_time
        result["reason"] = f"error: {str(e)}"
        result["duration_seconds"] = round(elapsed, 2)
        print(f"\n❌ 错误: {e}")

    return result


async def run_evaluation(
    task_indices: list[int] | None = None,
    resume: bool = True,
    skip_failed: bool = False,
    skip_multimodal: bool = False,
):
    """运行 GDPval 评估"""
    # 读取配置
    base_url = os.getenv("BASE_URL")
    api_key = os.getenv("API_KEY")
    model_name = os.getenv("MODEL_NAME")

    # 对齐 Artificial Analysis 官方参数
    max_turns = int(os.getenv("MAX_TURNS", "100"))
    temperature_str = os.getenv("TEMPERATURE")  # 不设置则使用模型默认值
    max_output_tokens = int(os.getenv("MAX_OUTPUT_TOKENS", "16384"))
    context_cutoff = float(os.getenv("CONTEXT_SUMMARIZATION_CUTOFF", "0.7"))
    turns_warning = int(os.getenv("TURNS_REMAINING_WARNING", "80"))
    shell_timeout = int(os.getenv("SHELL_TIMEOUT", "300"))
    max_retries = int(os.getenv("MAX_RETRIES", "30"))

    if not all([base_url, api_key, model_name]):
        print("❌ 请在 .env 文件中配置以下变量:")
        print("   BASE_URL=https://your-api-endpoint.com/v1")
        print("   API_KEY=sk-your-api-key")
        print("   MODEL_NAME=your-model-name")
        sys.exit(1)

    model_dir = get_model_dir(model_name)
    results_file = get_results_file(model_name)

    print(f"\n🔧 配置信息（对齐 Artificial Analysis 官方参数）:")
    print(f"   API 端点:       {base_url}")
    print(f"   模型:           {model_name}")
    print(f"   最大轮次:       {max_turns} (第{turns_warning}轮起警告)")
    print(f"   温度:           {temperature_str or '模型默认'}")
    print(f"   最大输出Token:  {max_output_tokens}")
    print(f"   上下文总结阈值: {context_cutoff*100:.0f}%")
    print(f"   Shell超时:      {shell_timeout}s")
    print(f"   API最大重试:    {max_retries}次")
    print(f"   输出目录:       {model_dir}")
    print(f"   结果文件:       {results_file}")

    # 创建 LLM 客户端
    extra_kwargs = {"max_tokens": max_output_tokens}
    if temperature_str is not None:
        extra_kwargs["temperature"] = float(temperature_str)

    client = ChatCompletionsClient(
        model=model_name,
        base_url=base_url,
        api_key=api_key,
        max_retries=max_retries,
        kwargs=extra_kwargs,
    )

    # 加载任务
    all_tasks = load_task_index()
    print(f"\n📦 共 {len(all_tasks)} 个任务")

    # 筛选要运行的任务
    if task_indices is not None:
        tasks = [all_tasks[i] for i in task_indices if i < len(all_tasks)]
        print(f"   已选择 {len(tasks)} 个任务")
    else:
        tasks = all_tasks

    # 断点续跑：跳过已完成的任务
    if resume:
        completed = get_completed_tasks(model_name)
        if completed:
            before = len(tasks)
            tasks = [t for t in tasks if t["task_id"] not in completed]
            print(f"   跳过已完成: {before - len(tasks)} 个")

    # 跳过已失败的任务（不重跑）
    if skip_failed:
        all_recorded = get_all_recorded_tasks(model_name)
        before = len(tasks)
        tasks = [t for t in tasks if t["task_id"] not in all_recorded]
        skipped = before - len(tasks)
        if skipped > 0:
            print(f"   跳过已记录(含失败): {skipped} 个")

    # 跳过多模态任务
    if skip_multimodal:
        mm_ids = get_multimodal_task_ids()
        before = len(tasks)
        tasks = [t for t in tasks if t["task_id"] not in mm_ids]
        skipped = before - len(tasks)
        if skipped > 0:
            print(f"   跳过多模态任务: {skipped} 个")

    print(f"   待运行:     {len(tasks)} 个")

    if not tasks:
        print("\n✅ 所有任务已完成！")
        print_model_summary(model_name)
        return

    # 创建输出目录
    model_dir.mkdir(parents=True, exist_ok=True)

    # 逐任务运行
    total = len(tasks)
    success_count = 0
    fail_count = 0

    for i, task in enumerate(tasks):
        print(f"\n{'#'*60}")
        print(f"  进度: [{i+1}/{total}] | 模型: {model_name}")
        print(f"{'#'*60}")

        result = await run_single_task(task, client, model_name, max_turns, context_cutoff, turns_warning)
        save_result(model_name, result)

        if result["success"]:
            success_count += 1
        else:
            fail_count += 1

    # 打印汇总
    print(f"\n{'='*60}")
    print(f"📊 评估完成 | 模型: {model_name}")
    print(f"{'='*60}")
    print(f"  成功: {success_count}")
    print(f"  失败: {fail_count}")
    print(f"  结果文件: {results_file}")
    print(f"  输出目录: {model_dir}")
    print(f"{'='*60}")

    print_model_summary(model_name)


def print_model_summary(model_name: str):
    """打印单个模型的结果汇总"""
    results_file = get_results_file(model_name)
    if not results_file.exists():
        print(f"  ⚠ 模型 {model_name} 暂无结果")
        return

    results = json.loads(results_file.read_text())
    if not results:
        return

    total = len(results)
    success = sum(1 for r in results if r.get("success"))
    total_time = sum(r.get("duration_seconds", 0) for r in results)

    # 按行业统计
    by_sector = {}
    for r in results:
        sector = r.get("sector", "Unknown")
        if sector not in by_sector:
            by_sector[sector] = {"total": 0, "success": 0}
        by_sector[sector]["total"] += 1
        if r.get("success"):
            by_sector[sector]["success"] += 1

    print(f"\n📊 [{model_name}] 结果汇总")
    print(f"  总任务: {total} | 成功: {success} | 成功率: {success/total*100:.1f}%")
    print(f"  总耗时: {total_time:.0f}s ({total_time/60:.1f}min)")
    if total > 0:
        print(f"  平均耗时: {total_time/total:.1f}s/task")

    print(f"\n  按行业统计:")
    for sector, stats in sorted(by_sector.items()):
        rate = stats["success"] / stats["total"] * 100 if stats["total"] > 0 else 0
        print(f"    {sector}: {stats['success']}/{stats['total']} ({rate:.0f}%)")


def print_all_summary():
    """打印所有模型的结果汇总对比"""
    if not OUTPUT_DIR.exists():
        print("⚠ 尚无评估结果")
        return

    # 扫描所有模型目录
    model_dirs = [d for d in OUTPUT_DIR.iterdir() if d.is_dir() and (d / "results.json").exists()]

    if not model_dirs:
        print("⚠ 尚无评估结果")
        return

    print(f"\n{'='*70}")
    print(f"📊 所有模型评估结果汇总")
    print(f"{'='*70}")

    summaries = []
    for model_dir in sorted(model_dirs):
        results_file = model_dir / "results.json"
        results = json.loads(results_file.read_text())
        if not results:
            continue

        model_name = results[0].get("model", model_dir.name)
        total = len(results)
        success = sum(1 for r in results if r.get("success"))
        total_time = sum(r.get("duration_seconds", 0) for r in results)
        avg_time = total_time / total if total > 0 else 0

        # 统计 token
        total_input = 0
        total_output = 0
        for r in results:
            usage_list = r.get("metadata", {}).get("token_usage", [])
            if isinstance(usage_list, list) and usage_list:
                # 取最后一条的累计输入 token
                last = usage_list[-1] if usage_list else ""
                if isinstance(last, str) and "input=" in last:
                    try:
                        parts = last.split()
                        for p in parts:
                            if p.startswith("input="):
                                total_input += int(p.split("=")[1])
                            elif p.startswith("answer="):
                                total_output += int(p.split("=")[1])
                    except (ValueError, IndexError):
                        pass

        summaries.append({
            "model": model_name,
            "total": total,
            "success": success,
            "rate": success / total * 100 if total > 0 else 0,
            "avg_time": avg_time,
            "total_time": total_time,
            "total_input": total_input,
            "total_output": total_output,
        })

    # 打印对比表格
    print(f"\n  {'模型':<30} {'任务':>5} {'成功':>5} {'成功率':>7} {'平均耗时':>10} {'总耗时':>10}")
    print(f"  {'-'*30} {'-'*5} {'-'*5} {'-'*7} {'-'*10} {'-'*10}")
    for s in summaries:
        print(f"  {s['model']:<30} {s['total']:>5} {s['success']:>5} {s['rate']:>6.1f}% {s['avg_time']:>8.1f}s {s['total_time']:>8.0f}s")

    print(f"\n{'='*70}")

    # 打印每个模型的详细信息
    for model_dir in sorted(model_dirs):
        results_file = model_dir / "results.json"
        results = json.loads(results_file.read_text())
        if results:
            model_name = results[0].get("model", model_dir.name)
            print_model_summary(model_name)


def main():
    parser = argparse.ArgumentParser(description="GDPval-AA 评估工具")
    parser.add_argument(
        "--task-index", type=int, default=None,
        help="运行指定索引的单个任务 (0-219)"
    )
    parser.add_argument(
        "--task-range", type=str, default=None,
        help="运行指定范围的任务，如 '0-9' 表示前10个"
    )
    parser.add_argument(
        "--all", action="store_true",
        help="运行全部 220 个任务"
    )
    parser.add_argument(
        "--no-resume", action="store_true",
        help="不跳过已完成的任务，全部重新运行"
    )
    parser.add_argument(
        "--skip-failed", action="store_true",
        help="跳过之前失败的任务，不重跑"
    )
    parser.add_argument(
        "--skip-multimodal", action="store_true",
        help="跳过涉及图片/音频/视频/CAD的多模态任务"
    )
    parser.add_argument(
        "--summary", action="store_true",
        help="打印所有模型的结果汇总"
    )
    parser.add_argument(
        "--model-summary", type=str, default=None,
        help="打印指定模型的结果汇总"
    )

    args = parser.parse_args()

    if args.summary:
        print_all_summary()
        return

    if args.model_summary:
        print_model_summary(args.model_summary)
        return

    # 确定要运行的任务
    task_indices = None

    if args.task_index is not None:
        task_indices = [args.task_index]
    elif args.task_range:
        start, end = args.task_range.split("-")
        task_indices = list(range(int(start), int(end) + 1))
    elif args.all:
        task_indices = None  # None = 全部
    else:
        # 默认跑第一个任务
        print("💡 未指定任务，默认运行第一个任务（验证环境）")
        print("   用 --all 运行全部，--task-index N 运行指定任务")
        print("   用 --task-range 0-9 运行前10个任务")
        task_indices = [0]

    asyncio.run(run_evaluation(
        task_indices=task_indices,
        resume=not args.no_resume,
        skip_failed=args.skip_failed,
        skip_multimodal=args.skip_multimodal,
    ))


if __name__ == "__main__":
    main()
