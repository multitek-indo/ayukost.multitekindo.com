"""Pure manual override policy; not yet wired into the MQTT publisher."""
from dataclasses import dataclass
import math

MAX_DURATION = 300


@dataclass(frozen=True)
class Override:
    room: int
    target: bool
    baseline: tuple
    connection: str
    board: str
    expires: float
    revision: str


def eligible(unit, status, *, monitor_only, audit_paused):
    return (
        not monitor_only and not audit_paused
        and unit.get("automatic") is True
        and not unit.get("sample")
        and status.get("online") is True
        and status.get("connected") is True
        and status.get("kind") == "esp32"
        and not status.get("warning")
        and bool(unit.get("bound_board"))
        and unit["bound_board"] == status.get("board")
        and bool(status.get("connection"))
    )


def create_override(unit, status, baseline, target, duration, now, revision,
                    *, monitor_only, audit_paused):
    if not eligible(unit, status, monitor_only=monitor_only,
                    audit_paused=audit_paused):
        raise ValueError("Hardware control unavailable")
    if type(target) is not bool or type(duration) is not int or not 1 <= duration <= MAX_DURATION:
        raise ValueError("Invalid target or duration")
    if not math.isfinite(now) or not revision:
        raise ValueError("Invalid clock or revision")
    return Override(unit["room"], target, baseline, status["connection"],
                    status["board"], now + duration, revision)


def active(override, unit, status, baseline, now, *, monitor_only, audit_paused):
    """Fail closed; caller must invalidate stale leases and recheck before SET."""
    return (
        override is not None and math.isfinite(now)
        and now < override.expires
        and override.room == unit.get("room")
        and override.baseline == baseline
        and override.connection == status.get("connection")
        and override.board == status.get("board")
        and eligible(unit, status, monitor_only=monitor_only,
                     audit_paused=audit_paused)
    )
