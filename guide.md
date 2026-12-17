# Beginner guide: Agent 365, Purview Compliance Graph and OpenTelemetry

Start offline, then configure an explicitly approved live integration. This is
a reusable template, not an already deployed service or a compliance certificate.
The [README](README.md) contains the detailed API behavior, permission table,
OIDC JSON and current official references. [DEVOPS.md](DEVOPS.md) covers
deployment, staging, production, health gates and rollback.

## 1. Copy the whole repository

Preserve hidden directories such as `.github/`, all tests and the license.
Replace every complete `<placeholder>`, including its angle brackets, with your
own non-secret value before running a template command.

```bash
git clone "https://github.com/<github-owner>/<repository-name>.git"
cd "<repository-name>"
```

| File | Purpose |
| --- | --- |
| `demo.py` | Offline readiness operation or fixed synthetic live interaction |
| `compliance.py` | Microsoft Graph v1.0 policy gates and conditional activity creation |
| `capture.py` | Optional minimized, local-memory readiness capture |
| `requirements.txt` | Reviewed direct dependency pins |
| `fleet-release.json`, `validate_fleet.py` | Non-production policy/SDK/API metadata and exact source ZIP checks |
| `tests/` | Mocked Graph, real distro/privacy, packaging and lifecycle tests |
| `.github/workflows/ci-cd.yml` | Offline CI and explicitly requested live smoke check |
| `.github/workflows/release.yml` | Protected promotion/rollback template |
| `devops.py`, `devops_adapter.py` | Implemented release gates and customer-specific integration stubs |

## 2. Install Python dependencies

Use Python **3.12**, the version exercised by CI.

macOS/Linux:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
```

Windows PowerShell:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip check
```

