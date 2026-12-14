"""Volt-Toy 内核：与框架无关的抽取、记账、文案与业务编排。

图片渲染使用 Pillow。适配层负责提供存储路径、会话信息与消息发送。
"""

from .model import TIERS, Roll, Tier, settle, tier_of
from .rankings import kings, top
from .records import Record, Result, apply_zap, new_record, roll_day
from .service import Outcome, ZapRequest, ZapService
from .settings import Settings
from .state import RuntimeState
from .storage import JsonlLog, JsonStore

__all__ = [
    "TIERS",
    "JsonStore",
    "JsonlLog",
    "Outcome",
    "Record",
    "Result",
    "Roll",
    "RuntimeState",
    "Settings",
    "Tier",
    "ZapRequest",
    "ZapService",
    "apply_zap",
    "kings",
    "new_record",
    "roll_day",
    "settle",
    "tier_of",
    "top",
]

__version__ = "0.3.1"
