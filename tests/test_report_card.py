from __future__ import annotations

import io
import random
from dataclasses import replace

import pytest
from PIL import Image, ImageChops, ImageFont

from volt_toy_core import report_art, report_card
from volt_toy_core.report_card import Award, Report, render_png, render_text

REPORT = Report(
    "2026-12-11",
    False,
    21,
    8.515,
    4.7,
    "今晚电网忙！",
    (
        Award("供电劳模", "u1", "甲", "6 次"),
        Award("用电大户", "u2", "乙", "8.52 度"),
    ),
    (1, 2, 3, 4, 5, 6),
    "睡前记得关灯。",
    2,
)


def test_text_covers_both_editions_and_six_periods() -> None:
    text = render_text(REPORT)
    assert "昨日" in text and "2026-12-11" in text
    assert "成功 21 次" in text and "反噬 2 次" in text
    assert "用电 8.52 度" in text and "电费约 4.70 元" in text
    assert REPORT.headline in text and REPORT.tip in text
    assert "供电劳模｜甲  6 次" in text and "用电大户｜乙  8.52 度" in text
    for i, count in enumerate(REPORT.slots):
        assert f"{4 * i:02d}-{4 * (i + 1):02d} 时  {count} 次" in text
    live = render_text(replace(REPORT, live=True, awards=(), slots=(0,) * 6))
    assert "今日实时" in live and "昨日" not in live and "暂无上榜" in live
    assert live.count("时  0 次") == 6


def test_text_is_literal_bounded_and_cannot_add_award_rows() -> None:
    noisy = "{uid.__class__}⚡\n冒名\u202e\ud800" + "汉" * 10000
    awards = (
        Award("雷电法王", "id", noisy, "2 次"),
        Award("劳模", "u2", " ", "4 次"),
        *REPORT.awards,
        Award("第五", "5", "五", "5 次"),
        Award("第六", "6", "六", "6 次"),
    )
    text = render_text(replace(REPORT, awards=awards, headline=noisy, tip=noisy))
    assert "{uid.__class__}⚡ 冒名" in text and "\u202e" not in text
    assert "劳模｜u2" in text and "第五" in text and "第六" not in text
    assert len(text.encode("utf-8")) < 2400 and "…" in text
    assert len(text.split("\n荣誉榜\n")[1].split("\n\n")[0].splitlines()) == 5


def test_unusable_font_raises_and_text_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOLT_REPORT_FONT", __file__)  # 本地文件存在，但并非字体
    with pytest.raises(RuntimeError, match="中文字体"):
        render_png(REPORT, {})
    assert REPORT.headline in render_text(REPORT)


def test_rejects_font_full_of_missing_glyphs(monkeypatch: pytest.MonkeyPatch) -> None:
    class NoChinese:
        def getmask(self, char: str) -> bytes:
            return char.encode() if char.isascii() else b"same tofu box"

    monkeypatch.setenv("VOLT_REPORT_FONT", __file__)
    monkeypatch.setattr(ImageFont, "truetype", lambda *args, **kwargs: NoChinese())
    with pytest.raises(RuntimeError, match="VOLT_REPORT_FONT"):
        render_png(REPORT, {})


class _FixedWidth:
    # CI 不一定有中文字体；一个字符固定占一格，复现实测最后一个句号溢出的情况。
    getlength = staticmethod(len)


def test_wrap_does_not_orphan_the_last_period() -> None:
    headline = "土豆申请把头条换成阿白。本报尊重事实，驳回。"
    assert report_card._wrap(headline, _FixedWidth(), len(headline) - 1, 2) == [
        "土豆申请把头条换成阿白。",
        "本报尊重事实，驳回。",
    ]


@pytest.mark.parametrize(
    ("text", "width"),
    [
        ("请签收，回执已寄出。", 5),
        ("他喊「有电！」", 4),
        ("开关合上了？！」", 5),
        ("大家都说（不可能）", 5),
        ("今天第六次。", 5),
        ("句子结束。再来", 4),
    ],
)
def test_wrap_respects_punctuation(text: str, width: int) -> None:
    lines = report_card._wrap(text, _FixedWidth(), width, 2)
    assert all(0 < len(line) <= width for line in lines)
    assert "".join(lines) == text
    assert lines[1][0] not in "，。？！）」" and lines[0][-1] not in "「（"


def test_wrap_still_limits_long_names_and_preserves_short_text() -> None:
    assert report_card._wrap("小明。", _FixedWidth(), 3, 2) == ["小明。"]
    assert report_card._wrap("群友名字太长了", _FixedWidth(), 4, 1) == ["群友名…"]
    assert report_card._wrap("甲" * 20, _FixedWidth(), 5, 2) == ["甲" * 5, "甲" * 4 + "…"]


def test_three_line_news_respects_closing_punctuation_on_each_line() -> None:
    text = "土豆按开关，阿白没事。跳闸。"
    lines = report_card._wrap(text, _FixedWidth(), 5, 3)
    assert len(lines) == 3 and "".join(lines) == text
    assert all(line[0] not in "，。" for line in lines)


