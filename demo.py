"""Trace a read-only Purview connectivity check with the Agent 365 SDK."""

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
from microsoft_agents_a365.observability.core import config
from microsoft_agents_a365.observability.core.agent_details import AgentDetails
from microsoft_agents_a365.observability.core.execute_tool_scope import ExecuteToolScope
from microsoft_agents_a365.observability.core.invoke_agent_details import InvokeAgentScopeDetails
from microsoft_agents_a365.observability.core.invoke_agent_scope import InvokeAgentScope
from microsoft_agents_a365.observability.core.request import Request
from microsoft_agents_a365.observability.core.tool_call_details import ToolCallDetails

PURVIEW_SCOPE = "https://purview.azure.net/.default"
API_VERSION = "2019-11-01-preview"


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
            "PURVIEW_ENDPOINT must be https://<account>.purview.azure.com"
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
    agent = AgentDetails(agent_id="ci-demo", agent_name="purview-connectivity-demo")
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
    # This demonstration deliberately exports only metadata to the console.
    os.environ["ENABLE_OBSERVABILITY"] = "true"
    os.environ["ENABLE_A365_OBSERVABILITY"] = "true"
    os.environ["ENABLE_A365_OBSERVABILITY_EXPORTER"] = "false"
    os.environ["ENABLE_OTLP_EXPORTER"] = "false"
    if not config.configure(
        service_name="purview-ci-demo",
        service_namespace="agent365-cicd",
        suppress_invoke_agent_input=True,
    ):
        print("Agent 365 telemetry configuration failed.", file=sys.stderr)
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
        config.get_tracer_provider().shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
