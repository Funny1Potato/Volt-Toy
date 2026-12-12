"""一次指令只结算一次。两个适配器按 Outcome.target 而非请求目标取头像。"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from random import random

from . import texts
from .daily import DailyService, Route
from .daily_stats import Data, open_day, record_hit, record_trip, rollover
from .fmt import fee_text, kwh_text, span_text
from .model import Roll, settle
from .records import Record, apply_zap, at_cap, new_record
from .settings import Settings
from .state import RuntimeState
from .storage import JsonlLog, JsonStore, today_str


@dataclass(frozen=True, slots=True)
class ZapRequest:
    gid: str
    actor: str
    target: str
    actor_name: str = ""
    target_name: str = ""
    self_zap: bool = False
    privileged: bool = False
    now: float | None = None
    route: Route | None = None
    is_private: bool = False


@dataclass(slots=True)
class Outcome:
    ok: bool
    reason: str
    text: str
    main_text: str = ""
    stats_text: str = ""
    roll: Roll | None = None
    target: str = ""
    kwh: float = 0.0
    total: float = 0.0
    fails: int = 0
    count: int = 0
    extra: dict[str, object] = field(default_factory=dict)
    backfire: bool = False


class ZapService:
    def __init__(
        self,
        store: JsonStore,
        state: RuntimeState,
        settings: Settings,
        *,
        log: JsonlLog | None = None,
    ) -> None:
        self.store = store
        self.state = state
        self.settings = settings
        self.log = log
        self.daily = DailyService(store, state, settings)

    def _values(self, req: ZapRequest, **extra: object) -> dict[str, object]:
        return {
            "actor": req.actor_name or req.actor,
            "target": req.target_name or req.target,
            "cap": self.settings.receive_cap,
            "name": req.target_name or req.target,
            **extra,
        }

    def _blocked(self, reason: str, req: ZapRequest, **extra: object) -> Outcome:
        text = texts.render(texts.pick(reason, scope=req.gid), **self._values(req, **extra))
        return Outcome(ok=False, reason=reason, text=text, target=req.target)

    def _check(self, req: ZapRequest, now: float, self_zap: bool) -> Outcome | None:
        cfg = self.settings
        if not self.state.group_enabled(req.gid, cfg.group_default_enabled):
            return Outcome(False, "disabled", "本群已关闭用电业务。", target=req.target)
        if req.target in self.state.whitelist and not req.privileged:
            return self._blocked("immune", req)
        ban_left = self.state.overload_left(req.gid, req.actor, now)
        if ban_left > 0:
            minutes, seconds = span_text(ban_left)
            return self._blocked("overload", req, m=minutes, s=seconds)
        cooldown = self.state.cooldown_left(req.gid, req.target, now, cfg.cooldown)
        if cooldown > 0:
            return self._blocked("cooldown", req, s=int(cooldown) + 1)
        if not self_zap and self.state.quota_left(req.gid, req.actor, now, cfg.daily_quota) == 0:
            return self._blocked("quota", req, used=cfg.daily_quota, quota=cfg.daily_quota)
        return None

    async def zap(self, req: ZapRequest) -> Outcome:
        cfg = self.settings
        self_zap = req.actor == req.target or req.self_zap
        # 锁内判定上限和反噬、更新日报与总账；锁外才做网络、图片和审计 I/O。
        async with self.store.edit(req.gid) as (group, daily):
            now = time.time() if req.now is None else req.now
            if blocked := self._check(req, now, self_zap):
                return blocked
            today = today_str(now)
            if not req.is_private:
                rollover(daily, req.gid, today, cfg)
                if req.route and daily.get("enabled", cfg.daily_report) and not daily.get("route"):
                    daily["route"] = req.route.copy()
                if cfg.overload_ban > 0 and self.state.will_trip(
                    req.gid, req.actor, now, cfg.overload_window, cfg.overload_threshold
                ):
                    record_trip(open_day(daily, today), req.actor, req.actor_name)
            outcome = self._settle(req, group, daily, now, today, self_zap)

        # 没有在提交与更新热状态之间 await，后一条请求一定能看到本次消耗。
        self.state.note_action(
            req.gid, req.actor, now, cfg.overload_window, cfg.overload_threshold, cfg.overload_ban
        )
        if not self_zap:
            self.state.consume_quota(req.gid, req.actor, now, cfg.daily_quota)
        if outcome.roll is not None:
            self.state.mark_combo(req.gid, outcome.target, now)
            self.state.cooldown_at[(req.gid, outcome.target)] = now
        await self._write_log(req, outcome, now)
        return outcome

    def _settle(
        self,
        req: ZapRequest,
        group: dict[str, Record],
        daily: Data,
        now: float,
        today: str,
        self_zap: bool,
    ) -> Outcome:
        cfg = self.settings
        # 超限仍走原有的「一次失败」分支，不能靠反噬绕开它。
        backfire = (
            not self_zap
            and not req.is_private
            and cfg.backfire_prob > 0
            and not at_cap(group.get(req.target, {}), today, cfg.receive_cap)
            and random() < cfg.backfire_prob
        )
        uid = req.actor if backfire else req.target
        name = (req.actor_name if backfire else req.target_name) or uid
        if backfire and (
            uid in self.state.whitelist
            or at_cap(group.get(uid, {}), today, cfg.receive_cap)
            or self.state.cooldown_left(req.gid, uid, now, cfg.cooldown) > 0
        ):
            return Outcome(
                False,
                "backfire_blocked",
                f"【反噬跳闸】线路接反，但「{name}」处于保护中。双方均未受电。",
                target=uid,
                backfire=True,
            )
        combo = self.state.combo_count(req.gid, uid, now)
        roll = settle(
            combo=combo,
            self_zap=self_zap,
            crit_prob=cfg.crit_prob,
            self_efficiency=cfg.self_efficiency,
        )
        record = group.setdefault(uid, new_record())
        result = apply_zap(
            record,
            req.actor,
            roll,
            cap=cfg.receive_cap,
            today=today,
            now=now,
            actor_name=req.actor_name,
            target_name=name,
            backfire=backfire,
        )
        pool, seconds = "over_cap", 0
        if result.ok and req.is_private:
            pool = "self" if self_zap else roll.tier
        elif result.ok:
            pool, seconds = record_hit(
                open_day(daily, today),
                actor=req.actor,
                actor_name=req.actor_name,
                intended=req.target,
                intended_name=req.target_name,
                roll=roll,
                now=now,
                backfire=backfire,
            )
        total = float(record.get("kwh", 0.0))
        n, fail = int(record["num"]), int(record.get("fail", 0))
        values = self._values(
            req,
            v=roll.volt,
            ah=roll.ah,
            tier=roll.tier,
            kwh=kwh_text(roll.kwh),
            n=n,
            total=kwh_text(total),
            fail=fail,
            fee=fee_text(cfg.fee(roll.kwh)),
            combo=combo + 1,
            seconds=seconds,
            backfires=record.get("day_backfires", 0),
        )
        # 只细分文案池，不改变抽取、账本或日报的事件类型。
        copy_pool = pool
        if backfire and roll.crit and roll.tier == "雷击":
            copy_pool = "backfire_jackpot"
        elif pool == "backfire" and record["day_backfires"] > 1:
            copy_pool = "backfire_again"
        template = texts.pick(copy_pool, scope=req.gid)
        head = texts.render(template, **values)
        if not result.ok:
            stats = f"「{name}」共被电 {n} 次，其中 {fail} 次失败，实际计量 {total:.2f} 度。"
        else:
            if backfire:
                # 反噬自带对白，连击与暴击只进标题，不在包袱后面追加旁白。
                label = f"反噬 · {roll.tier}" + (" · 暴击" if roll.crit else "")
                if combo:
                    label += f" · {combo + 1} 连"
                head = f"【{label}】{roll.volt}V / {roll.ah:.2f}Ah / {roll.kwh:.2f} 度\n{head}"
            elif roll.crit or combo:
                # 同时发生时只接一句，避免两句随机旁白互相打架。
                line = texts.pick("crit" if roll.crit else "combo", scope=req.gid)
                prefix = f"{combo + 1} 连 · " if combo and roll.crit else ""
                head += f"\n{prefix}{line}"
            stats = f"「{name}」第 {n} 次受电，累计 {total:.2f} 度（约 {cfg.fee(total):.2f} 元）"
            if fail:
                stats += f"，失败 {fail} 次"
            if backfire and "{backfires}" not in template:
                stats += f"，今日反噬 {record['day_backfires']} 次"
            stats += "。"
        return Outcome(
            ok=result.ok,
            reason="backfire" if backfire else result.reason,
            text=f"{head}\n{stats}",
            main_text=head,
            stats_text=stats,
            roll=roll,
            target=uid,
            kwh=result.kwh,
            total=total,
            fails=fail,
            count=n,
            backfire=backfire,
            extra={"tier": roll.tier, "scene": pool},
        )

    async def _write_log(self, req: ZapRequest, outcome: Outcome, now: float) -> None:
        if not self.settings.is_log or self.log is None:
            return
        roll = outcome.roll
        await self.log.append(
            {
                "ts": round(now, 3),
                "gid": req.gid,
                "actor": req.actor,
                "target": outcome.target,
                "intended": req.target,
                "backfire": outcome.backfire,
                "v": roll.volt if roll else 0,
                "ah": roll.ah if roll else 0,
                "kwh": outcome.kwh,
                "tier": roll.tier if roll else "",
                "crit": roll.crit if roll else False,
                "combo": roll.combo if roll else 0,
                "result": "ok" if outcome.ok else "fail",
                "reason": outcome.reason,
                "date": today_str(now),
            }
        )
