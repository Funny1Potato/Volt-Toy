from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from volt_toy_core import report_card, service
from volt_toy_core.daily_stats import archived, make_report
from volt_toy_core.model import Roll
from volt_toy_core.service import ZapRequest, ZapService
from volt_toy_core.settings import Settings
from volt_toy_core.state import RuntimeState
from volt_toy_core.storage import JsonStore

ROUTE = {"bot": "001", "group": "g"}


def stamp(days: int, hour: int = 8, minute: int = 0) -> float:
    return (datetime(2026, 12, 31, hour, minute) + timedelta(days=days)).timestamp()


async def create(tmp_path, **config):
    store = JsonStore(tmp_path / "zap.json")
    await store.load()
    config.setdefault("backfire_prob", 0)
    return ZapService(store, RuntimeState(), Settings(**config))


def req(now, actor="a", target="b", gid="g", route=ROUTE):
    return ZapRequest(gid, actor, target, actor.upper(), target.upper(), now=now, route=route)


def query(app, action, *, admin=False, now=None, **kwargs):
    return app.daily.command(
        "g", action, admin=admin, route=ROUTE, now=now if now is not None else stamp(0), **kwargs
    )


@pytest.mark.parametrize("clock", ["24:00", "8:00", "12:60", "-1:00", "08:00:00", "no"])
def test_bad_clock(clock):
    with pytest.raises(ValueError, match="volt_daily_report_time"):
        Settings(daily_report_time=clock)


def test_defaults_and_bad_retention():
    s = Settings()
    assert not s.daily_report and s.daily_report_time == "08:00" and s.report_retention == 30
    with pytest.raises(ValueError, match="report_retention"):
        Settings(report_retention=0)


@pytest.mark.asyncio
async def test_rollover_only_persists_report_and_does_not_read_log(tmp_path, monkeypatch):
    app = await create(tmp_path, report_retention=1)
    monkeypatch.setattr(service, "settle", lambda **kw: Roll(220, 0.45, 0.1, "家用", False, 0))
    monkeypatch.setattr(report_card, "render_png", Mock(side_effect=RuntimeError("no CJK")))
    for hour in range(0, 24, 4):
        await app.zap(req(stamp(0, hour)))
    await app.zap(req(stamp(0, 23, 59), actor="c", target="c"))
    text, image = await query(app, "今日", now=stamp(0, 23, 59))
    assert image is None and "今日实时" in text and "成功 7 次" in text and "0.70 度" in text
    assert not app.settings.is_log and not (tmp_path / "zap_log.jsonl").exists()
    assert (await query(app, "昨日"))[1] is None
    await app.zap(req(stamp(1, 0)))
    report = archived(app.store.daily_data("g"), "2026-12-31")
    assert report.slots == (1, 1, 1, 1, 1, 2)
    assert report.count == 7 and report.kwh == 0.7 and report.fee == app.settings.fee(0.7)
    assert [(a.uid, a.value) for a in report.awards] == [
        ("a", "6 次"),
        ("b", "6 次"),
        ("b", "0.60 度"),
    ]
    assert (await query(app, "昨日", now=stamp(1)))[0] == report_card.render_text(report)
    actual = app.store.daily_data("g")
    assert "users" not in actual["archive"]["2026-12-31"]
    assert actual["open"]["count"] == 1
    fresh = await create(tmp_path, report_retention=1, price_per_kwh=10)
    assert (await query(fresh, "昨日", now=stamp(1)))[0] == report_card.render_text(report)
    assert (await query(fresh, "今日", now=stamp(1)))[0] != text
    await fresh.daily.tick(AsyncMock(), pytest.fail, now=stamp(2))
    assert list(fresh.store.daily_data("g")["archive"]) == ["2027-01-01"]
    assert fresh.store.record("g", "b")["num"] == 7


@pytest.mark.asyncio
async def test_interactions_and_headlines(tmp_path, monkeypatch):
    app = await create(tmp_path)
    monkeypatch.setattr(service, "settle", lambda **kw: Roll(900, 1, 0.9, "雷击", False, 0))
    start = stamp(0, 2)
    assert (await app.zap(req(start))).extra["scene"] == "night"
    fresh = await create(tmp_path)
    reply = await fresh.zap(req(start + 7, "b", "a"))
    assert reply.extra["scene"] == "revenge" and "7" in reply.main_text
    assert (await fresh.zap(req(start + 8, "b", "a"))).extra["scene"] == "night"
    assert (await fresh.zap(req(start + 70))).extra["scene"] == "mutual"
    day = fresh.store.daily_data("g")["open"]
    assert day["news"]["mutual"]["fields"]["count"] == 4
    assert day["news"]["revenge"]["fields"]["seconds"] == 7
    assert "4" in make_report("g", day, fresh.settings, live=True).headline
    flipped = await create(tmp_path, backfire_prob=1)
    await flipped.zap(req(start + 80, "c", "d"))
    report = make_report("g", flipped.store.daily_data("g")["open"], flipped.settings, live=True)
    assert (
        report.count == 5
        and report.backfires == 1
        and "C" in report.headline
        and "D" in report.headline
    )
    assert len(report.awards) == 5
    assert {a.title: a.uid for a in report.awards}["天选倒霉蛋"] == "c"


