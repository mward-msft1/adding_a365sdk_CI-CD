import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from importlib.metadata import version
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

import demo
from azure.core.exceptions import ClientAuthenticationError


class DemoTests(unittest.TestCase):
    def setUp(self):
        self.endpoint = "https://demo-account.purview.azure.com"
        self.credential = MagicMock()
        self.credential.get_token.return_value.token = "test-token"

    def response(self, payload):
        opener = MagicMock()
        opener.open.return_value.__enter__.return_value = io.BytesIO(payload)
        return patch("demo.build_opener", return_value=opener), opener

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

    def test_live_request_uses_documented_path_scope_and_timeout(self):
        mocked, opener = self.response(b'{"value": [{"name": "test"}]}')
        with mocked:
            self.assertEqual(demo.collection_count(self.endpoint + "/", self.credential), 1)
        self.credential.get_token.assert_called_once_with(demo.PURVIEW_SCOPE)
        request = opener.open.call_args.args[0]
        self.assertEqual(
            request.full_url,
            self.endpoint + "/account/collections?api-version=2023-10-01-preview",
        )
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.get_header("Authorization"), "Bearer " + "test-token")
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 30)

    def test_empty_page_is_valid_and_pagination_is_not_followed(self):
        mocked, opener = self.response(b'{"value": [], "nextLink": "https://example.com"}')
        with mocked:
            self.assertEqual(demo.collection_count(self.endpoint, self.credential), 0)
        opener.open.assert_called_once()

    def test_invalid_endpoints_fail_before_token_acquisition(self):
        for endpoint in (
            "", "http://demo.purview.azure.com", "https://example.com",
            self.endpoint + ".example.com", self.endpoint + "/account",
            "https://user@demo.purview.azure.com", self.endpoint + ":443",
            self.endpoint + "?query=1", self.endpoint + "#fragment",
            self.endpoint + "\n",
        ):
            with self.subTest(endpoint=endpoint), self.assertRaises(ValueError):
                demo.collection_count(endpoint, self.credential)
        self.credential.get_token.assert_not_called()

    def test_redirects_are_not_followed(self):
        self.assertIsNone(demo.NoRedirects().redirect_request(
            None, None, 302, "redirect", {}, "https://example.com"
        ))

    def test_http_and_network_failures_are_sanitized(self):
        for error in (
            HTTPError(self.endpoint, 403, "sensitive response", {}, None),
            HTTPError(self.endpoint, 302, "sensitive redirect", {}, None),
            URLError("sensitive connection details"),
            TimeoutError("sensitive timeout"),
        ):
            with self.subTest(error=error), patch("demo.build_opener") as builder:
                builder.return_value.open.side_effect = error
                with self.assertRaises(RuntimeError) as raised:
                    demo.collection_count(self.endpoint, self.credential)
                self.assertNotIn("sensitive", str(raised.exception))

    def test_authentication_failure_is_sanitized(self):
        self.credential.get_token.side_effect = ClientAuthenticationError("sensitive token")
        with self.assertRaisesRegex(RuntimeError, "Azure authentication failed"):
            demo.collection_count(self.endpoint, self.credential)

    def test_malformed_responses_fail(self):
        for payload in (b"not json", b"\xff", b"[]", b"{}", b'{"value": null}'):
            mocked, _ = self.response(payload)
            with self.subTest(payload=payload), mocked, self.assertRaises(RuntimeError):
                demo.collection_count(self.endpoint, self.credential)

    def test_offline_mode_never_authenticates_or_calls_purview(self):
        with patch("demo.AzureCliCredential") as credential, \
                patch("demo.collection_count") as call, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(demo.run_check(), 1)
        credential.assert_not_called()
        call.assert_not_called()
        self.assertIn("OFFLINE (synthetic response; no Azure call)", output.getvalue())

    def test_live_mode_requires_a_valid_endpoint(self):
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
        with patch("demo.collection_count") as purview, \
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
                patch("demo.collection_count", return_value=2) as call, \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(demo.run_check(live=True, endpoint=self.endpoint), 2)
        call.assert_called_once_with(
            self.endpoint, credential.return_value.__enter__.return_value
        )
        self.assertIn("LIVE:", output.getvalue())

    def test_cli_missing_live_endpoint_fails_without_authenticating(self):
        result = subprocess.run(
            [sys.executable, str(Path(demo.__file__)), "--live"],
            env={**os.environ, "PURVIEW_ENDPOINT": ""},
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("PURVIEW_ENDPOINT must be", result.stderr)
        self.assertNotIn("Azure authentication failed", result.stderr)
        self.assertNotIn("check passed", result.stdout)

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
        status = ("OFFLINE (synthetic response; no Azure call): Purview connectivity "
                  "check passed; first-page collections=1.\n")
        self.assertEqual(output.count(status), 1)
        remaining = output.replace(status, "").strip()
        while remaining.strip():
            span, end = decoder.raw_decode(remaining.lstrip())
            spans.append(span)
            remaining = remaining.lstrip()[end:]
        self.assertEqual(len(spans), 2)
        tool, agent = spans
        self.assertEqual(tool["name"], "execute_tool purview_list_collections")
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
