"""用电日报：保存群聊地址，并在没有事件上下文时向原机器人、原会话投递。"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable

from nonebot import get_bots, logger
from nonebot.adapters import Bot, Event
from nonebot.exception import ActionFailed, ApiNotAvailable
from nonebot_plugin_alconna.uniseg import Image, SerializeFailed, Target, UniMessage, get_target

from volt_toy_core.report_card import Report

from . import platform, runtime

# 仅允许本地无法导出、接口不可用或平台明确拒绝。NetworkError 可能只是回执丢失。
_NOT_SENT = (SerializeFailed, ApiNotAvailable, ActionFailed)


def _group_session(bot: Bot, target: Target, gid: str) -> platform.SceneInfo | None:
    if (
        target.private is not False
        or not target.id
        or target.self_id != bot.self_id
        or target.adapter != bot.adapter.get_name()
        or (target.platform and getattr(bot, "platform", None) not in target.platform)
    ):
        return None
    session = platform.from_target(bot, target)
    return session if session.key == gid else None


def route_for(bot: Bot, event: Event, session: platform.SceneInfo) -> dict[str, str] | None:
    if session.is_private or not bot.self_id or session.bot_id != bot.self_id:
        return None
    try:
        target = get_target(event, bot)
        if target.id != session.chat_id or _group_session(bot, target, session.key) is None:
            return None
        # dump 不包含事件 source；保留频道父级、平台和话题等主动发送所需信息。
        payload = json.dumps(target.dump(), ensure_ascii=False, allow_nan=False)
        return {"bot_id": bot.self_id, "target": payload}
    except Exception as error:
        logger.debug(f"volt-toy: 无法保存日报地址: {error}")
        return None


def avatar_for(
    bot: Bot, session: platform.SceneInfo
) -> Callable[[str], Awaitable[bytes | None]] | None:
    config = runtime.config
    if not config.volt_show_avatar:
        return None

    async def fetch(uid: str) -> bytes | None:
        return await platform.fetch_avatar(
            bot, session, uid, config.volt_avatar_timeout, cache_enabled=config.volt_avatar_cache
        )

    return fetch


async def send_report(bot: Bot, target: Target | Event, text: str, image: bytes | None) -> None:
    if image:
        try:
            # 不能让 uniseg 自动把不支持的图片降级成 “[image]”。
            await UniMessage(Image(raw=image)).send(target=target, bot=bot, fallback=False)
            return
        except _NOT_SENT as error:
            logger.debug(f"volt-toy: 日报图片未发出，回退文本: {error}")
    await UniMessage.text(text).send(target=target, bot=bot)


async def deliver(gid: str, route: dict[str, str], report: Report) -> bool:
    try:
        # Target.select() 在原机器人离线时可能改选其它机器人，必须显式指定 bot。
        bot = get_bots().get(route["bot_id"])
        if bot is None:
            return False
        target = Target.load(json.loads(route["target"]))
        session = _group_session(bot, target, gid)
        if session is None:
            return False
        text, image = await runtime.service.daily.message(report, avatar_for(bot, session))
        if get_bots().get(bot.self_id) is not bot:  # 取头像、渲染期间可能掉线或重连
            return False
    except Exception as error:
        logger.warning(f"volt-toy: 群 {gid} 日报准备失败，尚未发送: {error}")
        return False

    # 一旦进入发送阶段，不能把未知异常当成“未投递”，由调度器保留当天的占位。
    try:
        await send_report(bot, target, text, image)
        return True
    except _NOT_SENT as error:
        logger.warning(f"volt-toy: 群 {gid} 日报未发出: {error}")
        return False
