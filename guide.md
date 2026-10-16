# Beginner Guide: Add the Agent 365 SDK and Purview Check to CI/CD

This guide explains how this repository works and how to run it from start to finish. The project demonstrates how to:

- Instrument a Python operation with the Microsoft Agent 365 observability SDK.
- Run unit tests without Azure credentials.
- Package the tested Python source as a GitHub Actions artifact.
- Optionally connect to an Azure Purview Data Map account using GitHub Actions OIDC authentication.
- Protect the live validation job with a GitHub environment approval.

> **Important:** This example performs a read-only Purview collections request. It does not deploy an agent, call an AI model, upload telemetry to the Agent 365 service, scan data, or prove regulatory compliance.

## 1. Understand the repository

The important files are:

| File | Purpose |
| --- | --- |
| `demo.py` | Runs the offline demonstration or the live Purview connectivity check. |
| `requirements.txt` | Pins the Python dependencies. |
| `tests/test_demo.py` | Tests endpoint validation, error handling, offline behavior, and SDK spans. |
| `fleet-release.json` | Secret-free non-production SDK/configuration/policy/tool and lifecycle metadata. |
| `validate_fleet.py` | Standard-library tracked-file, metadata, compatibility, and exact ZIP validation. |
| `tests/test_validate_fleet.py` | Tests safe and rejected configurations, credentials, and distributions. |
| `.github/workflows/ci-cd.yml` | Defines the CI workflow and optional protected live-validation job. |
| `README.md` | Contains the detailed technical background and security notes. |

The workflow has two jobs:

1. **`ci`** runs on pushes and pull requests. It installs Python dependencies, runs tests, runs the offline demo, and uploads a source artifact.
2. **`validate-environment`** runs only when you manually start the workflow with `run_live=true` from the default branch. It downloads the artifact produced by the same workflow run, signs in to Azure with GitHub OIDC, and performs the live Purview check.

## 2. Prerequisites

Install or have access to:

- GitHub access to this repository.
- Python 3.12 or later.
- Git, if you want to clone the repository locally.
- Azure CLI, only if you want to run the live check locally.
- An Azure Purview Data Map account, an Entra application/service principal, and the required Purview permissions, only if you want to run the live check.

The normal CI workflow does **not** require Azure credentials.

## 3. Clone the repository

Open a terminal and run:

```bash
git clone https://github.com/mward-msft1/adding_a365sdk_CI-CD.git
cd adding_a365sdk_CI-CD
```

If you already have the repository checked out, change into its directory instead.

## 4. Create a Python virtual environment

A virtual environment keeps this project's packages separate from other Python projects.

### macOS or Linux

```bash
python3.12 -m venv .venv
source .venv/bin/activate
```

### Windows PowerShell

```powershell
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
```

After activation, your terminal usually shows `(.venv)` at the beginning of the command prompt.

## 5. Install the dependencies

