"""Trace a synthetic Purview Compliance Graph interaction; offline unless --live."""

import argparse
import logging
import os
import platform
import sys

from capture import CapturePolicy, LocalCapture
from compliance import PurviewComplianceClient, validate_configuration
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

OTLP_ENDPOINT_VARIABLES = (
    "OTEL_EXPORTER_OTLP_ENDPOINT",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
    "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
    "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT",
)


def configure_telemetry():
    """Keep observability console-only, including during live Compliance Graph checks."""
    # The distro auto-enables OTLP from endpoints, not ENABLE_OTLP_EXPORTER.
    if any(os.environ.get(name) for name in OTLP_ENDPOINT_VARIABLES):
        raise ValueError("Unset OTEL_EXPORTER_OTLP_* endpoints for this console-only demo.")
    # Identity's default warning includes raw CLI errors; our client reports sanitized failures.
    logging.getLogger("azure.identity").setLevel(logging.CRITICAL)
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


def run_check(live=False, user_id="", app_id="", capture=None):
    if live:
        validate_configuration(user_id, app_id)
    if capture is None:
        capture = LocalCapture()
    agent = AgentDetails(agent_id=AGENT_ID, agent_name=AGENT_NAME)
    request = Request()
    with InvokeAgentScope.start(request, InvokeAgentScopeDetails(), agent):
        with ExecuteToolScope.start(
            request, ToolCallDetails(tool_name="purview_compliance_check"), agent
        ):
            operation = lambda _: run_custom_operation(capture)
            if live:
                with AzureCliCredential() as credential:
                    client = PurviewComplianceClient(credential, user_id, app_id, {
                        "operatingSystemSpecifications": {
                            "operatingSystemPlatform": platform.system(),
                            "operatingSystemVersion": platform.release(),
                        },
                    })
                    result = client.protect_interaction(
                        "Check readiness for the Compliance Graph template.", operation,
                    )
            else:
                result = operation(None)
    mode = "LIVE" if live else "OFFLINE (synthetic interaction; no Microsoft Graph call)"
    print(f"{mode}: Compliance Graph demo completed.")
    return result


def run_custom_operation(capture):
    """Capture only fixed public readiness labels, not Graph inputs or response bodies."""
    prompt = {"intent": "check_readiness"}
    response = {"outcome": "succeeded"}
    capture.record(prompt=prompt, response=response)
    return response["outcome"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true",
                        help="Submit synthetic content to Compliance Graph using az login.")
    args = parser.parse_args()
    try:
        configure_telemetry()
    except (ValueError, RuntimeError):
        print("Microsoft OpenTelemetry configuration failed; "
              "unset OTEL_EXPORTER_OTLP_* endpoints and check local configuration.",
              file=sys.stderr)
        return 1
    try:
        capture = None
        capture = LocalCapture(CapturePolicy.from_environment())
        run_check(args.live, os.environ.get("PURVIEW_USER_ID", ""),
                  os.environ.get("PURVIEW_APP_ID", ""), capture)
        if capture.policy.enabled:
            print(f"Custom-agent capture: {len(capture.events)} minimized event(s); "
                  "local memory only, no content printed.")
    except (ValueError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1
    finally:
        if capture is not None:
            capture.clear()
        trace.get_tracer_provider().shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
