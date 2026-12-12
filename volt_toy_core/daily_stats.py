"""日内只保留计数、双向互动摘要和头条候选。封版后只留成报，不依赖审计日志。"""

from __future__ import annotations

import random
import time
from dataclasses import asdict
from datetime import date, timedelta
from typing import Any

from . import texts
from .fmt import kwh_text
from .model import Roll
from .report_card import Award, Report
from .settings import Settings

Data = dict[str, Any]
# 高优先级先选，同档随机。单次峰值作保底，不能盖过每个稀有事件。
_HEADLINES = (("backfire",), ("mutual", "overload"), ("revenge", "night"), ("peak",))
_AWARDS = (
    ("供电劳模", "sent"),
    ("人形避雷针", "received"),
    ("用电大户", "kwh"),
    ("天选倒霉蛋", "backfires"),
    ("雷电法王", "lightning"),
)


def _user(day: Data, uid: str, name: str) -> Data:
    user = day["users"].setdefault(uid, {})
    # 适配器拿不到昵称时常回填用户 ID，不覆盖先前已知的群名片。
    if "name" not in user or (name and name != uid):
        user["name"] = " ".join((name or uid).split())[:64] or uid
    return user


def _inc(row: Data, key: str) -> int:
    row[key] = row.get(key, 0) + 1
    return row[key]


def _candidate(day: Data, kind: str, score: float, **fields: Any) -> None:
    best = day["news"].get(kind)
    if (
        not best
        or score > best["score"]
        or (score == best["score"] and random.choice((True, False)))
    ):
        day["news"][kind] = {"score": score, "fields": fields}


def open_day(data: Data, today: str) -> Data:
    return data.setdefault(
        "open",
        {
            "day": today,
            "count": 0,
            "kwh": 0.0,
            "slots": [0] * 6,
            "users": {},
            "news": {},
            "backfires": 0,
        },
    )


def record_trip(day: Data, actor: str, actor_name: str) -> None:
    user = _user(day, actor, actor_name)
    count = _inc(user, "trips")
    if count >= 2:
        _candidate(day, "overload", count, actor=user["name"], count=count)


def record_hit(
    day: Data,
    *,
    actor: str,
    actor_name: str,
    intended: str,
    intended_name: str,
    roll: Roll,
    now: float,
    backfire: bool,
) -> tuple[str, int]:
    """仅成功受电进入日报；返回本次互动的文案池名、回电间隔。"""
    local = time.localtime(now)
    src = _user(day, actor, actor_name)
    dst = src if backfire or actor == intended else _user(day, intended, intended_name)
    _inc(day, "count")
    day["slots"][local.tm_hour // 4] += 1
    day["kwh"] = round(day["kwh"] + roll.kwh, 2)
    _inc(dst, "received")
    dst["kwh"] = round(dst.get("kwh", 0) + roll.kwh, 2)
    if roll.tier == "雷击":
        _inc(dst, "lightning")
    fields = {
        "actor": src["name"],
        "target": dst["name"],
        "time": time.strftime("%H:%M", local),
        "kwh": kwh_text(roll.kwh),
        "tier": roll.tier,
    }
    _candidate(day, "peak", roll.kwh, **fields)
    night = local.tm_hour < 6 and roll.tier in ("高压", "雷击")
    if night:
        _candidate(day, "night", roll.kwh, **fields)
    if backfire:
        _inc(day, "backfires")
        _inc(src, "backfires")
        if roll.crit or roll.tier == "雷击":
            fields["target"] = " ".join((intended_name or intended).split())[:64]
            _candidate(day, "backfire", roll.kwh, **fields)
            return "backfire_big", 0
        return "backfire", 0
    if actor == intended:
        return "self", 0

    _inc(src, "sent")
    # 每对群友只保留累计次数和上次时间，连续单方出手不反复算作回击。
    forward = src.setdefault("out", {}).setdefault(intended, {})
    reverse = dst.get("out", {}).get(actor)
    previous = forward.get("last", -1)
    forward["last"] = now
    _inc(forward, "count")
    if reverse:
        count = forward["count"] + reverse["count"]
        if count >= 4:
            _candidate(day, "mutual", count, count=count, **fields)
        elapsed = now - reverse["last"]
        if previous < reverse["last"] and 0 <= elapsed <= 60:
            seconds = int(elapsed)
            _candidate(day, "revenge", -elapsed, seconds=seconds, **fields)
            return "revenge", seconds
        if count >= 4:
            return "mutual", 0
    return ("night" if night else roll.tier), 0


def _awards(day: Data) -> tuple[Award, ...]:
    awards = []
    for title, key in _AWARDS:
        uid, user = max(day["users"].items(), key=lambda item: item[1].get(key, 0))
        value = user.get(key, 0)
        if value:
            label = f"{kwh_text(value)} 度" if key == "kwh" else f"{value} 次"
            awards.append(Award(title, uid, user["name"], label))
    return tuple(awards)


def make_report(gid: str, day: Data, settings: Settings, *, live: bool) -> Report:
    # 查询一份实时表不应改变后续封版头条，也不应消耗电击文案的随机序列。
    rng = random.Random(f"{gid}:{day['day']}:{day['count']}")
    for tier in _HEADLINES:
        choices = [key for key in tier if key in day["news"]]
        if choices:
            kind = rng.choice(choices)
            break
    else:
        raise ValueError("有活动的日报缺少头条候选")

    def phrase(pool: str) -> str:
        if live:
            return rng.choice(texts.POOLS[pool])
        return texts.pick(pool, scope=gid, rng=rng)

    headline = texts.render(phrase("news_" + kind), **day["news"][kind]["fields"])
    return Report(
        day=day["day"],
        live=live,
        count=day["count"],
        kwh=day["kwh"],
        fee=settings.fee(day["kwh"]),
        headline=headline,
        awards=_awards(day),
        slots=tuple(day["slots"]),
        tip=phrase("news_tip"),
        backfires=day["backfires"],
    )


def archived(data: Data, day: str) -> Report | None:
    item = data.get("archive", {}).get(day)
    if not item:
        return None
    return Report(
        **{
            **item,
            "awards": tuple(Award(**a) for a in item["awards"]),
            "slots": tuple(item["slots"]),
        }
    )


def rollover(data: Data, gid: str, today: str, settings: Settings) -> None:
    """跨日封版，过期整日删除。保留天数指完整历史天数，不包含今天。"""
    cutoff = (date.fromisoformat(today) - timedelta(days=settings.report_retention)).isoformat()
    current = data.get("open")
    if current and current["day"] < today:
        day = data.pop("open")
        if day["count"] and day["day"] >= cutoff:
            report = make_report(gid, day, settings, live=False)
            data.setdefault("archive", {})[day["day"]] = asdict(report)
    archive = data.get("archive", {})
    for key in list(archive):
        if key < cutoff:
            del archive[key]
    if data.get("claimed", today) < cutoff:
        del data["claimed"]
    if not archive and not data.get("open") and "enabled" not in data:
        data.pop("route", None)
