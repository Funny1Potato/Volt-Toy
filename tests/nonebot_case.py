"""在 pytest 的独立子进程与临时工作目录中运行真实 NoneBot/OneBot 事件链。"""

# 必须先准备源码路径并加载插件，才能导入其运行时。
# ruff: noqa: E402
from __future__ import annotations

import asyncio
import base64
import io
import json
import os
import sys
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx
import nonebot
from nonebot.adapters.onebot.v11 import (
    Adapter,
    Bot,
    GroupMessageEvent,
    Message,
    MessageSegment,
    PrivateMessageEvent,
)
from nonebot.adapters.onebot.v11.exception import ActionFailed, NetworkError
from PIL import Image

AUTO = os.environ.get("VOLT_TEST_DAILY") == "1"
nonebot.init(
    driver="~fastapi",
    localstore_use_cwd=True,
    localstore_cache_dir=os.environ.get("VOLT_TEST_CACHE_DIR"),
    volt_receive_cap=0,
    volt_overload_threshold=1000,
    volt_backfire_prob=0,
    volt_daily_report=AUTO,
    volt_daily_report_time="09:15",
    volt_report_retention=7,
    superusers=set(),
    log_level="ERROR",
)
nonebot.get_driver().register_adapter(Adapter)
plugin = nonebot.load_plugin("nonebot_plugin_volt_toy")
assert plugin is not None
assert Path(plugin.module.__file__).resolve().parent == ROOT / "nonebot_plugin_volt_toy"

from nonebot.message import handle_event

from nonebot_plugin_volt_toy import commands, daily, platform, runtime, store
from nonebot_plugin_volt_toy.config import PluginConfig
from volt_toy_core import report_card, service
from volt_toy_core.avatars import AvatarCache
from volt_toy_core.daily import DailyService
from volt_toy_core.model import Roll
from volt_toy_core.storage import JsonStore

SELF, USER, TARGET, GROUP = "30000", "10001", "30004", "617770183"
GID = f"onebot11:{GROUP}"
platform.member_name = AsyncMock(return_value="目标")
platform._avatar_url = AsyncMock(return_value="https://example.invalid/avatar.png")
settled = {"tier": "家用"}
service.settle = lambda **kwargs: Roll(220, 0.45, 0.1, settled["tier"], False, 0)
buffer = io.BytesIO()
Image.new("RGB", (32, 24), "orange").save(buffer, format="PNG")
AVATAR = buffer.getvalue()
network = {"calls": 0, "mode": "ok"}


def respond(request):
    network["calls"] += 1
    if network["mode"] == "fail":
        raise httpx.ConnectError("offline", request=request)
    if network["mode"] == "invalid":
        return httpx.Response(200, content=b"<html>error</html>")
    if network["mode"] == "large":
        return httpx.Response(200, content=b"x" * (platform.MAX_AVATAR_BYTES + 1))
    return httpx.Response(200, content=AVATAR)


client_class = httpx.AsyncClient
platform.httpx.AsyncClient = lambda **kwargs: client_class(
    transport=httpx.MockTransport(respond), **kwargs
)
sent = []
pushes = []
send_control = {"fail_image": False, "fail_all": False}


async def record_message(message):
    if send_control["fail_all"]:
        raise ActionFailed(status="failed", retcode=100)
    if send_control["fail_image"] and any(seg.type == "image" for seg in message):
        raise ActionFailed(status="failed", retcode=100)
    sent.append(message)
    return {"message_id": len(sent)}


async def recording_send(self, event, message, **kwargs):
    return await record_message(message)


async def recording_api(self, **kwargs):
    pushes.append((self.self_id, kwargs["message_type"], kwargs.get("group_id")))
    return await record_message(kwargs["message"])


# 真实适配器和 uninfo 解析，只替换数据请求和发送出口；不启动连接。
adapter = nonebot.get_adapter(Adapter)
bot = Bot(adapter, SELF)
other = Bot(adapter, "40000")
for instance in (bot, other):
    instance.send = recording_send.__get__(instance)
    instance.send_msg = recording_api.__get__(instance)
    instance.get_group_info = AsyncMock(return_value={"group_name": "测试群"})
    instance.get_group_member_info = AsyncMock(return_value={"card": "测试员"})
sequence = 2000


