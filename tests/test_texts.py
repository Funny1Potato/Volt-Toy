from __future__ import annotations

import random
import string

import pytest

from volt_toy_core import texts
from volt_toy_core.texts import (
    INFO_TEXT,
    MISSING_TEXT,
    POOLS,
    RANK_TITLES,
    TIER_TEXTS,
    pick,
    render,
)

ZAP = {"actor", "target", "v", "ah", "kwh", "tier", "combo", "fee"}
NEWS = {"actor", "target", "time", "kwh", "tier", "count", "seconds"}
POOL_FIELDS = {
    **dict.fromkeys(TIER_TEXTS, ZAP),
    "self": ZAP,
    "backfire": {"actor", "target"},
    "backfire_big": {"actor", "target"},
    "backfire_again": {"actor", "target", "backfires"},
    "backfire_jackpot": {"actor", "target"},
    "combo": set(),
    "crit": set(),
    "revenge": ZAP | {"seconds"},
    "night": ZAP,
    "mutual": ZAP,
    "over_cap": {"actor", "target", "cap", "n", "fail", "total"},
    "immune": {"actor", "target", "cap"},
    "overload": {"actor", "target", "m", "s"},
    "quota": {"actor", "target", "quota", "used"},
    "cooldown": {"actor", "target", "s"},
    "bot": {"actor", "target"},
    "empty": set(),
    "clear": {"actor", "name", "n", "total"},
    "news_backfire": NEWS - {"seconds", "count"},
    "news_mutual": {"actor", "target", "count"},
    "news_peak": {"target", "time", "tier", "kwh"},
    "news_overload": {"actor", "count"},
    "news_revenge": NEWS - {"count"},
    "news_night": {"target", "time", "tier", "kwh"},
    "news_empty": set(),
    "news_tip": set(),
}


def fields_of(template: str) -> set[str]:
    return {field for _, field, _, _ in string.Formatter().parse(template) if field}


def test_pool_sizes_and_unique_templates() -> None:
    # 旧版五档共 44 条，其他池共 60 条。修订旧句不计入新增数。
    for name, previous in {"静电": 10, "家用": 10, "工业": 8, "高压": 8, "雷击": 8}.items():
        assert len(TIER_TEXTS[name]) >= previous + 15
    assert len(POOLS["self"]) >= 6 + 20
    assert len(POOLS["backfire"]) >= 30
    assert len(POOLS["backfire_big"]) >= 15
    assert len(POOLS["backfire_again"]) >= 8
    assert len(POOLS["backfire_jackpot"]) >= 8
    assert len(POOLS["combo"]) + len(POOLS["crit"]) >= 8 + 6 + 25
    for name in ("overload", "immune", "over_cap"):
        assert len(POOLS[name]) >= 6 + 10
    for name in ("revenge", "night", "mutual"):
        assert len(POOLS[name]) >= 10
    for name in POOL_FIELDS:
        if name.startswith("news_"):
            assert len(POOLS[name]) >= (10 if name == "news_tip" else 5)
    pools = TIER_TEXTS | POOLS
    assert pools.keys() == POOL_FIELDS.keys()
    templates = [line.strip() for pool in pools.values() for line in pool]
    assert len(templates) == len(set(templates)) >= 104 + 270 + 16


def test_every_pool_renders_with_its_own_fields() -> None:
    used = set()
    for name, pool in (TIER_TEXTS | POOLS).items():
        allowed = POOL_FIELDS[name]
        values = {field: f"<{field}>" for field in allowed}
        for template in pool:
            fields = fields_of(template)
            assert bool(fields) == bool(allowed), (name, template)
            assert fields <= allowed, (name, fields - allowed, template)
            result = render(template, **values)
            assert result and "{" not in result and "}" not in result
            assert all(values[field] in result for field in fields)
            used.update(fields)
    assert ZAP | NEWS | {"backfires"} <= used


def test_roles_and_pool_specific_values() -> None:
    required = {
        "self": {"actor"},
        "backfire": {"actor"},
        "backfire_big": {"actor"},
        "backfire_again": {"actor"},
        "backfire_jackpot": {"actor"},
        "overload": {"m", "s"},
        "revenge": {"seconds", "target"},
        "mutual": {"actor", "target"},
        "news_backfire": {"actor", "target"},
        "news_mutual": {"actor", "target", "count"},
        "news_peak": {"target", "kwh"},
        "news_overload": {"actor", "count"},
        "news_revenge": {"actor", "target", "seconds"},
        "news_night": {"target"},
    }
    for name, fields in required.items():
        for template in POOLS[name]:
            assert fields <= fields_of(template), (name, template)


def test_dialogue_spacing_and_length() -> None:
    for pool in (TIER_TEXTS | POOLS).values():
        for line in pool:
            for key in ("{actor}", "{target}", "{name}", "{tier}"):
                assert f" {key}" not in line and f"{key} " not in line
            assert len(line.splitlines()) <= 3
            assert all(part.strip() for part in line.splitlines())
    assert render("{actor}：{target}呢？", actor="A B", target="小 白") == "A B：小 白呢？"


def test_no_fixed_settings_or_guaranteed_upgrades() -> None:
    assert all("380V" not in line for line in TIER_TEXTS["工业"])
    assert all("0.8 倍" not in line for line in POOLS["self"])
    assert all("60 秒内 10 次" not in line for line in POOLS["overload"])
    for line in POOLS["combo"] + POOLS["crit"]:
        assert not any(word in line for word in ("升档", "翻档", "跳了一级", "第二下"))


def test_static_templates_render() -> None:
    assert render(MISSING_TEXT, name="小满")
    for template in RANK_TITLES.values():
        assert "TOP5" in render(template, limit=5)
    info = render(
        INFO_TEXT, name="小满", n=12, fail=3, day_n=5, day_fail=1, total="4.00", fee="2.20"
    )
    assert info == (
        "小满：共 12 次，其中 3 次失败；今日 5 次（失败 1）；实际计量 4.00 度，约 2.20 元。"
    )


def test_render_rejects_missing_field() -> None:
    with pytest.raises(KeyError, match="seconds, target"):
        render("{actor} 隔了 {seconds} 秒回电给 {target}", actor="小满")


def test_pick_sliding_window_including_small_pools(monkeypatch: pytest.MonkeyPatch) -> None:
    texts.reset_recent()
    monkeypatch.setitem(POOLS, "single", ("唯一一条",))
    monkeypatch.setitem(POOLS, "pair", ("第一条", "第二条"))
    rng = random.Random(1)
    for name, pool in (TIER_TEXTS | POOLS).items():
        window = min(5, len(pool) - 1)
        history = []
        for _ in range(40):
            line = pick(name, rng=rng, scope="群甲")
            assert line in pool
            if window:
                assert line not in history[-window:], (name, line)
            history.append(line)


def test_pick_is_scoped_by_group_and_pool(monkeypatch: pytest.MonkeyPatch) -> None:
    texts.reset_recent()
    # 使用相同候选和种子：不同群或不同池都应当能抽到同一句。
    monkeypatch.setitem(POOLS, "same", TIER_TEXTS["雷击"])
    first = texts.pick_tier("雷击", rng=random.Random(7), scope="群甲")
    assert first in TIER_TEXTS["雷击"]
    assert pick("雷击", rng=random.Random(7), scope="群乙") == first
    assert pick("same", rng=random.Random(7), scope="群甲") == first
    assert pick("雷击", rng=random.Random(7), scope="群甲") != first
    texts.reset_recent()
    assert pick("雷击", rng=random.Random(7), scope="群甲") == first
