# Doc-Ver Staging Deployment and Acceptance Checklist

**Scope:** disposable staging only. Do not edit or reload the production vhost. Use the exact candidate SHA `06d7100` or record the actual reviewed SHA. Use test accounts and a private staging bucket. Never print `.env`, tokens, signing keys, or complete environment dumps in logs.

## 1. Record topology and preserve rollback state

- [ ] Confirm staging host, Ubuntu release, Nginx/Gunicorn versions, deployed source SHA and clean/known source state.
- [ ] Confirm Gunicorn listens only on `127.0.0.1:8013` and host firewall does not expose that port.
- [ ] Confirm staging credentials point only to the private staging bucket. Use a dedicated least-privilege bucket-scoped token.
- [ ] Record the current managed vhost, application revision and service state. Take a protected copy of the current staging vhost and a verified database/storage backup using [BACKUP_RESTORE_RUNBOOK.md](BACKUP_RESTORE_RUNBOOK.md).
- [ ] Ensure no unrelated site configuration is included in the change.

Evidence fields: operator, timestamp UTC, host alias, source SHA, Nginx version, service status, backup IDs/checksums, rollback file path (restricted), and test account/repository IDs.

## 2. Current versus proposed Nginx behavior

Review the exact deployed vhost and the candidate `deploy/nginx-https.conf` side by side before install. Do not assume staging matches the template.

| Setting | Current audit finding / prior template | Candidate template proposal | Acceptance |
|---|---|---|---|
| General body cap | `client_max_body_size 12m` for ordinary paths | Remains 12 MiB | Ordinary oversized requests still reject. |
| Graph route | Inherited 12 MiB cap, smaller than app graph limit | Regex location `^/api/repositories/[0-9]+/graph/$` sets `35m`; Django/client protocol cap is 34 MiB | A valid request at or just below 34 MiB reaches application; 35 MiB Nginx overage rejects. |
| 413 response | Nginx default may be HTML | Graph location maps 413 to named JSON response | Response status 413 and JSON body. |
| Forwarded identity | Proxy to loopback; app now reads `X-Real-IP` only from loopback peer | Nginx sets `X-Real-IP $remote_addr`; overwrites `X-Forwarded-For` with `$remote_addr` | Two real clients have separate buckets; spoofed headers cannot choose another IP. |
| Backend reachability | Must be verified on the host | Still loopback proxy target `127.0.0.1:8013` | Remote connection to backend port fails; public requests go through Nginx. |

The candidate gives the graph JSON request up to 34 MiB. Base64 costs approximately 4/3 of raw object data, plus graph JSON and metadata. Existing Phase 1 test sizing uses two 10 MiB objects and should exceed the old 12 MiB proxy cap while remaining under 34 MiB. For staging, construct a legal request whose serialized UTF-8 body length is near but below 34 MiB, record exact byte length and object digest(s), and use a disposable repository with sufficient quota. Do not claim a “maximum valid” test from a smaller body. Confirm repository policy allows the fixture.

## 3. Validate and deploy candidate config on staging only

First capture evidence without changing configuration:

```sh
sudo nginx -T > /tmp/docver-nginx-before.txt
sudo nginx -t
sudo ss -ltnp | grep -E '(:80|:443|:8013)\b'
sudo systemctl status docver-gunicorn --no-pager
```

Review `/tmp/docver-nginx-before.txt` locally; redact hostnames and unrelated site details before sharing. Compare the effective Doc-Ver server block with the candidate. Apply the reviewed staging file using the repository’s guarded installer procedure only after saving the current managed file. Then:

```sh
sudo nginx -t
sudo systemctl reload nginx
sudo nginx -T > /tmp/docver-nginx-after.txt
sudo systemctl is-active nginx docver-gunicorn
```

Store the redacted diff and `nginx -t` output. If the managed installer is used, note its backup/rollback path and confirm it touched only the Doc-Ver staging vhost.

## 4. D01 graph upload and resource tests

Use an authenticated staging test client and a disposable repository. Record the client version, exact request size, HTTP response, repository ID and SHA-256 of each document. Use graph push through the public HTTPS hostname, not direct Gunicorn.

