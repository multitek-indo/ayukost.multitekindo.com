# AyuKost V1.2 — Management release checklist

Status: draft, not approved for production. Base: fix/ayukost-backend-v1.1.
PR #3. Dashboard QA is the current priority; MQTT and firmware regression are deferred, not passed.

## Scope
- Single-property name per installation; not a multi-tenant SaaS.
- Admin-only property and room-location configuration.
- Authenticated occupant registration and cashflow, including XLSX/PDF.
- Preserve existing room numbers, state icons, billing, quick lease workflow and MQTT configuration.
- Cashflow is a manual ledger, not automatically synchronized with rent payments.
- Export limit: 5000 entries per request. Identity upload limit: 2 MiB.

## Release gates
- Latest commit dashboard job green, including new management API and browser tests.
- Inspect desktop/mobile previews with labels, existing state icons and cashflow.
- Verify valid identity upload, encryption, authorization and cleanup.
- Verify upgrade on disposable environment with existing data and export dependencies.
- Record deferred MQTT/firmware findings separately; do not claim full system certification.

## Deployment and rollback (operator approval required)
Do not deploy from this draft PR. Before any approved release, record the exact production commit,
service configuration and runtime paths. Use the existing backup procedure and verify a restorable
database snapshot and its matching encryption key. Preserve file permissions and restrict backup access.
Test restore on an isolated instance before changing production. Use the existing upgrade procedure
only after confirming it supports the selected release and dependencies.
If validation fails, stop the service, restore the previous runtime and compatible database/key snapshot
using the verified backup procedure, then restart and check health and dashboard. Do not restore an
old database over new transactions without explicit reconciliation and approval. Do not change MQTT
credentials, topics, firmware or device configuration as part of this dashboard release.

## Privacy
Identity images contain personal data. Restrict access to authorized operators, protect backups and
encryption keys, and define retention and deletion policies before collecting real KTP images.
Deleting a live profile does not erase historical backups. Use synthetic images in QA only.
