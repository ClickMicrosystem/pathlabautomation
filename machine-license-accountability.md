# Machine Licensing and Usage Accountability

**Status:** Approved for implementation  
**Scope:** Client-side accountability integration and a separately built central accountability service. Existing Pysan user authentication and the current host-bound license format remain in place.

## Context

The software is deployed on client premises. The vendor needs to know which
lab machines are authorized, which machines connect to the system, and how
many tests are run by each machine each month. A machine must not be usable
unless it is explicitly included in the applicable license.

## Requirements captured from discussion

1. **Machine and test counts**
   - Provide the count of licensed PathLabAutomation host computers using the
     software, even when the client adds hosts over time. One host computer
     uses one existing license; connected analyzer devices are tracked
     separately and do not consume additional host licenses.
   - Count one successfully decoded sample/report with at least one valid
     result as one test event, and report these events by analyzer and host.

2. **Machine connection reporting**
   - Provide a detailed report of all machines that have connected to the
     system.
   - The report should support identifying a machine, its client/account,
     connection history, and whether it is currently authorized.

3. **Machine-bound licensing**
   - Preserve the current signed `license.lic` format and host-machine
     validation. Do not introduce central license issuance, online leases, or
     a new license-capacity mechanism in this phase.
   - Validate the existing license at service startup and at least once every
     24 hours while running. If it is missing, invalid, or expired, stop the
     service.

4. **No supported license bypass**
   - The product must not provide a supported bypass, unlicensed mode, or
     administrative override or environment setting that permits licensed
     operation without a valid current license.
   - Keep any test-only license bypass unavailable to production deployments.

5. **Accountability service**
   - Develop a separate service responsible for machine enrollment and
     inventory, analyzer/host connection and usage reporting, and auditability.
     It records license status/host references but does not issue or enforce
     licenses.
   - The service must help prevent machines from being onboarded or used
     without the vendor's knowledge.
   - Build the accountability service separately from the client product and
     support independent deployments for the company and ClickMicrosystem
     environments, each with its own configuration and database.

6. **Daily reporting sync**
   - Use the existing LabDecoderService database as the local source for
     machine and test-usage data; do not introduce a separate local database
     just for accountability.
   - Synchronize new and previously unacknowledged usage records to the
     vendor's central accountability service once per day.
   - Store centrally received records in the central service database for
     consolidated reporting.
   - Mark local records as synced only after the central service acknowledges
     them. Unacknowledged records remain eligible for retry.

7. **Single-page reports**
   - Provide one page to view the machine and test-usage report.
   - Allow the report to be generated for daily, weekly, and monthly periods.
   - Show each machine's lab/device name and the number of tests attributed to
     that device for the selected period.

8. **Database-backed device status**
   - In PathLabAutomation, the Connected Device / Active Device Link control
     must list registered machines from the existing database and show each
     machine as Active or Inactive.
   - Persist connection status in the database when a connection is
     established or lost. Mark a machine Inactive after five minutes without
     connection activity if an unexpected disconnect is not detected directly.
   - The UI reads the persisted status from the database when the page loads
     or is refreshed; a real-time push or live connection feed to the UI is
     not required. Do not remove inactive machines from the list or their
     historical captures/configuration.

9. **Analyzer identity and packet attribution**
   - Distinguish the computer running PathLabAutomation from analyzer devices
     connected to it. The existing host-bound license remains the licensing
     identity. Accountability uses a separate persistent host ID and a
     per-host token protected by Windows DPAPI; each analyzer has its own
     device record.
   - When an ASTM packet provides a sender/device name in its header, read it
     and save it with the raw capture. Associate the raw capture and decoded
     result with the configured analyzer record and host installation, not
     only with a generic socket source.
   - If the header name is absent or does not match a configured analyzer,
     preserve the packet and mark its device attribution unknown or requiring
     review; do not discard it or guess based only on the name.

10. **Multiple analyzers on one host**
    - Support multiple analyzer devices connected to one PathLabAutomation
      computer at the same time using a separate enabled TCP listener port for
      each analyzer.
    - Receive, store, parse, and attribute each analyzer's transmissions
      independently. Do not mix packets or results between device records.
    - When configured LIS auto-submission is enabled, submit each eligible
      parsed result independently and retain its capture/device association
      and submission outcome.