async def drive(
    command="/电", *, with_at=True, role="member", private=False, client=bot, group=GROUP
):
    global sequence
    sequence += 1
    message = Message(command)
    if with_at:
        message += MessageSegment.text(" ") + MessageSegment.at(TARGET)
    # 私聊用户号与群号故意相同。
    uid = int(GROUP if private else USER)
    event_type = PrivateMessageEvent if private else GroupMessageEvent
    ev = event_type(
        time=1_800_000_000,
        self_id=int(client.self_id),
        post_type="message",
        sub_type="group" if private else "normal",
        user_id=uid,
        message_type="private" if private else "group",
        message_id=sequence,
        message=message,
        original_message=message,
        raw_message=str(message),
        font=0,
        sender={"user_id": uid, "nickname": "测试员", "role": role},
        to_me=private,
        reply=None,
        group_id=int(group),  # 群临时私聊也有来源群号
    )
    sent.clear()
    await handle_event(client, ev)
    assert len(sent) == 1, (command, sent)
    return sent[0]


def image_bytes(message):
    parts = [segment for segment in message if segment.type == "image"]
    assert len(parts) == 1
    encoded = parts[0].data["file"]
    assert encoded.startswith("base64://")
    return base64.b64decode(encoded.removeprefix("base64://"))


async def check_backfire():
    platform.configure_avatar_cache(store.AVATAR_CACHE_DIR)
    network["mode"] = "ok"
    runtime.config.volt_avatar_effect = False
    forced = replace(runtime.settings, backfire_prob=1)
    with (
        patch.object(runtime.service, "settings", forced),
        patch.object(platform, "fetch_avatar", wraps=platform.fetch_avatar) as fetch,
    ):
        message = await drive()
    assert [seg.type for seg in message] == ["text", "image", "text"]
    assert "反噬" in message.extract_plain_text()
    assert fetch.await_count == 1 and fetch.await_args.args[2] == USER
    assert runtime.get_store().record(GID, USER)["num"] == 1
    assert runtime.get_store().record(GID, TARGET)["num"] == 16


async def check_daily():
    async def query(command, **kwargs):
        message = await drive(command, with_at=False, **kwargs)
        return message.extract_plain_text()

    db = runtime.get_store()
    assert bool(db.daily_data(GID).get("route")) is AUTO
    status = await query("/zapdaily 状态")
    assert "09:15" in status and ("已开启" if AUTO else "已关闭") in status
    assert "无权限" in await query("/用电日报 开启")
    assert "已开启" in await query("/电击日报 开启", role="admin")
    assert "无权限" in await query("/供电日报 关闭")
    assert "已开启" in await query("/用电日报 状态")
    assert "用法" in await query("/zapdaily 开启 其它", role="owner")
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    assert yesterday in await query("/zapdaily")
    assert yesterday in await query("/供电日报")
    with patch.object(daily, "get_target", side_effect=NotImplementedError):
        assert "不能开启" in await query("/zapdaily 开启", role="owner")
        assert yesterday in await query("/用电日报")

    # 从真实落盘的 JSON 读取，验证主动地址未绑定旧上下文或被同群另一机器人改写。
    route = json.loads(store.ACCOUNT_FILE.read_text(encoding="utf-8"))["daily"][GID]["route"]
    assert all(isinstance(value, str) for value in route.values())
    assert route["bot_id"] == SELF
    runtime.config.volt_show_avatar = False
    await drive(client=other)
    assert db.daily_data(GID)["route"] == route
    assert "尚无" in await query("/今日用电", group="12345")
    for command in ("/用电日报 关闭", "/今日用电"):
        assert "仅限群聊" in await query(command, private=True, role="owner")
    before = db.daily_data(GID)["open"]["count"]
    await drive(private=True, with_at=False)
    with patch.object(platform, "get_session", return_value=None):
        assert "仅限群聊" in await query("/zapdaily 状态", private=True, client=other)
        await drive(private=True, with_at=False, client=other)
    for client in (bot, other):
        private_key = f"private:onebot11:{client.self_id}:{GROUP}"
        assert db.record(private_key, GROUP)["num"] == 1
        assert not db.daily_data(private_key)
    assert db.daily_data(GID)["open"]["count"] == before
    assert db.daily_data(GID)["route"] == route

    # 不依赖宿主字体；真实日报取头像、文本渲染、导出和发送均执行。
    with patch.object(report_card, "render_png", return_value=AVATAR) as render:
        assert image_bytes(await drive("/zaptoday", with_at=False)) == AVATAR
        report, avatars = render.call_args.args
        assert report.live and report.count == before and not avatars
        runtime.config.volt_show_avatar = True
        send_control["fail_image"] = True
        assert "今日实时" in await query("/今日用电")
        assert render.call_args.args[1] == {USER: AVATAR, TARGET: AVATAR}
        send_control["fail_image"] = False
        with patch.dict(nonebot.get_bots(), {other.self_id: other}, clear=True):
            await check_delivery(route, report, render)
    assert "已关闭" in await query("/zapdaily 关闭", role="owner")
    assert "已关闭" in await query("/电击日报 状态")
    assert not db.daily_data(GID).get("route")
    print("nonebot daily delivery passed")


