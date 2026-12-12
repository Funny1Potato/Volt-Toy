"""供电局日报。仅使用本地字体与传入的头像；VOLT_REPORT_FONT 可指定中文字体文件。"""

from __future__ import annotations

import io
import os
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .avatars import MAX_AVATAR_BYTES
from .fmt import fee_text, kwh_text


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
_PAPER, _INK, _BLUE, _LIGHT, _RULE = "#F7F2EB", "#192E57", "#334EAC", "#7096D1", "#BAD6EB"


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
    )


def _font() -> ImageFont.FreeTypeFont:
    # 能打开不代表有中文。用未分配码位的缺字字形检查固定版面，拒绝空白或方框。
    required = set(
        "供电局日报今日实时昨日刊头条成功次数用电量度预估电费元反噬荣誉榜"
        "本期暂无上榜群友匿名高峰各时段寄语0123456789-./…·VOLTTOYPOWERDAILYHALLOFFAME"
    )
    for path in _fonts():
        try:
            if not path.is_file():
                continue
            font = ImageFont.truetype(str(path), 32, layout_engine=ImageFont.Layout.BASIC)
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
        if row == rows - 2:
            lo = _break_at(text, lo, font, width)
        lines.append(text[:lo].rstrip() + suffix)
        text = text[lo:].lstrip()
    return lines


def _bolt(draw: ImageDraw.ImageDraw, x: int, y: int, size: int) -> None:
    draw.ellipse((x, y, x + size, y + size), fill=_BLUE)
    points = [(53, 13), (76, 13), (54, 44), (74, 44), (31, 89), (44, 55), (26, 55)]
    draw.polygon([(x + dx * size / 100, y + dy * size / 100) for dx, dy in points], fill=_PAPER)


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
                        Image.alpha_composite(Image.new("RGBA", face.size, _RULE), face),
                        (x, y),
                        mask,
                    )
                    return
        except Exception:
            # 单个头像的格式、解码错误不能吞掉整份日报。
            pass
    _bolt(ImageDraw.Draw(image), x, y, size)