11. **Connection configuration and status display**
    - In the existing Connected Device area, show each analyzer's name, IP
      address, assigned listener port, and persisted Active or Inactive
      status.
    - In the existing Connections tab, show the host computer name and IP,
      analyzer configuration and identity, local listening port, remote
      analyzer port when available, protocol, connection status, last
      connected/disconnected time, and the latest communication test/result.
    - Read and display these details from the existing database. Do not add a
      separate monitoring/status port. For serial connections, show the COM
      port and baud rate instead of network-only fields.
    - Treat an accepted TCP connection and a successfully received/parsed
      ASTM transmission as separate communication facts; display the last
      observed connection and communication result without sending probe
      traffic that could disrupt analyzer operation.

12. **Usage sync and retention**
    - Send usage and connection metadata, not raw ASTM payloads or patient
      results, to the central accountability service.
    - Retain central raw accountability events for one year and monthly
      aggregates and audit records for five years.

13. **Authentication and reporting access**
    - Keep the existing PathLabAutomation/Pysan user-authentication flow
      unchanged.
    - Restrict the standalone accountability portal to internal
      ClickMicrosystem administration. Configure its admin username and
      password at deployment time; never store the password in source,
      package artifacts, or the database as plaintext.

## Agreed reporting direction

- Reporting sync cadence: once per day.
- The existing LabDecoderService SQLite databases are the local source of
  machine and usage records; implementation uses the existing decoded,
  mapping, and raw-capture databases rather than creating a separate local
  accountability database.
- The central accountability service stores the synchronized copy in its
  central database (SQLite for the initial version, per prior discussion).
- A record is considered synced only after explicit server acknowledgment.
  Retries must not double-count tests.
- User interface: one report page with daily, weekly, and monthly views.
- Per-machine report identity: show the lab/device name and its test count.
- These decisions were approved for implementation; this document records the
  requirements, while source code and deployment artifacts track the
  implementation.

## Consolidated understanding

### Confirmed product requirements

1. The product is installed on client host computers. The vendor must
   maintain visibility of licensed hosts and their attached analyzer devices
   across clients.
2. The current signed, host-bound `license.lic` remains the authority for
   licensed operation. A host without a valid license must not run the
   service; check at startup and at least once every 24 hours while running.
   The central accountability service does not issue or enforce licenses.
3. There must be no supported license bypass or unlicensed operating mode.
   Production must not expose an environment-variable or administrative
   override that allows the service to continue without a valid license.
4. The accountability capability is a separate service from
   LabDecoderService.
5. LabDecoderService's existing SQLite databases are the source of local
   machine and test activity data. Use the existing decoded, mapping, and
   raw-capture databases, including their additive migrations and usage
   outbox; do not create a separate local accountability database.
6. Client sites synchronize new/unacknowledged machine and test information
   with the vendor's central accountability service once per day.
7. The central service stores a consolidated copy in a central database.
   SQLite is the initial central database choice from the discussion.
8. The central service provides one report page with daily, weekly, and monthly
   views, including test counts per machine and machine/device names.
9. A local record is marked Synced only after the central service confirms
   receipt. Unacknowledged records remain eligible for retry, and retries must
   not double-count tests.
10. The Connected Device / Active Device Link control lists registered
    machines from the database and displays their persisted Active or Inactive
    status. The UI does not require a real-time connection feed.
11. The PathLabAutomation host installation and the analyzers connected to it
    are distinct identities. Raw captures and decoded results are associated
    with the analyzer that sent them, using the configured listener/device
    record and the ASTM header sender name when available.
12. One host supports multiple simultaneously connected analyzer devices when
    each is assigned its own enabled TCP listener port. Each transmission is
    stored and processed independently, and eligible results are independently
    submitted to the configured LIS API.
13. The existing Connected Device area and Connections tab display analyzer
    and host configuration, network/serial endpoint details, persisted
    Active/Inactive status, connection timestamps, and the latest
    communication test/result. These views read from the database and do not
    require a separate monitoring port or real-time UI feed.
14. Count one successfully decoded sample/report with at least one valid
    result as one usage event. Use its stable order/report identity to
    deduplicate synchronization and downstream LIS retries.
15. Send only accountability and usage metadata centrally; do not send raw
    ASTM payloads or patient results. Retain central raw events for one year
    and monthly aggregates/audit records for five years.
16. Keep existing PathLabAutomation/Pysan user authentication unchanged.
    The separately deployed central portal is for internal administration and
    obtains its admin credentials from deployment-time secrets.
17. Build the central accountability service separately from the client
    product. Deployments for company and ClickMicrosystem environments use
    independent configuration and databases.

### Proposed end-to-end data flow