Run:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python -m pip check
```

The project currently uses:

- `azure-identity` for Azure CLI authentication.
- `microsoft-agents-a365-observability-core` for Agent 365 tracing and nested operation spans.

## 6. Run the tests

Run the complete test suite:

```bash
python -m unittest discover -s tests -v
```

The tests use mocks, so they do not need an Azure account. They verify that:

- The Purview URL is validated before a token is requested.
- The request uses the expected collections endpoint and API version.
- Redirects are rejected.
- Authentication, HTTP, network, timeout, and malformed-response errors are sanitized.
- Offline mode never authenticates or calls Purview.
- The SDK emits an invocation span and a nested tool span.

All tests should pass before you make changes or enable the live job.

## 7. Run the offline demonstration

The safest way to try the application is offline mode:

```bash
python demo.py
```

You should see a message similar to:

```text
OFFLINE (synthetic response; no Azure call): Purview connectivity check passed; first-page collections=1.
```

The program also prints two JSON tracing spans:

- `invoke_agent purview-connectivity-demo`
- `execute_tool purview_list_collections`

The tool span is nested under the agent invocation span and shares its trace ID. The warning about falling back to a console exporter is expected because this example intentionally disables remote exporters.

## 8. Understand how the Agent 365 SDK is used

`demo.py` enables observability when the program starts:

```python
os.environ["ENABLE_OBSERVABILITY"] = "true"
os.environ["ENABLE_A365_OBSERVABILITY"] = "true"
os.environ["ENABLE_A365_OBSERVABILITY_EXPORTER"] = "false"
os.environ["ENABLE_OTLP_EXPORTER"] = "false"
```

It then configures the tracer:

```python
config.configure(
    service_name="purview-ci-demo",
    service_namespace="agent365-cicd",
    suppress_invoke_agent_input=True,
)
```

The operation is wrapped in two scopes:

1. `InvokeAgentScope` represents the agent operation.
2. `ExecuteToolScope` represents the Purview tool call.

To adapt this pattern to a real application, place the invocation scope around your agent request and the tool scope around each tool handler. Keep sensitive prompts, tokens, tool arguments, and response bodies out of logs and telemetry.

## 9. Optional: configure a real Purview account

Only complete this section if you want to make a real read-only request.

Use a non-production **public Azure Purview Data Map account**. This sample accepts an endpoint in this format only:

```text
https://<account>.purview.azure.com
```

The code calls:

```text
GET https://<account>.purview.azure.com/account/collections?api-version=2019-11-01-preview
```

Before running the live check:

1. Create or choose an Entra application/service principal for the pipeline.
2. Ask a Purview administrator to grant it the **Data Reader** role on the required Data Map collection.
3. Confirm that the machine or GitHub runner can reach the Purview account.
4. Allow time for role assignments to propagate.

Subscription Reader access by itself does not grant Purview Data Map data-plane access. Do not grant broader roles such as Data Curator or Collection Admin just for this read-only example.

## 10. Optional: run the live check locally

Install and sign in with Azure CLI:

```bash
az login --tenant "<tenant-id>" --allow-no-subscriptions
```

Set the endpoint.

### macOS or Linux

```bash
export PURVIEW_ENDPOINT="https://<account>.purview.azure.com"
python demo.py --live
```

### Windows PowerShell

```powershell
$env:PURVIEW_ENDPOINT = "https://<account>.purview.azure.com"
python demo.py --live
```

A successful run prints a message similar to:

```text
LIVE: Purview connectivity check passed; first-page collections=<number>.
```

The program reports only the number of collections in the first response page. It does not print collection names, tokens, response bodies, or other catalog contents.

## 11. Understand the GitHub Actions workflow

The workflow file is `.github/workflows/ci-cd.yml`.

For every push and pull request, the `ci` job:

1. Checks out the source without persisting Git credentials.
2. Installs Python 3.12.
3. Installs the pinned dependencies.
4. Runs `pip check`.
5. Runs the unit tests.
6. Runs `python demo.py` in offline mode.
7. Validates tracked files and the fleet manifest (this gate runs before tests).
8. Packages only `demo.py`, `requirements.txt`, and `fleet-release.json` into `dist/agent365-purview.zip`.
9. Validates the exact ZIP for security and source/manifest consistency before upload.
10. Uploads the ZIP as the immutable `agent365-purview` artifact for seven days.

This means normal pull requests can verify the code without access to Azure or any secret.

## 12. Configure the protected GitHub environment

To enable the optional live job:

1. Open the repository on GitHub.
2. Select **Settings**.
3. Select **Environments**.
4. Create an environment named exactly:

   ```text
   purview-demo
   ```

5. Add required reviewers.
6. Restrict deployment branches to the default branch, which is currently `main`.
7. Add these environment variables:

   | Variable | Value |
   | --- | --- |
   | `AZURE_CLIENT_ID` | The Entra application/client ID. |
   | `AZURE_TENANT_ID` | The Entra directory/tenant ID. |
   | `PURVIEW_ENDPOINT` | `https://<account>.purview.azure.com` |

