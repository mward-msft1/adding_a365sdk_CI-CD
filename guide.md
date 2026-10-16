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
7. Packages `demo.py` and `requirements.txt` into `dist/agent365-purview.zip`.
8. Uploads the ZIP as the `agent365-purview` artifact for seven days.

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
- Use OIDC instead of long-lived Azure client secrets where possible.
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
