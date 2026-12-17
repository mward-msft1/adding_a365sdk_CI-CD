# Add Microsoft OpenTelemetry Distro and Microsoft Purview APIs to CI/CD

A runnable Python/GitHub Actions demonstration: instrument an agent operation with
the **Microsoft OpenTelemetry Distro** (including its Agent 365 scopes), test it without cloud credentials,
package the tested source, then optionally validate that artifact against a real
**Microsoft Purview Data Map** account using secretless authentication.

> **Purview lifecycle notice (checked 2026-12-17):** Microsoft is retiring
> Purview **data governance**, not Purview data security/compliance. New data
> governance accounts can no longer be created; existing capabilities remain in
> maintenance through **November 12, 2027**. The optional collections check is
> for an existing account, not new-customer governance onboarding. See the
> [Microsoft announcement](https://aka.ms/DG-Deprecation). Fabric migration and
> Purview data-security/compliance APIs are separate integrations, not implemented here.

For the full development-to-operations cycle, use the
[platform-neutral release template](DEVOPS.md): verified build artifacts,
protected staging/production promotion, live application/Purview/Agent 365 gates,
measured monitoring, and an explicitly approved rollback path.
Implement the customer adapters before enabling live releases; unfilled adapters
fail closed. The offline demo itself remains console-only.

## Copy-and-paste template setup

Copy this repository into your own repository, preserving the complete directory
structure, including `.github/workflows/`, `tests/`, and `LICENSE`. The
[workflow](.github/workflows/ci-cd.yml) is ready to copy unchanged: it reads your
configuration from GitHub environment **Variables**, not hard-coded credentials.
Enable GitHub Actions in the destination repository if needed.

Replace the complete `<placeholder>` text, including angle brackets, with your
own value before running a template command. Do not paste real values back into
this public template or commit credentials.
Shell templates below use POSIX syntax; the [beginner guide](guide.md) also
includes PowerShell commands for local setup.

| Placeholder | Your value | Needed for |
| --- | --- | --- |
| `<github-owner>` | Your GitHub user or organization name | Clone, GitHub CLI commands, OIDC subject |
| `<repository-name>` | Your destination repository name | Clone, GitHub CLI commands, OIDC subject |
| `<default-branch>` | Your repository's actual default branch, for example `main` | Environment branch protection and manual live run |
| `<azure-client-id>` | Entra application/client ID of the pipeline service principal | Optional live Purview job |
| `<azure-tenant-id>` | Entra directory/tenant ID containing that application | Optional live Purview job or local Azure CLI sign-in |
| `<purview-account-name>` | Existing public Azure Purview Data Map account name, without URL/domain | Optional live Purview endpoint |
| `<service-name>` | Your application's telemetry service name | `SERVICE_NAME` in `demo.py` |
| `<service-namespace>` | Your application's telemetry service namespace | `SERVICE_NAMESPACE` in `demo.py` |
| `<agent-id>` | A non-secret identifier for your demo agent | `AGENT_ID` in `demo.py` |
| `<agent-name>` | A non-secret display name for your demo agent | `AGENT_NAME` in `demo.py` |

**Offline CI needs no Azure values.** Replace the four telemetry labels at the
top of `demo.py` to personalize the demo; the tests read those same values.
Unfilled placeholders are also valid offline labels, so the template remains
runnable before customization. Keep the example fleet manifest unchanged;
it is not where you configure real tenant authorization.

### 1. Clone your copy and run offline

POSIX shell (macOS/Linux), with Python 3.12 installed:

```bash
git clone "https://github.com/<github-owner>/<repository-name>.git"
cd "<repository-name>"
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -m unittest discover -s tests -v
python demo.py
```

To personalize the output, edit only the quoted values in this block near the
top of `demo.py`, keeping the Python variable names and quotes:

```python
SERVICE_NAME = "<service-name>"
SERVICE_NAMESPACE = "<service-namespace>"
AGENT_ID = "<agent-id>"
AGENT_NAME = "<agent-name>"
```

For example, replace `<service-name>` with `contoso-readiness` and `<agent-name>`
with `Readiness Assistant`. Use non-sensitive labels; these values appear in
console spans. Run the tests and `python demo.py` again after editing. No Azure
login, real Entra agent identity, token, or endpoint is needed for offline mode.

### 2. Optional: fill in the live job's environment variables

First complete the [Purview permissions](#3-configure-a-real-purview-account-and-identity). In your destination
repository, create the GitHub environment **`purview-demo`**, configure required
reviewers, and restrict deployments to **`<default-branch>`**. See the
[OIDC and approval prerequisites](#4-configure-github-actions-oidc-and-approvals).
Then paste these commands into a terminal signed in
to GitHub CLI, replacing every placeholder:

```bash
gh variable set AZURE_CLIENT_ID \
  --repo "<github-owner>/<repository-name>" --env "purview-demo" \
  --body "<azure-client-id>"
gh variable set AZURE_TENANT_ID \
  --repo "<github-owner>/<repository-name>" --env "purview-demo" \
  --body "<azure-tenant-id>"
gh variable set PURVIEW_ENDPOINT \
  --repo "<github-owner>/<repository-name>" --env "purview-demo" \
  --body "https://<purview-account-name>.purview.azure.com"
```

These are non-secret identifiers and endpoint configuration. Do not add a client
secret, bearer token, or `.env` file. The commands do not create the Entra
application, assign Purview permissions, or configure environment protections.

### 3. Optional: copy the Entra federated identity settings

On the Entra application identified by `<azure-client-id>`, add a federated
identity credential using these fields, replacing the subject placeholders:

```json
{
  "name": "github-purview-demo",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:<github-owner>/<repository-name>:environment:purview-demo",
  "audiences": ["api://AzureADTokenExchange"]
}
```

Keep `purview-demo` unchanged unless you also rename the environment in the
workflow, GitHub settings, all `--env` arguments, and the OIDC subject. The issuer,
audience, GitHub variable names and Purview API/scope are protocol/configuration
constants, **not** placeholders. The workflow discovers your default branch
automatically; it does not hard-code `main`.

### 4. Optional: run the protected live check

After these prerequisites and the workflow are present on your default branch:

```bash
gh workflow run ci-cd.yml \
  --repo "<github-owner>/<repository-name>" \
  --ref "<default-branch>" \
  --field run_live=true
```

Approve the environment deployment in GitHub when prompted. A successful run
validates Purview connectivity, not remote Agent 365 telemetry ingestion.

## 1. Explain the architecture

```text
Pull request / push
  -> install distro -> fleet/security gates -> offline tests -> real distro console spans
  -> source + fleet manifest ZIP -> distribution gate -> immutable Actions artifact

Manual run on the default branch, with run_live=true
  -> the same CI steps -> protected purview-demo environment approval
  -> download that run's artifact -> Entra sign-in using GitHub OIDC
  -> Agent 365 invoke_agent span
       -> execute_tool span -> GET Purview collections (read-only)
  -> nonzero exit on authentication, network, HTTP, or response failure
```

These are separate concerns:

| Component | What this example demonstrates | What it does NOT do |
| --- | --- | --- |
| Microsoft OpenTelemetry Distro | Agent 365 invocation/tool spans, correlation and console export | Register/deploy an agent, call a model, or upload telemetry to the Agent 365 service |
| Purview Data Map API | Authenticated, read-only collection discovery | Scan source code, enforce DLP, apply sensitivity labels, or prove regulatory compliance |
| GitHub Actions | CI, source packaging, protected promotion and live validation; optional full lifecycle orchestration | Provision or deploy a host without your platform adapter and environment setup |

“Purview APIs” is a family of APIs, not a single endpoint. This sample deliberately
uses **Azure Purview Data Map account collections**, not Microsoft Graph compliance,
Microsoft 365 audit/eDiscovery, or Purview data security APIs. Those integrations
require their own supported endpoints, licenses, permissions and authentication.
Do not reuse the Data Map token for Microsoft Graph or Agent 365 telemetry.

**The Purview Data Map collections API does not capture custom-agent prompts or
responses.** It is a separate governance/control-plane integration, and a
successful call proves connectivity, not consent, eligibility or compliance.
Prompt/response observability belongs at the application/Agent 365 instrumentation
boundary. This repository implements only an application-controlled, local-memory
audit demonstration (`capture.py`), not Purview ingestion or remote Agent 365
content export. Production export requires a separately approved supported
service, tenant eligibility/consent and a data-handling review.

## 2. Run the demo locally, without Azure

Requires Python 3.12. Run commands from your checkout root:

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip check
python -m unittest discover -s tests -v
python demo.py
```

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1` instead.
The default mode never authenticates or calls Purview. It uses a synthetic
one-collection result while executing the **real installed Microsoft OpenTelemetry Distro**.

Expected output includes:

```text
OFFLINE (synthetic response; no Azure call): Purview connectivity check passed; first-page collections=1.
```

Two JSON spans are printed before the status line: `execute_tool purview_list_collections` and
`invoke_agent <agent-name>` before customization. They share a trace ID; the tool's
`parent_id` matches the invocation's span ID. IDs and timestamps vary. Each span identifies
`telemetry.sdk.name=microsoft-opentelemetry` and the installed distro version.

### How the code integrates the distro

The pinned packages are in `requirements.txt`; the complete implementation is in
`demo.py`. `configure_telemetry()` initializes one tracing provider through the
distro; it does not initialize the retired observability SDK alongside it.
For your own application, copy this initialization template and replace
`<service-name>` and `<service-namespace>`. In the runnable demo, those values
come from the editable `SERVICE_NAME` and `SERVICE_NAMESPACE` block:

```python
import os

from microsoft.opentelemetry import use_microsoft_opentelemetry
from opentelemetry.sdk.resources import Resource

if any(os.environ.get(name) for name in (
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
    "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT",
)):
    raise ValueError("Unset OTLP endpoints for this console-only template.")

os.environ["ENABLE_A365_OBSERVABILITY_EXPORTER"] = "false"
os.environ["APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL"] = "true"
os.environ["APPLICATIONINSIGHTS_CONTROLPLANE_DISABLED"] = "true"
use_microsoft_opentelemetry(
    enable_a365=True,
    a365_enable_observability_exporter=False,
    a365_suppress_invoke_agent_input=True,
    enable_azure_monitor=False,
    enable_spectra=False,
    enable_console=True,
    enable_sensitive_data=False,
    disable_logging=True,
    disable_metrics=True,
    resource=Resource.create({
        "service.name": "<service-name>",
        "service.namespace": "<service-namespace>",
    }),
)
```

The Agent 365 scope imports now come from `microsoft.opentelemetry.a365.core`.
`enable_a365=True` enables those scopes and baggage enrichment; the separate
exporter setting remains off. The sample disables metrics/log export to preserve
its existing metadata-only tracing contract, and disables SDK self-telemetry
(Statsbeat) and remote configuration (OneSettings) to keep offline runs offline.
The distro automatically enables OTLP when any of
`OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`,
`OTEL_EXPORTER_OTLP_METRICS_ENDPOINT`, or `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT`
is nonempty. The demo rejects those settings before initialization without
printing their values. The old `ENABLE_OTLP_EXPORTER=false` switch does **not**
disable OTLP in this distro.

`run_check()` wraps the operation with `InvokeAgentScope.start(...)`, then wraps
the API call with `ExecuteToolScope.start(...)`. This is the pattern to move into
your actual agent's invocation and tool handlers. The CLI shuts down the configured
tracer provider in `finally`, flushing queued spans even when the check fails.
The editable `<agent-id>` value is demo metadata, not a registered Entra agent
identity. Changing it does not register or authorize an agent.

### Migration and verifiable validation

Microsoft recommends the distro for Python; the older
`microsoft-agents-a365-observability-core` dependency has been removed.
[Agent 365 SDK 3.0 no longer publishes observability packages](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/sdk-3-0-migration#observability-packages-are-removed).
Its runtime, tooling and notifications packages are separate capabilities, not
required dependencies for this observability-only sample. This
repository pins the published `microsoft-opentelemetry==1.6.1` package, rather
than assuming the version in the Learn API overview is the latest release.
The [direct OTel guidance](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/direct-open-telemetry-integration)
is an exception for integrations that cannot use the distro, not an additional
pipeline to initialize here.

The commands above are reproducible validation steps. The suite checks actual
distro span identity/version, exactly two correlated spans, service metadata,
absence of message content, rejection of all four OTLP endpoint variables, and
an offline subprocess with DNS/socket and credential acquisition assertions.
It also retains the existing Purview, capture-privacy and artifact-gate tests.
GitHub Actions repeats these checks on pushes/PRs; its run logs and validated
source ZIP are the evidence for that revision.

The protected promotion job installs the same ZIP's dependencies, runs
`pip check`, and executes the packaged distro offline **before** Azure OIDC
sign-in. Live Purview access still requires the configured environment and
approval. Neither offline spans nor a successful Purview call prove Agent 365
service ingestion. That requires an eligible tenant, registered identity,
route-appropriate authorization and verification of accepted ingestion results
and downstream visibility; HTTP 200 alone is insufficient.

### Upstream currency check: 2026-12-17

| Integration | Verified current selection | Authoritative source |
| --- | --- | --- |
| Agent 365 observability | SDK 3.0 migration uses the distro, not the deprecated observability packages | [SDK 3.0 migration](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/sdk-3-0-migration) |
| Microsoft OpenTelemetry Distro | `microsoft-opentelemetry==1.6.1`, latest non-yanked stable PyPI release when checked | [Published release](https://pypi.org/project/microsoft-opentelemetry/1.6.1/) and [PyPI metadata](https://pypi.org/pypi/microsoft-opentelemetry/json) |
| Purview authentication client | `azure-identity==1.27.1`, latest non-yanked stable PyPI release when checked | [Published release](https://pypi.org/project/azure-identity/1.27.1/) and [PyPI metadata](https://pypi.org/pypi/azure-identity/json) |
| Purview Account List Collections | `2023-10-01-preview`, newest published account specification when checked; still a preview API | [Specification/default version](https://github.com/Azure/azure-rest-api-specs/blob/main/specification/purview/data-plane/account/readme.md) and [operation/schema](https://github.com/Azure/azure-rest-api-specs/blob/main/specification/purview/data-plane/account/preview/2023-10-01-preview/account.json) |

The generated [List Collections REST reference](https://learn.microsoft.com/en-us/rest/api/purview/accountdataplane/collections/list-collections)
still displays `2019-11-01-preview`; the published account specification and
its default generation tag use `2023-10-01-preview`. This template follows the
newer specification for the same read-only operation and `value` array response.
Do not substitute a newer date from another Purview API family, or treat a
published specification as proof that your account accepts the request.

These are dated checks, not a promise of future currency or live tenant validation.
Before each dependency/API upgrade, review the first-party release/specification,
update `requirements.txt` and `fleet-release.json` together, and rerun the documented
tests, exact-package validation and protected live checks. Keep distro-compatible
transitive OpenTelemetry dependencies; do not force unrelated newer versions past
its dependency constraints. Assess the data-governance retirement before any new
customer adoption.

### Opt-in custom-agent capture (offline, local memory only)

Capture is **disabled by default**, independently of SDK span instrumentation.
The separate `run_custom_operation()` example uses only public, fixed readiness
labels, never Purview inputs, responses, credentials or tool arguments.

| Non-secret variable | Default | Allowed values |
| --- | --- | --- |
| `AGENT_CAPTURE_ENABLED` | `false` | `true`, `false` (exact lowercase) |
| `AGENT_CAPTURE_MODE` | `metadata-only` | `metadata-only`, `redacted` |
| `AGENT_CAPTURE_SAMPLE_RATE` | `1` | Finite number from `0` to `1`; `0` drops all events |

For a single opt-in run (POSIX shell; no Azure credentials or `.env` file):

```bash
AGENT_CAPTURE_ENABLED=true AGENT_CAPTURE_MODE=redacted AGENT_CAPTURE_SAMPLE_RATE=1 python demo.py
```

PowerShell: set `$env:AGENT_CAPTURE_ENABLED = "true"` and
`$env:AGENT_CAPTURE_MODE = "redacted"`, run `python demo.py`, then remove the
variables with `Remove-Item Env:AGENT_CAPTURE_ENABLED, Env:AGENT_CAPTURE_MODE`.
Metadata-only mode retains operation/mode labels without inspecting content.
Redacted mode retains only the exact `intent=check_readiness` and
`outcome=succeeded|failed` vocabulary. Everything else is replaced with
`[REDACTED]`; other fields, including names, email, authorization, passwords,
tokens, tool arguments and Purview bodies, are dropped without traversal.
**This is deliberately not free-text transcription**: regex redaction cannot
guarantee removal of arbitrary credentials from natural language. Extending this
vocabulary or capturing free text requires a new privacy/security review.

`LocalCapture.record(prompt=..., response=...)` stores at most 100 minimized
events per instance in memory; `events` returns a defensive snapshot and `clear()`
discards retained records. The CLI prints only the event count, then clears the
buffer. It never attaches capture content to SDK spans or writes files/network
requests. Invalid configuration disables capture; sampling/minimization failures
silently drop the event without failing the operation or logging exception text.
No durable audit, retention enforcement service, or exporter is implemented.

**Prompts and responses can contain personal, confidential or regulated data.**
Before any production capture, require data minimization, tenant consent and
eligibility, approved destinations/regions, least-privilege access, deletion and
retention policies, and access-controlled audit evidence. Keep credentials out
of capture entirely. See guide section 20 for capture rollout and rollback gates.

## 3. Configure a real Purview account and identity

Use an existing non-production **public Azure** Purview account with Data Map collections.
This sample accepts only `https://<purview-account-name>.purview.azure.com` account roots;
sovereign-cloud endpoints and the unified governance endpoint format are not
implemented. The collections endpoint uses the documented preview API version:

```http
GET https://<purview-account-name>.purview.azure.com/account/collections?api-version=2023-10-01-preview
Authorization: <bearer authorization value>
Accept: application/json
```

`AzureCliCredential` requests `https://purview.azure.net/.default`. The code reads
only the **first page** of `value`, reports its count, and does not follow
`nextLink`. An empty list is a valid connectivity result. This is not a full
catalog inventory or a policy evaluation.

1. Create or choose an Entra application/service principal for the pipeline.
2. Have a Purview administrator review the endpoint's authorization requirements.
   The [collections API tutorial](https://learn.microsoft.com/en-us/purview/legacy/tutorial-metadata-policy-collections-apis#microsoft-purview-catalog-collections-api-reference-summary)
   specifies **Collection Admin**, whereas the
   [portal role guide](https://learn.microsoft.com/en-us/purview/data-map-domains-collections-manage#roles)
   describes Data Reader access to collections. Do not assume portal access proves
   this REST operation is authorized: Data Reader-only access has not been
   tenant-validated here. Establish the least privilege that actually authorizes
   this GET in your non-production account; elevated assignments require explicit
   administrator review, never automatic escalation. Azure subscription Reader
   alone does not grant Data Map data-plane access.
3. Ensure the runner can reach the account. For a private endpoint or restricted
   account, use a trusted self-hosted runner with appropriate routing and DNS;
   do not weaken the account firewall for this demo.
4. Configure the federated identity and environment below. Allow time for role
   assignment propagation.

For an interactive local check, install Azure CLI, sign in as a user with the
corresponding Purview permissions, and run:

```bash
az login --tenant "<azure-tenant-id>" --allow-no-subscriptions
export PURVIEW_ENDPOINT="https://<purview-account-name>.purview.azure.com"
python demo.py --live
```

PowerShell uses `$env:PURVIEW_ENDPOINT = "https://<purview-account-name>.purview.azure.com"`.
The sample intentionally uses only `AzureCliCredential`, not an implicit credential
chain. GitHub Actions establishes that CLI session with `azure/login`.

## 4. Configure GitHub Actions OIDC and approvals

The workflow is `.github/workflows/ci-cd.yml`. Normal push/PR runs need **no
Azure configuration**. For the opt-in live job:

1. In repository **Settings → Environments**, create `purview-demo`.
2. Add required reviewers and restrict deployment branches to the default branch.
   Configure these protections before enabling live runs; declaring an environment
   in YAML alone does not enforce reviewer approval. Protection availability
   depends on your GitHub plan and repository visibility.
3. Under that environment's **Variables**, set:

   | Variable | Value |
   | --- | --- |
   | `AZURE_CLIENT_ID` | `<azure-client-id>` |
   | `AZURE_TENANT_ID` | `<azure-tenant-id>` |
   | `PURVIEW_ENDPOINT` | `https://<purview-account-name>.purview.azure.com` |

   These identifiers are configuration, not client secrets. No subscription ID is
   required because this check only calls the Purview data plane.
4. On the Entra application, add a federated identity credential:

   | Field | Exact value |
   | --- | --- |
   | Issuer | `https://token.actions.githubusercontent.com` |
   | Subject | `repo:<github-owner>/<repository-name>:environment:purview-demo` |
   | Audience | `api://AzureADTokenExchange` |

   Replace the owner/repository placeholders with your destination repository.
   Because the job uses an environment, its subject is
   **environment-based**, not `ref:refs/heads/main`. The workflow condition and
   environment branch rules separately constrain the branch.
5. On the default branch, open **Actions → Agent 365 and Purview demonstration
   → Run workflow**, select `run_live`, then approve the environment deployment.

The live job depends on successful CI, downloads only **that run's tested
artifact**, installs its requirements, signs in via OIDC, and runs
`python app/demo.py --live` after dependency and offline smoke checks. `id-token: write` is scoped to this job; PR CI
has only read access to repository contents and cannot trigger the live job.
Actions are pinned to commit SHAs, and checkout does not persist credentials.

### Where actual deployment fits

There is no deployable service in this starter repository. The protected job is
an **artifact promotion / environment-validation demonstration**, not a claim
that an agent has been hosted. For an executable platform-neutral lifecycle,
`.github/workflows/release.yml` consumes a successful default-branch CI artifact
and uses `devops.py` plus your `devops_adapter.py` implementation. It gates staging,
production, live API/Agent 365 evidence, measured health and manual rollback.
See [DEVOPS.md](DEVOPS.md) for all placeholders, adapter contracts, hosted SDK
initialization, trust configuration, commands and verification limits.

In an existing application pipeline:

1. Instrument your real agent and tools using the same SDK scopes.
2. Build and test the application's immutable deployable artifact/container.
3. Promote that exact artifact into a protected staging environment and use your
   existing deployment command for App Service, Container Apps, AKS, etc.
4. Run this read-only check as an integration prerequisite or post-deploy smoke
   test. Separately exercise the deployed agent's health and behavior.
5. Gate production promotion on your actual governance requirements and approvals.
   Define explicit policy assertions against the appropriate supported Purview
   API; a successful collections request is **not** a compliance pass.

The example pins direct dependencies but packages **source**, not a locked,
hermetic runtime. For production, use your approved dependency lock/hash process,
vulnerability scanning, signed artifacts and deployment tooling.

### Secure custom-agent fleet delivery

CI/CD is the delivery mechanism for packaging and deploying **approved SDK
versions, non-secret configuration, policy bindings, and tool contracts** across
custom-agent fleets. This repository packages those inputs together in
`agent365-purview.zip`; it does not deploy or enforce policy on running agents.
The separate release workflow performs platform operations only after you
implement the explicit customer adapters and configure protected environments.

`fleet-release.json` is a secret-free, **non-production example**, not a tenant
authorization or a production approval. It binds the pinned dependencies to the
read-only tool contract and policy, denies tenants by default (only the synthetic
`offline-example` label is listed), and declares rollout, monitoring, rollback,
and audit requirements. The vault URI is a placeholder; no vault call is made.
The demo does not load this manifest at runtime.

`python validate_fleet.py` scans tracked files and checks the narrow example
schema, SDK pins, safe configuration, tool name/API version in source, policy
binding, disabled-by-default `capture_policy`, and lifecycle requirements.
The capture policy declares mode, sampling, ephemeral retention classification
and the sole allowed destination, `local-memory`; endpoints and extra policy
fields are rejected. CI runs capture privacy/failure tests before packaging
`capture.py` with the source and manifest. CI also runs
`python validate_fleet.py --artifact dist/agent365-purview.zip` **before upload**:
the ZIP must contain exactly the four approved files, byte-for-byte identical to
the checked source. Extra files (including `.env.example`), duplicate entries,
changed contents, and missing files fail the gate.

The scanner rejects tracked `.env`, `.env.*`, and `*.env` files, except a
non-secret `.env.example`, and detects common credential assignments, private
keys, GitHub/AWS token formats, and shared-key/SAS patterns in tracked files and
package contents. Failures never echo matched values. It is a heuristic guard,
not proof that arbitrary text contains no secrets; retain human review and
platform secret scanning. Stage newly added files before running the tracked-file
check locally. Ignore rules alone do not protect already-tracked files.

**Never commit secrets in `.env` files, and never package or distribute secret
`.env` files in artifacts, images, or deployment bundles.** Pipeline environment
variables may carry non-secret settings such as endpoint URLs and tenant/client
identifiers. Agents should retrieve secrets at runtime from a managed vault
(for example Azure Key Vault) using their own workload identity/managed identity,
not a client secret. GitHub OIDC authenticates the pipeline; it is not the hosted
agent's identity. This read-only demo needs no vault secrets and retains its
existing CLI/OIDC authentication.

For a real fleet, follow the [beginner fleet lifecycle steps](guide.md#19-adapt-the-demo-to-a-real-custom-agent-fleet):

1. Build an immutable, signed, digest-addressed artifact with approved SDK locks,
   configuration, versioned policy bindings and tool contracts.
2. Validate compatibility, security, behavior and tenant eligibility; deny unknown
   tenants and stop on missing evidence.
3. Promote the **same digest** through protected canary, pilot and broad rings,
   with approvals and health gates between environments.
4. Monitor health, error rate, latency, policy denials and correlated telemetry;
   halt on regression.
5. Roll back the whole bundle to the last approved artifact after rechecking
   eligibility, policy validity and data compatibility.
6. Retain digest, commit, validation, eligibility, approval, ring, monitoring and
   rollback decisions in access-controlled audit records.

Local metadata/security checks, protected Purview connectivity validation and
the platform-neutral release/evidence/health gates are implemented here.
Real eligibility queries, deployments, monitoring queries, rollback operations,
and long-term audit storage must be connected to your organization's systems
through reviewed adapters before any production use.

## 5. Present a short demonstration

1. Explain the separation between agent observability, Purview governance, and
   deployment orchestration using the table above.
2. Run the tests and offline CLI; point out the nested, correlated SDK spans.
3. Show a push/PR workflow: tests and packaging run without tenant credentials.
4. Show the protected manual run and explain the environment-bound OIDC trust.
5. Run the live check; show only status and first-page count, not catalog contents.
6. Demonstrate failure handling safely with a missing `PURVIEW_ENDPOINT`:
   `--live` fails with a nonzero exit before credential acquisition. Do not remove
   real production permissions to demonstrate a failure.

## Security and troubleshooting

- Tokens, collection names, response bodies, prompts and tool arguments are not
  logged. Invocation input capture is suppressed. Treat CI logs and telemetry as
  potentially sensitive if you extend the sample; do not add raw response dumps.
- HTTPS account-host validation happens before token acquisition. Redirects are
  rejected so credentials cannot be forwarded to another host. Calls time out
  after 30 seconds; failures stop the job rather than silently passing.
- **401/authentication failure:** verify tenant, client ID, OIDC subject/audience,
  and the CLI login. Do not print tokens to debug.
- **403:** check Data Map collection roles, assignment propagation and account
  network restrictions. Azure control-plane RBAC is not a substitute.
- **Connection failure:** check private DNS, routing, firewall and runner access.
- **404/unsupported API:** verify that this is a Data Map account endpoint and
  supports the specified collections preview API.
- **Live job skipped:** it runs only on a manual dispatch from the repository's
  default branch with `run_live=true`.
- **Telemetry configuration failure:** unset all four `OTEL_EXPORTER_OTLP_*`
  endpoint variables above. Remote export is intentionally rejected by this demo.
- **No Agent 365 portal telemetry:** expected. This demo forces console-only
  export. A production integration needs separate Agent 365 onboarding,
  tenant/agent identity and an authorized exporter token resolver for the
  observability resource. Do not simply reuse the Purview credential scope or
  synthetic ID; follow the distro and authentication guidance below.

## References

- [Microsoft OpenTelemetry Distro integration](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/microsoft-opentelemetry?tabs=python)
- [Direct OTel integration and ingestion validation](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/direct-open-telemetry-integration)
- [Python distro reference](https://learn.microsoft.com/en-us/python/api/opentelemetry-python/opentelemetry-overview)
- [Pinned Python distro release](https://pypi.org/project/microsoft-opentelemetry/1.6.1/)
- [Python distro configuration and self-telemetry opt-out](https://github.com/microsoft/opentelemetry-distro-python/blob/main/README.md)
- [Azure Monitor remote configuration opt-out implementation](https://github.com/Azure/azure-sdk-for-python/blob/main/sdk/monitor/azure-monitor-opentelemetry-exporter/azure/monitor/opentelemetry/exporter/_configuration/_state.py)
- [Agent 365 observability authentication](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/observability-authentication-setup)
- [Agent 365 SDK 3.0 migration](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/sdk-3-0-migration)
- [Purview collections API specification and endpoint](https://github.com/Azure/azure-rest-api-specs/blob/main/specification/purview/data-plane/account/preview/2023-10-01-preview/account.json)
- [Purview Data Map roles and retirement notice](https://learn.microsoft.com/en-us/purview/data-map-domains-collections-manage)
- [Purview data governance retirement announcement](https://aka.ms/DG-Deprecation)
- [Pinned Azure Identity release](https://pypi.org/project/azure-identity/1.27.1/)
- [Azure Identity AzureCliCredential](https://learn.microsoft.com/en-us/python/api/azure-identity/azure.identity.azureclicredential)
- [GitHub OIDC with Azure](https://docs.github.com/en/actions/security-for-github-actions/security-hardening-your-deployments/configuring-openid-connect-in-azure)