# -*- coding: utf-8 -*-
"""结果导出与预览工具：CSV、JSON、控制台表格、结果截图。"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path
from typing import Any, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402


def write_csv(path: Path, rows: list[dict[str, Any]], columns: Sequence[str]) -> None:
    """导出 CSV（utf-8-sig，Excel 直接打开不乱码）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    print(f"[输出] CSV  -> {path}")


def write_json(path: Path, rows: list[dict[str, Any]]) -> None:
    """导出 JSON（保留中文）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"[输出] JSON -> {path}")


def print_table(rows: list[dict[str, Any]], columns: Sequence[str], limit: int = 10) -> None:
    """在控制台打印前 N 行，便于快速核对抓取结果。"""
    print("\n========== 抓取结果预览（前 %d 条）==========" % min(limit, len(rows)))
    print(" | ".join(columns))
    print("-" * 100)
    for row in rows[:limit]:
        print(" | ".join(str(row.get(col, ""))[:24] for col in columns))
    print("=" * 100)


def _load_terminal_font(size: int):
    """终端截图使用等宽/宋体风格字体，保证中文不出现方框。"""
    from PIL import ImageFont

    candidates = [
        "C:/Windows/Fonts/simsun.ttc",   # 宋体：最朴素的中文字体
        "C:/Windows/Fonts/consola.ttf",  # Consolas
        "C:/Windows/Fonts/msyh.ttc",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def _fit_line(draw, text: str, font, max_width: int) -> str:
    """按实际像素宽度截断过长的终端输出行。"""
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text + "…"


def render_terminal_image(
    path: Path,
    lines: Sequence[str],
    command: str = "",
    max_lines: int = 55,
    max_width: int = 1300,
) -> None:
    """把真实终端输出渲染成纯白底黑字的「终端截图」。

    不做任何配色、圆角、标题栏装饰；内容来自脚本实际运行的 stdout。
    """
    from PIL import Image, ImageDraw

    config.ensure_dirs()
    font = _load_terminal_font(16)
    line_height = 24
    padding = 12
    content = ([command] if command else []) + list(lines)
    if len(content) > max_lines:
        head = content[:max_lines // 2]
        tail = content[-(max_lines - max_lines // 2 - 1):]
        content = head + ["... (中间输出省略) ..."] + tail

    image = Image.new("RGB", (max_width, padding * 2 + line_height * len(content)), "white")
    draw = ImageDraw.Draw(image)
    text_width = max_width - padding * 2
    for index, line in enumerate(content):
        draw.text(
            (padding, padding + index * line_height),
            _fit_line(draw, str(line).rstrip(), font, text_width),
            fill="#000000",
            font=font,
        )
    image.save(path)
    print(f"[输出] 终端截图 -> {path}")


def _load_font(size: int):
    """加载支持中文的字体。"""
    from PIL import ImageFont

    candidates = [
        "C:/Windows/Fonts/msyh.ttc",   # 微软雅黑
        "C:/Windows/Fonts/simhei.ttf",  # 黑体
        "/System/Library/Fonts/PingFang.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    ]
    for candidate in candidates:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def render_table_image(
    path: Path,
    rows: list[dict[str, Any]],
    columns: Sequence[str],
    widths: Sequence[int],
    title: str,
    limit: int = 10,
    labels: Sequence[str] | None = None,
) -> None:
    """把结果表格绘制成 PNG，作为博客「运行结果」配图。

    labels 是可选的表头显示名（例如用中文短名代替较长的英文字段名）。
    """
    from PIL import Image, ImageDraw

    config.ensure_dirs()
    font = _load_font(14)
    title_font = _load_font(16)
    display_labels = list(labels) if labels else list(columns)
    row_height = 30
    header_height = 30
    padding = 16
    shown = min(limit, len(rows))
    width = sum(widths) + padding * 2
    height = padding * 2 + title_font.size + 12 + header_height + row_height * (shown + 1)

    # 纯白底 + 黑字 + 细灰分隔线，不加任何配色或装饰
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    ink = "#000000"
    rule = "#B0B0B0"
    draw.text((padding, padding), title, fill=ink, font=title_font)

    top = padding * 2 + title_font.size
    draw.line([(padding, top), (width - padding, top)], fill=rule, width=1)
    x = padding
    for label, column_width in zip(display_labels, widths):
        draw.text((x + 4, top + 7), label, fill=ink, font=font)
        x += column_width

    for index, row in enumerate(rows[:shown]):
        y = top + header_height + index * row_height
        draw.line([(padding, y + row_height), (width - padding, y + row_height)],
                  fill="#E0E0E0", width=1)
        x = padding
        for column, column_width in zip(columns, widths):
            # 按列宽估算可容纳字符数，避免文字溢出单元格
            max_chars = max(4, int(column_width / 8))
            text = str(row.get(column, "")).replace("\n", " ")
            if len(text) > max_chars:
                text = text[:max_chars - 1] + "…"
            draw.text((x + 4, y + 7), text, fill=ink, font=font)
            x += column_width

    image.save(path)
    print(f"[输出] PNG  -> {path}")
