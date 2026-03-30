#!/usr/bin/env python3
"""
GDPval 数据集下载脚本
从 HuggingFace 下载 openai/gdpval 数据集及其参考文件
"""

import json
import os
import sys
from pathlib import Path

import httpx
from datasets import load_dataset
from tqdm import tqdm

TASKS_DIR = Path(__file__).parent / "tasks"


def download_file(url: str, dest: Path, client: httpx.Client) -> bool:
    """下载单个文件，返回是否成功"""
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            return True  # 已下载，跳过

        resp = client.get(url, follow_redirects=True)
        resp.raise_for_status()
        dest.write_bytes(resp.content)
        return True
    except Exception as e:
        print(f"  ⚠ 下载失败: {dest.name} - {e}")
        return False


def main():
    print("=" * 60)
    print("GDPval 数据集下载工具")
    print("=" * 60)

    # 1. 加载数据集
    print("\n📦 正在从 HuggingFace 加载 openai/gdpval 数据集...")
    try:
        ds = load_dataset("openai/gdpval", split="train")
    except Exception as e:
        print(f"❌ 加载数据集失败: {e}")
        print("请确认网络连接正常，或设置 HF_ENDPOINT 环境变量使用镜像源")
        print("例如: export HF_ENDPOINT=https://hf-mirror.com")
        sys.exit(1)

    print(f"✅ 数据集加载成功，共 {len(ds)} 个任务")

    # 2. 下载参考文件并保存任务元数据
    TASKS_DIR.mkdir(parents=True, exist_ok=True)

    stats = {"total": len(ds), "downloaded": 0, "files_ok": 0, "files_fail": 0}

    with httpx.Client(timeout=60.0) as client:
        for i, task in enumerate(tqdm(ds, desc="下载任务数据")):
            task_id = task["task_id"]
            task_dir = TASKS_DIR / task_id
            task_dir.mkdir(parents=True, exist_ok=True)

            # 保存任务元数据
            meta = {
                "task_id": task_id,
                "sector": task["sector"],
                "occupation": task["occupation"],
                "prompt": task["prompt"],
                "reference_files": task["reference_files"],
                "deliverable_files": task["deliverable_files"],
                "rubric_pretty": task["rubric_pretty"],
                "rubric_json": task["rubric_json"],
            }
            meta_path = task_dir / "meta.json"
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2))

            # 下载参考文件
            ref_dir = task_dir / "reference_files"
            ref_dir.mkdir(exist_ok=True)

            ref_files = task.get("reference_files") or []
            ref_urls = task.get("reference_file_urls") or []

            for fname, url in zip(ref_files, ref_urls):
                if not url:
                    continue
                dest = ref_dir / fname
                ok = download_file(url, dest, client)
                if ok:
                    stats["files_ok"] += 1
                else:
                    stats["files_fail"] += 1

            # 下载标准答案文件（deliverable files）用于后续对比
            deliv_dir = task_dir / "deliverable_files"
            deliv_dir.mkdir(exist_ok=True)

            deliv_files = task.get("deliverable_files") or []
            deliv_urls = task.get("deliverable_file_urls") or []

            for fname, url in zip(deliv_files, deliv_urls):
                if not url:
                    continue
                dest = deliv_dir / fname
                ok = download_file(url, dest, client)
                if ok:
                    stats["files_ok"] += 1
                else:
                    stats["files_fail"] += 1

            stats["downloaded"] += 1

    # 3. 生成任务索引文件
    index = []
    for task in ds:
        task_dir = TASKS_DIR / task["task_id"]
        ref_dir = task_dir / "reference_files"
        ref_file_paths = []
        for fname in (task.get("reference_files") or []):
            fpath = ref_dir / fname
            if fpath.exists():
                ref_file_paths.append(str(fpath))

        index.append({
            "task_id": task["task_id"],
            "sector": task["sector"],
            "occupation": task["occupation"],
            "prompt": task["prompt"],
            "reference_file_paths": ref_file_paths,
            "deliverable_files": task.get("deliverable_files") or [],
        })

    index_path = TASKS_DIR / "task_index.json"
    index_path.write_text(json.dumps(index, ensure_ascii=False, indent=2))

    # 4. 打印统计
    print("\n" + "=" * 60)
    print("📊 下载统计")
    print("=" * 60)
    print(f"  任务总数:     {stats['total']}")
    print(f"  已下载任务:   {stats['downloaded']}")
    print(f"  文件成功:     {stats['files_ok']}")
    print(f"  文件失败:     {stats['files_fail']}")
    print(f"\n  任务目录:     {TASKS_DIR}")
    print(f"  任务索引:     {index_path}")
    print("=" * 60)


if __name__ == "__main__":
    main()
