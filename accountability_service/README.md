# PathLab Accountability Service

This is a separately built internal service for host enrollment, analyzer
inventory, daily usage synchronization, and accountability reports. It does
not issue, renew, or replace `license.lic`.

## Deployment

Build the standalone archive from the repository root:

```powershell
python tools\build_accountability_zip.py
```

Extract the archive into a dedicated deployment directory, install its
`requirements-accountability.txt`, and configure a deployment-specific
environment through the service manager or secret store. The app does not load
`.env`; `.env.example` is a settings reference only. Never package or commit a
filled-in configuration.

Set `ACCOUNTABILITY_DB_PATH` to a persistent local path. Set unique,
random `ACCOUNTABILITY_SESSION_SECRET` and `ACCOUNTABILITY_ENROLLMENT_TOKEN`
values for each deployment; use a secret manager or protected service
environment for the administrator credentials. The app refuses to start when
these settings are absent or too short.

Run behind a TLS-terminating reverse proxy. Client synchronization rejects
non-HTTPS service URLs, and the admin session cookie is HTTPS-only. Restrict
the portal and API at the firewall to intended networks. SQLite does not
encrypt its own files; use a BitLocker-protected volume or equivalent
encrypted storage, plus tested backups.

Start the app from the extracted directory:

```powershell
python -m uvicorn accountability_service.main:app --host 127.0.0.1 --port 8000
```

Deploy separate archives/configuration/database paths for the company and
ClickMicrosystem environments. Do not share administrator credentials,
enrollment tokens, databases, or host tokens between them.

## Enrollment and data flow

Configure each PathLabAutomation client with `ACCOUNTABILITY_URL` and the
deployment's `ACCOUNTABILITY_ENROLLMENT_TOKEN`. On first sync the client
requests a host token and protects it with Windows DPAPI in its local database.
The host appears as Pending in the portal until an administrator approves it.
Later daily syncs use the per-host token. The central database stores only the
token hash. The client also reports a SHA-256 reference derived from the
verified license signature; the license payload and signature are not sent.

The client sends analyzer configuration/status, connection metadata, and
deduplicated sample-count events. Usage and connection events remain in local
outboxes until the service acknowledges them, and retries are idempotent.
Connection history is sent in bounded batches so an outage can catch up beyond
the current batch. It does not send ASTM payloads, patient results, patient
identifiers, or clear-text order IDs. Host hardware changes
or reinstallations require service-provider recovery because the DPAPI token
cannot be transferred to another Windows installation; local license handling
remains unchanged.

Raw usage and connection events are retained for one year. Monthly aggregates
and audit records are retained for five years. Run the portal only over HTTPS;
administrative sign-in, enrollment approval, and CSV export are audited.
Rejected enrollment/sync attempts are also audited. Events received more than
24 hours after their event timestamp are marked delayed. The report supports
daily, rolling seven-day, and calendar-month UTC views with accepted-event
drill-down.