async def check_lost_response(now, render):
    # 让模拟协议端先接收，再丢弃回执。每组场景有独立的持久化标记。
    for mode in ("image", "text", "fallback"):
        accepted = []
        warnings = []
        path = Path.cwd() / f"lost-{mode}.json"
        path.write_bytes(store.ACCOUNT_FILE.read_bytes())
        db = JsonStore(path)
        await db.load()
        scheduler = DailyService(db, runtime.state, runtime.settings)

        async def lose_ack(*, message, mode=mode, accepted=accepted, **kwargs):
            if mode == "fallback" and any(s.type == "image" for s in message):
                raise ActionFailed(status="failed", retcode=100)
            accepted.append([s.type for s in message])
            raise NetworkError("WebSocket call api send_msg timeout")

        render.return_value = None if mode == "text" else AVATAR
        with patch.object(bot, "send_msg", lose_ack):
            for delta in (0, 300):
                await scheduler.tick(daily.deliver, warnings.append, now=now + delta)
            fresh = JsonStore(path)
            await fresh.load()
            restarted = DailyService(fresh, runtime.state, runtime.settings)
            await restarted.tick(daily.deliver, warnings.append, now=now + 600)
        assert accepted == [["image" if mode == "image" else "text"]], (mode, accepted)
        assert fresh.daily_data(GID)["claimed"] == date.today().isoformat()
        assert len(warnings) == 1
    render.return_value = AVATAR


async def check_delivery(route, report, render):
    pushes.clear()
    assert not await daily.deliver(GID, route, report)  # 原机器人离线，不能随机改选
    nonebot.get_bots()[SELF] = bot
    assert not await daily.deliver("onebot11:123", route, report)
    assert not await daily.deliver(GID, {**route, "bot_id": other.self_id}, report)
    for change in ({"private": True}, {"adapter": "OneBot V12"}, {"id": USER}):
        payload = json.dumps({**json.loads(route["target"]), **change})
        assert not await daily.deliver(GID, {**route, "target": payload}, report)
    with patch.object(daily, "get_bots", side_effect=[{SELF: bot}, {}]):
        assert not await daily.deliver(GID, route, report)  # 制作日报期间离线
    assert not pushes
    count = network["calls"]
    assert await daily.deliver(GID, route, report)
    assert pushes == [(SELF, "group", int(GROUP))]
    assert image_bytes(sent[-1]) == AVATAR
    assert network["calls"] == count and render.call_args.args[1] == {USER: AVATAR, TARGET: AVATAR}
    runtime.config.volt_show_avatar = False
    send_control["fail_image"] = True
    assert await daily.deliver(GID, route, report)
    assert "今日实时" in sent[-1].extract_plain_text() and not render.call_args.args[1]
    send_control["fail_all"] = True
    assert not await daily.deliver(GID, route, report)
    send_control.update(fail_all=False, fail_image=False)

    # 模拟进入次日推送时段；停电不发，恢复后只发一次。
    tomorrow = datetime.combine(date.today() + timedelta(days=1), datetime.min.time())
    now = (tomorrow + timedelta(hours=10)).timestamp()
    await check_lost_response(now, render)
    pushes.clear()
    await drive("/zapoff", with_at=False, role="owner")
    paused = await drive("/用电日报 状态", with_at=False)
    assert "已订阅，因本群停用而暂停" in paused.extract_plain_text()
    await runtime.service.daily.tick(daily.deliver, Mock(), now=now)
    assert not pushes
    await drive("/zapon", with_at=False, role="admin")
    active = await drive("/用电日报 状态", with_at=False)
    assert "已开启" in active.extract_plain_text()
    for _ in range(2):
        await runtime.service.daily.tick(daily.deliver, Mock(), now=now)
    assert pushes == [(SELF, "group", int(GROUP))] and not render.call_args.args[0].live