```text
LabDecoderService database
    -> daily sync of pending records
    -> central accountability API
    -> central database
    -> single daily/weekly/monthly report page
```

Each test event should have a stable unique identifier. The local sync process
should track Pending, InFlight, Synced, or Retry status, attempt/acknowledgment
timestamps, and a batch identifier. The central API should deduplicate retries
and acknowledge accepted events/batches. A missed daily sync should catch up
all pending records.

### Proposed host enrollment and accountability flow

```text
Client host creates accountability identity/key
    -> enrollment request is sent to central accountability service
    -> vendor approves and records the host and attached analyzers
    -> local service authenticates daily usage/connection syncs
    -> central service stores events and produces reports
```

The lab/device name is for display and reporting. Accountability uses a
persistent random host ID stored in the existing local database and a
per-host bearer token protected with Windows DPAPI. The host ID is not the
machine name, IP address, MAC address, hardware fingerprint, or license
identity. This accountability identity is separate from the existing
host-bound license and does not replace or mint `license.lic`.

The computer running PathLabAutomation and the analyzer instruments connected
to it are different entities: licensing applies to the host installation,
while packet attribution and per-device reporting use analyzer records. A
configured analyzer listener/port must map to one analyzer record. An ASTM
header sender name can provide a human-readable identity, but it is not by
itself a trusted or unique authorization credential.

### Important distinction: accountability sync versus existing licensing

The daily sync is the agreed cadence for reporting usage and machine
accountability and does not change current local licensing. The client
continues to validate the existing signed `license.lic` at startup and checks
it at least once every 24 hours while running. An invalid or expired license
stops the service. Losing central-service connectivity delays reporting but
does not alter a still-valid local license. The central accountability service
does not issue, revoke, or replace local licenses in this phase.

### Design limitations

If the customer fully controls the client machine, operating system, and
software, local license enforcement and usage reports cannot be guaranteed
absolutely tamper-proof. Signed local licenses, machine keys, idempotent event
reporting, audits, and server-side checks make unapproved use harder and more
detectable. Higher assurance may require vendor-controlled test execution or
supported hardware-backed keys.

## Recommended design

### 1. Central accountability service

Create a vendor-operated service with authenticated APIs and an administrative
portal for internal ClickMicrosystem use. Build it separately from the client
application and allow independent deployment configurations and databases for
the company and ClickMicrosystem environments. It should maintain:

- Client/customer account and license records.
- Machine enrollment requests and approval decisions.
- Host inventory and references to existing host-bound licenses, without
  issuing or validating those licenses.
- Analyzer inventory and analyzer-to-host/listener assignments.
- Last-seen time and connection history.
- Usage events and monthly aggregates, including event source and reporting
  status.
- Audit records for enrollment, approval, denials, and
  administrative actions.

Keep the service separate from the client-installed product. Client
authentication through the existing Pysan flow remains unchanged. Configure
the internal portal administrator credentials through deployment secrets;
never hard-code or package the password.

### 2. Explicit host enrollment and approval

On first installation, generate a unique accountability identity and
per-host secret. The current implementation stores a random persistent host
ID in the existing local database and protects the server-issued host token
with Windows DPAPI. The client submits the identity and proposed client/host
details; a vendor-authorized administrator reviews and approves the host for
accountability reporting.

After approval, associate the host with its analyzer records and existing
license reference, represented centrally by a non-reversible hash of the
license signature. This enrollment does not create or alter `license.lic`.
Machine names are useful for people and reports, but are not security
credentials; authenticate reporting requests with the per-host token.

Do not treat an IP address, MAC address, hostname, or a hardware fingerprint
alone as proof of machine identity. These can change, be duplicated, or expose
unnecessary personal/device information. DPAPI protects the current host token
on its Windows installation; asymmetric/TPM-backed keys are not part of this
initial implementation. Contact the service provider for re-enrollment after
a host replacement or reinstall.

### 3. Preserve current local license enforcement

Keep the current signed, host-bound `license.lic` mechanism. Validate it when
the Windows service starts and revalidate it at least once every 24 hours. If
the license is missing, invalid, or expired, stop the service. Remove any
production environment-variable or administrative bypass. The accountability
service does not issue, renew, or revoke product licenses; its connectivity
does not determine whether an otherwise-valid local license remains valid.

Use defense in depth:

- Keep license signing private keys outside client installations.
- Protect accountability API requests with HTTPS and a per-host token.
- Reject unauthenticated, unapproved, or mismatched host sync requests, and
  deduplicate accepted event IDs.
