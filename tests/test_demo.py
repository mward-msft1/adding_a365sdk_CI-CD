import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from importlib.metadata import version
from unittest.mock import patch
import demo


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.user_id = "11111111-1111-4111-8111-111111111111"
        self.app_id = "22222222-2222-4222-8222-222222222222"

    def test_distro_configuration_preserves_console_only_metadata_tracing(self):
        with patch.dict(os.environ, {}, clear=True), \
                patch("demo.use_microsoft_opentelemetry") as configure:
            demo.configure_telemetry()
            self.assertEqual(os.environ["ENABLE_A365_OBSERVABILITY_EXPORTER"], "false")
            self.assertEqual(os.environ["APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL"], "true")
            self.assertEqual(os.environ["APPLICATIONINSIGHTS_CONTROLPLANE_DISABLED"], "true")
        configure.assert_called_once()
        options = configure.call_args.kwargs
        resource = options.pop("resource")
        self.assertEqual(resource.attributes["service.name"], demo.SERVICE_NAME)
        self.assertEqual(resource.attributes["service.namespace"], demo.SERVICE_NAMESPACE)
        self.assertEqual(options, {
            "enable_a365": True,
            "a365_enable_observability_exporter": False,
            "a365_suppress_invoke_agent_input": True,
            "enable_azure_monitor": False,
            "enable_spectra": False,
            "enable_console": True,
            "enable_sensitive_data": False,
            "disable_logging": True,
            "disable_metrics": True,
        })

    def test_otlp_endpoints_are_rejected_before_initializing_any_exporter(self):
        for name in demo.OTLP_ENDPOINT_VARIABLES:
            with self.subTest(name=name), \
                    patch.dict(os.environ, {name: "https://private-marker.invalid"}, clear=True), \
                    patch("demo.use_microsoft_opentelemetry") as configure:
                with self.assertRaisesRegex(ValueError, "console-only") as raised:
                    demo.configure_telemetry()
                self.assertNotIn("private-marker", str(raised.exception))
                configure.assert_not_called()
            result = subprocess.run(
                [sys.executable, str(Path(demo.__file__))],
                env={**os.environ, name: "https://private-marker.invalid"},
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 1)
            self.assertIn("configuration failed", result.stderr)
            self.assertNotIn("private-marker", result.stdout + result.stderr)
            self.assertNotIn("check passed", result.stdout)

    def test_real_distro_offline_run_makes_no_network_attempts(self):
        script = """
import atexit
from unittest.mock import patch
with (
    patch("socket.socket.connect", side_effect=AssertionError("network attempt")) as connect,
    patch("socket.socket.connect_ex", side_effect=AssertionError("network attempt")) as connect_ex,
    patch("socket.getaddrinfo", side_effect=AssertionError("DNS attempt")) as resolve,
):
    import demo
    with patch("demo.AzureCliCredential") as credential:
        assert demo.main() == 0
        credential.assert_not_called()
    atexit._run_exitfuncs()
    connect.assert_not_called()
    connect_ex.assert_not_called()
    resolve.assert_not_called()
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=Path(demo.__file__).parent,
            env={**os.environ, "ENABLE_A365_OBSERVABILITY_EXPORTER": "true",
                 "APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL": "false",
                 "APPLICATIONINSIGHTS_CONTROLPLANE_DISABLED": "false"},
            capture_output=True, text=True, timeout=30, check=True,
        )
        self.assertIn("OFFLINE", result.stdout)
        self.assertEqual(result.stderr, "")

    def test_offline_mode_never_authenticates_or_calls_purview(self):
        with patch("demo.AzureCliCredential") as credential, \
                patch("demo.PurviewComplianceClient") as call, \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(demo.run_check(), "succeeded")
        credential.assert_not_called()
        call.assert_not_called()
        self.assertIn("OFFLINE (synthetic interaction; no Microsoft Graph call)", output.getvalue())

    def test_live_mode_requires_valid_user_and_application_ids(self):
        with patch("demo.AzureCliCredential") as credential, self.assertRaises(ValueError):
            demo.run_check(live=True)
        credential.assert_not_called()

    def test_custom_operation_capture_failure_does_not_change_result(self):
        capture = demo.LocalCapture(demo.CapturePolicy(enabled=True, mode="redacted"))
        with patch("capture.minimize_content", side_effect=RuntimeError("private-marker")):
            self.assertEqual(demo.run_custom_operation(capture), "succeeded")
        self.assertEqual(capture.events, [])

    def test_custom_capture_is_separate_from_purview_and_tool_payloads(self):
        capture = demo.LocalCapture(demo.CapturePolicy(enabled=True, mode="redacted"))
        with patch("demo.PurviewComplianceClient") as purview, \
                patch("demo.AzureCliCredential") as credential:
            self.assertEqual(demo.run_custom_operation(capture), "succeeded")
        purview.assert_not_called()
        credential.assert_not_called()
        self.assertEqual(capture.events[0]["prompt"], {"intent": "check_readiness"})
        self.assertEqual(capture.events[0]["response"], {"outcome": "succeeded"})

    def test_cli_opt_in_captures_locally_without_printing_content(self):
        for mode in ("metadata-only", "redacted"):
            result = subprocess.run(
                [sys.executable, str(Path(demo.__file__))],
                env={**os.environ, "AGENT_CAPTURE_ENABLED": "true",
                     "AGENT_CAPTURE_MODE": mode, "AGENT_CAPTURE_SAMPLE_RATE": "1"},
                capture_output=True, text=True, check=True,
            )
            self.assertIn("Custom-agent capture: 1 minimized event(s)", result.stdout)
            self.assertIn("OFFLINE", result.stdout)
            self.assertNotIn("check_readiness", result.stdout + result.stderr)
            self.assertNotIn('"prompt"', result.stdout + result.stderr)
            self.assertNotIn('"response"', result.stdout + result.stderr)

    def test_cli_default_has_no_capture_content(self):
        env = {key: value for key, value in os.environ.items()
               if not key.startswith("AGENT_CAPTURE_")}
        result = subprocess.run(
            [sys.executable, str(Path(demo.__file__))], env=env,
            capture_output=True, text=True, check=True,
        )
        self.assertNotIn("Custom-agent capture:", result.stdout)
        self.assertNotIn("check_readiness", result.stdout + result.stderr)
        self.assertNotIn('"prompt"', result.stdout + result.stderr)
        self.assertNotIn('"response"', result.stdout + result.stderr)

    def test_live_mode_uses_cli_credential_and_real_client(self):
        with patch("demo.AzureCliCredential") as credential, \
                patch("demo.PurviewComplianceClient") as client, \
                redirect_stdout(io.StringIO()) as output:
            client.return_value.protect_interaction.side_effect = lambda text, op: op(text)
            self.assertEqual(demo.run_check(True, self.user_id, self.app_id), "succeeded")
        self.assertEqual(client.call_args.args[:3], (
            credential.return_value.__enter__.return_value, self.user_id, self.app_id,
        ))
        self.assertTrue(client.call_args.args[3]["operatingSystemSpecifications"]
                        ["operatingSystemPlatform"])
        client.return_value.protect_interaction.assert_called_once()
        self.assertIn("LIVE:", output.getvalue())

    def test_cli_missing_live_user_fails_without_authenticating(self):
        result = subprocess.run(
            [sys.executable, str(Path(demo.__file__)), "--live"],
            env={**os.environ, "PURVIEW_USER_ID": ""},
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("PURVIEW_USER_ID must be", result.stderr)
        self.assertNotIn("authentication failed", result.stderr)
        self.assertNotIn("demo completed", result.stdout)

    def test_real_cli_credential_failure_does_not_log_raw_sdk_error(self):
        script = """
