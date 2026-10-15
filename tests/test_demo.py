import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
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

    def test_live_request_uses_documented_path_scope_and_timeout(self):
        mocked, opener = self.response(b'{"value": [{"name": "test"}]}')
        with mocked:
            self.assertEqual(demo.collection_count(self.endpoint + "/", self.credential), 1)
        self.credential.get_token.assert_called_once_with(demo.PURVIEW_SCOPE)
        request = opener.open.call_args.args[0]
        self.assertEqual(
            request.full_url,
            self.endpoint + "/account/collections?api-version=2019-11-01-preview",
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

    def test_cli_emits_real_nested_sdk_spans(self):
        result = subprocess.run(
            [sys.executable, str(Path(demo.__file__))],
            capture_output=True, text=True, check=True,
        )
        output = result.stdout
        self.assertIn("OFFLINE", output)
        decoder = json.JSONDecoder()
        spans = []
        remaining = output[output.index("{"):]
        while remaining.strip():
            span, end = decoder.raw_decode(remaining.lstrip())
            spans.append(span)
            remaining = remaining.lstrip()[end:]
        self.assertEqual(len(spans), 2)
        tool, agent = spans
        self.assertEqual(tool["name"], "execute_tool purview_list_collections")
        self.assertEqual(agent["name"], "invoke_agent purview-connectivity-demo")
        self.assertEqual(tool["context"]["trace_id"], agent["context"]["trace_id"])
        self.assertEqual(tool["parent_id"], agent["context"]["span_id"])
        self.assertNotIn("test-token", output)


if __name__ == "__main__":
    unittest.main()
