# AyuKost OTA foundation (proposed V1.3.0)
Status: development only; not deployable. Preserve existing production behavior.
## Architecture
MQTT carries authenticated per-device jobs and status; HTTPS streams immutable signed application binaries into inactive OTA partitions. Server stores release history. Device keeps current and previous applications and local configuration. Never distribute a binary with another room's embedded credentials.
## Gates
1. Audit actual flash, partition sizes, binary size, bootloader rollback support, runtime heap and relay startup behavior. USB commissioning required if existing firmware lacks OTA.
2. Migrate device identity and credentials to separate versioned NVS records without deleting WiFi profiles. Preserve backward compatibility on rollback. No fleet-wide binary until verified.
3. Signed manifest binds release ID, version, target hardware, partition compatibility, size and SHA-256. Pin trusted signing public key; keep private key offline. Verify TLS and signature before selecting boot partition. No insecure TLS fallback.
4. Separate download and activation; use bounded streaming and timeouts. Reject concurrent jobs, wrong device, expired/replayed jobs and incompatible versions. Persist job identity across restart. Do not touch bootloader or partition table via application OTA.
5. Verify actual rollback-enabled bootloader; pending verification must be resolved by bounded self-test, watchdog and explicit valid/invalid APIs. Test network loss, power interruption and NVS compatibility. No promise of uninterrupted relay during reboot.
6. Add authenticated Super Admin release/job API, persistent audit, MQTT ACL, dashboard and bounded rollout. Preserve current SET/PING and manual override behavior; defer activation during manual override.
7. CI, isolated broker, physical test, canary 1 device then staged rollout; stop on first critical failure. Explicit approval before merge/deploy.
## Deferred
Automatic WiFi AP fallback and prior R01-R03 changes are out of scope.