1. Push a request built from two valid 10 MiB documents; record actual encoded JSON size (base64 + metadata) and prove it is greater than 12 MiB and no more than 34 MiB. Expected: success response, graph head advances, downloaded object hashes match source.
2. Push a valid request near the 34 MiB application cap. Expected: success through Nginx and application if serialized bytes are `<= 34 * 1024 * 1024` and other business limits permit it.
3. Send an application-authenticated body of `34 * 1024 * 1024 + 1` bytes but below Nginx’s 35 MiB cap. Expected: JSON HTTP 413 from Django.
4. Send a body above the Nginx 35 MiB limit. Expected: HTTP 413 with JSON body; request does not reach graph mutation and head remains unchanged.
5. Repeat a normal request on another route above its 12 MiB limit. Expected: reject; graph route allowance must not widen unrelated uploads.
6. Observe app RSS, Nginx RSS, temporary body files, disk free space and request duration for one and expected concurrent uploads. Record peak memory and temporary disk bytes. Set the staging concurrency to the beta expectation. Do not set production capacity based on a single request.

Evidence: sanitized request logs, command/script invocation, payload byte count, response status/body, before/after graph head, hashes, peak RSS, temp filesystem use and cleanup result. Do not retain bearer tokens in evidence.

## 5. D02 client-specific rate limit and spoofing

Using two external clients with distinct source addresses, exercise the login IP limit and contact form limit through Nginx. Record the test threshold and request sequence. Exhaust client A’s bucket; client B must remain unaffected. From client A, add spoofed `X-Real-IP` and multiple/spoofed `X-Forwarded-For` values; they must not select B’s bucket. Confirm Nginx overwrites forwarding headers from its observed peer. Test a direct backend request from outside the host; it must be unreachable. A local loopback test alone does not demonstrate external isolation.

Expected: client-specific rate limits, no cross-client throttling, no forwarded-header bypass, backend unavailable off-host. Evidence must include source IPs as privacy-safe labels (A/B), Nginx effective config snippets, status/response sequence, and listener/firewall proof.

## 6. Private Hugging Face storage and D07 tests

Run only against a private disposable staging bucket and uniquely named disposable repositories. First run:

```sh
cd /opt/docver/source
sudo -u docver-web /opt/docver/worker-venv/bin/python doc_ver/manage.py check_hf_storage --write-test
```

Use the actual venv/manage.py path configured on staging; never put credentials on a command line. This check uploads, reads/hash-compares and deletes one diagnostic key. Confirm bucket privacy from an authorized provider console/API without exposing token material.

Perform and record each:

- [ ] Upload then download DOCX/XLSX/PPTX fixture; compare SHA-256 at source and download.
- [ ] Clone, fetch, push and pull disposable repo; verify graph/branch heads and every referenced object digest.
- [ ] Restore an earlier commit and compare restored bytes to original hash. Exercise merge/revert/stash in desktop where applicable.
- [ ] Interrupt a sufficiently large upload in staging; verify no reference/commit is published for incomplete bytes and identify any orphan safely.
- [ ] Inject or simulate DB failure after successful object write in isolated staging. Verify no graph reference is published; wait the configured grace period or use disposable aged fixture, then run dry-run reconciliation.
- [ ] Exercise pending deletion failure and retry. Recreate a reference before retry; verify referenced object is retained and stale deletion task is cleared safely.
- [ ] Run dry-run orphan detection and retain output. Verify all reported candidates against DB references. Include one known referenced old object and prove it is not reported for deletion.
- [ ] Repeat dry-run to demonstrate idempotence. Only apply cleanup to reviewed, unreferenced disposable staging objects after a fresh backup; never target production objects.

Commands for non-destructive preview and operational queue inspection:

```sh
sudo -u docver-web /opt/docver/worker-venv/bin/python doc_ver/manage.py cleanup_object_storage --orphans --min-age-hours 48
sudo -u docver-web /opt/docver/worker-venv/bin/python doc_ver/manage.py cleanup_object_storage
```

Do not use `--apply` for a general inventory sweep. For staging, ensure DB failure/interrupt fixtures are isolated and stale by the required grace period. Record exact object keys only in access-controlled evidence. Run `--apply` only after dry-run review and a verified backup, and only if the output contains disposable test objects.

## 7. Rollback commands

Do not touch the live server. On staging, if validation fails, restore the saved managed vhost to its original managed location using the host’s established ownership/mode-preserving procedure, then:

```sh
sudo nginx -t
sudo systemctl reload nginx
sudo systemctl is-active nginx
```

