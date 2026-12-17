# Platform-neutral SDK, API, and OpenTelemetry DevOps template

This is a **customer integration template, not an already deployed service**.
The orchestration, artifact verification, acceptance gates, and offline tests
are implemented. Your developer/platform team must implement
[`devops_adapter.py`](devops_adapter.py) against its deployment, identity,
eligibility, API, telemetry, approval-history, and monitoring systems.
Every shipped adapter raises `NotImplementedError`; missing implementation or
evidence fails the release instead of pretending that deployment succeeded.

**Purview integration:** Microsoft Graph v1.0 policy evaluation and compliance
activity submission, with explicit target user/application IDs and the
`https://graph.microsoft.com/.default` token resource. These are content-submitting
POST operations, not read-only connectivity probes. Review the
[permissions, processing behavior and source discrepancy](README.md#implemented-compliance-graph-flow)
before implementing live validation.

The existing `demo.py` stays console-only and safe for offline development.
The release template validates a real, separately instrumented application.
Do not enable service export in the offline test process or initialize two
OpenTelemetry providers in one application.

## 1. Lifecycle and responsibilities

```text
Develop and review SDK/API/instrumentation changes
  -> push/PR: install, dependency checks, unit/privacy/lifecycle tests
  -> offline distro spans -> source/fleet ZIP validation
  -> release.json: source commit + CI run + payload SHA-256
  -> immutable Actions artifact

Manual release from the protected default branch
  -> verify successful default-branch push CI and both artifact digests
  -> staging environment approval -> authenticate -> eligibility -> deploy
  -> live application + Purview API assertions
  -> fresh deployed trace visible in Agent 365's downstream telemetry
  -> Agent 365 ingestion receipt accepted -> measured health thresholds
  -> production environment approval -> repeat the same gates, same ZIP

Regression or incident
  -> halt promotion -> on-call triage -> manually select approved previous CI run
  -> production approval -> current eligibility + prior approval/revocation/
     compatibility checks -> rollback -> repeat live validation and health gates
```

| Delivered here | Customer must supply before a live release |
| --- | --- |
| Build/test/package workflow and direct dependency pins | Reviewed application, target runtime packaging, complete dependency locks/scans |
| Source ZIP digest, CI provenance, archive digest verification | Protected default branch, signed attestations/registry if required |
| Staging/production job ordering and OIDC token permission | Environment reviewers/branch restrictions and provider federation |
| Adapter execution and fail-closed eligibility gate | Real tenant/license/consent/policy eligibility checks |
| API, correlated visibility and ingestion-response acceptance gates | Real API exercises, ingestion diagnostics and downstream telemetry queries |
| Measured error/latency/traffic/window/policy gates | Release-filtered monitoring data, thresholds and continuous alerting |
| Explicit, protected rollback path and revalidation | Approved artifact history, rollback implementation and compatibility checks |
| Minimized success/failure JSON artifacts | Access-controlled long-term audit/incident records and retention |

The shipped ZIP is still a **non-production source demonstration**, not a
container, hosted agent, hermetic runtime or tenant authorization. For your real
application, replace the CI packaging command and narrow bundle validators
through review with your approved deployable format, locked dependencies and
configuration/policy contracts. Build once; do not rebuild during promotion or
rollback. The platform-neutral adapter must deploy the exact approved bundle.

## 2. Copy the complete template and implement the adapter

Preserve the repository structure, including both workflows, `devops.py`,
`devops_adapter.py`, tests, SDK pins and validators. Personalize the four offline
labels in `demo.py` using the [placeholder table](README.md#copy-and-paste-template-setup).
Then implement each adapter function; do not copy the synthetic test adapter
into your release implementation.

All functions receive a read-only `release` mapping containing:

| Key | Meaning |
| --- | --- |
| `artifact_path` | Local path to the exact verified ZIP; not a request to rebuild it |
| `artifact_sha256` | Expected payload SHA-256, without a `sha256:` prefix |
| `source_commit`, `source_run_id` | Verified source revision and build run |
| `environment` | `staging` or `production` |
| `operation` | `release` or `rollback` |
| `validation_trace_id` | Fresh 32-character trace challenge generated for this stage |
| `started_at` | UTC stage start; queries must use fresh observations from this attempt |
| `schema_version` | Release metadata schema version, currently `1` |

### Required adapter contracts

| Function | Required behavior and return value |
| --- | --- |
| `authenticate(release)` | Establish short-lived provider access through this job's workload identity; return no credentials. |
| `check_eligibility(release)` | Check the actual target tenant, onboarding/license assignment, route-specific consent/permissions, identity, release/policy compatibility and data boundaries. Return exactly `eligible` (a verified boolean) and `reference` (an opaque decision record ID). |
| `deploy(release)` | Deploy the exact artifact plus approved runtime configuration; return exactly `deployment_id` and `artifact_sha256` observed at the target. |
| `validate(release, deployment_id)` | Exercise deployed application and Compliance Graph allow/block/activity cases, collect a real Agent 365 ingestion response, and query downstream visibility; return the fields below. |
| `monitor(release, deployment_id)` | Query real, fresh metrics filtered to the deployment, environment and digest; return the fields below. |
| `authorize_rollback(release)` | Query the real production approval history and current revocation/compatibility state. Return exactly `previously_approved`, `compatible`, `revoked` (booleans) and an opaque `reference`. |
| `rollback(release)` | Restore the approved artifact/configuration/policy bundle without rebuilding or reverting rotated secrets; return the same fields as `deploy`. |

Only eligibility `True` permits deployment. Rollback additionally needs prior
approval `True`, compatibility `True`, and revocation `False`. A successful old
CI run alone is **not** rollback authorization. Revalidate current security,
tenant eligibility, data/schema compatibility and external tool contracts.
References/deployment IDs must be short, non-secret opaque identifiers, not
URLs containing credentials or raw response text.

Adapters must validate non-secret settings, reject unfilled `<placeholders>`,
use bounded waits/timeouts and avoid logging credentials or raw responses.
Keep provider-specific dependencies pinned in the reviewed requirements and
configure any additional workload-identity settings in the workflow explicitly.
The runner's dependencies are control-plane tools; do not use their installation
as a substitute for building a locked hosted application.

### Live API and Agent 365 evidence

`validate()` must return exactly these fields. Read observed values from the
running application and monitoring systems; **do not echo expected inputs as
if they were observations**.

| Field | Required evidence |
| --- | --- |
| `application_api_ok` | Actual application health/behavior/contract assertions passed |
| `purview_api_ok` | Documented Graph v1.0 operations succeeded with the intended caller, user and protected app |
| `purview_policy_enforced` | Actual assigned policies allowed an approved case and blocked a controlled disallowed case before input consumption/output release |
| `purview_activity_accepted` | A separately approved synthetic activity returned 201 with a receipt ID and matching target user |
| `artifact_sha256`, `environment` | Release identity observed at the deployed target |
| `trace_id` | The stage's fresh `validation_trace_id`, propagated into a real deployed operation using W3C trace context |
| `span_id` | Nonzero 16-character lowercase hex ID of that deployed operation's span |
| `visible_trace_id`, `visible_span_id` | Matching IDs actually found downstream, not just emitted locally |
| `ingestion_span_id` | Known span ID covered by the real ingestion acceptance receipt |
| `ingestion_response` | Parsed Agent 365 response body, used only in memory by the gate |

Empty protection scopes or a successful HTTP request alone cannot establish
`purview_policy_enforced`. The smoke CLI conditionally creates activities only
when no evaluation scope applies; it is not the complete release acceptance
suite. Exercise policy enforcement and explicit `record_activity()` separately
with approved synthetic fixtures. An `evaluateOffline` 202/204 response is not a
completed inline verdict. Warning/override UI is unsupported and fails closed.
API acceptance does not independently prove Audit/eDiscovery/report visibility
or retention. Query those authoritative systems separately under your approved
validation/retention plan; reporting can take at least a day. Do not fabricate an
immediate analytics query or mark a missing record as verified.

The gate requires nonempty `results`, nonempty sinks for each result, every
reported sink's `status` equal to `sent`, and
`partialSuccess.rejectedSpans` equal to `0` (numeric or string). Nonzero
rejections, an error message, missing results, empty sinks, or an unmatched
ingestion span fail even with HTTP 200. This is deliberately conservative:
`not_routed` also fails; review applicable destinations with your tenant team
rather than deleting acceptance checks.

Most SDK exporters do not return ingestion response bodies to application code.
Use your approved integration diagnostic harness to obtain the receipt, or send
the documented **controlled diagnostic request** using the same intended tenant,
identity, route and environment. `ingestion_span_id` may therefore identify a
separate diagnostic span. Independently query the **actual deployed SDK span**
using the fresh application trace challenge and deployment metadata. A direct
probe alone does not prove that the application's exporter works; console output,
`force_flush()` success, HTTP 200, or an unrelated historical trace is insufficient.
Use bounded polling for downstream delay; missing evidence fails the stage.
Never retain raw payloads, bearer headers or receipt error messages in CI logs.

The minimized evidence records only the matched IDs, acceptance count and passed
API/visibility flags, not the raw ingestion response. These gates validate the
adapter's supplied evidence; they cannot independently establish whether custom
adapter code queried an authoritative system. Review and test that code.

### Monitoring evidence

`monitor()` returns exactly `artifact_sha256`, `environment`, `requests`,
`errors`, `p95_latency_ms`, `observation_seconds`, and `policy_violations`.
Counts must be integers; latency/window must be finite nonnegative numbers.
Use fresh observations from this deployment, not aggregate metrics from another
release or a pre-deployment window. Unknown/missing metrics must fail, not become
zeros.

The gate enforces minimum request count, minimum observation time, maximum
`errors / requests`, maximum p95 latency, and zero unexpected policy violations.
Choose an observation window that fits the workflow's 30-minute stage timeout;
if needed, change the timeout through review. Establish continuous dashboards,
alerts, incident ownership and rollback runbooks outside this bounded release
gate. No continuous monitoring service or automatic rollback daemon is shipped.

## 3. Configure protected environments and placeholder values

Create GitHub environments named **`staging`** and **`production`**. Configure
at least one required reviewer, prevent self-review, select custom deployment
branch rules with **exactly one branch rule for `<default-branch>`** (no wildcard
or tag rules), and establish least-privilege provider federation. Protect the
default branch and review workflow/adapter changes. GitHub plan/visibility affects
which environment protection rules are available; YAML alone creates no approvals.
The preparation gate reads both environments' reviewer/self-review and branch
rules through GitHub's API and fails if those required settings are absent or
unreadable. Rollback checks production's settings. If your plan cannot enforce
them, this template will not proceed with a weaker approval policy.
Disable administrative bypass where supported and govern administrator access;
the preflight snapshot does not independently enforce subsequent admin actions.

For Azure federation, use separate credentials/permissions per environment.
The subject is `repo:<github-owner>/<repository-name>:environment:staging` or
`repo:<github-owner>/<repository-name>:environment:production`; issuer and
audience remain those in the README's OIDC template. Other providers need their
supported federation setup. `id-token: write` is limited to deployment jobs;
it grants token issuance permission, not access to a cloud by itself.

Set these **non-secret environment Variables** separately for staging/production:

| Variable | Replace with |
| --- | --- |
| `DEPLOYMENT_TARGET` | `<platform-specific-target-id>` |
| `APPLICATION_ENDPOINT` | `https://<deployed-application-host>` |
| `PURVIEW_USER_ID` | `<purview-user-object-id>`: approved target user's nonzero Entra object UUID |
| `PURVIEW_APP_ID` | `<purview-protected-app-id>`: application/client UUID covered by Purview policies |
| `AGENT365_TENANT_ID` | `<eligible-tenant-id>` |
| `AGENT365_AGENT_ID` | `<registered-agent-app-id>` |
| `RELEASE_MAX_ERROR_RATE` | `<maximum-error-fraction-0-to-1>` |
| `RELEASE_MAX_P95_LATENCY_MS` | `<maximum-p95-milliseconds>` |
| `RELEASE_MIN_REQUESTS` | `<minimum-positive-request-count>` |
| `RELEASE_MIN_OBSERVATION_SECONDS` | `<minimum-positive-observation-seconds>` |

There are no permissive health defaults. Empty, unfilled, nonfinite or invalid
thresholds stop before authentication/deployment. Target/endpoint/agent settings
are passed to your adapter, which must validate their semantics.

For each environment, repeat this command for each variable in the table:

```bash
gh variable set "<VARIABLE_NAME_FROM_TABLE>" \
  --repo "<github-owner>/<repository-name>" \
  --env "<staging-or-production>" \
  --body "<your-non-secret-value>"
```

Keep tokens, passwords and private keys out of these variables, Git, ZIPs, logs
and command arguments. Prefer workload identity/managed identity and retrieve
necessary secrets from a managed vault at runtime. Pipeline deployment identity,
hosted application identity, Purview API authorization and Agent 365 telemetry
authorization are separate trust relationships.

## 4. Integrate the hosted application with the distro

Use the [pinned distro](requirements.txt) and supported scope imports. Initialize
one provider once, before instrumented application libraries load. This S2S
initialization example is for the **hosted application**, not `demo.py` or CI's
offline test process:

```python
import os

from microsoft.opentelemetry import use_microsoft_opentelemetry
from opentelemetry.sdk.resources import Resource


def configure_agent365(token_resolver):
    if not callable(token_resolver):
        raise TypeError("Provide the approved refreshing S2S token resolver.")
    os.environ["APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL"] = "true"
    os.environ["APPLICATIONINSIGHTS_CONTROLPLANE_DISABLED"] = "true"
    use_microsoft_opentelemetry(
        enable_a365=True,
        a365_enable_observability_exporter=True,
        a365_token_resolver=token_resolver,
        a365_use_s2s_endpoint=True,
        a365_suppress_invoke_agent_input=True,
        a365_exporter_disable_offline_storage=True,
        enable_sensitive_data=False,
        enable_azure_monitor=False,
        enable_console=False,
        disable_logging=True,
        disable_metrics=True,
        resource=Resource.create({
            "service.name": "<service-name>",
            "service.namespace": "<service-namespace>",
            "service.version": os.environ["RELEASE_ARTIFACT_SHA256"],
            "deployment.environment.name": os.environ["RELEASE_ENVIRONMENT"],
        }),
    )
```

Your deployment adapter must inject the verified digest/environment as
`RELEASE_ARTIFACT_SHA256` / `RELEASE_ENVIRONMENT` into the hosted application.
Unset all `OTEL_EXPORTER_OTLP_*` endpoint variables unless an additional destination
has been explicitly approved; distro endpoint variables can enable OTLP export.
The example disables unencrypted offline retry persistence; production must choose
an approved delivery/retention policy rather than silently persisting payloads.

Supply a synchronous `(agent_id, tenant_id) -> access-token-string` resolver
backed by your approved credential library, with refresh/caching, tenant/agent
validation and sanitized failure handling. Do not copy a static token or reuse
the Purview token. For app-only export the observability resource scope is
`api://9b975845-388f-4429-889e-eab1ef63949c/.default`; Compliance Graph uses
`https://graph.microsoft.com/.default`. Blueprint-derived agent identities need
their documented two-step exchange; a pipeline OIDC login is not that exchange.
Registered Agent 365 instances and standard app registrations have different
S2S permission/consent requirements. If using OBO, use its supported delegated
resolver, permission/consent and `a365_use_s2s_endpoint=False` instead.

In the real invocation/tool handler, use the registered identity rather than
the offline demo's editable labels:

```python
from microsoft.opentelemetry.a365.core import (
    AgentDetails, BaggageBuilder, ExecuteToolScope,
    InvokeAgentScope, InvokeAgentScopeDetails, Request, ToolCallDetails,
)


def run_instrumented_operation(operation, agent_id, tenant_id):
    request = Request()
    agent = AgentDetails(
        agent_id=agent_id, tenant_id=tenant_id, agent_name="<agent-name>",
    )
    with BaggageBuilder().tenant_id(tenant_id).agent_id(agent_id).build():
        with InvokeAgentScope.start(request, InvokeAgentScopeDetails(), agent):
            with ExecuteToolScope.start(
                request, ToolCallDetails(tool_name="purview_compliance_check"), agent,
            ):
                return operation()
```

`operation` must wrap the input-consuming handler using
`PurviewComplianceClient.protect_interaction()` from `compliance.py`, with the
approved Graph credential, user/app and accurate device metadata. The input gate
precedes consumption and the output gate precedes release; an output block cannot
undo prior external side effects. Keep content processing/retention authorization
separate from telemetry consent. `AGENT_CAPTURE_ENABLED=false` does not disable
explicit Graph submissions. Wrap other application tools with their own reviewed
contracts/names. Configure W3C incoming context extraction in your application
framework so the release probe's trace challenge reaches these spans; the helper
alone does not implement an HTTP server or propagation middleware.
Avoid request content, raw responses and tool arguments in spans. Flush/shut down
the configured provider during your application's controlled shutdown.

Complete tenant onboarding and actual license assignment, agent registration,
route-appropriate authorization/consent, network access and data-handling review
before enabling export. Do not turn the synthetic `fleet-release.json`
allowlist into production authorization.

## 5. Release and rollback commands

After implementing/reviewing adapters and configuring both environments, merge
the template/application to your protected default branch and wait for its
**push** CI run to succeed. PR/feature-branch runs are not releasable. For a new
release, the source CI commit must equal the release workflow's default-branch
revision. No automatic live job runs on a PR or normal push.

```bash
gh workflow run release.yml \
  --repo "<github-owner>/<repository-name>" \
  --ref "<default-branch>" \
  --field operation=release \
  --field source_run_id="<successful-default-branch-ci-run-id>"
```

Approve staging, inspect its live API/telemetry/health evidence, then separately
approve production. Both stages consume the same verified ZIP without rebuilding.
Failed or missing staging evidence blocks production. Releases/rollbacks share
one concurrency group with `cancel-in-progress: false`; GitHub may replace an older
pending run with a newer pending run, so review the actual run before approval.

For an incident, halt/triage first and select a previous artifact that your
approval history marks as healthy and still eligible:

```bash
gh workflow run release.yml \
  --repo "<github-owner>/<repository-name>" \
  --ref "<default-branch>" \
  --field operation=rollback \
  --field source_run_id="<previous-approved-default-branch-ci-run-id>"
```

Rollback intentionally skips staging and requires the protected production
approval, current eligibility, rollback-history checks, restore, live validation
and health gates. It is **manual**, not a side effect of a failing test. The
current reviewed adapter/policy controls the rollback, not executable scripts
from the old ZIP.

Artifacts expire after seven days in the starter CI. Older runs without
`release.json`, expired/missing artifacts, tampered bytes, unknown sources and
revoked/incompatible rollback targets fail. Configure retention/immutable registry
storage and tested retrieval for your real rollback window **before** relying on
rollback. No unsafe "latest" fallback or source rebuild is provided.
Current validators also enforce the reviewed API/tool contract: a contract
upgrade can make older bundles ineligible. Review compatibility and rehearse
rollback across upgrades; never rewrite a historical bundle to bypass validation.

## 6. Verify and retain evidence

```bash
python -m pip check
python -m unittest discover -s tests -v
python demo.py
python validate_fleet.py
```

Tests use synthetic adapter observations, never real deployment credentials.
They exercise provenance/digest rejection, environment protection checks, staging
gate ordering, acceptance receipts, fresh trace correlation, missing/unsafe health policy, threshold
breaches, unimplemented adapters, rollback approval and sanitized failures.
They prove the runner's contract, not that a customer's adapters work in a tenant.
Add adapter-specific contract/integration tests and rehearse a staging release,
deliberate failed gate and rollback with real non-production infrastructure.

CI uploads `release.json` next to the validated source ZIP.
`prepare` verifies the GitHub archive's API-reported digest, inner payload digest,
successful source workflow, branch, revision and CI run identity. This is
authenticated provenance checking, not a signed build attestation.
Stage jobs upload minimized `staging-evidence` / `production-evidence` artifacts
on success or failure, retained for 30 days. They include digest/commit, stage
and operation, phase/status, timestamps, run ID/attempt, decision/deployment IDs,
trace IDs, health policy and measured health. A terminated process or setup
failure may have no report; absence never counts as success.

Keep reviewer/deployment approvals in GitHub and correlate them using the run
ID. Archive approved release digests, eligibility decisions, monitoring/incident
outcomes and rollback history in your access-controlled audit store. Actions
artifacts are not a compliance retention system, a signed approval ledger or
an independent audit of customer-supplied evidence. Restrict their access because
trace/decision/deployment identifiers may still be sensitive.

## Official integration references

- [Microsoft OpenTelemetry Distro](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/microsoft-opentelemetry?tabs=python)
- [Purview Compliance API overview](https://learn.microsoft.com/en-us/purview/developer/microsoft-purview-sdk-documentation-overview)
- [Configure Purview policies and ingestion](https://learn.microsoft.com/en-us/purview/developer/configurepurview)
- [Graph policy evaluation and activities tutorial](https://learn.microsoft.com/en-us/purview/developer/use-the-api)
- [Agent 365 authentication routes and token resolvers](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/observability-authentication-setup)
- [Ingestion response acceptance requirements](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/direct-open-telemetry-integration#validate-ingestion)
- [Downstream ingestion verification](https://learn.microsoft.com/en-us/microsoft-agent-365/developer/direct-open-telemetry-troubleshooting#verify-ingestion)
- [GitHub deployment protection rules](https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments)
- [GitHub environment settings API](https://docs.github.com/en/rest/deployments/environments?apiVersion=2022-11-28#get-an-environment)
- [GitHub deployment branch policies API](https://docs.github.com/en/rest/deployments/branch-policies?apiVersion=2022-11-28#list-deployment-branch-policies)
- [GitHub artifact validation](https://docs.github.com/en/actions/how-tos/writing-workflows/choosing-what-your-workflow-does/storing-and-sharing-data-from-a-workflow)
