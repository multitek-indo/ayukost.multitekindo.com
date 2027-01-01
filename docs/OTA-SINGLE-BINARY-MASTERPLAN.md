# V1.3.3 Single Binary Upload
Baseline: 44c23e85ce854e7fe86b5190fec511a105035687.
Goal: mobile and desktop browser upload of one ESP32 application binary.
## Architecture
- Preserve existing signed upload and immutable release validation.
- Add isolated local signing service, separate Unix identity and private key directory. Web service never reads private key.
- One-time installer provisioning, no silent replacement of existing trust anchor. Export public key for commissioning firmware. Encrypted offline key backup.
- Admin-only upload, existing CSRF protection, bounded streaming, rate and storage limits, reauthentication before signing. Derive digest and size server-side; verify version and contact pin against embedded universal marker. Minimum version must be explicit and validated. Reject merged images, invalid or incompatible images, duplicates and unsigned deployment.
- Sign canonical manifest with P-256, verify result using existing publish_release. Audit actor, release and digest. Do not log secrets.
- Mobile responsive form, binary file and version metadata, upload result and catalog. Preserve offline signing option.
- Keep production OTA activation disabled until commissioning, physical A/B and rollback tests pass. Existing firmware 1.0.3 OTA capability is not established.
## Gates
1. Isolated signer and one-time provisioning, no key overwrite.
2. Valid/invalid image, unauthorized requests, CSRF, replay, size, duplicate and signer failure tests.
3. Mobile and desktop browser upload UAT.
4. Backup/recovery and key continuity test.
5. CI and production repository-only deployment.
6. Separate room 03 commissioning and isolated-load physical OTA test.
No changes to relay control or MQTT activation in repository-only release.