- Record license validation failures and accountability enrollment/usage
  denials.
- Audit host approval and administrative actions.

No system can promise that license enforcement is impossible to bypass when
the customer fully controls the machine, operating system, and binaries.
The existing signed license and service checks make circumvention harder;
they are not an absolute guarantee.

### 4. Reliable usage and connection reporting

Emit one usage event for each successfully decoded sample/report containing
at least one valid result. Include a stable event ID, order/report ID,
analyzer ID, host installation ID, client/license reference, event time, and
outcome category. Do not include raw ASTM payloads or patient results in
central usage events.

The accountability service should:

- Authenticate the reporting machine and reject unassigned identities.
- Make ingestion idempotent so retries do not double-count tests.
- Store event times in UTC and define the reporting time-zone and week-start
  rules.
- Preserve raw event records or an auditable aggregation basis.
- Report daily, weekly, and monthly totals per host, analyzer, client, and
  license reference.
- Distinguish reported, accepted, rejected, and delayed/offline events.
- Show last contact, first/last connection, and enrollment/license history.
- Show pending or blocked enrollment/sync attempts, delayed synchronization,
  reported local license status, and analyzer attribution requiring review.
  The central service does not issue licenses or enforce local licensing.

Queue usage and connection events locally until the daily sync succeeds.
Record the last successful sync and surface delayed or failed syncs in the
report. Use the existing LabDecoderService databases for the local
queue/source. Identify each event with a stable event ID. The central service
acknowledges accepted usage and connection events, and ingestion is
idempotent. Track pending records, attempt counts/timestamps, errors, and
acknowledgments. Only acknowledged records become Synced locally; failed or
unacknowledged records
remain eligible for retry in later daily syncs. Send bounded batches and catch
up all pending records after missed syncs, not only the previous calendar
day's records. A daily sync provides a “last seen” signal; it does not prove
continuous connectivity. Handle duplicate and delayed events, clock changes,
and local database/storage loss explicitly. License expiry is handled by the
existing local license validation, not by a central lease.

For PathLabAutomation's local Connected Device / Active Device Link control,
list registered machines from the existing database and display each
machine's persisted Active or Inactive status. Update that status in the
database when a connection starts or ends; mark it Inactive after five
minutes without connection activity if an unexpected disconnect is not
detected directly. The UI reads this database state on page load or refresh;
real-time push updates are not required. Retain inactive machine records and
their history/configuration. This local status does not change the agreed
daily central reporting cadence; central status is based on the latest
successfully synchronized information.

For analyzer packet intake, configure a distinct TCP listener port for each
analyzer that must connect concurrently to the same host. Save each complete
raw transmission as its own capture and associate it with the analyzer record
for the listener/port that received it. Also retain the sender/device name
from the ASTM header when present. Link the decoded result and any downstream
LIS submission log to that same raw capture and analyzer record. If identity
is missing or inconsistent, preserve the capture and flag it for attribution
review rather than assigning it to another analyzer.

The configured analyzer identity and listener/port provide the primary
association; a packet-provided name is descriptive and should be checked
against that configuration. When LIS auto-submission is enabled, each eligible
decoded transmission is submitted independently, with its success or failure
recorded against the capture. Accountability usage synchronization to the
central service remains governed by the separate daily-sync requirement.

Display analyzer name, address, assigned listener port, and persisted
Active/Inactive status in the existing Connected Device area. The existing
Connections tab should show the host computer name/IP and the analyzer's
configured identity and endpoint details, including the local listening port
and remote port when available. It should also show protocol/configuration,
connection status, last connect/disconnect times, and the latest
communication test/result. Read these values from the existing database;
do not introduce a separate monitoring/status port or real-time UI feed.
Network-only fields should be marked not applicable for serial connections.

### 5. Reporting and administration

The initial UI is one report page with a daily, rolling seven-day, or
calendar-month UTC period selector. At minimum, show:

- Selected reporting period and aggregated test count per host and analyzer.
- Analyzer name/ID, host ID, client/license reference, and local license
  status as last reported.
- Last connection and last successful daily sync.
- Delayed usage events and rejected enrollment/sync attempts in the report;
  reported license status and latest analyzer communication/attribution status
  in host inventory. The portal does not authorize or deny local analyzer
  connections or LIS submissions.
- Drill-down from a count to the underlying accepted usage events.

The internal portal is for vendor operations and can include enrolled,
pending, and unknown hosts/analyzers, plus reported license status and
connection/usage history. Access to the report and exports must be
authenticated and audited. Do not change the existing client
PathLabAutomation/Pysan user-authentication flow.

