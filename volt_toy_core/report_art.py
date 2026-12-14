"""抄表单的走纸孔、计度器和记录曲线。只缓存不含群数据的印刷底图。"""

from __future__ import annotations

from functools import lru_cache
from itertools import pairwise

from PIL import Image, ImageDraw, ImageOps

PAPER = "#FAFBF6"
INK = "#1B373B"
TEAL = "#176D69"
MUTED = "#536E70"
RULE = "#C5D7D2"
COPPER = "#AD572F"


def paper(height: int) -> Image.Image:
    """两侧是连续打印纸的孔带，底部留一联抄表员留言。"""
    page = Image.new("RGB", (1080, height), PAPER)
    d = ImageDraw.Draw(page)
    for x, edge in ((20, 40), (1059, 1039)):
        d.rectangle((x - 20, 0, x + 20, height), "#EFF4EE")
        for y in range(0, height, 16):
            d.line((edge, y, edge, y + 7), "#B7CEC7", 2)
        count = height // 55
        for i in range(count):
            y = round((i + 0.5) * height / count)
            d.ellipse((x - 8, y - 8, x + 8, y + 8), "#C6D6D1")
            d.arc((x - 8, y - 8, x + 8, y + 8), 190, 345, "#ABC1BB", 2)
    return page


@lru_cache(maxsize=1)
def logo() -> Image.Image:
    """三道电流线环绕负形闪电的局标。"""
    art = Image.new("RGBA", (360, 360))
    d = ImageDraw.Draw(art)
    d.ellipse((9, 9, 351, 351), TEAL)
    for x, y, end in ((0, 128, 127), (0, 168, 105), (0, 208, 83)):
        d.polygon([(x, y), (end, y), (end - 12, y + 20), (x, y + 20)], PAPER)
    d.polygon(
        [(197, 52), (263, 52), (188, 156), (265, 156), (125, 315), (166, 205), (98, 205)], PAPER
    )
    return art.resize((100, 100), Image.Resampling.LANCZOS)


def _gradient(size: tuple[int, int], start: str, end: str) -> Image.Image:
    return ImageOps.colorize(Image.linear_gradient("L").resize(size), start, end)


@lru_cache(maxsize=1)
def _housing() -> Image.Image:
    """浅青搪瓷外壳，左边为计度窗，右边为本次抄表的其他读数。"""
    shell = Image.new("RGB", (920, 278), PAPER)
    d = ImageDraw.Draw(shell)
    d.rounded_rectangle((0, 4, 919, 277), 24, "#C2D3CE")
    d.rounded_rectangle((0, 0, 919, 272), 24, "#E1EEE9", "#A6C3BB", 2)
    d.rounded_rectangle((4, 4, 915, 268), 21, outline="#F6FAF6", width=2)
    for x in (25, 894):
        for y in (24, 248):
            d.ellipse((x - 8, y - 8, x + 8, y + 8), "#BED3CD", "#92ADA7", 1)
            d.line((x - 4, y + 4, x + 4, y - 4), "#7D9D96", 2)
    d.line((562, 35, 562, 237), "#B1CCC4", 2)
    d.line((564, 35, 564, 237), "#F6FBF8", 2)
    for y in (99, 173):
        d.line((598, y, 870, y), "#B8CFC9", 2)
    # 窄缝下方的标线模拟老电表转盘，不编码额外统计值。
    for i in range(61):
        x = 46 + i * 8
        length = 16 if i % 5 == 0 else 8
        d.line((x, 218, x, 218 + length), "#799D94", 2)
    d.polygon([(276, 241), (286, 224), (296, 241)], COPPER)
    return shell


def meter(page: Image.Image, top: int, reading: str) -> list[tuple[int, str, str, int]]:
    """绘制滚轮，返回每个字的横坐标、内容、墨色、字号；整数位随读数扩展。"""
    page.paste(_housing(), (80, top))
    d = ImageDraw.Draw(page)
    left, y = 124, top + 84
    d.rounded_rectangle((left - 5, y - 5, left + 489, y + 117), 12, "#91ACA6")
    d.rounded_rectangle((left - 2, y - 2, left + 486, y + 114), 10, "#132F31")
    whole, fraction_digits = reading.split(".")
    digits = whole.zfill(4) + fraction_digits
    # 超长读数改用整窗显示，避免过多分格挤压字形。
    if len(digits) > 11:
        return [(366, reading, PAPER, 52)]
    step = 464 / len(digits)
    size = min(88, int(step * 1.14))
    labels = []
    for i, digit in enumerate(digits):
        fraction = i >= len(digits) - 2
        x = left + round(i * step) + (20 if fraction else 0)
        width = round((i + 1) * step) - round(i * step)
        if i == len(digits) - 2:
            dot = y + 56 + round(0.38 * size)
            d.ellipse((x - 17, dot - 6, x - 4, dot + 7), PAPER)
        dark, light = ("#AACBC1", "#F3F8F0") if fraction else ("#183335", "#36595B")
        surface = _gradient((width - 4, 54), dark, light)
        page.paste(surface, (x + 2, y + 2))
        page.paste(ImageOps.flip(surface), (x + 2, y + 56))
        labels.append((x + width // 2, digit, INK if fraction else PAPER, size))
    return labels


def trace(page: Image.Image, top: int, slots: tuple[int, ...]) -> list[tuple[int, int]]:
    """每个采样点表示一个四小时时段；段间单调插值，不产生虚假的峰谷。"""
    peak = max(slots)
    points = [
        (70 + 156 * i, 188 - round(128 * n / peak) if peak else 188) for i, n in enumerate(slots)
    ]
    line = []
    for (x0, y0), (x1, y1) in pairwise(points):
        for x in range(x0, x1):
            t = (x - x0) / (x1 - x0)
            line.append((x, y0 + (y1 - y0) * t * t * (3 - 2 * t)))
    line.append(points[-1])
    # 在单独的画布上抗锯齿，避免对整张长图做三倍放大。
    plot = Image.new("RGB", (920 * 3, 210 * 3), PAPER)
    d = ImageDraw.Draw(plot)
    path = [(3 * x, round(3 * y)) for x, y in line]
    d.polygon([*path, (path[-1][0], 564), (path[0][0], 564)], "#DFEFE8")
    for y in range(28, 189, 32):
        d.line((0, y * 3, plot.width, y * 3), "#D7E4DF", 3)
    for x, _ in points:
        for y in range(28, 188, 8):
            d.line((x * 3, y * 3, x * 3, y * 3 + 10), "#B7CFC6", 3)
    d.line(path, TEAL, 15)
    for (x, y), count in zip(points, slots, strict=True):
        high = count == peak and peak > 0
        x, y = 3 * x, 3 * y
        r = 34 if high else 25
        d.ellipse(
            (x - r, y - r, x + r, y + r), COPPER if high else PAPER, PAPER if high else TEAL, 10
        )
    page.paste(plot.resize((920, 210), Image.Resampling.LANCZOS), (80, top))
    return [(80 + x, top + y) for x, y in points]
