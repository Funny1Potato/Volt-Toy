from __future__ import annotations

import asyncio
import json
from datetime import datetime
from unittest.mock import Mock

import pytest

from volt_toy_core import service
from volt_toy_core.model import Roll
from volt_toy_core.rankings import kings
from volt_toy_core.render import info_text
from volt_toy_core.service import ZapRequest, ZapService
from volt_toy_core.settings import Settings
from volt_toy_core.state import RuntimeState
from volt_toy_core.storage import JsonlLog, JsonStore, today_str

NOW = datetime(2026, 10, 22, 9, 0).timestamp()


async def build(tmp_path, **settings):
    store = JsonStore(tmp_path / "zap.json")
    await store.load()
    return ZapService(store, RuntimeState(), Settings(**settings), log=JsonlLog(tmp_path / "log"))


def request(actor="a", target="b", now=NOW, **kwargs):
    return ZapRequest("g", actor, target, actor.upper(), target.upper(), now=now, **kwargs)


@pytest.mark.parametrize("value", [-0.1, 1.01, float("nan"), float("inf")])
def test_invalid_probability(value):
    with pytest.raises(ValueError, match="volt_backfire_prob"):
        Settings(backfire_prob=value)


@pytest.mark.asyncio
@pytest.mark.parametrize("point,flipped", [(0.00999, True), (0.01, False), (0.999, False)])
async def test_default_probability_threshold(tmp_path, monkeypatch, point, flipped):
    app = await build(tmp_path)
    draw = Mock(return_value=point)
    monkeypatch.setattr(service, "random", draw)
    outcome = await app.zap(request())
    assert outcome.backfire == flipped
    assert outcome.target == ("a" if flipped else "b")
    draw.assert_called_once_with()


@pytest.mark.asyncio
async def test_rebound_is_full_power_once_and_only_hits_actor(tmp_path, monkeypatch):
    app = await build(tmp_path, backfire_prob=1, daily_quota=1, cooldown=5, is_log=True)
    app.state.mark_combo("g", "a", NOW - 10)
    app.state.mark_combo("g", "b", NOW - 20)
    app.state.mark_combo("g", "b", NOW - 30)
    roll = Mock(return_value=Roll(900, 2, 1.8, "雷击", True, 1))
    monkeypatch.setattr(service, "settle", roll)
    result = await app.zap(request())
    assert result.ok and result.target == "a" and result.backfire
    assert result.extra["scene"] == "backfire_big"
    assert "反噬 · 雷击 · 暴击" in result.main_text and "「A」" in result.stats_text
    assert "1.80 度" in result.stats_text and "今日反噬 1 次" in result.stats_text
    roll.assert_called_once_with(combo=1, self_zap=False, crit_prob=0.15, self_efficiency=0.8)
    assert set(app.store.records("g")) == {"a"}
    actual = app.store.record("g", "a")
    assert actual["peak"] == actual["kwh"] == 1.8
    assert actual["backfires"] == actual["day_backfires"] == actual["num"] == 1
    assert actual["zap_by"] == {} and not actual["first_by"]
    assert kings(app.store.records("g")) == []
    assert app.state.cooldown_at == {("g", "a"): NOW}
    assert app.state.combo_count("g", "a", NOW) == app.state.combo_count("g", "b", NOW) == 2
    assert (await app.zap(request())).reason == "quota"
    (logged,) = await app.log.tail()
    assert (logged["intended"], logged["target"], logged["backfire"]) == ("b", "a", True)
    day = app.store.daily_data("g")["open"]
    assert day["count"] == day["backfires"] == 1
    assert set(day["users"]) == {"a"} and "sent" not in day["users"]["a"]
    assert day["news"]["backfire"]["fields"]["target"] == "B"
    assert day["news"]["peak"]["fields"]["target"] == "A"
    fresh = await build(tmp_path, backfire_prob=0)
    await fresh.zap(request("c", "a", NOW + 86400))
    updated = fresh.store.record("g", "a")
    assert updated["backfires"] == 1 and updated["day_backfires"] == 0
    assert updated["first_by"] == "c" and kings(fresh.store.records("g")) == [("c", "C", 3)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tier", "crit", "first", "again"),
    [
        ("家用", False, "backfire", "backfire_again"),
        ("工业", True, "backfire_big", "backfire_big"),
        ("雷击", False, "backfire_big", "backfire_big"),
        ("雷击", True, "backfire_jackpot", "backfire_jackpot"),
    ],
)
async def test_dialogue_priority_and_reset(tmp_path, monkeypatch, tier, crit, first, again):
    app = await build(tmp_path, backfire_prob=1)
    pick = Mock(wraps=service.texts.pick)
    monkeypatch.setattr(service.texts, "pick", pick)
    monkeypatch.setattr(service, "settle", lambda **kw: Roll(900, 2, 1.8, tier, crit, kw["combo"]))
    for offset, pool in ((0, first), (2, again), (86400, first)):
        result = await app.zap(request(now=NOW + offset))
        # 跨日封版还会抽取头条、寄语，但回执只抽一条对白，没有随机附句。
        chosen = [c.args[0] for c in pick.call_args_list if not c.args[0].startswith("news_")]
        assert chosen == [pool]
        pick.reset_mock()
        assert result.main_text.count("1.80 度") == 1
        assert ("2 连" in result.main_text) == (offset == 2)
        assert "失败 0 次" not in result.stats_text
        assert result.backfire and result.target == "a"
        assert app.store.record("g", "a")["day_backfires"] == (2 if offset == 2 else 1)