async def main():
    defaults = PluginConfig()
    assert defaults.volt_backfire_prob == 0.01 and not defaults.volt_daily_report
    assert defaults.volt_daily_report_time == "08:00" and defaults.volt_report_retention == 30
    assert runtime.settings.backfire_prob == 0 and runtime.settings.daily_report is AUTO
    assert runtime.settings.daily_report_time == "09:15" and runtime.settings.report_retention == 7
    original_cache_dir = store.get_plugin_cache_dir
    store.get_plugin_cache_dir = Mock(side_effect=PermissionError("cache directory denied"))
    store.resolve()
    assert store.AVATAR_CACHE_DIR is None
    store.get_plugin_cache_dir = original_cache_dir
    await runtime._prepare()
    cache_root = Path(os.environ.get("VOLT_TEST_CACHE_DIR", Path.cwd() / "cache"))
    expected = cache_root / "nonebot_plugin_volt_toy" / "avatars"
    assert expected == store.AVATAR_CACHE_DIR
    assert platform._avatar_cache._disk.directory == expected
    assert store.ACCOUNT_FILE.is_relative_to(Path.cwd())

    # 真实五档渲染；同一头像只下载一次。每条事件都有不同的 message_id。
    for tier in ("静电", "家用", "工业", "高压", "雷击"):
        settled["tier"] = tier
        message = await drive()
        assert [seg.type for seg in message] == ["text", "image", "text"]
        with Image.open(io.BytesIO(image_bytes(message))) as image:
            assert image.format == ("GIF" if tier == "雷击" else "PNG")
        assert "累计" in message.extract_plain_text()
    assert network["calls"] == 1
    files = list(expected.glob("*.avatar"))
    assert len(files) == 1 and files[0].read_bytes()[8:] == AVATAR

    # 重新创建缓存对象，验证 localstore 落盘后的原图可以复用。
    platform.configure_avatar_cache(expected)
    runtime.config.volt_avatar_effect = False
    assert image_bytes(await drive()) == AVATAR
    assert network["calls"] == 1
    runtime.config.volt_avatar_effect = True
    runtime.config.volt_avatar_effect_gif = False
    with Image.open(io.BytesIO(image_bytes(await drive()))) as image:
        assert image.format == "PNG"

    # 渲染异常回原图；图片消息发送异常回文本，账本仍然只结算一次。
    commands.effects.render = Mock(side_effect=RuntimeError("render failed"))
    assert image_bytes(await drive()) == AVATAR
    send_control["fail_image"] = True
    message = await drive()
    assert all(seg.type == "text" for seg in message)
    assert "累计" in message.extract_plain_text()
    send_control["fail_image"] = False

    # 缓存关闭时每次下载，且不会误用已有的磁盘缓存。
    runtime.config.volt_avatar_cache = False
    runtime.config.volt_avatar_effect = False
    before = network["calls"]
    for _ in range(2):
        assert image_bytes(await drive()) == AVATAR
    assert network["calls"] == before + 2
    runtime.config.volt_avatar_cache = True

    # 热缓存刷新失败仍可带图；关闭头像时完全不触发下载。
    now = [platform._avatar_cache._clock() + 3600]
    platform._avatar_cache._clock = lambda: now[0]
    network["mode"] = "fail"
    assert image_bytes(await drive()) == AVATAR
    runtime.config.volt_show_avatar = False
    before = network["calls"]
    assert all(seg.type == "text" for seg in await drive())
    assert network["calls"] == before
    runtime.config.volt_show_avatar = True

    # 首次失败、错误页面、超过大小上限都只发文字，不污染缓存。
    for mode in ("fail", "invalid", "large"):
        platform._avatar_cache = AvatarCache(directory=expected / mode)
        network["mode"] = mode
        message = await drive()
        assert all(seg.type == "text" for seg in message)
        assert "累计" in message.extract_plain_text()
        assert not list((expected / mode).glob("*.avatar"))

    count = runtime.get_store().record(GID, TARGET)["num"]
    assert count == 16, count
    for command, heading in (
        ("/被电榜", "被电榜"),
        ("/度数榜", "度数榜"),
        ("/峰值榜", "峰值榜"),
        ("/电王榜", "电王榜"),
    ):
        message = await drive(command, with_at=False)
        assert heading in message.extract_plain_text()
    assert runtime.get_store().record(GID, TARGET)["num"] == count
    await check_backfire()
    await check_daily()
    task = runtime._daily_task
    assert task is not None and not task.done()
    await runtime._shutdown()
    assert task.cancelled() and runtime._daily_task is None
    print("nonebot adapter regression passed")


if __name__ == "__main__":
    asyncio.run(main())