def test_paper_is_reproducible_and_does_not_affect_game_rng() -> None:
    state = random.getstate()
    original = report_art.paper(480)
    copy = report_art.paper(480)
    copy.paste("red", (0, 0, 90, 100))
    report_art.meter(copy, 100, "4.83")
    report_art.trace(copy, 220, REPORT.slots)
    assert random.getstate() == state
    assert original.tobytes() == report_art.paper(480).tobytes()
    assert copy.tobytes() != original.tobytes()


@pytest.mark.parametrize(
    ("reading", "digits"),
    [("0.01", "000001"), ("39.86", "003986"), ("12345.67", "1234567")],
)
def test_meter_preserves_integer_and_fractional_digits(reading: str, digits: str) -> None:
    labels = report_art.meter(report_art.paper(300), 0, reading)
    assert "".join(text for _, text, _, _ in labels) == digits
    assert [color for _, _, color, _ in labels] == [report_art.PAPER] * (len(digits) - 2) + [
        report_art.INK,
        report_art.INK,
    ]


def test_trace_handles_tied_peaks_and_zero_activity() -> None:
    page = report_art.paper(300)
    points = report_art.trace(page, 0, (0, 2, 4, 2, 4, 0))
    levels = [y for _, y in points]
    assert levels[0] == levels[5] and levels[1] == levels[3] and levels[2] == levels[4]
    assert levels[0] > levels[1] > levels[2]
    assert page.getpixel(points[2]) == page.getpixel(points[4]) != page.getpixel(points[1])
    flat = report_art.trace(page, 0, (0,) * 6)
    assert {y for _, y in flat} == {levels[0]}


def _avatar() -> bytes:
    buf = io.BytesIO()
    Image.new("RGBA", (200, 100), "red").save(buf, "PNG")
    return buf.getvalue()


def test_bad_avatar_gets_its_own_placeholder_even_without_fonts() -> None:
    image = Image.new("RGB", (180, 60), "white")
    report_card._portrait(image, 0, 0, b"corrupt")
    report_card._portrait(image, 60, 0, None)
    report_card._portrait(image, 120, 0, _avatar())
    assert image.crop((0, 0, 60, 60)).tobytes() == image.crop((60, 0, 120, 60)).tobytes()
    assert image.getpixel((150, 30)) == (255, 0, 0)
    assert image.getpixel((120, 0)) == (255, 255, 255)


@pytest.fixture
def local_font(monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        font = report_card._font()
    except RuntimeError:
        pytest.skip("本机未安装中文字体；无字体回退由独立测试覆盖")
    monkeypatch.setenv("VOLT_REPORT_FONT", str(font.path))


@pytest.mark.usefixtures("local_font")
def test_png_preserves_other_avatars_and_limits_awards() -> None:
    report = replace(REPORT, awards=REPORT.awards * 3)
    raw = render_png(report, {"u1": b"damaged", "u2": _avatar()})
    assert raw == render_png(replace(report, awards=report.awards[:5]), {"u2": _avatar()})
    with Image.open(io.BytesIO(raw)) as image:
        assert image.format == "PNG" and image.mode == "RGB" and image.height > image.width
        # 不写死版面坐标。和全占位图比较，仅第二、四行的同一个人出现红色头像。
        with Image.open(io.BytesIO(render_png(report, {}))) as empty:
            diff = ImageChops.difference(image, empty)
            left, top, right, bottom = diff.getbbox()
            x = (left + right) // 2
            radius = (right - left) // 2
            assert image.getpixel((x, top + radius)) == (255, 0, 0)
            assert image.getpixel((x, bottom - radius)) == (255, 0, 0)
            assert diff.getpixel((x, (top + bottom) // 2)) == (0, 0, 0)


@pytest.mark.usefixtures("local_font")
def test_png_reuses_art_but_not_edition_or_group_data() -> None:
    original = render_png(REPORT, {})
    with Image.open(io.BytesIO(original)) as a:

        def diff(**changes):
            with Image.open(io.BytesIO(render_png(replace(REPORT, **changes), {}))) as b:
                return ImageChops.difference(a, b).getbbox()

        # 单独变更各项，避免日期、章印或头像的变化掩盖曲线没有更新的问题。
        assert diff(day="2026-12-12")[3] < 180
        assert diff(live=True)[3] > a.height - 150
        meter_change = diff(kwh=9.515)
        curve_change = diff(slots=(7, 7, 7, 0, 0, 0))
        assert 180 < meter_change[1] < meter_change[3] < curve_change[1]
        assert curve_change[3] < a.height - 350
    assert original == render_png(REPORT, {})


@pytest.mark.usefixtures("local_font")
def test_png_handles_long_copy_emoji_and_empty_chart() -> None:
    noisy = "{value}⚡👩‍💻\n中\x00" * 10000
    report = replace(REPORT, headline=noisy, tip=noisy, live=True, slots=(0,) * 6)
    for awards in ((), (Award(noisy, "42", noisy, noisy),)):
        raw = render_png(replace(report, awards=awards), {})
        with Image.open(io.BytesIO(raw)) as image:
            image.load()
            assert image.width == 1080 and image.height < 1600
