"""日报的查询、封版和订阅。平台只负责解析路由、取头像、把消息发出去。"""

from __future__ import annotations

import asyncio
import random
import time
from collections.abc import Awaitable, Callable
from datetime import date, timedelta

from . import report_card, texts
from .daily_stats import Data, archived, make_report, rollover
from .report_card import Report
from .settings import Settings
from .state import RuntimeState
from .storage import JsonStore, today_str

Route = dict[str, str]
Avatar = Callable[[str], Awaitable[bytes | None]]
# True 已投递；仅 False 明确未发出。缺少确认、超时或发送异常均不能自动重发。
Delivery = Callable[[str, Route, Report], Awaitable[bool | None]]
Message = tuple[str, bytes | None]


def _yesterday(today: str) -> str:
    return (date.fromisoformat(today) - timedelta(days=1)).isoformat()


class DailyService:
    def __init__(self, store: JsonStore, state: RuntimeState, settings: Settings) -> None:
        self.store = store
        self.state = state
        self.settings = settings
        self._render_slots = asyncio.Semaphore(2)
        self._maintained = ""
        self._retry_at: dict[str, float] = {}

    def _enabled(self, data: Data) -> bool:
        return data.get("enabled", self.settings.daily_report)

    def _group_active(self, gid: str) -> bool:
        return self.state.group_enabled(gid, self.settings.group_default_enabled)

    def _status(self, gid: str, data: Data, route: Route | None) -> str:
        if not self._enabled(data):
            return "已关闭"
        if not self._group_active(gid):
            return "已订阅，因本群停用而暂停"
        if not (data.get("route") or route):
            return "暂无可用投递地址（仅手动查询）"
        return "已开启"

    async def command(
        self,
        gid: str,
        action: str,
        *,
        admin: bool,
        route: Route | None,
        avatar: Avatar | None = None,
        now: float | None = None,
    ) -> Message:
        action = action.strip() or "昨日"
        if action in ("开启", "关闭"):
            if not admin:
                return "无权限使用此命令。", None
            if action == "开启" and not route:
                return "无法取得群投递地址，不能开启定时推送。仍可手动查询。", None
            async with self.store.edit(gid) as (_, data):
                data["enabled"] = action == "开启"
                if action == "开启":
                    data["route"] = route.copy()
                else:
                    data.pop("route", None)
            return f"本群用电日报推送{self._status(gid, data, route)}。", None
        if action == "状态":
            status = self._status(gid, self.store.daily_data(gid), route)
            clock = self.settings.daily_report_time
            return f"本群用电日报推送{status}，推送时间 {clock}（服务器本地时间）。", None
        if action not in ("今日", "昨日"):
            return "用法：/用电日报 [开启|关闭|状态]，或 /今日用电。", None
        live = action == "今日"
        async with self.store.edit(gid) as (_, data):
            today = today_str(now)
            day = today if live else _yesterday(today)
            rollover(data, gid, today, self.settings)
            current = data.get("open", {})
            if live:
                report = (
                    make_report(gid, current, self.settings, live=True)
                    if current.get("count") and current["day"] == today
                    else None
                )
            else:
                report = archived(data, day)
        if not report:
            if live:
                return f"{day} · 今日尚无成功用电记录，电表还在休息。", None
            empty = random.Random(f"{gid}:{day}").choice(texts.POOLS["news_empty"])
            return f"{day} · {empty}", None
        return await self.message(report, avatar)

    async def message(self, report: Report, avatar: Avatar | None = None) -> Message:
        text = report_card.render_text(report)
        images: dict[str, bytes] = {}

        async def get(uid: str) -> None:
            try:
                if avatar is not None and (raw := await asyncio.wait_for(avatar(uid), 6)):
                    images[uid] = raw
            except Exception:
                pass  # 单个头像失败不影响整份日报

        async with self._render_slots:
            if avatar:
                await asyncio.gather(*(get(uid) for uid in {a.uid for a in report.awards}))
            try:
                png = await asyncio.to_thread(report_card.render_png, report, images)
            except Exception:
                return text, None
        return text, png

    def _due(self, gid: str, data: Data, day: str) -> bool:
        return bool(
            self._enabled(data)
            and data.get("route")
            and data.get("claimed") != day
            and day in data.get("archive", {})
            and self._group_active(gid)
        )

    async def _deliver(self, gid: str, day: str, deliver: Delivery, now: float) -> None:
        # 先持久化占位，避免并发 tick 或进程在发送后退出造成重复推送。
        async with self.store.edit(gid) as (_, data):
            if not self._due(gid, data, day):
                return
            report = archived(data, day)
            if not report:
                return
            route = data["route"].copy()
            data["claimed"] = day
        # 单个平台卡住时不应永久阻塞其余群；超时后投递状态不明，保留占位。
        self._retry_at.pop(gid, None)
        try:
            result = await asyncio.wait_for(deliver(gid, route, report), timeout=60)
        except Exception as error:
            raise RuntimeError(
                f"{day} 日报投递结果不明，保留去重标记，不再自动重发：{error!r}"
            ) from error
        if result is True:
            return
        if result is not False:
            raise RuntimeError(f"{day} 日报缺少投递确认，保留去重标记，不再自动重发")
        # 只有适配层明确返回未投递才重试。异常中断、结果不明时保留占位。
        self._retry_at[gid] = now + 300
        async with self.store.edit(gid) as (_, data):
            if data.get("claimed") == day:
                del data["claimed"]

    async def tick(
        self, deliver: Delivery, warn: Callable[[str], None], *, now: float | None = None
    ) -> None:
        now = time.time() if now is None else now
        today = today_str(now)
        yesterday = _yesterday(today)
        due = time.strftime("%H:%M", time.localtime(now)) >= self.settings.daily_report_time
        maintain = self._maintained != today
        if not maintain and not due:
            return
        clean = True
        for gid in self.store.daily_groups():
            try:
                if maintain:
                    async with self.store.edit(gid) as (_, data):
                        rollover(data, gid, today, self.settings)
                data = self.store.daily_data(gid)
                if due and now >= self._retry_at.get(gid, 0) and self._due(gid, data, yesterday):
                    await self._deliver(gid, yesterday, deliver, now)
            except Exception as error:
                clean = False
                warn(f"volt-toy: {gid} 日报处理失败: {error}")
        if clean:
            self._maintained = today

    async def run(self, deliver: Delivery, warn: Callable[[str], None]) -> None:
        """启动补检当天应推的昨日公报；不补更早的日报。由适配层负责取消任务。"""
        while True:
            await self.tick(deliver, warn)
            await asyncio.sleep(30)
