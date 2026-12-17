"""Trace a read-only Purview check with Microsoft OpenTelemetry Distro."""

import argparse
import json
import os
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request as HttpRequest, build_opener

from capture import CapturePolicy, LocalCapture
from azure.core.exceptions import AzureError
from azure.identity import AzureCliCredential
from microsoft.opentelemetry import use_microsoft_opentelemetry
from microsoft.opentelemetry.a365.core import (
    AgentDetails,
    ExecuteToolScope,
    InvokeAgentScopeDetails,
    InvokeAgentScope,
    Request,
    ToolCallDetails,
)
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource

# Replace these non-secret telemetry labels with your own values, not credentials.
SERVICE_NAME = "<service-name>"
SERVICE_NAMESPACE = "<service-namespace>"
AGENT_ID = "<agent-id>"
AGENT_NAME = "<agent-name>"

PURVIEW_SCOPE = "https://purview.azure.net/.default"
API_VERSION = "2019-11-01-preview"
OTLP_ENDPOINT_VARIABLES = (
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
    "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT",
)


def configure_telemetry():
    """Keep both offline CI and live Purview checks console-only."""
    # The distro auto-enables OTLP from endpoints, not ENABLE_OTLP_EXPORTER.
    if any(os.environ.get(name) for name in OTLP_ENDPOINT_VARIABLES):
        raise ValueError("Unset OTEL_EXPORTER_OTLP_* endpoints for this console-only demo.")
    # In 1.6.1, the environment can enable A365 even with a False kwarg.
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
            "service.name": SERVICE_NAME,
            "service.namespace": SERVICE_NAMESPACE,
        }),
    )


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_endpoint(endpoint):
    """Allow only account roots in the public Azure Purview cloud."""
    if not re.fullmatch(
        r"https://[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])?\.purview\.azure\.com/?",
        endpoint,
    ):
        raise ValueError(
            "PURVIEW_ENDPOINT must be https://<purview-account-name>.purview.azure.com"
        )
    return endpoint.rstrip("/")


def collection_count(endpoint, credential):
    """Read one page only; never log the response or bearer token."""
    endpoint = validate_endpoint(endpoint)
    try:
        token = credential.get_token(PURVIEW_SCOPE).token
    except AzureError:
        raise RuntimeError("Azure authentication failed; check the CLI login.") from None
    request = HttpRequest(
        f"{endpoint}/account/collections?api-version={API_VERSION}",
        headers={"Authorization": "Bearer " + token, "Accept": "application/json"},
    )
    try:
        with build_opener(NoRedirects()).open(request, timeout=30) as response:
            body = json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"Purview request failed (HTTP {error.code}).") from None
    except (URLError, TimeoutError, OSError):
        raise RuntimeError("Purview connection failed; check network access.") from None
    except (ValueError, UnicodeError):
        raise RuntimeError("Purview returned invalid JSON.") from None
    if not isinstance(body, dict) or not isinstance(body.get("value"), list):
        raise RuntimeError("Purview returned an unexpected collections response.")
    return len(body["value"])


def run_check(live=False, endpoint=""):
    agent = AgentDetails(agent_id=AGENT_ID, agent_name=AGENT_NAME)
    request = Request()
    with InvokeAgentScope.start(request, InvokeAgentScopeDetails(), agent):
        with ExecuteToolScope.start(
            request, ToolCallDetails(tool_name="purview_list_collections"), agent
        ):
            if live:
                validate_endpoint(endpoint)
                with AzureCliCredential() as credential:
                    count = collection_count(endpoint, credential)
            else:
                count = 1
    mode = "LIVE" if live else "OFFLINE (synthetic response; no Azure call)"
    print(f"{mode}: Purview connectivity check passed; first-page collections={count}.")
    return count


def run_custom_operation(capture):
    """Public, structured demo operation; never pass Purview/tool data to capture."""
    prompt = {"intent": "check_readiness"}
    response = {"outcome": "succeeded"}
    capture.record(prompt=prompt, response=response)
    return response["outcome"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Call Azure using az login.")
    args = parser.parse_args()
    try:
        configure_telemetry()
    except (ValueError, RuntimeError):
        print("Microsoft OpenTelemetry configuration failed; "
              "unset OTEL_EXPORTER_OTLP_* endpoints and check local configuration.",
              file=sys.stderr)
        return 1
    try:
        capture = LocalCapture(CapturePolicy.from_environment())
        run_custom_operation(capture)
        if capture.policy.enabled:
            print(f"Custom-agent capture: {len(capture.events)} minimized event(s); "
                  "local memory only, no content printed.")
        capture.clear()
        run_check(args.live, os.environ.get("PURVIEW_ENDPOINT", ""))
    except (ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        trace.get_tracer_provider().shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
