"""AstrBot 适配层契约测试（SDK 边界桩，不冒充真实 AstrBot 运行时测试）。"""

from __future__ import annotations

import asyncio
import importlib.util
import io
import logging
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from PIL import Image as PILImage

from volt_toy_core import report_card, service
from volt_toy_core.model import Roll


@dataclass
class Plain:
    text: str


@dataclass
class Image:
    raw: bytes

    @classmethod
    def fromBytes(cls, raw):
        return cls(raw)


@dataclass
class At:
    qq: str
    name: str = "目标"


class Reply:
    pass


@pytest.fixture
def adapter(monkeypatch, tmp_path):
    def module(name, **attributes):
        value = ModuleType(name)
        value.__dict__.update(attributes)
        monkeypatch.setitem(sys.modules, name, value)

    class Star:
        def __init__(self, context):
            self.context = context

    module("astrbot")
    module("astrbot.api", AstrBotConfig=dict, logger=logging.getLogger("astrbot-test"))
    module(
        "astrbot.api.event",
        AstrMessageEvent=object,
        MessageChain=SimpleNamespace,
        filter=SimpleNamespace(command=lambda *a, **kw: lambda function: function),
    )
    module("astrbot.api.message_components", At=At, Plain=Plain, Image=Image, Reply=Reply)
    module("astrbot.api.star", Context=object, Star=Star)
    module("astrbot.core")
    module("astrbot.core.utils")
    module("astrbot.core.utils.astrbot_path", get_astrbot_data_path=lambda: str(tmp_path))
    path = Path(__file__).resolve().parents[1] / "main.py"
    spec = importlib.util.spec_from_file_location("volt_toy_astrbot_test", path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    buffer = io.BytesIO()
    PILImage.new("RGB", (32, 32), "orange").save(buffer, format="PNG")
    avatar = buffer.getvalue()
    download = Mock(return_value=avatar)
    render = Mock(return_value=b"effect-image")
    monkeypatch.setattr(loaded, "_download_avatar", download)
    monkeypatch.setattr(loaded, "_render_effect", render)
    monkeypatch.setattr(service, "random", lambda: 0.5)
    monkeypatch.setattr(service, "settle", lambda **kw: Roll(900, 1.11, 1.0, "雷击", False, 0))
    return loaded, avatar, download, render


def event(platform="aiocqhttp"):
    return SimpleNamespace(
        get_platform_name=lambda: platform,
        get_group_id=lambda: "617770183",
        get_sender_id=lambda: "10001",
        get_sender_name=lambda: "测试员",
        get_self_id=lambda: "30000",
        unified_msg_origin="qq:GroupMessage:617770183",
        get_messages=lambda: [At("30004")],
        is_admin=lambda: False,
        plain_result=lambda text: ("text", text),
        chain_result=lambda chain: ("chain", chain),
    )


async def zap(plugin, ev=None):
    return [result async for result in plugin.zap(ev or event())]


@pytest.mark.parametrize("tier", ["家用", "雷击"])
@pytest.mark.parametrize("effect,gif", [(False, False), (False, True), (True, False), (True, True)])
def test_effect_and_gif_switches(adapter, monkeypatch, tier, effect, gif):
    loaded, avatar, download, render = adapter
    monkeypatch.setattr(service, "settle", lambda **kw: Roll(220, 0.45, 0.1, tier, False, 0))
    plugin = loaded.VoltToy(None, {"volt_avatar_effect": effect, "volt_avatar_effect_gif": gif})
    results = asyncio.run(zap(plugin))
    assert len(results) == 1
    kind, chain = results[0]
    assert kind == "chain"
    assert [type(part) for part in chain] == [Plain, Image, Plain]
    assert "累计" not in chain[0].text
    assert "累计" in chain[2].text
    assert chain[1].raw == (b"effect-image" if effect else avatar)
    assert download.call_count == 1
    if effect:
        render.assert_called_once_with(avatar, tier, 220, 0.1, tier == "雷击" and gif)
    else:
        render.assert_not_called()
    assert plugin._store.record(event().unified_msg_origin, "30004")["num"] == 1


@pytest.mark.parametrize("failure", ["download", "invalid", "render"])
def test_image_failure_preserves_settlement(adapter, failure):
    loaded, avatar, download, render = adapter
    if failure == "download":
        download.side_effect = TimeoutError()
    elif failure == "invalid":
        download.return_value = b"<html>bad gateway</html>"
    else:
        render.side_effect = RuntimeError("broken renderer")
    plugin = loaded.VoltToy(None)
    kind, body = asyncio.run(zap(plugin))[0]
    if failure == "render":
        assert kind == "chain"
        assert body[1].raw == avatar
    else:
        assert kind == "text"
        assert "累计" in body
        render.assert_not_called()
    assert plugin._store.record(event().unified_msg_origin, "30004")["num"] == 1


@pytest.mark.parametrize("disabled", ["volt_show_avatar", "unsupported-platform"])
def test_hidden_or_unsupported_avatar_does_not_download(adapter, disabled):
    loaded, _, download, _ = adapter
    config = {"volt_show_avatar": False} if disabled == "volt_show_avatar" else {}
    plugin = loaded.VoltToy(None, config)
    ev = event("telegram") if disabled == "unsupported-platform" else event()
    assert asyncio.run(zap(plugin, ev))[0][0] == "text"
    download.assert_not_called()


def test_cache_uses_astrbot_directory_and_survives_restart(adapter, tmp_path):
    loaded, avatar, download, render = adapter
    config = {"volt_avatar_effect": False}

    async def scenario():
        first = loaded.VoltToy(None, config)
        assert (await zap(first))[0][1][1].raw == avatar
        base = tmp_path / "plugin_data" / loaded.PLUGIN_NAME
        assert first._store.path == base / "zap.json"
        assert len(list((base / "cache" / "avatars").glob("*.avatar"))) == 1
        second = loaded.VoltToy(None, config)
        assert (await zap(second))[0][1][1].raw == avatar
        assert download.call_count == 1
        render.assert_not_called()

    asyncio.run(scenario())


def test_legacy_path_fallback_does_not_write_cache_into_source(adapter, monkeypatch):
    loaded, avatar, _, _ = adapter
    monkeypatch.setattr(loaded, "_data_dir", lambda name: loaded._ROOT / "data")
    plugin = loaded.VoltToy(None, {"volt_avatar_effect": False})
    assert plugin._avatar_cache._disk is None
    outcome = SimpleNamespace(roll=Roll(220, 0.45, 0.1, "家用", False, 0))
    assert asyncio.run(plugin._avatar_image(event(), "30004", outcome)) == avatar


def test_cache_disable_and_no_effect_caching(adapter):
    loaded, _, download, render = adapter

    async def scenario():
        plugin = loaded.VoltToy(None, {"volt_avatar_cache": False})
        await zap(plugin)
        await zap(plugin)
        assert download.call_count == 2
        assert render.call_count == 2
        assert not plugin._avatar_cache._disk.directory.exists()
        cached = loaded.VoltToy(None)
        await zap(cached)
        await zap(cached)
        assert download.call_count == 3
        assert render.call_count == 4  # 每次按当次结算重新渲染，只有原图缓存

    asyncio.run(scenario())


@pytest.mark.asyncio
async def test_backfire_uses_actor_image_and_profile(adapter):
    loaded, _, download, _ = adapter
    plugin = loaded.VoltToy(None, {"volt_backfire_prob": 1})
    kind, chain = (await zap(plugin))[0]
    assert kind == "chain" and "反噬" in chain[0].text and "测试员" in chain[2].text
    download.assert_called_once_with(loaded.AVATAR_URL.format(uid="10001"))
    ev = event()
    ev.get_messages = lambda: []
    profile = await anext(plugin.zapinfo(ev))
    assert "今日反噬 1 次" in profile[1]
    assert list(plugin._store.records(ev.unified_msg_origin)) == ["10001"]
    reply = Reply()
    reply.sender_id = "10001"
    ev.get_messages = lambda: [reply]
    assert (await plugin._resolve_target(ev))[2]
    await zap(plugin, ev)
    assert plugin._store.record(ev.unified_msg_origin, "10001")["backfires"] == 1


@pytest.mark.asyncio
async def test_daily_group_permissions_and_formats(adapter, monkeypatch):
    loaded, avatar, download, _ = adapter
    plugin = loaded.VoltToy(None, {"volt_daily_report_time": "09:45", "volt_report_retention": 7})
    ev = event()
    assert "无权限" in (await anext(plugin.zapdaily(ev, "开启")))[1]
    assert "09:45" in (await anext(plugin.zapdaily(ev, "状态")))[1]
    assert plugin.settings.report_retention == 7
    ev.is_admin = lambda: True
    assert "已开启" in (await anext(plugin.zapdaily(ev, "开启")))[1]
    await anext(plugin.zapoff(ev))
    assert "已订阅，因本群停用而暂停" in (await anext(plugin.zapdaily(ev, "状态")))[1]
    await anext(plugin.zapon(ev))
    assert "已开启" in (await anext(plugin.zapdaily(ev, "状态")))[1]
    await zap(plugin, ev)
    png = Mock(return_value=b"daily-image")
    monkeypatch.setattr(report_card, "render_png", png)
    assert await anext(plugin.zaptoday(ev)) == ("chain", [Image(b"daily-image")])
    assert png.call_args.args[1] == {"10001": avatar, "30004": avatar}
    assert download.call_count == 2  # 受电者已在缓存中
    png.side_effect = RuntimeError("missing font")
    assert "今日实时" in (await anext(plugin.zaptoday(ev)))[1]
    assert "已关闭" in (await anext(plugin.zapdaily(ev, "关闭")))[1]
    ev.get_group_id = lambda: ""
    assert "仅供群聊" in (await anext(plugin.zapdaily(ev)))[1]
    assert "仅供群聊" in (await anext(plugin.zaptoday(ev)))[1]
    ev.unified_msg_origin = "qq:FriendMessage:10001"
    ev.get_messages = lambda: []
    await zap(plugin, ev)
    assert not plugin._store.daily_data(ev.unified_msg_origin)
    official = event("qq_official")
    official.is_admin = lambda: True
    assert "不支持" in (await anext(plugin.zapdaily(official, "开启")))[1]


@pytest.mark.asyncio
async def test_daily_startup_routing_and_stop(adapter, monkeypatch):
    loaded, _, download, _ = adapter
    send = AsyncMock(return_value=True)
    context = SimpleNamespace(send_message=send)
    config = {"volt_daily_report": True, "volt_show_avatar": False}
    first = loaded.VoltToy(context, config)
    ev = event()
    await zap(first, ev)
    plugin = loaded.VoltToy(context, config)
    await plugin.initialize()
    task = plugin._report_task
    await plugin.initialize()
    assert task is not None and plugin._report_task is task
    # 验证初始化即创建单一后台任务；用显式时间推进测试，避免真实等待。
    await plugin.terminate()
    assert task.cancelled() and plugin._report_task is None
    await plugin._ensure()
    monkeypatch.setattr(report_card, "render_png", lambda *args: b"image")
    now = datetime.combine(date.today() + timedelta(days=1), datetime.min.time()).timestamp()
    for _ in range(2):
        await plugin.service.daily.tick(plugin._deliver_report, pytest.fail, now=now + 43200)
    send.assert_awaited_once()
    assert send.await_args.args[0] == ev.unified_msg_origin
    assert send.await_args.args[1].chain == [Image(b"image")]
    download.assert_not_called()
    assert not await plugin._deliver_report("other", {"origin": ev.unified_msg_origin}, None)
    send.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [TimeoutError(), RuntimeError("connection closed")])
