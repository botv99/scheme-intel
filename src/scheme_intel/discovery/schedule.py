"""
Weekly Wednesday Schedule Controller for Scheme Intel Discovery Engine.
Guarantees execution strictly once weekly on Wednesdays (IST) unless explicitly overridden.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple
from ..logger import get_logger

logger = get_logger(__name__)

# India Standard Time (UTC+5:30)
IST = timezone(timedelta(hours=5, minutes=30))


def now_ist() -> datetime:
    """Current timestamp in India Standard Time."""
    return datetime.now(timezone.utc).astimezone(IST)


def is_wednesday_ist(dt: Optional[datetime] = None) -> bool:
    """
    Check if the given datetime (or current time if None) is Wednesday in IST.
    In Python datetime, Monday=0, Tuesday=1, Wednesday=2.
    """
    check_time = (dt or datetime.now(timezone.utc)).astimezone(IST)
    return check_time.weekday() == 2


def should_run_discovery(
    force: bool = False,
    dt: Optional[datetime] = None,
) -> Tuple[bool, str]:
    """
    Determine whether the weekly discovery engine should proceed.
    Returns:
        (proceed: bool, reason: str)
    """
    if force:
        return True, "Execution forced (--force flag enabled)."

    target_dt = (dt or datetime.now(timezone.utc)).astimezone(IST)
    if is_wednesday_ist(target_dt):
        return True, f"Scheduled execution verified: Today is Wednesday ({target_dt.strftime('%Y-%m-%d %A')} IST)."

    day_name = target_dt.strftime("%A")
    date_str = target_dt.strftime("%Y-%m-%d")
    return (
        False,
        f"Discovery engine runs weekly on Wednesdays. Current date is {date_str} ({day_name} IST). "
        f"Skipping scheduled run (use --force to bypass).",
    )