import sys
from unittest.mock import patch
from azure.core.exceptions import ClientAuthenticationError
import demo
sys.argv = ["demo.py", "--live"]
with patch("azure.identity._credentials.azure_cli.shutil.which", return_value="/test/az"), \
     patch("azure.identity._credentials.azure_cli._run_command",
           side_effect=ClientAuthenticationError("private-marker-cli-error")):
    sys.exit(demo.main())
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True,
            cwd=Path(demo.__file__).parent,
            env={**os.environ, "PURVIEW_USER_ID": self.user_id, "PURVIEW_APP_ID": self.app_id},
            timeout=30,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("Graph authentication failed", result.stderr)
        self.assertNotIn("private-marker", result.stdout + result.stderr)
        self.assertNotIn("demo completed", result.stdout)

    def test_live_graph_requests_do_not_export_user_content_or_request_metadata(self):
        script = """
import json
from unittest.mock import MagicMock, patch
from opentelemetry import trace
with patch("socket.socket.connect", side_effect=AssertionError("network attempt")):
    import demo
    import compliance
    demo.configure_telemetry()
    credential = MagicMock()
    credential.get_token.return_value.token = "private-marker-token"
    responses = []
    for payload in (
        {"value": []}, {"id": "receipt-1", "userId": "11111111-1111-4111-8111-111111111111"},
        {"value": []}, {"id": "receipt-2", "userId": "11111111-1111-4111-8111-111111111111"},
    ):
        response = MagicMock(status=200 if "value" in payload else 201, headers={})
        response.read.return_value = json.dumps(payload).encode()
        response.__enter__.return_value = response
        responses.append(response)
    with patch("compliance.build_opener") as builder:
        builder.return_value.open.side_effect = responses
        client = compliance.PurviewComplianceClient(
            credential, "11111111-1111-4111-8111-111111111111",
            "22222222-2222-4222-8222-222222222222",
            {"operatingSystemSpecifications": {
                "operatingSystemPlatform": "test", "operatingSystemVersion": "test"}},
        )
        with trace.get_tracer(__name__).start_as_current_span("controlled-interaction"):
            assert client.protect_interaction("private-marker-input", lambda _: "private-marker-output")
        assert builder.return_value.open.call_count == 4
    trace.get_tracer_provider().shutdown()
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True,
            cwd=Path(demo.__file__).parent, check=True, timeout=30,
        )
        self.assertNotIn("private-marker", result.stdout + result.stderr)
        self.assertNotIn(self.user_id, result.stdout + result.stderr)
        self.assertNotIn("graph.microsoft.com", result.stdout + result.stderr)
        self.assertEqual(result.stderr, "")

    def test_cli_emits_real_nested_distro_spans(self):
        result = subprocess.run(
            [sys.executable, str(Path(demo.__file__))],
            capture_output=True, text=True, check=True,
        )
        output = result.stdout
        self.assertIn("OFFLINE", output)
        decoder = json.JSONDecoder()
        spans = []
        # ConsoleSpanExporter is synchronous; status may follow the spans.
        status = ("OFFLINE (synthetic interaction; no Microsoft Graph call): "
                  "Compliance Graph demo completed.\n")
        self.assertEqual(output.count(status), 1)
        remaining = output.replace(status, "").strip()
        while remaining.strip():
            span, end = decoder.raw_decode(remaining.lstrip())
            spans.append(span)
            remaining = remaining.lstrip()[end:]
        self.assertEqual(len(spans), 2)
        tool, agent = spans
        self.assertEqual(tool["name"], "execute_tool purview_compliance_check")
        self.assertEqual(agent["name"], f"invoke_agent {demo.AGENT_NAME}")
        self.assertEqual(tool["context"]["trace_id"], agent["context"]["trace_id"])
        self.assertEqual(tool["parent_id"], agent["context"]["span_id"])
        self.assertIsNone(agent["parent_id"])
        for span in spans:
            self.assertEqual(span["attributes"]["telemetry.sdk.name"],
                             "microsoft-opentelemetry")
            self.assertEqual(span["attributes"]["telemetry.sdk.version"],
                             version("microsoft-opentelemetry"))
            self.assertEqual(span["resource"]["attributes"]["service.name"],
                             demo.SERVICE_NAME)
            self.assertEqual(span["resource"]["attributes"]["service.namespace"],
                             demo.SERVICE_NAMESPACE)
            self.assertEqual(span["attributes"]["gen_ai.agent.id"], demo.AGENT_ID)
            self.assertEqual(span["attributes"]["gen_ai.agent.name"], demo.AGENT_NAME)
            self.assertFalse(span["events"])
            self.assertNotIn("gen_ai.input.messages", span["attributes"])
            self.assertNotIn("gen_ai.output.messages", span["attributes"])
        self.assertNotIn("test-token", output)


if __name__ == "__main__":
    unittest.main()