The current direct pins are `azure-identity==1.27.1` and
`microsoft-opentelemetry==1.6.1`. Agent 365 invocation/tool instrumentation comes
from the distro; do not add discontinued observability packages.
See the [dated upstream check](README.md#upstream-currency-check-2026-12-17)
before changing versions.

## 3. Personalize the offline demo

Edit these quoted values near the top of `demo.py`:

```python
SERVICE_NAME = "<service-name>"
SERVICE_NAMESPACE = "<service-namespace>"
AGENT_ID = "<agent-id>"
AGENT_NAME = "<agent-name>"
```

Use public labels, not secrets, user content or tenant authorization decisions.
Unfilled placeholders work offline too; tests read the same labels.

```bash
python -m unittest discover -s tests -v
python demo.py
python validate_fleet.py
```

You should see correlated console spans named `invoke_agent <agent-name>` and
`execute_tool purview_compliance_check`, followed by:

```text
OFFLINE (synthetic interaction; no Microsoft Graph call): Compliance Graph demo completed.
```

There is no sign-in, Graph request or service telemetry export in offline mode.
Tests block network attempts during real distro initialization/execution/shutdown.
If an `OTEL_EXPORTER_OTLP_*` endpoint is set, unset it before running this
console-only demo. Configuration errors stop instead of exporting unexpectedly.

## 4. Understand what live mode does

Live mode uses the documented Microsoft Graph **v1.0** endpoints, with
`https://graph.microsoft.com/.default` authentication and an explicit
`/users/{user-object-id}` target. App-only tokens cannot use `/me`.

Before the readiness operation consumes input, the client computes protection
scopes and processes the input when a policy applies. With no applicable policy,
it creates a compliance content activity. The same flow checks output before it
is returned. Blocking instructions stop the operation/output; unknown or incomplete
decisions fail closed. Audit is nonblocking; warning/override UI is not implemented,
so warnings stop too. Asynchronous acceptance applies only to offline-policy mode,
not a completed inline allow decision.

**These are content-submitting POST requests, not read-only health requests.**
The live CLI sends only fixed public synthetic readiness strings. Even synthetic
activities may create retained records for the selected user.
Keep real customer content out until processing, policy and retention are approved.

The activity request follows the official Graph SDK's `contentMetadata` entity
field. A Learn HTTP example differs; the
[README discrepancy note](README.md#activity-request-documentation-discrepancy)
explains the evidence and required tenant confirmation. No alternate-body retry
is attempted.

## 5. Prepare the tenant and identity

Ask your authorized tenant administrators to confirm licensing/availability,
target user and protected app, required policies, content handling and retention.
Follow [Microsoft's configuration instructions](https://learn.microsoft.com/en-us/purview/developer/configurepurview).
For application DLP rules, use the documented `New-DlpComplianceRule` setup with
`EnforcementPlanes "Application"`, not the deprecated `"Entra"` setting.

The pipeline caller needs administrator-consented application permissions
`ProtectionScopes.Compute.User`, `Content.Process.User` and `ContentActivity.Write`.
Do not grant broader alternatives just to bypass a failure.
The protected app ID must identify the app to which the policy applies; it is
not necessarily the caller's client ID.

Create the GitHub environment **`purview-demo`**, configure required reviewers,
prevent self-review where supported, and restrict deployments to your protected
default branch. Configure its four Variables using the
[copy-and-paste commands](README.md#configure-the-optional-live-check):

| Variable | Your value |
| --- | --- |
| `AZURE_CLIENT_ID` | `<azure-client-id>` for the pipeline caller |
| `AZURE_TENANT_ID` | `<azure-tenant-id>` |
| `PURVIEW_USER_ID` | `<purview-user-object-id>`, a UUID, not email |
| `PURVIEW_APP_ID` | `<purview-protected-app-id>`, an application/client UUID |

Add the README's federated identity credential to that caller application.
Keep issuer/audience and the `purview-demo` environment name consistent.
No client secret or Azure subscription is needed for the Graph check.
OIDC sign-in does not itself assign Graph permissions or create policies.

## 6. Run approved live validation

After review and merge to your default branch:

```bash
gh workflow run ci-cd.yml \
  --repo "<github-owner>/<repository-name>" \
  --ref "<default-branch>" --field run_live=true
```

The workflow runs offline CI first, then waits for the configured environment
approval. Its live job downloads that run's tested artifact, signs in with OIDC,
and submits the synthetic interaction. Ordinary pushes/PRs never run this job.
Agent 365 spans remain console-only, even for this live check.

For local delegated CLI testing, separately confirm delegated permissions/consent
for that identity. Follow the [local live commands](README.md#configure-the-optional-live-check).
A pipeline application's application permissions do not authorize a developer's
interactive CLI session automatically.

## 7. Diagnose without leaking content

| Failure | Check |
| --- | --- |
| Invalid user/application UUID | Replace the entire placeholder with the correct nonzero UUID |
| Authentication or HTTP 401/403 | Actual calling identity, Graph audience, admin consent and route-specific permission |
| Policy blocked operation | Intended policy/user/app assignment; do not bypass the block |
| Missing/unsupported evidence | Response schema, ETag, execution mode/actions and current official contract |
| Inline 202/204 or repeated policy changes | The template cannot establish an inline decision; investigate before retrying |
| Activity request rejected | Confirm the documented resource/SDK body in your tenant; do not blindly retry different bodies |
| Release adapter not implemented | Implement and review the platform-specific contracts in DEVOPS.md |

Do not print bearer tokens, HTTP bodies, user-specific Graph URLs, prompts or raw
errors. The client suppresses transport instrumentation and emits fixed sanitized
errors. Keep SDK/HTTP debug logging disabled. Absence of a policy does not prove
DLP enforcement, and HTTP 200/201 does not prove downstream record visibility.

Local capture is independent: `AGENT_CAPTURE_ENABLED=false` disables only the
optional local-memory feature, **not live Graph content submission**.

## 8. Extend into the full DevOps cycle

Implement `devops_adapter.py` for your actual host and approved identity.
The shipped stubs raise `NotImplementedError`; synthetic unit-test evidence is
not a real adapter. Follow [DEVOPS.md](DEVOPS.md) to configure protected staging
and production, immutable bundles, tenant eligibility, actual allow/block/activity
checks, hosted Agent 365 ingestion/visibility, measured health and prior-approved
rollback.

No real tenant, downstream compliance record, deployment or Agent 365 service
ingestion is verified by offline tests. Validate these in approved staging before
production, including record visibility and retention requirements.
