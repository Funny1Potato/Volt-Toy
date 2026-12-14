"""供电局日报。仅使用本地字体与传入的头像；VOLT_REPORT_FONT 可指定中文字体文件。"""

from __future__ import annotations

import io
import os
import unicodedata
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .avatars import MAX_AVATAR_BYTES
from .fmt import fee_text, kwh_text
from .report_art import COPPER, INK, MUTED, PAPER, RULE, TEAL, logo, meter, paper, trace


@dataclass(frozen=True)
class Award:
    title: str
    uid: str
    name: str
    value: str


@dataclass(frozen=True)
class Report:
    day: str
    live: bool
    count: int
    kwh: float
    fee: float
    headline: str
    awards: tuple[Award, ...]
    slots: tuple[int, ...]
    tip: str
    backfires: int


_PERIODS = tuple(f"{hour:02d}-{hour + 4:02d}" for hour in range(0, 24, 4))


def _clean(value: str, limit: int = 160) -> str:
    # 只展示字面内容，不把昵称当模板；去掉控制符，防止换行冒充其他榜项。
    truncated = len(value) > limit
    value = unicodedata.normalize("NFC", value[:limit])
    value = " ".join(value.split())
    value = "".join(c for c in value if c.isprintable() or c == "\u200d")
    return value[: limit - 1] + "…" if truncated and value else value


def _name(award: Award) -> str:
    return _clean(award.name, 48) or _clean(award.uid, 48) or "匿名群友"


def render_text(report: Report) -> str:
    """不探测字体或读取头像的纯文字版。"""
    lines = [
        f"供电局日报 · {'今日实时' if report.live else '昨日'} · {report.day}",
        f"头条｜{_clean(report.headline)}",
        f"成功 {report.count} 次 · 用电 {kwh_text(report.kwh)} 度",
        f"电费约 {fee_text(report.fee)} 元 · 反噬 {report.backfires} 次",
        "\n荣誉榜",
    ]
    for award in report.awards[:5]:
        lines.append(f"{_clean(award.title, 24)}｜{_name(award)}  {_clean(award.value, 32)}")
    if not report.awards:
        lines.append("本期暂无上榜群友")
    lines.append("\n用电高峰 · 各时段成功次数")
    for period, count in zip(_PERIODS, report.slots, strict=True):
        lines.append(f"{period} 时  {count} 次")
    lines.append(f"\n供电局寄语｜{_clean(report.tip)}")
    return "\n".join(lines)


def _fonts() -> tuple[Path, ...]:
    if path := os.environ.get("VOLT_REPORT_FONT"):
        return (Path(path).expanduser(),)
    windows = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    return (
        windows / "NotoSansSC-VF.ttf",
        windows / "msyh.ttc",
        windows / "simhei.ttf",
        windows / "simsun.ttc",
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc"),
        Path("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
        Path("/System/Library/Fonts/STHeiti Light.ttc"),
        windows / "NotoSerifSC-VF.ttf",
        Path("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"),
        Path("/usr/share/fonts/noto-cjk/NotoSerifCJK-Regular.ttc"),
        Path("/usr/share/fonts/google-noto-cjk/NotoSerifCJK-Regular.ttc"),
        Path("/System/Library/Fonts/Supplemental/Songti.ttc"),
    )


def _font() -> ImageFont.FreeTypeFont:
    # 能打开不代表有中文。用未分配码位的缺字字形检查固定版面，拒绝空白或方框。
    required = set(
        "供电局日报今日实时昨日结算成功次数用电量度电费约元反噬群聊抄表单"
        "本期暂无上榜群友匿名值班记录分曲线每小时称号员留言已星期一二三四五六"
        "0123456789-./…·VOLTTOYkWh"
    )
    for path in _fonts():
        try:
            if not path.is_file():
                continue
            # Noto CJK 合集第 0 面是日文，第 2 面是简体中文。
            index = 2 if path.name in {"NotoSerifCJK-Regular.ttc", "NotoSansCJK-Regular.ttc"} else 0
            font = ImageFont.truetype(
                str(path), 32, index=index, layout_engine=ImageFont.Layout.BASIC
            )
            missing = bytes(font.getmask("\uffff"))
            if all(bytes(font.getmask(c)) not in (b"", missing) for c in required):
                return font
        except (OSError, ValueError):
            continue
    raise RuntimeError("未找到可用的中文字体，请设置 VOLT_REPORT_FONT 或改用 render_text")


_NO_START = "，。？！、：；…）》】」』〉”’％,.?!:;)]}%"
_NO_END = "（《【「『〈“‘([{"


def _break_at(text: str, limit: int, font: ImageFont.FreeTypeFont, width: int) -> int:
    """两行能排完时优先沿句读平衡分行；很长的文本则尽量用满首行。"""
    legal = []
    for pos in range(limit, 0, -1):
        left = text[:pos].rstrip()
        right = text[pos:].lstrip()
        if left and right and left[-1] not in _NO_END and right[0] not in _NO_START:
            legal.append(pos)
    if not legal:
        return limit  # 纯标点或特别窄的区域仍需保持宽度上限
    best = legal[0]
    if font.getlength(text[best:].lstrip()) > width:
        return best

    # 先避开孤字尾行，再尽量不拆开完整句子。保留空格内侧的禁则检查。
    def score(pos: int) -> tuple[bool, bool, float]:
        left, right = text[:pos].rstrip(), text[pos:].lstrip()
        a, b = font.getlength(left), font.getlength(right)
        return min(a, b) < max(a, b) / 3, left[-1] not in "。！？；，：、」』”", abs(a - b)

    return min((p for p in legal if font.getlength(text[p:].lstrip()) <= width), key=score)


def _wrap(text: str, font: ImageFont.FreeTypeFont, width: int, rows: int) -> list[str]:
    """按实际字宽折行，最后一行保留省略号的位置。"""
    lines = []
    for row in range(rows):
        if font.getlength(text) <= width:
            lines.append(text)
            break
        suffix = "…" if row == rows - 1 else ""
        lo, hi = 0, len(text)
        while lo + 1 < hi:
            mid = (lo + hi) // 2
            if font.getlength(text[:mid] + suffix) <= width:
                lo = mid
            else:
                hi = mid
        if row < rows - 1:
            lo = _break_at(text, lo, font, width)
        lines.append(text[:lo].rstrip() + suffix)
        text = text[lo:].lstrip()
    return lines


def _portrait(image: Image.Image, x: int, y: int, raw: bytes | None) -> None:
    size = 60
    if raw and len(raw) <= MAX_AVATAR_BYTES:
        try:
            with Image.open(io.BytesIO(raw)) as src:
                if src.width * src.height <= 16_000_000:
                    face = ImageOps.fit(src.convert("RGBA"), (size, size), Image.Resampling.LANCZOS)
                    mask = Image.new("L", (size, size))
                    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)
                    image.paste(
                        Image.alpha_composite(Image.new("RGBA", face.size, PAPER), face),
                        (x, y),
                        mask,
                    )
                    return
        except Exception:
            # 单个头像的格式、解码错误不能吞掉整份日报。
            pass
    draw = ImageDraw.Draw(image)
    draw.ellipse((x, y, x + size - 1, y + size - 1), "#E3F0EA", RULE, 2)
    bolt = [(33, 10), (16, 34), (28, 34), (24, 51), (44, 24), (31, 24)]
    draw.polygon([(x + u, y + v) for u, v in bolt], TEAL)


