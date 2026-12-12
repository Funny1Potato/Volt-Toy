"""跨协议会话解析（依据 nonebot-plugin-uninfo 与 alconna 官方文档）。

- `get_session(bot, event)`：uninfo 的公开接口，适配器不支持时返回 None
- `get_target(event, bot)`：alconna 的回落，只保证有会话 id
- 群键：`适配器slug:scene_path`（群=群号，频道=父id_子id），私聊另按机器人隔离
- 昵称/头像：uninfo 的 `User.name` / `User.avatar`，取不到再退回 id
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from nonebot import get_driver, logger
from nonebot.adapters import Bot, Event
from nonebot_plugin_alconna.uniseg import At, Target, UniMessage, get_target
from nonebot_plugin_uninfo import get_interface, get_session

from volt_toy_core.avatars import MAX_AVATAR_BYTES, AvatarCache

_avatar_cache = AvatarCache()


def configure_avatar_cache(directory: Path | None) -> None:
    global _avatar_cache
    _avatar_cache = AvatarCache(directory=directory, logger=logger.debug)


_ADAPTER_ALIASES = {
    "OneBot V11": "onebot11",
    "OneBot V12": "onebot12",
}

# uninfo 在各适配器里统一了角色 id（见 uninfo permission.py 的 ADMIN/OWNER）
_ADMIN_ROLE_IDS = {"OWNER", "ADMINISTRATOR"}
_ADMIN_ROLE_NAMES = {"owner", "admin"}


def adapter_name_of(value: Any) -> str:
    """SupportAdapter 是枚举，必须取 .value 才是 'onebot11'。"""
    return str(getattr(value, "value", value) or "")


def adapter_slug(name: Any) -> str:
    text = adapter_name_of(name).strip()
    if text in _ADAPTER_ALIASES:
        return _ADAPTER_ALIASES[text]
    return re.sub(r"[^0-9a-z]+", "", text.lower()) or "unknown"


def _user_name(user: Any) -> str:
    if user is None:
        return ""
    return str(getattr(user, "name", None) or getattr(user, "nick", None) or "")


@dataclass(slots=True)
class SceneInfo:
    key: str
    slug: str
    scene_path: str
    chat_id: str
    user_id: str
    user_name: str
    card: str = ""
    avatar: str = ""
    is_private: bool = False
    is_channel: bool = False
    adapter: str = ""
    role_id: str = ""
    role_name: str = ""
    bot_id: str = ""
    scene_type: Any = None
    member_scene_type: Any = None
    member_scene_id: str = ""

    @property
    def display_user(self) -> str:
        return self.card or self.user_name or self.user_id


def _role_fields(member: Any) -> tuple[str, str]:
    role = getattr(member, "role", None) if member is not None else None
    if role is None:
        return "", ""
    return str(getattr(role, "id", "") or ""), str(getattr(role, "name", "") or "")


def _scene_key(bot: Bot, slug: str, path: str, private: bool) -> str:
    # 群键保持兼容；私聊用户号可能恰好等于群号，不能合并记账或投递。
    return f"private:{slug}:{bot.self_id}:{path}" if private else f"{slug}:{path}"


async def _from_uninfo(bot: Bot, event: Event, session: Any) -> SceneInfo:
    scene = session.scene
    member = getattr(session, "member", None)
    user = getattr(session, "user", None)
    parent = getattr(scene, "parent", None) or scene
    slug = adapter_slug(session.adapter)
    role_id, role_name = _role_fields(member)
    private = bool(scene.is_private)
    return SceneInfo(
        key=_scene_key(bot, slug, str(session.scene_path), private),
        slug=slug,
        scene_path=str(session.scene_path),
        chat_id=str(scene.id),
        user_id=str(getattr(user, "id", "") or _event_user_id(event)),
        user_name=_user_name(user),
        card=str(getattr(member, "nick", "") or "").strip(),
        avatar=str(getattr(user, "avatar", "") or ""),
        is_private=private,
        is_channel=bool(getattr(scene, "is_channel", False)),
        adapter=bot.adapter.get_name(),
        role_id=role_id,
        role_name=role_name.lower(),
        bot_id=str(getattr(session, "self_id", "") or getattr(bot, "self_id", "")),
        scene_type=getattr(scene, "type", None),
        member_scene_type=getattr(parent, "type", None),
        member_scene_id=str(getattr(parent, "id", "") or ""),
    )


def _event_user_id(event: Event) -> str:
    try:
        return str(event.get_user_id() or "")
    except Exception:
        return ""


async def resolve(bot: Bot, event: Event) -> SceneInfo | None:
    """解析当前事件所属会话；适配器不支持时返回 None。"""
    try:
        session = await get_session(bot, event)
    except Exception as error:
        logger.debug(f"volt-toy: uninfo 解析会话失败: {error}")
        session = None

    # uninfo 的会话缓存按事件 session_id 命中，可能来自另一机器人。
    info = None
    if session is not None and str(getattr(session, "self_id", "")) == bot.self_id:
        try:
            info = await _from_uninfo(bot, event, session)
        except Exception as error:
            logger.debug(f"volt-toy: uninfo 会话结构异常: {error}")

    # OneBot 的群临时会话是私聊，但可能附带来源 group_id；uniseg 优先读群号。
    slug = adapter_slug(bot.adapter.get_name())
    if (slug == "onebot11" and getattr(event, "message_type", None) == "private") or (
        slug == "onebot12" and getattr(event, "detail_type", None) == "private"
    ):
        if info is not None and info.is_private:
            return info
        uid = _event_user_id(event)
        return from_target(bot, Target.user(uid), uid) if uid else None
    if info is None:
        try:
            info = from_target(bot, get_target(event, bot), _event_user_id(event))
        except Exception as error:
            logger.debug(f"volt-toy: 无法解析会话: {error}")
            return None
    if info.slug == "onebot11" and not info.is_private:
        # OneBot V11 每条消息都带当前身份，不能用缓存中可能已撤销的管理员权限。
        info.role_id = ""
        info.role_name = getattr(getattr(event, "sender", None), "role", None) or ""
    return info


def from_target(bot: Bot, target: Target, uid: str = "") -> SceneInfo:
    """uniseg 会话回落与离线保存的日报地址使用同一套键。"""
    path = f"{target.parent_id}_{target.id}" if (target.channel and target.parent_id) else target.id
    slug = adapter_slug(bot.adapter.get_name())
    return SceneInfo(
        key=_scene_key(bot, slug, path, target.private),
        slug=slug,
        scene_path=str(path),
        chat_id=str(target.id),
        user_id=uid,
        user_name=uid,
        is_private=bool(getattr(target, "private", False)),
        is_channel=bool(getattr(target, "channel", False)),
        adapter=bot.adapter.get_name(),
        bot_id=str(getattr(bot, "self_id", "") or ""),
    )


async def member_name(bot: Bot, session: SceneInfo | None, uid: str) -> str:
    """按 id 取显示名：群名片 > 昵称 > id。"""
    uid = str(uid or "").strip()
    if not uid or session is None:
        return uid
    interface = get_interface(bot)
    if interface is None:
        return uid
    if session.member_scene_type is not None and session.member_scene_id:
        try:
            member = await interface.get_member(
                session.member_scene_type, session.member_scene_id, uid
            )
            if member is not None:
                return str(
                    getattr(member, "nick", "") or _user_name(getattr(member, "user", None)) or uid
                )
        except Exception as error:
            logger.debug(f"volt-toy: 取成员 {uid} 失败: {error}")
    try:
        user = await interface.get_user(uid)
        if user is not None:
            return _user_name(user) or uid
    except Exception as error:
        logger.debug(f"volt-toy: 取用户 {uid} 失败: {error}")
    return uid


def replied_target(event: Any) -> tuple[str, str] | None:
    """引用回复时，取被引用消息的发送者作为默认目标。

    目前只覆盖 OneBot 系（event.reply）；其它适配器没有 reply 信息时返回 None，
    调用方会退回「电自己」。
    """
    reply = getattr(event, "reply", None)
    sender = getattr(reply, "sender", None) if reply is not None else None
    if sender is None:
        return None
    uid = str(getattr(sender, "user_id", "") or "")
    if not uid:
        return None
    name = str(getattr(sender, "nickname", "") or getattr(sender, "card", "") or uid)
    return uid, name


async def mentioned_self(bot: Bot, event: Event, self_id: str) -> bool:
    """判断这条消息是否 @ 了机器人。

    命令解析会先把「@ 机器人」剥掉（to_me 处理），所以 `/电 @bot` 在参数里
    看不到 At，只能回到原始消息里查一次。
    """
    if not self_id:
        return False
    try:
        message = event.get_message()
    except Exception:
        return False
    try:
        unimsg = await UniMessage.of(message, bot=bot)
    except Exception:
        unimsg = None
    if unimsg is not None:
        return any(
            isinstance(seg, At) and str(getattr(seg, "target", "")) == self_id for seg in unimsg
        )
    for seg in message:
        if str(getattr(seg, "target", "")) == self_id:
            return True
        data = getattr(seg, "data", None)
        if isinstance(data, dict) and str(data.get("qq", "")) == self_id:
            return True
    return False


def is_admin(bot: Bot, session: SceneInfo | None, uid: str) -> bool:
    if not uid:
        return False
    superusers = set(getattr(get_driver().config, "superusers", set()) or set())
    if uid in superusers:
        return True
    if session is None or session.is_private:
        return False
    return session.role_id in _ADMIN_ROLE_IDS or session.role_name in _ADMIN_ROLE_NAMES


def _qq_like(session: SceneInfo) -> bool:
    return session.slug in {"onebot11", "onebot12", "qq"} or "qq" in session.adapter.lower()


async def _avatar_url(bot: Bot, session: SceneInfo, uid: str) -> str:
    """优先用 uninfo 给出的头像地址；QQ 系协议再用 qlogo 兜底。"""
    if uid == session.user_id and session.avatar:
        return session.avatar
    interface = get_interface(bot)
    if interface is not None:
        try:
            user = await interface.get_user(uid)
            if user is not None and user.avatar:
                return str(user.avatar)
        except Exception as error:
            logger.debug(f"volt-toy: 取头像地址失败: {error}")
    if _qq_like(session) and uid.isdigit():
        return f"https://q4.qlogo.cn/headimg_dl?dst_uin={uid}&spec=640"
    return ""


async def fetch_avatar(
    bot: Bot, session: SceneInfo, uid: str, timeout: float, *, cache_enabled: bool = True
) -> bytes | None:
    """缓存原图；过期刷新失败时尽量沿用旧头像，不影响文本结算。"""

    async def download() -> bytes | None:
        try:
            url = await _avatar_url(bot, session, uid)
            if not url.startswith(("http://", "https://")):
                return None
            async with (
                httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client,
                client.stream("GET", url) as response,
            ):
                if response.status_code != 200:
                    return None
                data = bytearray()
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_AVATAR_BYTES:
                        return None
                return bytes(data)
        except Exception as error:
            logger.debug(f"volt-toy: 头像下载失败: {error}")
            return None

    # 不按群隔离以便同一用户跨群复用；平台与机器人维度避免跨协议 id 碰撞。
    key = (session.slug, session.bot_id or str(bot.self_id), str(uid))
    return await _avatar_cache.get(key, download, enabled=cache_enabled)