def _grid(draw: ImageDraw.ImageDraw) -> None:
    """刊头的输电塔与两侧悬垂的电缆。"""
    cables = {}
    for x, y in ((692, 61), (782, 115)):
        h = 192 - y
        for sign in (-1, 1):
            draw.line((x, y, x + sign * h * 0.16, 192), _LIGHT, 2)
            dx = sign * h * 0.032
            for i in range(1, 5):
                draw.line(
                    (x + i * dx, y + i * h / 5, x - (i + 1) * dx, y + (i + 1) * h / 5), _LIGHT, 2
                )
            for n in (1, 2):
                arm = x + sign * h * (0.16 + n * 0.05)
                top = y + n * h / 5
                draw.line([(x, top), (arm, top), (x, top - h / 12)], _LIGHT, 2)
                draw.line((arm, top, arm, top + 6), _LIGHT, 2)
                if (sign, n) in cables:
                    a, b = cables[sign, n]
                    draw.line(
                        [
                            (a + (arm - a) * t, b + (top + 6 - b) * t + 68 * t * (1 - t))
                            for t in (i / 20 for i in range(21))
                        ],
                        _LIGHT,
                        2,
                    )
                cables[sign, n] = arm, top + 6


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

    @lru_cache(maxsize=24)
    def font(size: int) -> ImageFont.FreeTypeFont:
        return base.font_variant(size=size)

    headline = _wrap(printable(report.headline), font(38), 830, 2)
    tip = _wrap(printable(report.tip), font(30), 770, 2)
    first = 312 + (len(headline) - 1) * 50
    awards = report.awards[:5]
    chart = first + 262 + 88 * max(1, len(awards))
    bottom = chart + 426 + (len(tip) - 1) * 42
    image = Image.new("RGB", (1080, bottom), _PAPER)
    draw = ImageDraw.Draw(image)

    def label(
        x: int,
        y: int,
        value: str,
        size: int,
        color: str = _INK,
        *,
        align: str = "l",
        bold: int = 0,
        width: int = 0,
    ) -> None:
        face = font(size)
        if width:
            value = _wrap(value, face, width, 1)[0]
        _, top, _, end = face.getbbox(value)
        draw.text(
            (x, y - (top + end) // 2), value, color, face, anchor=align + "a", stroke_width=bold
        )

    def rule(y: int, color: str = _RULE, weight: int = 1) -> None:
        draw.line((54, y, 1026, y), color, weight)

    rule(38, _BLUE, 6)
    _bolt(draw, 54, 70, 104)
    label(180, 101, "供电局日报", 78, _BLUE, bold=3)
    label(184, 165, "V O L T   T O Y    /    P O W E R   D A I L Y", 19, _BLUE, width=435)
    _grid(draw)
    draw.rectangle((854, 75, 1026, 119), _BLUE)
    label(940, 97, "今日实时" if report.live else "昨日刊", 26, _PAPER, align="m")
    label(1026, 155, report.day, 32, _BLUE, align="r", bold=1)
    rule(196, _BLUE, 4)
    rule(204, _BLUE)
    draw.rectangle((54, 238, 162, 284), _BLUE)
    label(108, 261, "头条", 29, _PAPER, align="m")
    for i, line in enumerate(headline):
        label(188, 261 + i * 50, line, 38, bold=1)

    draw.rectangle((54, first, 1026, first + 156), _BLUE)
    metrics = (
        ("成功 / 次", str(report.count)),
        ("用电量 / 度", kwh_text(report.kwh)),
        ("预估电费 / 元", fee_text(report.fee)),
        ("反噬 / 次", str(report.backfires)),
    )
    for i, (title, value) in enumerate(metrics):
        x = 54 + i * 243
        if i:
            draw.line((x, first + 32, x, first + 124), _LIGHT, 2)
        label(x + 121, first + 40, title, 26, _PAPER, align="m")
        size = min(56, max(22, int(56 * 216 / font(56).getlength(value))))
        label(x + 121, first + 102, value, size, _PAPER, align="m", bold=1, width=222)

    label(54, first + 217, "荣誉榜", 38, _BLUE, bold=1)
    label(1026, first + 217, "HALL OF FAME", 22, _BLUE, align="r")
    rule(first + 258, _BLUE, 3)
    if not awards:
        label(540, first + 303, "本期暂无上榜群友", 30, align="m")
    for i, award in enumerate(awards):
        y = first + 303 + i * 88
        if i:
            rule(y - 44)
        label(56, y, printable(award.title), 31, _BLUE, bold=1, width=232)
        _portrait(image, 300, y - 30, avatars.get(award.uid))
        name = printable(_name(award))
        if not name.strip(" ·…"):
            name = printable(award.uid) or "匿名群友"
        label(384, y, name, 32, width=392)
        label(1024, y, printable(award.value), 32, align="r", bold=1, width=224)
    rule(chart)

    label(54, chart + 56, "用电高峰", 38, _BLUE, bold=1)
    label(1026, chart + 56, "各时段成功次数 / 次", 25, _BLUE, align="r")
    peak = max(report.slots)
    for i, (period, count) in enumerate(zip(_PERIODS, report.slots, strict=True)):
        x = 135 + i * 162
        y = chart + 244 - round(112 * count / peak) if peak else chart + 244
        if count:
            draw.rectangle((x - 45, y, x + 45, chart + 244), _BLUE if count == peak else _LIGHT)
        label(x, y - 24, str(count), 28, align="m", bold=1, width=150)
        label(x, chart + 275, period, 26, align="m")
    rule(chart + 244, _BLUE, 2)
    rule(chart + 322, _BLUE, 3)
    label(54, chart + 368, "供电局寄语", 29, _BLUE, bold=1)
    for i, line in enumerate(tip):
        label(242, chart + 368 + i * 42, line, 30)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()
