# Agent 365, Purview Compliance Graph, and OpenTelemetry CI/CD template

A copy-and-paste Python/GitHub Actions template for **Microsoft Agent 365
instrumentation, Microsoft Purview Compliance APIs in Microsoft Graph, and the
Microsoft OpenTelemetry Distro**. Default CI is offline. An explicitly approved
live check submits fixed synthetic input/output to Microsoft Graph.

The [full DevOps template](DEVOPS.md) adds immutable artifact promotion,
protected staging/production, real API/policy/telemetry evidence, measured health
gates and approved rollback. Customer deployment adapters are intentionally
unimplemented and fail closed. This repository does not deploy a hosted agent,
call an AI model, or certify regulatory compliance.

## Copy-and-paste template setup

Copy the complete repository, preserving `.github/workflows/`, tests and the
license. Replace every complete `<placeholder>`, including angle brackets,
before running a setup command. Never commit credentials or real content.

| Placeholder | Your value |
| --- | --- |
| `<github-owner>`, `<repository-name>` | Destination GitHub owner and repository |
| `<default-branch>` | Actual default branch, protected in your repository |
| `<azure-client-id>` | Pipeline caller's Entra application/client ID |
| `<azure-tenant-id>` | Directory containing the caller and target user |
| `<purview-user-object-id>` | Approved target user's Entra object UUID, not email/UPN |
| `<purview-protected-app-id>` | Entra application/client UUID targeted by your Purview policies |
| `<service-name>`, `<service-namespace>` | Non-sensitive console telemetry labels |
| `<agent-id>`, `<agent-name>` | Non-sensitive offline agent labels, not credentials |

### Run offline

Requires Python **3.12**. From your repository root:

```bash
git clone "https://github.com/<github-owner>/<repository-name>.git"
cd "<repository-name>"
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -m unittest discover -s tests -v
python demo.py
python validate_fleet.py
```

In `demo.py`, personalize these four values while preserving variable names and
quotes. Unfilled labels also work offline; tests follow your chosen values.

```python
SERVICE_NAME = "<service-name>"
SERVICE_NAMESPACE = "<service-namespace>"
AGENT_ID = "<agent-id>"
AGENT_NAME = "<agent-name>"
```

Expected status, following two real, correlated distro console spans:

```text
OFFLINE (synthetic interaction; no Microsoft Graph call): Compliance Graph demo completed.
```

Offline mode does not acquire credentials, contact Microsoft Graph, or submit
telemetry to Agent 365. It demonstrates instrumentation and local readiness
only, not a remote policy decision. See the [beginner guide](guide.md) for Windows.

### Configure the optional live check

**Live mode sends content and can create compliance records.** Its prompt and
response are fixed public synthetic readiness strings, not customer input.
Before enabling it, obtain authorization for the target user/application,
licensing, content processing/ingestion, retention and policy configuration.

