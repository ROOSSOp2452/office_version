# Unified builder validation - 2026-12-17

Executed on the Windows development workstation using the existing `.venv`
(Python 3.12.0). This is repository validation, not validation of the pinned
Ubuntu/Wine toolchain.

`python scripts/verify-clean-checkout.py` passed against an independent temporary
Git commit and extracted archive containing the implementation:

- Committed source verification and real worker allowlist export, including the bundle policy.
- Fresh SQLite migration application and migration consistency (`makemigrations --check --dry-run`).
- Django system checks: no issues.
- 4 builder contract tests, including actual PyInstaller archives, all six forbidden DLLs,
  source/destination filtering, missing ICU exports, ordinal imports, context coverage,
  and fingerprint invalidation for every context file.
- 93 web/API/release tests, including both packaging modes/platforms, immutable image reuse,
  signatures, acceptance-gated publication, cancellation and resource limits.
- 65 desktop/document tests.

Shell syntax checks passed using Git Bash. No migrations, production data,
public verification key, portfolio code or release publication logic changed.
An initial run found two fixture errors caused by importing PyInstaller while
subprocess calls were mocked; fixtures now create real PyInstaller archive data.
The independent clean-checkout rerun passed all 162 tests.

Docker is not installed in this workspace. No Docker image was built, no
Wine/ICU runtime validation was executed here, and no release artifacts were
generated. Package availability, complete Linux dependency installation,
toolchain smoke gates, peak disk/RAM consumption and native Windows/Linux GUI
acceptance remain to be verified on the target systems. The Dockerfile contains
fail-closed gates for toolchain drift; those gates are not a substitute for an
executed build. No native acceptance or live Ubuntu deployment is claimed.

See [the runbook](unified-builder.md) for exact deployment, preparation, artifact
generation and acceptance commands. No release was published automatically.