These are identifiers and configuration values, not client secrets. The workflow does not require a subscription ID because it calls the Purview data plane directly.

Environment protection rules must be configured in GitHub. Merely writing `environment: purview-demo` in YAML does not automatically create reviewer protections.

## 13. Configure Azure federated identity for GitHub OIDC

On the Entra application used by the workflow, add a federated identity credential with these exact values:

| Field | Value |
| --- | --- |
| Issuer | `https://token.actions.githubusercontent.com` |
| Subject | `repo:mward-msft1/adding_a365sdk_CI-CD:environment:purview-demo` |
| Audience | `api://AzureADTokenExchange` |

The subject includes the GitHub environment name. Do not replace it with a branch subject for this workflow.

The workflow requests only `id-token: write` in the live job. It does not use a client secret. GitHub issues an OIDC token, and `azure/login` exchanges it for an Azure session.

## 14. Start a protected live workflow run

After the environment and federated identity are configured:

1. Open the repository's **Actions** tab.
2. Select **Agent 365 and Purview demonstration**.
3. Select **Run workflow**.
4. Choose the `main` branch.
5. Set `run_live` to `true`.
6. Start the workflow.
7. Approve the `purview-demo` environment deployment when GitHub requests approval.

The live job will:

1. Wait for the CI job to succeed.
2. Download the artifact from that same workflow run.
3. Extract the tested source.
4. Install the artifact's dependencies.
5. Sign in to Azure using GitHub OIDC.
6. Run `python app/demo.py --live` with `PURVIEW_ENDPOINT` from the environment.

The live job can run only for a manual dispatch from the default branch when `run_live` is enabled.

## 15. Make a normal code change safely

Use a branch for changes:

```bash
git checkout -b improve-guide
```

Edit the code or documentation, then run:

```bash
python -m unittest discover -s tests -v
python demo.py
git status
git add .
git commit -m "Improve the beginner guide"
git push -u origin improve-guide
```

Open a pull request on GitHub. The CI workflow should run automatically. Review the test output and offline demonstration before merging.

## 16. Troubleshooting

### Tests fail during dependency installation

Confirm that Python 3.12 is active and recreate the virtual environment:

```bash
rm -rf .venv
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

On Windows, use `Remove-Item -Recurse -Force .venv` and the PowerShell activation command from earlier.

### Live mode says the endpoint is invalid

Use only a public account root in this exact format:

```text
https://<account>.purview.azure.com
```

Do not include `/account`, a query string, a fragment, credentials, a port, or a trailing path.

### Authentication fails

Check the Azure CLI login locally, or check the client ID, tenant ID, OIDC issuer, OIDC subject, and audience in the GitHub setup. Never print access tokens while troubleshooting.

### Purview returns HTTP 403

Verify the service principal's Data Map collection role, role-assignment propagation, and network access. Azure subscription permissions do not replace Purview data-plane permissions.

### The runner cannot connect

Check private DNS, routing, firewall rules, and whether the account requires a trusted self-hosted runner. Do not weaken production network controls for this demonstration.

### The live job is skipped

Confirm all of the following:

- The workflow was started with **Run workflow**.
- `run_live` was set to `true`.
- The workflow ran from the repository's default branch.
- The `purview-demo` environment exists and is configured.

### No Agent 365 portal telemetry appears

That is expected. This repository intentionally disables remote exporters and writes demonstration spans to the console. Production Agent 365 service export requires separate onboarding, identity, exporter configuration, and authorization.

## 17. Security checklist

Before using this pattern in production:

- Keep live validation behind a protected environment.
- Use OIDC for the pipeline and workload identity for hosted agents, not long-lived client secrets.
- Never commit or distribute secrets in `.env` files; never include them in artifacts or images.
- Inject only non-secret configuration through pipeline environment variables; retrieve agent secrets at runtime from a managed vault.
- Grant the smallest Purview role required.
- Keep `id-token: write` limited to the job that needs it.
- Do not log tokens, prompts, tool arguments, collection contents, or response bodies.
- Use approved dependency locking, hash verification, vulnerability scanning, signed artifacts, and deployment tooling.
- Treat a successful collections request as a connectivity result, not a compliance result.
- Add explicit policy checks against the correct supported Purview API if governance validation is required.

## 18. Quick command reference

```bash
# Create and activate an environment
python3.12 -m venv .venv
source .venv/bin/activate