@pytest.mark.asyncio
async def test_repeat_count_in_dialogue_is_not_echoed(tmp_path, monkeypatch):
    app = await build(tmp_path, backfire_prob=1)
    monkeypatch.setattr(service, "settle", lambda **kw: Roll(220, 0.45, 0.1, "家用", False, 0))
    await app.zap(request())
    line = next(s for s in service.texts.POOLS["backfire_again"] if "{backfires}" in s)
    monkeypatch.setattr(service.texts, "pick", lambda *a, **kw: line)
    reply = await app.zap(request(now=NOW + 1))
    assert "第 2 次" in reply.main_text and "今日反噬" not in reply.stats_text
    assert "累计 0.20 度" in reply.stats_text


@pytest.mark.asyncio
@pytest.mark.parametrize("cause", ["immune", "cap", "cooldown"])
async def test_rebound_protection_trips_without_retargeting(tmp_path, monkeypatch, cause):
    app = await build(tmp_path, backfire_prob=1, receive_cap=1, daily_quota=1, cooldown=10)
    if cause == "immune":
        app.state.whitelist.add("a")
    elif cause == "cap":
        await app.zap(request("a", "a", NOW - 20))
    else:
        app.state.cooldown_at[("g", "a")] = NOW - 1
    before = await app.store.snapshot()
    monkeypatch.setattr(service, "settle", Mock(side_effect=AssertionError("不该抽档位")))
    result = await app.zap(request(privileged=True))
    assert not result.ok and result.reason == "backfire_blocked" and result.backfire
    assert await app.store.snapshot() == before
    assert app.state.quota_left("g", "a", NOW, 1) == 0
    assert ("g", "b") not in app.state.combo


@pytest.mark.asyncio
async def test_preconditions_self_and_disabled_skip_draw(tmp_path, monkeypatch):
    app = await build(tmp_path, backfire_prob=1, receive_cap=1, cooldown=10)
    draw = Mock(side_effect=AssertionError("不能抽取反噬"))
    monkeypatch.setattr(service, "random", draw)
    roll = Mock(return_value=Roll(220, 0.45, 0.1, "家用", False, 0))
    monkeypatch.setattr(service, "settle", roll)
    own = await app.zap(request("b", "b"))
    assert own.ok and not own.backfire and roll.call_args.kwargs["self_zap"]
    assert (await app.zap(request())).reason == "cooldown"
    assert (await app.zap(request(now=NOW + 12))).reason == "over_cap"
    assert app.store.record("g", "b")["fail"] == 1
    assert app.store.daily_data("g")["open"]["count"] == 1
    app.state.whitelist.add("c")
    assert (await app.zap(request(target="c"))).reason == "immune"
    app.state.set_group_enabled("g", False)
    assert (await app.zap(request(target="d"))).reason == "disabled"
    off = await build(tmp_path, backfire_prob=0)
    assert (await off.zap(request(target="d"))).target == "d"
    draw.assert_not_called()


@pytest.mark.asyncio
async def test_concurrent_requests_obey_quota_and_do_not_drop_groups(tmp_path):
    app = await build(tmp_path, backfire_prob=1, daily_quota=1)
    results = await asyncio.gather(*(app.zap(request()) for _ in range(8)))
    assert [out.reason for out in results].count("quota") == 7
    await asyncio.gather(*(app.zap(ZapRequest(str(i), "a", "b", now=NOW)) for i in range(12)))
    fresh = await build(tmp_path)
    assert len(fresh.store.daily_groups()) == 13
    for gid in fresh.store.daily_groups():
        assert fresh.store.record(gid, "a")["num"] == 1
        assert fresh.store.daily_data(gid)["open"]["count"] == 1


@pytest.mark.asyncio
async def test_atomic_failure_does_not_consume_or_commit(tmp_path, monkeypatch):
    app = await build(tmp_path, backfire_prob=1, daily_quota=1)
    monkeypatch.setattr(app.store, "_write_atomic", Mock(side_effect=OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        await app.zap(request())
    assert not app.store.daily_groups() and app.store.records("g") == {}
    assert not app.state.quota and not app.state.cooldown_at


@pytest.mark.asyncio
async def test_upgrade_and_profile_on_an_idle_day(tmp_path):
    old = {"num": 8, "kwh": 0.4, "day": "2001-01-01", "day_num": 8, "day_fail": 3}
    (tmp_path / "zap.json").write_text(json.dumps({"v": 1, "groups": {"g": {"a": old}}}))
    app = await build(tmp_path, backfire_prob=1)
    summary = info_text(app.store.record("g", "a"), app.settings)
    assert "今日 0 次" in summary and "反噬 0 次" in summary
    await app.zap(request(now=None))
    current = app.store.record("g", "a")
    assert current["num"] == 9 and current["day"] == today_str()
    assert "今日反噬 1 次" in info_text(current, app.settings)
    assert app.store.daily_data("g")["open"]["count"] == 1
