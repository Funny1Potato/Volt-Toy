"""按群、按场景抽取供电局文案，严格校验占位符。"""

from __future__ import annotations

import random
import string
from collections import OrderedDict, deque

from .phrases import POOLS, TIER_TEXTS

RANK_TITLES: dict[str, str] = {
    "kwh": "度数榜 TOP{limit} · 本群用电巨头",
    "top": "被电榜 TOP{limit} · 谁最耐电",
    "max": "峰值榜 TOP{limit} · 谁一次性挨得最狠",
    "king": "电王榜 TOP{limit} · 谁最爱上手",
}

INFO_TEXT = (
    "{name}：共 {n} 次，其中 {fail} 次失败；今日 {day_n} 次（失败 {day_fail}）；"
    "实际计量 {total} 度，约 {fee} 元。"
)

MISSING_TEXT = "没查到{name}的用电记录。电表还是新的，膜都没撕。"

_FORMATTER = string.Formatter()
_RECENT: OrderedDict[tuple[str, str], deque[str]] = OrderedDict()


def render(template: str, **values: object) -> str:
    """严格渲染：模板里有而 values 里没有的占位符直接报错。"""
    missing = sorted(
        {field for _, field, _, _ in _FORMATTER.parse(template) if field and field not in values}
    )
    if missing:
        raise KeyError(f"文案缺少占位符: {', '.join(missing)}")
    return template.format(**values)


def pick(name: str, *, rng: random.Random | None = None, scope: str = "") -> str:
    """同群同池避开最近五条，小池最多排除到只剩一条可选。"""
    rng = rng or random
    pool = TIER_TEXTS[name] if name in TIER_TEXTS else POOLS[name]
    key = (scope, name)
    if key in _RECENT:
        _RECENT.move_to_end(key)
    else:
        if len(_RECENT) >= 4096:
            _RECENT.popitem(last=False)
        _RECENT[key] = deque(maxlen=min(5, len(pool) - 1))
    recent = _RECENT[key]
    candidates = [item for item in pool if item not in recent]
    chosen = rng.choice(candidates)
    recent.append(chosen)
    return chosen


def pick_tier(tier: str, *, rng: random.Random | None = None, scope: str = "") -> str:
    return pick(tier, rng=rng, scope=scope)


def reset_recent() -> None:
    """测试用：清空去重历史。"""
    _RECENT.clear()