Require explicit vendor approval before accepting a new host enrollment.
The portal administrator account is provisioned through deployment-time
environment secrets; the password must not be stored in source code or
packaged files. Authenticate and audit central API calls from enrolled hosts.

### 6. Privacy, security, and operations

- Tell customers what device identifiers, connection metadata, and usage
  counts are collected, why they are collected, and how long they are kept.
- Minimize collection; do not send raw ASTM payloads or patient results to
  the central service.
- Encrypt data in transit and at rest; restrict staff access and audit it.
- Retain raw accountability events for one year and monthly aggregates and
  audit records for five years, subject to applicable contract and privacy
  requirements.
- Protect per-host tokens, block hosts that should no longer sync, and
  document token recovery, host replacement, and incident response.
- Avoid placing secrets or long-lived bearer credentials in configuration
  files or license documents.
- Keep the accountability service separately buildable and deployable in the
  company and ClickMicrosystem environments. Isolate their configuration,
  credentials, and databases; monitor and back up each deployment.
- If central sync is unavailable, retain unacknowledged client events and
  retry later. This does not invalidate a locally valid `license.lic`.

## Confirmed implementation decisions

1. Keep the existing signed, host-bound `license.lic` implementation. Check
   it at startup and at least once every 24 hours; stop the service if it is
   invalid or expired. Do not add a production bypass or change license
   issuance.
2. One host computer uses one existing license. Multiple analyzer devices
   attached to that host are separate inventory/reporting records and use
   distinct TCP listener ports for simultaneous connections.
3. Count one successfully decoded sample/report with at least one valid
   result. Use the stable order/report identity to deduplicate retries.
4. Keep current PathLabAutomation/Pysan user authentication unchanged. The
   separate accountability portal is for internal use and receives its admin
   credentials only from deployment-time secrets.
5. Deploy the accountability service as a separate build in the company and
   ClickMicrosystem environments, with isolated configuration and databases.
6. Retain central raw accountability events for one year and monthly
   aggregates/audit records for five years. Never send raw ASTM payloads or
   patient results centrally.
7. Mark a device Inactive after five minutes without connection activity; the
   UI reads persisted status from the database on page load or refresh.
8. A client with a host hardware change or reinstall contacts the service
   provider, who handles the license/re-enrollment process.
9. Retry failed eligible LIS submissions using the same order/report ID:
   after 30 seconds, then after 2 and 10 minutes, with three retries maximum.
   Record each attempt; confirm the downstream LIS's duplicate handling before
   production because its idempotency guarantee has not been independently
   verified.
10. Use the configured listener/device mapping as the primary analyzer
    identity. Preserve packets with missing or conflicting header names and
    flag them for review instead of guessing.

## Production validation and rollout

- Verify ASTM sender-name and order/report ID behavior against representative
  customer packets. Preserve the capture if those fields are missing or
  malformed.
- Supply the accountability API URL and deployment-time secrets separately
  for each central-service environment.
- Confirm each customer deployment's local/central database paths, backups,
  TLS termination, encrypted storage, and recovery procedures.
- Review customer privacy notices and applicable contracts before production
  rollout. Evaluate SQLite backup, concurrency, and availability limits before
  scaling either central deployment.

The central database is SQLite for the initial version. Before production
scale-out, evaluate its single-host/write-concurrency and high-availability
limits. The local source databases are SQLite: the existing decoded, mapping,
and raw-capture databases. The accountability outbox and identity use additive
schema changes in the existing decoded database; capture attribution is
persisted with the raw and decoded records.

## Current implementation boundaries and operational readiness

- The central service reports the most recently synchronized local license
  status; it does not issue, renew, revoke, or enforce PathLabAutomation
  licenses, and it does not authorize analyzer connections or LIS submissions.
- Analyzer captures with missing or conflicting attribution remain local and
  are flagged for review; raw packets and patient results are never sent
  centrally.
- The portal marks usage events delayed when their event time is more than
  24 hours before receipt. A client clock that is materially ahead of UTC is
  not corrected automatically; compare event and receipt times during review.
- Client and central database backups, TLS termination, encrypted storage,
  deployment secrets, customer privacy notices, and downstream LIS
  idempotency must be verified for each production deployment.
- Client-controlled software cannot be made absolutely tamper-proof. Central
  sync and host reports provide accountability, not a guarantee of continuous
  connectivity or independent proof of client-side license validity.