@pytest.mark.asyncio
async def test_trips_count_once_not_once_per_rejected_request(tmp_path):
    app = await create(tmp_path, overload_threshold=2, overload_ban=10)
    now = stamp(0)
    for delta in (0, 1, 2, 3, 12, 13):
        await app.zap(req(now + delta))
    day = app.store.daily_data("g")["open"]
    assert day["count"] == 4 and day["news"]["overload"]["fields"]["count"] == 2
    assert "2" in make_report("g", day, app.settings, live=True).headline


@pytest.mark.asyncio
async def test_default_off_permissions_and_manual_read(tmp_path, monkeypatch):
    app = await create(tmp_path)
    assert "已关闭" in (await query(app, "状态"))[0]
    assert "无权限" in (await query(app, "开启"))[0]
    assert "无法" in (await app.daily.command("g", "开启", admin=True, route=None))[0]
    assert "用法" in (await query(app, "xyz"))[0]
    assert (await query(app, "")) == (await query(app, "昨日"))
    assert "尚无" in (await query(app, "今日"))[0]
    await app.zap(req(stamp(0)))
    send = AsyncMock(return_value=True)
    await app.daily.tick(send, pytest.fail, now=stamp(1))
    send.assert_not_awaited()
    render = Mock(return_value=b"png")
    monkeypatch.setattr(report_card, "render_png", render)

    async def avatar(uid):
        if uid == "a":
            raise OSError("timeout")
        return b"avatar"

    text, image = await query(app, "昨日", now=stamp(1), avatar=avatar)
    assert "2026-12-31" in text and image == b"png"
    assert render.call_args.args[1] == {"b": b"avatar"}
    assert "已开启" in (await query(app, "开启", admin=True))[0]
    assert "无权限" in (await query(app, "关闭"))[0]
    assert "已开启" in (await query(app, "状态"))[0]
    assert "已关闭" in (await query(app, "关闭", admin=True))[0]
    fresh = await create(tmp_path, daily_report=True)
    assert "已关闭" in (await query(fresh, "状态"))[0]
    await fresh.daily.tick(send, pytest.fail, now=stamp(1))
    send.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("default_on", [False, True])
async def test_subscription_status_during_group_pause(tmp_path, default_on):
    app = await create(tmp_path, daily_report=default_on)
    if not default_on:
        await query(app, "开启", admin=True)
    app.state.set_group_enabled("g", False)
    text, _ = await query(app, "状态")
    assert "已订阅，因本群停用而暂停" in text and "08:00" in text and "已开启" not in text
    assert "暂停" in (await query(app, "开启", admin=True))[0]
    app.state.set_group_enabled("g", True)
    assert "已开启" in (await query(app, "状态"))[0]
    app.state.set_group_enabled("g", False)
    await query(app, "关闭", admin=True)
    assert "已关闭" in (await query(app, "状态"))[0]


@pytest.mark.asyncio
async def test_missing_confirmation_is_not_explicit_rejection(tmp_path):
    app = await create(tmp_path, daily_report=True)
    await app.zap(req(stamp(0)))
    send = AsyncMock(return_value=None)
    warnings = []
    for offset in (0, 300, 600):
        await app.daily.tick(send, warnings.append, now=stamp(1) + offset)
    send.assert_awaited_once()
    assert app.store.daily_data("g")["claimed"] == "2026-12-31"
    assert len(warnings) == 1


@pytest.mark.asyncio
async def test_push_time_concurrency_restarts_and_idle_groups(tmp_path):
    app = await create(tmp_path, daily_report_time="08:30")
    await query(app, "开启", admin=True)
    await app.daily.command("idle", "开启", admin=True, route={"group": "idle"})
    await app.zap(req(stamp(0), route={"bot": "other"}))
    await app.zap(req(stamp(0), gid="unsubscribed"))
    send = AsyncMock(return_value=True)
    app = await create(tmp_path, daily_report_time="08:30")
    await app.daily.tick(send, pytest.fail, now=stamp(1, 8, 29))
    app.state.set_group_enabled("g", False)
    await app.daily.tick(send, pytest.fail, now=stamp(1, 8, 30))
    send.assert_not_awaited()
    app.state.set_group_enabled("g", True)
    await asyncio.gather(
        *(app.daily.tick(send, pytest.fail, now=stamp(1, 8, 30)) for _ in range(3))
    )
    gid, route, report = send.await_args.args
    assert gid == "g" and route == ROUTE and report.day == "2026-12-31"
    fresh = await create(tmp_path)
    await fresh.daily.tick(send, pytest.fail, now=stamp(1, 15))
    await fresh.daily.tick(send, pytest.fail, now=stamp(2, 15))
    send.assert_awaited_once()


@pytest.mark.asyncio
async def test_delivery_retry_and_unknown_result_isolation(tmp_path):
    app = await create(tmp_path, daily_report=True)
    for gid in ("ambiguous", "offline", "ok"):
        await app.zap(req(stamp(0), gid=gid, route={"group": gid}))
    seen, warnings = [], []

    async def deliver(gid, route, report):
        assert gid == route["group"]
        seen.append(gid)
        if gid == "ambiguous":
            raise RuntimeError("lost confirmation")
        return gid != "offline" or seen.count(gid) == 2

    for delta in (0, 30, 300, 600):
        await app.daily.tick(deliver, warnings.append, now=stamp(1) + delta)
    assert seen == ["ambiguous", "offline", "ok", "offline"]
    assert len(warnings) == 1 and "lost confirmation" in warnings[0]
    fresh = await create(tmp_path, daily_report=True)
    send = AsyncMock()
    await fresh.daily.tick(send, pytest.fail, now=stamp(1, 20))
    send.assert_not_awaited()