Use the [Purview configuration guidance](https://learn.microsoft.com/en-us/purview/developer/configurepurview)
and [API tutorial](https://learn.microsoft.com/en-us/purview/developer/use-the-api).
Configure and assign the intended policies to the actual user and protected app.
For Entra-application DLP rules, follow the current `New-DlpComplianceRule`
instructions using `EnforcementPlanes "Application"`; do not copy the deprecated
`"Entra"` value or assume portal rule creation is supported for that scenario.
Do not enable tenant-wide content ingestion as a side effect of this template.

The pipeline uses **application permissions** with administrator consent:

| Operation | Least-privileged documented permission |
| --- | --- |
| Compute protection scopes | `ProtectionScopes.Compute.User` |
| Process content | `Content.Process.User` |
| Create content activity | `ContentActivity.Write` |

Microsoft also documents higher-privileged `.All` alternatives for the first two
operations; do not grant them automatically. Personal Microsoft accounts are not
supported. For local delegated testing, confirm the signed-in CLI application's
consent and the documented delegated permissions separately; application consent
on your pipeline app does not grant permissions to Azure CLI's delegated identity.

The token resource is **`https://graph.microsoft.com/.default`**. App-only callers
must use `/users/{user-object-id}`, not `/me`. The protected app ID can differ
from the calling client ID, but must be the app covered by the approved policy.
The client accepts nonzero UUIDs only and fixes the host to global-cloud
`https://graph.microsoft.com`; sovereign-cloud routing is not implemented.

Create a GitHub environment **`purview-demo`**, configure required reviewers,
prevent self-review where available, and restrict deployments to the exact
default branch. Protect that branch and review workflow changes. YAML does not
configure these approval rules; availability depends on your GitHub plan.

Set these non-secret environment **Variables**, not tokens or client secrets:

```bash
gh variable set AZURE_CLIENT_ID \
  --repo "<github-owner>/<repository-name>" --env "purview-demo" \
  --body "<azure-client-id>"
gh variable set AZURE_TENANT_ID \
  --repo "<github-owner>/<repository-name>" --env "purview-demo" \
  --body "<azure-tenant-id>"
gh variable set PURVIEW_USER_ID \
  --repo "<github-owner>/<repository-name>" --env "purview-demo" \
  --body "<purview-user-object-id>"
gh variable set PURVIEW_APP_ID \
  --repo "<github-owner>/<repository-name>" --env "purview-demo" \
  --body "<purview-protected-app-id>"
```

Add a federated identity credential to the Entra application identified by
`<azure-client-id>`. Replace only the placeholders; issuer/audience are constants:

```json
{
  "name": "github-purview-demo",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:<github-owner>/<repository-name>:environment:purview-demo",
  "audiences": ["api://AzureADTokenExchange"]
}
```

No Azure subscription is required by these Graph operations. `azure/login`
therefore uses `allow-no-subscriptions: true`. OIDC establishes caller identity;
it does not configure Graph permissions, user policy assignments or licensing.

After merging to your default branch, explicitly dispatch:

```bash
gh workflow run ci-cd.yml \
  --repo "<github-owner>/<repository-name>" \
  --ref "<default-branch>" --field run_live=true
```

Approve the environment deployment after reviewing the run. Pushes/PRs do not
run the live job. The live job consumes that run's tested ZIP; it does not rebuild.
Its traces remain console-only: a successful Graph check does **not** establish
remote Agent 365 telemetry ingestion.

For an approved local application/service-principal sign-in using your chosen
secretless mechanism, or a separately consented delegated CLI identity:

```bash
az login --tenant "<azure-tenant-id>" --allow-no-subscriptions
export PURVIEW_USER_ID="<purview-user-object-id>"
export PURVIEW_APP_ID="<purview-protected-app-id>"
python demo.py --live
```

The interactive `az login` command is delegated, not a reproduction of pipeline
application authentication. The client always requests the Graph scope through
`AzureCliCredential`; investigate consent/identity instead of weakening gates.

## Implemented Compliance Graph flow

[`compliance.py`](compliance.py) uses these **Microsoft Graph v1.0 POST** paths:

```text
/users/{user_id}/dataSecurityAndGovernance/protectionScopes/compute
/users/{user_id}/dataSecurityAndGovernance/processContent
/users/{user_id}/dataSecurityAndGovernance/activities/contentActivities
```

`dataSecurityAndGovernance` is Microsoft's required Graph URL namespace and
cannot be renamed. All integrations in this template target Compliance Graph.

For each interaction, the client:

1. Computes `uploadText` protection scopes for the user and protected app.
2. Enforces applicable scope actions, then evaluates content with the returned
   ETag in `If-None-Match`. With no applicable scope, creates a content activity.
3. Only after the input gate succeeds, invokes the supplied operation.
4. Repeats the gate for `downloadText` before returning the operation's output.

Input/output share a fresh conversation correlation UUID and use sequence 0/1
with different content-entry UUIDs. Requests include required activity, content,
device, protected-application and integrating-application metadata.
The demo identifies the actual runner OS; it does not claim that a runner is
the end user's managed device. Production callers must supply accurate,
approved device context and replace the template app name/version as appropriate.

**Decision behavior:** the most restrictive matching execution mode wins.
`restrictAccess`/`block` stops release; `audit` is nonblocking.
`warn` fails closed because this template has no user acknowledgment/override UI.
Unknown actions/modes, invalid app locations, missing ETags, processing errors,
malformed responses and incomplete inline decisions fail explicitly.
A `modified` scope state causes bounded recomputation and reevaluation; repeated
changes fail. This is not an idempotency guarantee or a general HTTP retry policy.

`processContent` HTTP **202/204** responses are accepted only for
`evaluateOffline`, never as an inline allow decision. They establish submission
acceptance, **not final policy evaluation**. The client does not poll asynchronous
results. A 200 evaluation must include valid state/actions and no processing
errors. An activity submission needs HTTP **201**, a nonempty receipt ID and the
matching user ID; raw response content is not logged.

The conditional activity path follows Microsoft's tutorial: do not automatically
submit a second duplicate activity after every evaluation. A live smoke run with
policies can therefore use only `processContent`, not `contentActivities`.
The full release adapter must separately exercise an approved activity case.

### Activity request documentation discrepancy

The Learn create-activity HTTP example currently uses `contentToProcess`, while
the [contentActivity resource](https://learn.microsoft.com/en-us/graph/api/resources/contentactivity?view=graph-rest-1.0)
and [official Python SDK model](https://github.com/microsoftgraph/msgraph-sdk-python/blob/main/msgraph/generated/models/content_activity.py)
serialize the entity field **`contentMetadata`**. The
[official request builder](https://github.com/microsoftgraph/msgraph-sdk-python/blob/main/msgraph/generated/users/item/data_security_and_governance/activities/content_activities/content_activities_request_builder.py)
posts that entity. This template follows the resource/SDK serialization; it does
not retry with a speculative alternate body that could duplicate records.
This discrepancy requires confirmation in your approved tenant.

## Integrate a real application

Use the same gate around the actual input-consuming operation, not around an
already completed call:

```python
from compliance import PurviewComplianceClient


def run_protected(credential, user_id, app_id, device_metadata, prompt, operation):
    client = PurviewComplianceClient(credential, user_id, app_id, device_metadata)
    return client.protect_interaction(prompt, operation)
```

`operation(prompt)` must return text and must not release its output elsewhere
before the output gate. An input block prevents the operation; an output block
cannot undo external side effects already performed by the operation.
Review tool authorization, side effects, streaming, files and error paths
separately. This text-only template is not complete coverage for every app channel.
Use approved short-lived credentials and data-handling policies in the hosted
application. Do not copy the offline labels as tenant authorization.

## Telemetry and local-capture boundaries

The distro enables actual Agent 365 `InvokeAgentScope` / `ExecuteToolScope`
instrumentation through `microsoft.opentelemetry.a365.core`.
`use_microsoft_opentelemetry()` returns `None`; it is not a success boolean.
The public distro package replaces the discontinued observability-specific
Agent 365 packages. Runtime, tooling and notification SDK capabilities are
separate and not used by this readiness example.

`demo.py` forces `ENABLE_A365_OBSERVABILITY_EXPORTER=false`, disables SDK
self-telemetry/remote configuration, Azure Monitor and Spectra, suppresses agent
input, and disables sensitive-data collection/logs/metrics.
Nonempty `OTEL_EXPORTER_OTLP_*` endpoint variables are rejected before setup;
the distro can enable OTLP from endpoints regardless of an obsolete exporter flag.
Credential and Graph transport instrumentation is suppressed to avoid recording
user-specific URLs, headers or content. The demo also suppresses Azure Identity's
raw credential warnings and reports sanitized failures instead. Hosted integrations
must review their credential logging as well. Do not enable HTTP body/debug logging.

`capture.py` is a separate, optional, bounded **local-memory** demonstration.
It captures only fixed allowlisted public readiness fields, supports sampling
and metadata-only/redacted modes, clears on completion, and has no network/file
sink. Example local opt-in:

```bash
AGENT_CAPTURE_ENABLED=true AGENT_CAPTURE_MODE=redacted \
  AGENT_CAPTURE_SAMPLE_RATE=1 python demo.py
```

**`AGENT_CAPTURE_ENABLED=false` does not disable explicit live Graph content
submissions.** Conversely, local capture is not Graph ingestion or remote
Agent 365 prompt/response export. Console labels and trace IDs may still be
sensitive in your deployment. For approved hosted Agent 365 export and its
separate S2S token resource, use [DEVOPS.md](DEVOPS.md#4-integrate-the-hosted-application-with-the-distro).

## CI, packaging, release and rollback

CI checks dependencies, source/manifest/tool compatibility, credential patterns,
mocked Graph enforcement, offline no-network behavior and real nested distro
spans. The source ZIP contains exactly `demo.py`, `compliance.py`, `capture.py`,
`requirements.txt` and `fleet-release.json`.

The fleet schema is **2**; release provenance metadata remains schema **1**.
The manifest is explicitly non-production, with deny-default synthetic tenant
eligibility, disabled local capture and example rollout/rollback/audit contracts.
It does not provision policies, permissions, a vault, deployment rings or monitoring.
The credential-pattern gate is not a replacement for a complete secret scanner.

The [release workflow](.github/workflows/release.yml) validates source-run identity,
default branch and both archive/payload digests. Customer adapters must implement
eligibility, deployment, actual Compliance Graph allow/block/activity evidence,
Agent 365 ingestion and downstream visibility, deployment-filtered health and
rollback history. Empty/missing/synthetic live evidence fails by default.
See [DEVOPS.md](DEVOPS.md) before enabling it.

## Upstream currency check: 2026-12-17

| Component | Verified selection and source |
| --- | --- |
| Microsoft OpenTelemetry Distro | Latest stable `1.6.1`: [PyPI](https://pypi.org/project/microsoft-opentelemetry/), [Microsoft guide](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/microsoft-opentelemetry?tabs=python) |
| Azure Identity | Latest stable `1.27.1`: [PyPI](https://pypi.org/project/azure-identity/) |
| Agent 365 SDK | [3.0 migration guidance](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/sdk-3-0-migration); observability moved to the distro, not an additional obsolete observability dependency |
| Purview Compliance integration | Documented Graph **v1.0**, not beta: [overview](https://learn.microsoft.com/en-us/purview/developer/microsoft-purview-sdk-documentation-overview), [compute](https://learn.microsoft.com/en-us/graph/api/userprotectionscopecontainer-compute?view=graph-rest-1.0), [process](https://learn.microsoft.com/en-us/graph/api/userdatasecurityandgovernance-processcontent?view=graph-rest-1.0), [activities](https://learn.microsoft.com/en-us/graph/api/activitiescontainer-post-contentactivities?view=graph-rest-1.0) |

Direct dependencies are pinned for repeatability; transitive dependencies are not
a fully locked production supply chain. Before updating, recheck official release
metadata, API permissions/schemas and runtime initialization, update pins and
manifest together, then rerun the tests and exact-package gates.

**Verification limits:** source contracts and synthetic/mocked behavior are
testable here. No tenant licensing/consent, real Graph execution or activity-body
acceptance, assigned DLP policy, Audit/eDiscovery/report visibility, hosted Agent
365 ingestion, deployment or rollback has been established by offline CI.
HTTP acceptance alone is not downstream compliance evidence; reports can be delayed
by at least a day. Customer staging validation and authoritative record queries
remain mandatory before production.
