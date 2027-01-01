# Manual Hardware Control — V1.2.5 design checkpoint

Status: design only; not deployable. Baseline b17eebdf (V1.2.4).

## Scope
Super Admin may request a bounded ON/OFF override for one explicitly selected hardware room. Preserve BENCH isolation, billing records, and all other rooms. ESP32 WSS 1.0.3 remains BENCH_MODE=false subject to protocol verification.

## Architecture
Use the existing Bridge/Channel/Device production command path, not bench_commands.send or a second MQTT publisher. Channel.send_one already serializes pending PING/SET, checks current database decisions, board identity, audit availability and fresh session confirmation. Extend this path with an explicit effective target and a revision that invalidates stale confirmations when an override changes. Never remove the global MONITOR_ONLY guard.

## Proposed state machine
AUTO -> manual override -> AUTO. Require existing AUTO eligibility, current bound board, healthy online hardware, no sample, authorized admin and current control revision. Reject concurrent or stale changes. Proposed maximum duration five minutes, explicit cancellation, and visible expiry. On expiry or restart reconcile the current billing target via a fresh PING before SET; do not promise physical restoration while offline. Do not queue new manual commands for offline devices. Persist audit events for actor, room, target, expiry and outcome; distinguish accepted request, matching ACK, timeout and unknown physical state. Decide persistence and restart behavior explicitly before implementation.

## Acceptance gates
- RBAC, CSRF and strict payload validation; global guard blocks manual SET.
- Reject BENCH, simulator, sample, stale revision, wrong board and disconnected device.
- Existing production session marker, fresh PING, non-retained QoS 1 SET and matching ACK.
- No competing AUTO SET during override; no cross-room impact; expiry/cancel reconciles latest schedule.
- Test disconnect, reconnect, restart, profile change, board change, duplicate request, ACK timeout and audit failure.
- Existing regression suite and isolated broker integration pass before PR approval.
- Hardware commissioning on room 01 with mains load isolated; verify GPIO and physical contacts separately from logical ACK.
- No merge or VPS deployment before review and explicit approval.

## Next implementation checkpoint
Inspect Device.packet/accept, control_key, still_current, snapshot, authorization and transaction boundaries. Implement state and scheduler integration first, then API, dashboard and tests. Update version and deployment checks only after feature tests pass.
