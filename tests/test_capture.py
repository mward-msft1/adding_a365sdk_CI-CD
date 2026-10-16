import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from capture import CapturePolicy, LocalCapture


class CaptureTests(unittest.TestCase):
    def test_disabled_by_default_and_no_content_access(self):
        class Unreadable(dict):
            def get(self, *args):
                raise AssertionError("Content must not be inspected")

        for env in ({}, {"AGENT_CAPTURE_ENABLED": "false"}):
            capture = LocalCapture(CapturePolicy.from_environment(env))
            self.assertFalse(capture.record(prompt=Unreadable(), response=Unreadable()))
            self.assertEqual(capture.events, [])

    def test_metadata_only_never_reads_or_retains_content(self):
        capture = LocalCapture(CapturePolicy(enabled=True))
        with patch("capture.minimize_content", side_effect=AssertionError):
            self.assertTrue(capture.record(prompt=object(), response=object()))
        self.assertEqual(capture.events, [
            {"operation": "custom-agent", "mode": "metadata-only"},
        ])

    def test_unvalidated_policy_objects_are_rejected(self):
        with self.assertRaises(ValueError):
            LocalCapture(policy=object())

    def test_opt_in_redacted_capture_keeps_only_public_vocabulary(self):
        capture = LocalCapture(CapturePolicy.from_environment({
            "AGENT_CAPTURE_ENABLED": "true", "AGENT_CAPTURE_MODE": "redacted",
            "AGENT_CAPTURE_SAMPLE_RATE": "1",
        }))
        capture.record(
            prompt={"intent": "check_readiness", "email": "private-marker",
                    "authorization": "private-marker", "tool_arguments": object()},
            response={"outcome": "succeeded", "purview_body": object()},
        )
        self.assertEqual(capture.events[0]["prompt"], {"intent": "check_readiness"})
        self.assertEqual(capture.events[0]["response"], {"outcome": "succeeded"})
        self.assertNotIn("private-marker", repr(capture.events))

    def test_credentials_personal_data_raw_payloads_and_unknown_fields_are_removed(self):
        # Deliberately non-sensitive markers, not sample credentials or personal data.
        for field in ("password", "client_secret", "access_token", "authorization",
                      "email", "name", "tool_arguments", "purview_body", "unknown"):
            capture = LocalCapture(CapturePolicy(enabled=True, mode="redacted"))
            capture.record(
                prompt={"intent": "private-marker", field: "private-marker"},
                response={"outcome": "private-marker", field: "private-marker"},
            )
            self.assertEqual(capture.events[0]["prompt"], {"intent": "[REDACTED]"})
            self.assertEqual(capture.events[0]["response"], {"outcome": "[REDACTED]"})
            self.assertNotIn("private-marker", repr(capture.events))
        for payload in ("private-marker", b"private-marker",
                        {"value": [{"name": "private-marker"}]}, object()):
            capture = LocalCapture(CapturePolicy(enabled=True, mode="redacted"))
            capture.record(prompt=payload, response=payload)
            self.assertNotIn("private-marker", repr(capture.events))

    def test_invalid_configuration_fails_closed(self):
        for key, value in (
            ("AGENT_CAPTURE_ENABLED", "yes"), ("AGENT_CAPTURE_MODE", "raw"),
            ("AGENT_CAPTURE_SAMPLE_RATE", "-1"), ("AGENT_CAPTURE_SAMPLE_RATE", "2"),
            ("AGENT_CAPTURE_SAMPLE_RATE", "nan"), ("AGENT_CAPTURE_SAMPLE_RATE", "inf"),
            ("AGENT_CAPTURE_SAMPLE_RATE", "not-a-number"),
        ):
            env = {"AGENT_CAPTURE_ENABLED": "true", key: value}
            with self.subTest(key=key, value=value):
                self.assertFalse(CapturePolicy.from_environment(env).enabled)
        for kwargs in (
            {"enabled": "true"}, {"mode": "raw"}, {"sample_rate": True},
            {"sample_rate": float("nan")}, {"allowed_destinations": ("remote",)},
            {"retention_classification": "forever"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                CapturePolicy(**kwargs)

    def test_sampling_and_disabled_path_do_not_read_content(self):
        for policy, draw, expected in (
            (CapturePolicy(), 0, False),
            (CapturePolicy(enabled=True, sample_rate=0), 0, False),
            (CapturePolicy(enabled=True, sample_rate=0.5), 0.6, False),
            (CapturePolicy(enabled=True, sample_rate=0.5), 0.4, True),
        ):
            with patch("capture.random.random", return_value=draw):
                self.assertEqual(LocalCapture(policy).record(), expected)

    def test_capture_failure_is_silent_and_drops_event(self):
        capture = LocalCapture(CapturePolicy(enabled=True, mode="redacted"))
        with patch("capture.minimize_content", side_effect=RuntimeError("private-marker")), \
                redirect_stdout(io.StringIO()) as out, \
                redirect_stderr(io.StringIO()) as err:
            self.assertFalse(capture.record())
        self.assertEqual(capture.events, [])
        self.assertEqual(out.getvalue() + err.getvalue(), "")

    def test_memory_is_bounded_clearable_and_not_mutable_through_snapshot(self):
        capture = LocalCapture(CapturePolicy(enabled=True, mode="redacted"))
        for _ in range(100):
            self.assertTrue(capture.record())
        self.assertFalse(capture.record())
        snapshot = capture.events
        snapshot[0]["prompt"]["intent"] = "private-marker"
        self.assertNotIn("private-marker", repr(capture.events))
        capture.clear()
        self.assertEqual(capture.events, [])