# Install and verify dependencies
python -m pip install -r requirements.txt
python -m pip check

# Test
python -m unittest discover -s tests -v

# Run without Azure
python demo.py

# Run with Azure CLI authentication
az login --tenant "<tenant-id>" --allow-no-subscriptions
export PURVIEW_ENDPOINT="https://<account>.purview.azure.com"
python demo.py --live
```

## 19. Adapt the demo to a real custom-agent fleet

CI/CD can deliver approved SDK versions, configuration, policy bindings and tool
contracts as one versioned bundle across a fleet. Start offline; do not treat
this example as a production deployment system. No real tenant IDs, credentials,
vaults, policy enforcement or fleet deployment commands are provided.

### Step 1: Review the example release bundle

Open `fleet-release.json`. Its `sdk_versions` must match `requirements.txt`.
`configuration` keeps remote telemetry exporters disabled.
`policy_binding` allows only the read-only `purview_list_collections` tool;
`tool_contract` records its version, GET path, API version and response shape.
The validator checks the tool name/API version against source as well as the
expected example contract. It is not a general semantic analysis of Python or a
policy enforcement engine. The application does not consume the manifest.

The only eligible tenant label, `offline-example`, is synthetic and cannot
authorize a real tenant. The Key Vault URI containing `<vault-name>` is also a
placeholder. Lifecycle fields are requirements for your future deployment
controller, not evidence that a rollout, approval or rollback occurred.

### Step 2: Separate configuration from secrets

Use GitHub environment **Variables** for non-secret configuration such as
`PURVIEW_ENDPOINT`, tenant/client identifiers and reviewed feature flags. Inject
these as environment variables, as the live job already does. Do not put secret
values in variables, the manifest, command arguments, logs or telemetry.

**Never commit `.env` files containing secrets. Never package or distribute
secret `.env` files in ZIPs, containers, or deployment bundles.** This repository
ignores `.env`, `.env.*`, and `*.env`; the gate also rejects tracked versions,
even when empty. A non-secret `.env.example` with angle-bracket placeholders
would be permitted by the scanner but must be explicitly force-added through
the ignore rule, reviewed, and excluded from deployment artifacts. None is needed
or provided here. Do not force-add a real environment file.

For an agent that needs a secret:

1. Store it in Azure Key Vault, not Git or a packaged file.
2. Give the hosted agent a managed identity or federated workload identity.
3. Restrict its Key Vault secret-read permissions to the necessary scope; verify
   tenant boundaries, network access, rotation and revocation behavior.
4. Use the supported Azure Identity/workload-identity credential on that host
   to obtain a vault access token and retrieve the secret at runtime. Keep it
   in memory only as needed; never export a secret `.env` file.
5. Test denied access and sanitize diagnostics. Fail closed if required secrets
   cannot be retrieved.

GitHub's environment-bound OIDC identity belongs to the **pipeline**. Configure
the hosted agent's trust separately. Do not pass the pipeline's login session
or tokens to agents. The current demo needs no vault retrieval and continues to
use `AzureCliCredential` after CLI/OIDC sign-in for its Purview smoke test.

### Step 3: Build and validate one approved artifact

Stage new files so the local tracked-file scanner includes them, then run:

```bash
python validate_fleet.py
python -m unittest discover -s tests -v
python demo.py
mkdir -p dist
zip -j dist/agent365-purview.zip demo.py requirements.txt fleet-release.json
python validate_fleet.py --artifact dist/agent365-purview.zip
```

CI performs these checks before upload. Existing ZIP entries are not silently
trusted: extra, duplicate, changed and missing members fail validation. The
scanner detects common credential patterns without echoing values. It cannot
detect every possible secret or replace review and platform secret scanning.
Do not bypass a failure; inspect locally without printing values into CI logs.
If a real secret was committed, revoke/rotate it and follow your incident and
history-remediation process; deleting the file alone is insufficient.

For production, replace source-only packaging with your approved locked,
hash-verified runtime/container build and vulnerability scanning. Review SDK
upgrades, configuration schema changes, tool input/output compatibility, policy
versions and least privilege together. Add runtime contract and policy
enforcement tests, negative authorization tests, and configuration compatibility
tests for each supported agent version. Update the deliberately narrow example
validator and its tests through review, not by simply disabling failed checks.
Sign/attest the resulting artifact, record its digest and source commit, and
promote that exact digest without rebuilding between rings.

### Step 4: Enforce real tenant eligibility before every promotion

Replace the synthetic allowlist with an organization-owned eligibility service
or reviewed inventory. Verify each target tenant's onboarding/consent, required
licenses, supported SDK/API capabilities, allowed tool/policy versions, region
and data-boundary rules, workload identity, vault access, and Purview permissions.
Bind the decision to the target tenant, release digest and ring.

Deny unknown, ineligible or unverifiable tenants by default; recheck immediately
before deployment, including rollback. A manifest declaration or successful
Purview collections request is **not** proof of eligibility or compliance.
Do not grant the real live job access based on `offline-example`.

### Step 5: Promote through protected rings

Create separate GitHub environments for canary, pilot and broad rollout. Have
administrators configure required reviewers, branch restrictions and narrowly
scoped OIDC trust for each; environment names in YAML do not create approvals.
Restrict production promotion to reviewed releases from a protected branch.

Connect your existing deployment platform only after these protections and
tenant checks are in place. Deploy a small eligible canary cohort first, wait
for health evaluation, then require approval before pilot and broad cohorts.
Limit concurrent changes per tenant/ring and stop promotion on any failed gate.
The current `purview-demo` environment remains an optional connectivity check,
not a canary fleet deployment.

### Step 6: Monitor and halt on regression

Set explicit baselines, error/latency thresholds and observation windows with
your service owner before rollout. Collect agent health, error rate, latency,
policy denials and SDK traces tagged with release digest and ring using
privacy-reviewed tenant identifiers. Keep prompts, credentials, tool arguments
and response contents out of telemetry.

Check your real monitoring system after each ring. Fail closed on missing
signals or threshold breaches, pause further promotions, and notify the owner.
This demo exports console spans only; it neither queries production monitoring
nor implements automatic health gates.

### Step 7: Rehearse rollback to the last approved artifact

Maintain an approved digest history per tenant/ring. On regression, halt the
rollout and select the last known healthy, still-approved bundle: SDK runtime,
configuration, policy bindings and tool contracts together. Recheck tenant
eligibility and current security policy; a revoked or vulnerable older version
is not a valid rollback target. Check data/schema and external tool compatibility
before restoring, obtain emergency approval, then verify health again.
Do not rebuild old source or roll back vault secret rotation blindly. Rehearse
this process in non-production before a real release.

### Step 8: Retain audit evidence

Record source commit, artifact digest/signature, SDK/config/policy/contract
versions, validation results, eligibility decision and time, approver, target
ring, rollout time, health decision, and any rollback target/reason/result.
Use access-controlled, tamper-resistant storage and your required retention
policy; never include secret values or raw sensitive telemetry.

GitHub run IDs, test logs, artifact digests and protected environment approval
records provide starting evidence, not a complete compliance record. The demo
keeps the uploaded artifact for only seven days. Export required evidence and
retain approved rollback artifacts separately for your organization's required
period. Periodically test that audit records and rollback artifacts can be
retrieved.
