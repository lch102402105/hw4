# -*- coding: utf-8 -*-
"""一键复现作业①、作业②，并保存真实终端输出（日志 + 朴素终端截图）。

运行：
    py -3.11 run_all.py
    py -3.11 run_all.py --no-mysql          # 本机没有 MySQL 时
    py -3.11 run_all.py --shots-only       # 只根据已有日志重新生成终端截图
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE_DIR))
import config  # noqa: E402
from utils import render_terminal_image  # noqa: E402


def run_task(script: str, arguments: list[str], log_path: Path,
             shot_path: Path, command_text: str) -> bool:
    """执行单个作业脚本，回显并保存终端输出，再渲染纯文本终端截图。"""
    command = [sys.executable, str(BASE_DIR / script), *arguments]
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    print(f"\n===== 开始运行：{command_text} =====")
    result = subprocess.run(
        command, cwd=str(BASE_DIR), env=env,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    output = f"PS {BASE_DIR}> {command_text}\n" + result.stdout
    if result.stderr.strip():
        output += "\n[stderr]\n" + result.stderr
    log_path.write_text(output, encoding="utf-8")
    print(output)
    print(f"===== 结束运行：退出码 {result.returncode}，日志 {log_path} =====")

    render_terminal_image(shot_path, output.splitlines(), max_lines=55)
    return result.returncode == 0


def main() -> int:
    """入口：依次运行两个作业，最后汇总终端截图。"""
    parser = argparse.ArgumentParser(description="一键运行第四次作业①与作业②")
    parser.add_argument("--pages", type=int, default=2, help="作业①每板块页数")
    parser.add_argument("--max-courses", type=int, default=3, help="作业②每关键词课程数")
    parser.add_argument("--no-mysql", action="store_true", help="不连接 MySQL")
    parser.add_argument("--shots-only", action="store_true",
                        help="不重跑爬虫，只用已有日志重新生成终端截图")
    args = parser.parse_args()

    config.ensure_dirs()
    common = ["--no-mysql"] if args.no_mysql else []
    tasks = [
        (
            "作业1/eastmoney_selenium.py",
            ["--pages", str(args.pages), *common],
            config.OUTPUT_DIR / "terminal_task1.log",
            config.IMAGE_DIR / "06_terminal_task1.png",
            f"py -3.11 作业1/eastmoney_selenium.py --pages {args.pages}",
        ),
        (
            "作业2/icourse163_selenium.py",
            ["--max-courses", str(args.max_courses), *common],
            config.OUTPUT_DIR / "terminal_task2.log",
            config.IMAGE_DIR / "07_terminal_task2.png",
            f"py -3.11 作业2/icourse163_selenium.py --max-courses {args.max_courses}",
        ),
    ]

    if args.shots_only:
        for _, _, log_path, shot_path, _ in tasks:
            if log_path.exists():
                render_terminal_image(
                    shot_path, log_path.read_text(encoding="utf-8").splitlines(),
                    max_lines=55,
                )
        return 0

    success = True
    for script, arguments, log_path, shot_path, command_text in tasks:
        success = run_task(script, arguments, log_path, shot_path, command_text) and success

    print("\n===== 产物 =====")
    for path in sorted(config.OUTPUT_DIR.glob("*")):
        print(f"  {path}")
    for path in sorted(config.IMAGE_DIR.glob("*.png")):
        print(f"  {path}")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