If `nginx -t` fails, do not reload; restore the last known-good staging file and test again. Roll application source back to the recorded prior SHA using the staging deployment procedure. Preserve the database and all object data; do not reverse migrations or run storage deletion. The prior 12 MiB configuration will again reject some legal graph pushes; record that limitation in rollback status.

## 8. Result record

For each numbered test, complete: **Environment / Command(s) / Expected / Actual / Status (PASS, FAIL, BLOCKED, NOT RUN) / Evidence artifact / Owner / Remaining action**. Attach sanitized logs and hashes. Staging passes do not substitute for a production change approval or native Linux desktop acceptance.

### Current Phase 2 evidence matrix

Environment for every row: **manual Ubuntu staging host and private staging bucket unavailable to this Windows run**. No command in these rows was executed. Status is **BLOCKED** where a specific environment is required; the command column is the prepared command/action for the operator, not evidence of execution.

| Item | Prepared command/action | Expected behavior | Actual behavior | Status | Evidence / remaining action |
|---|---|---|---|---|---|
| Effective Nginx config and syntax | `sudo nginx -T`; `sudo nginx -t` | Effective Doc-Ver route cap matches reviewed proposal; config parses | Not run; live/staging host not accessed | BLOCKED | Save redacted before/after config and `nginx -t`; verify no unrelated vhost changed. |
| Direct backend restriction | `ss -ltnp`; external `curl --connect-timeout 3 http://HOST:8013/` | Gunicorn listens on loopback; off-host direct access fails | Not run | BLOCKED | Attach listener and firewall evidence. |
| Maximum valid graph payload | Authenticated disposable repo push through staging HTTPS; capture UTF-8 body length | Near-34-MiB valid request succeeds; head advances and object SHA-256s match | Not run | BLOCKED | Record real body length, graph heads, digest and response. |
| Django oversize | Authenticated graph POST with body `34*1024*1024+1` and `<35 MiB` | JSON HTTP 413 from Django; no graph mutation | Not run | BLOCKED | Attach status/body and unchanged head evidence. |
| Nginx oversize | Authenticated POST larger than 35 MiB | HTTP 413 JSON at proxy; no graph mutation | Not run | BLOCKED | Attach status/body and unchanged head evidence. |
| Non-graph body cap | Send >12 MiB to a controlled non-graph staging route | Request remains rejected under general cap | Not run | BLOCKED | Attach response and route config. |
| Upload memory and temp disk | Observe `/proc/<pid>/status`, `ps`, `df`, Nginx temp path during 1 and expected concurrent pushes | Peak RSS/temp use fit agreed host limits; request completes without OOM/disk exhaustion | Not run | BLOCKED | Record concurrency, peak RSS, disk delta, duration and capacity decision. |
| Client-specific login/contact buckets | Two distinct external IPs; exhaust A then test B via Nginx | A throttled; B remains allowed | Not run | BLOCKED | Attach sanitized request sequence and responses. |
| Forwarded-header spoof protection | Repeat from A with forged `X-Real-IP`/`X-Forwarded-For` | Forged values cannot select B’s bucket | Not run | BLOCKED | Verify effective Nginx overwrites and app behavior. |
| HF diagnostic upload/download/hash/delete | `python doc_ver/manage.py check_hf_storage --write-test` under staging service identity | Private bucket access and exact diagnostic bytes verified, then diagnostic key removed | Not run; bucket not accessed | BLOCKED | Run only against confirmed private disposable bucket; retain redacted output. |
| Clone/fetch/push/pull and exact history restore | Disposable staging repositories through desktop/API | Graph/history intact; DOCX/XLSX/PPTX download/restore hashes match source | Not run | BLOCKED | Attach repository IDs, branch/head evidence and hashes. |
| Interrupted upload and DB-failure reconciliation | Isolated failure injection; `manage.py cleanup_object_storage --orphans --min-age-hours 48` | No incomplete graph reference; dry-run finds eligible old orphan, and never finds referenced object | Not run | BLOCKED | Repeat dry-run for idempotence; use reviewed disposable fixture only. |
| Pending deletion retry/reference protection | Inject storage deletion failure, retry queue, recreate object reference | Failure remains retryable; reused referenced object survives | Not run | BLOCKED | Keep exact task/object evidence access-controlled. Never run against production. |