def _stamp(image: Image.Image, y: int, face: ImageFont.FreeTypeFont, live: bool) -> None:
    """存根上的抄表章，实时读数与昨日结算分开标记。"""
    mark = Image.new("RGBA", (216, 88))
    d = ImageDraw.Draw(mark)
    ink = "#4A8880"
    d.rounded_rectangle((3, 3, 212, 84), 9, outline=ink, width=4)
    d.rounded_rectangle((10, 10, 205, 77), 4, outline=ink, width=1)
    value = "已抄表" if live else "已结算"
    _, top, _, bottom = face.getbbox(value)
    d.text((123, 44 - (top + bottom) // 2), value, ink, face, anchor="ma")
    d.line([(26, 44), (37, 56), (55, 30)], ink, 6, joint="curve")
    mark = mark.rotate(7, resample=Image.Resampling.BICUBIC, expand=True)
    image.paste(mark, (1000 - mark.width, y - mark.height // 2), mark)


def render_png(report: Report, avatars: dict[str, bytes]) -> bytes:
    """返回 RGB PNG；无中文字体时抛出 RuntimeError，调用方应回退到 render_text。"""
    base = _font()
    missing = bytes(base.getmask("\uffff"))

    @lru_cache(maxsize=256)
    def glyph(c: str) -> str:
        if c.isascii() or bytes(base.getmask(c)) not in (b"", missing):
            return c
        return "·"

    def printable(value: str) -> str:
        return "".join(
            glyph(c) for c in _clean(value) if unicodedata.category(c) not in {"Cf", "Mn"}
        )

    try:
        axes = base.get_variation_axes()
    except (OSError, NotImplementedError, AttributeError):  # 静态字体或不支持可变字重的 FreeType
        axes = []
    weight_axis = next((a for a in axes if a["name"] == b"Weight"), None)

    @lru_cache(maxsize=32)
    def font(size: int, weight: int = 550) -> ImageFont.FreeTypeFont:
        face = base.font_variant(size=size)
        if weight_axis:
            weights = [a["default"] for a in axes]
            weights[axes.index(weight_axis)] = min(
                weight_axis["maximum"], max(weight_axis["minimum"], weight)
            )
            face.set_variation_by_axes(weights)
        return face

    day = date.fromisoformat(report.day)
    headline = _wrap(printable(report.headline), font(34), 738, 3)
    tip = _wrap(printable(report.tip), font(29), 666, 2)
    awards = report.awards[:5]
    chart = 658 + (len(headline) - 1) * 48
    board = chart + 294
    stub = board + 66 + 90 * max(1, len(awards))
    bottom = stub + 158 + (len(tip) - 1) * 42
    image = paper(bottom)
    draw = ImageDraw.Draw(image)

    def label(
        x: int,
        y: int,
        value: str,
        size: int,
        color: str = INK,
        *,
        align: str = "l",
        weight: int = 550,
        width: int = 0,
    ) -> None:
        face = font(size, weight)
        if width:
            value = _wrap(value, face, width, 1)[0]
        _, top, _, end = face.getbbox(value)
        stroke = 0 if weight_axis or weight < 650 or size < 30 else max(1, size // 36)
        draw.text(
            (x, y - (top + end) // 2), value, color, face, anchor=align + "a", stroke_width=stroke
        )

    def fit(value: str, size: int, width: int) -> int:
        length = font(size, 700).getlength(value)
        return max(22, int(size * width / length)) if length > width else size

    # 抄表日期取统计日，查历史记录时也不使用当前机器日期。
    emblem = logo()
    image.paste(emblem, (76, 49), emblem)
    label(200, 78, "供电局日报", 66, weight=850)
    label(203, 137, "V O L T  T O Y   /   群聊抄表单", 22, TEAL, width=410)
    label(1000, 80, day.strftime("%Y.%m.%d"), 42, align="r", weight=700)
    label(837, 136, "星期" + "一二三四五六日"[day.weekday()], 26, MUTED, align="r")
    draw.ellipse((866, 130, 878, 142), TEAL if report.live else MUTED)
    label(1000, 136, "今日实时" if report.live else "昨日结算", 26, TEAL, align="r", weight=650)

    # 读数窗只展示当天电量，右侧三项保持原有计费和记账口径。
    for x, value, color, size in meter(image, 186, kwh_text(report.kwh)):
        label(x, 326, value, fit(value, size, 450), color, align="m", weight=700, width=450)
    label(124, 235, "本群用电量", 32, weight=700)
    label(608, 235, "kWh / 度", 25, MUTED, align="r")
    entries = (
        ("成功", f"{report.count} 次"),
        ("反噬", f"{report.backfires} 次"),
        ("电费", f"约 {fee_text(report.fee)} 元"),
    )
    for i, (title, value) in enumerate(entries):
        y = 248 + i * 74
        label(678, y, title, 29, MUTED)
        label(950, y, value, fit(value, 36, 198), align="r", weight=700, width=198)

    draw.rounded_rectangle((82, 501, 89, 538), 3, COPPER)
    label(106, 519, "值班记录", 31, COPPER, weight=700)
    for i, line in enumerate(headline):
        label(261, 519 + i * 48, line, 34)

    # 曲线纵轴是成功次数，不用度数或预估电费推测单个时段的负荷。
    draw.line((80, chart - 82, 1000, chart - 82), RULE, 2)
    label(80, chart - 32, "分时曲线", 38, weight=750)
    label(1000, chart - 32, "每 4 小时成功次数", 26, MUTED, align="r")
    points = trace(image, chart, report.slots)
    peak = max(report.slots)
    for (x, y), period, count in zip(points, _PERIODS, report.slots, strict=True):
        color = COPPER if count and count == peak else INK
        # 让网格线在读数两侧断开，避免穿过数字。
        number = str(count)
        size = fit(number, 31, 108)
        half = min(54, round(font(size, 700).getlength(number) / 2)) + 5
        draw.rectangle((x - half, y - 53, x + half, y - 19), PAPER)
        label(x, y - 36, number, size, color, align="m", weight=700, width=108)
        label(x, chart + 226, period, 27, MUTED, align="m")

    label(80, board, "上榜群友", 38, weight=750)
    label(534, board, "称号", 27, MUTED)
    label(1000, board, "记录", 27, MUTED, align="r")
    draw.line((80, board + 42, 1000, board + 42), TEAL, 3)
    if not awards:
        label(540, board + 87, "本期暂无上榜群友", 32, MUTED, align="m")
    for i, award in enumerate(awards):
        y = board + 87 + i * 90
        if i:
            draw.line((80, y - 45, 1000, y - 45), RULE, 1)
        _portrait(image, 82, y - 30, avatars.get(award.uid))
        name = printable(_name(award))
        if not name.strip(" ·…"):
            name = printable(award.uid) or "匿名群友"
        label(166, y, name, 33, width=344)
        label(534, y, printable(award.title), 32, TEAL, width=180)
        value = printable(award.value)
        label(1000, y, value, fit(value, 35, 256), align="r", weight=700, width=256)

    draw.rectangle((41, stub, 1037, bottom), "#ECF4EE")
    for x in range(46, 1028, 24):
        draw.line((x, stub, x + 12, stub), "#90ABA4", 2)
    label(80, stub + 47, "抄表员留言", 27, TEAL, weight=700)
    for i, line in enumerate(tip):
        label(80, stub + 99 + i * 42, line, 29)
    _stamp(image, (stub + bottom) // 2, font(37, 700), report.live)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()
