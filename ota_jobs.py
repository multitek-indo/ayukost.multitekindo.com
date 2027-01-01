"""Pure OTA job policy. No MQTT publishing or production integration."""
from enum import Enum

class State(str, Enum):
    QUEUED = "queued"
    PRECHECK = "precheck"
    DOWNLOADING = "downloading"
    READY = "ready"
    ACTIVATING = "activating"
    VERIFYING = "verifying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    ROLLED_BACK = "rolled_back"
    UNKNOWN = "unknown"

# UNKNOWN requires operator reconciliation, never automatic redispatch.
TRANSITIONS = {
    State.QUEUED: {State.PRECHECK, State.CANCELLED, State.FAILED},
    State.PRECHECK: {State.DOWNLOADING, State.FAILED, State.CANCELLING, State.UNKNOWN},
    State.DOWNLOADING: {State.READY, State.FAILED, State.CANCELLING, State.UNKNOWN},
    State.READY: {State.ACTIVATING, State.CANCELLING, State.FAILED, State.UNKNOWN},
    State.CANCELLING: {State.CANCELLED, State.UNKNOWN, State.FAILED},
    State.ACTIVATING: {State.VERIFYING, State.UNKNOWN, State.ROLLED_BACK},
    State.VERIFYING: {State.SUCCEEDED, State.ROLLED_BACK, State.UNKNOWN},
}

def transition(current: State, requested: State, *, activation_approved: bool = False) -> State:
    if not isinstance(current, State) or not isinstance(requested, State):
        raise ValueError("invalid state")
    if requested not in TRANSITIONS.get(current, set()):
        raise ValueError("invalid transition")
    if requested is State.ACTIVATING and activation_approved is not True:
        raise ValueError("explicit activation approval required")
    return requested

# Caller must authenticate device and correlate job, release, board, session,
# sequence and expected state; persist transitions atomically before dispatch.
# A timeout after activation is UNKNOWN, not proof of failure or rollback.