async def test_daily_send_without_receipt_does_not_send_text_or_retry(adapter, monkeypatch, error):
    loaded, *_ = adapter
    send = AsyncMock(side_effect=error)
    plugin = loaded.VoltToy(
        SimpleNamespace(send_message=send), {"volt_daily_report": True, "volt_show_avatar": False}
    )
    await zap(plugin)
    monkeypatch.setattr(report_card, "render_png", lambda *args: b"image")
    now = datetime.combine(date.today() + timedelta(days=1), datetime.min.time()).timestamp()
    warnings = []
    for seconds in (43200, 43500):
        await plugin.service.daily.tick(plugin._deliver_report, warnings.append, now=now + seconds)
    send.assert_awaited_once()
    assert send.await_args.args[1].chain == [Image(b"image")]
    assert len(warnings) == 1


@pytest.mark.asyncio
async def test_daily_image_conversion_error_can_still_send_text(adapter, monkeypatch):
    loaded, *_ = adapter
    send = AsyncMock(return_value=True)
    plugin = loaded.VoltToy(
        SimpleNamespace(send_message=send), {"volt_daily_report": True, "volt_show_avatar": False}
    )
    await zap(plugin)
    monkeypatch.setattr(report_card, "render_png", lambda *args: b"image")
    monkeypatch.setattr(Image, "fromBytes", Mock(side_effect=ValueError("cannot convert")))
    now = datetime.combine(date.today() + timedelta(days=1), datetime.min.time()).timestamp()
    await plugin.service.daily.tick(plugin._deliver_report, pytest.fail, now=now + 43200)
    send.assert_awaited_once()
    assert "昨日" in send.await_args.args[1].chain[0].text


@pytest.mark.parametrize(
    "key,value",
    [
        ("volt_backfire_prob", -1),
        ("volt_backfire_prob", 2),
        ("volt_daily_report_time", "25:00"),
        ("volt_report_retention", 0),
        ("volt_daily_report", "false"),
    ],
)
def test_bad_daily_settings(adapter, key, value):
    loaded, *_ = adapter
    with pytest.raises(ValueError, match=key):
        loaded.VoltToy(None, {key: value})
