import json
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError

from azure.core.exceptions import ClientAuthenticationError

import compliance


class ComplianceTests(unittest.TestCase):
    def setUp(self):
        self.user_id = "11111111-1111-4111-8111-111111111111"
        self.app_id = "22222222-2222-4222-8222-222222222222"
        self.correlation_id = "33333333-3333-4333-8333-333333333333"
        self.credential = MagicMock()
        self.credential.get_token.return_value.token = "test-token"
        self.device = {"operatingSystemSpecifications": {
            "operatingSystemPlatform": "test-platform", "operatingSystemVersion": "test-version",
        }}
        self.client = compliance.PurviewComplianceClient(
            self.credential, self.user_id, self.app_id, self.device,
        )
        self.scope = {
            "activities": "uploadText,downloadText", "executionMode": "evaluateInline",
            "locations": [{"value": self.app_id}], "policyActions": [],
        }
        self.decision = {
            "protectionScopeState": "notModified", "policyActions": [], "processingErrors": [],
        }
        self.receipt = {"id": "test-receipt", "userId": self.user_id}

    def wire(self, *specifications):
        opener = MagicMock()
        responses = []
        for status, body, etag in specifications:
            response = MagicMock(status=status, headers={} if etag is None else {"ETag": etag})
            response.read.return_value = (
                body if isinstance(body, bytes)
                else b"" if body is None else json.dumps(body).encode()
            )
            response.__enter__.return_value = response
            responses.append(response)
        opener.open.side_effect = responses
        return patch("compliance.build_opener", return_value=opener), opener

    def evaluate(self):
        self.client.evaluate_text("public test content", "uploadText", self.correlation_id, 0)

    def test_documented_graph_contract_etag_metadata_and_token_scope(self):
        mocked, opener = self.wire(
            (200, {"value": [self.scope]}, 'W/"scope-1"'), (200, self.decision, None),
        )
        with mocked:
            self.evaluate()
        self.assertEqual(self.credential.get_token.call_count, 2)
        self.credential.get_token.assert_called_with("https://graph.microsoft.com/.default")
        compute, process = [call.args[0] for call in opener.open.call_args_list]
        base = f"https://graph.microsoft.com/v1.0/users/{self.user_id}/dataSecurityAndGovernance"
        self.assertEqual(compute.full_url, base + "/protectionScopes/compute")
        self.assertEqual(process.full_url, base + "/processContent")
        self.assertEqual(process.get_header("If-none-match"), 'W/"scope-1"')
        for call in opener.open.call_args_list:
            request = call.args[0]
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-token")
            self.assertEqual(request.get_header("Prefer"), "include-unknown-enum-members")
            self.assertEqual(call.kwargs["timeout"], 30)
        self.assertEqual(json.loads(compute.data)["locations"], [self.client.location])
        content = json.loads(process.data)["contentToProcess"]
        self.assertEqual(set(content), {
            "contentEntries", "activityMetadata", "deviceMetadata",
            "protectedAppMetadata", "integratedAppMetadata",
        })
        self.assertEqual(content["deviceMetadata"], self.device)
        self.assertEqual(content["activityMetadata"], {"activity": "uploadText"})
        entry = content["contentEntries"][0]
        self.assertEqual(entry["content"], {
            "@odata.type": "microsoft.graph.textContent", "data": "public test content",
        })
        self.assertEqual(entry["correlationId"], self.correlation_id)
        self.assertEqual(entry["sequenceNumber"], 0)
        self.assertFalse(entry["isTruncated"])

    def test_empty_scopes_submit_content_activity_with_sdk_entity_shape(self):
        mocked, opener = self.wire(
            (200, {"value": []}, None), (201, self.receipt, None),
            (200, {"value": []}, None), (201, self.receipt, None),
        )

        def operation(prompt):
            self.assertEqual(opener.open.call_count, 2)
            self.assertEqual(prompt, "test input")
            return "test output"

        with mocked:
            self.assertEqual(self.client.protect_interaction("test input", operation), "test output")
        requests = [call.args[0] for call in opener.open.call_args_list]
        entries = []
        for index in (1, 3):
            request = requests[index]
            self.assertTrue(request.full_url.endswith("/activities/contentActivities"))
            body = json.loads(request.data)
            self.assertEqual(set(body), {"contentMetadata"})
            entries.append(body["contentMetadata"]["contentEntries"][0])
        self.assertEqual(entries[0]["correlationId"], entries[1]["correlationId"])
        self.assertNotEqual(entries[0]["identifier"], entries[1]["identifier"])
        self.assertEqual([entry["sequenceNumber"] for entry in entries], [0, 1])

    def test_invalid_identity_and_device_fail_before_authentication(self):
        for value in ("", "<user-object-id>", "user@example.com", self.user_id + "/me",
                      "00000000-0000-0000-0000-000000000000", self.user_id + "\n"):
            for user, app in ((value, self.app_id), (self.user_id, value)):
                with self.subTest(user=user, app=app), self.assertRaises(ValueError):
                    compliance.PurviewComplianceClient(self.credential, user, app, self.device)
        for device in ({}, {"operatingSystemSpecifications": {"operatingSystemPlatform": "test"}}):
            with self.assertRaises(RuntimeError):
                compliance.PurviewComplianceClient(
                    self.credential, self.user_id, self.app_id, device,
                )
        self.credential.get_token.assert_not_called()

    def test_input_block_prevents_operation_and_output_block_prevents_release(self):
        blocked = {**self.decision, "policyActions": [
            {"action": "restrictAccess", "restrictionAction": "block"},
        ]}
        for block_input in (True, False):
            specifications = [(200, {"value": [self.scope]}, '"scope"'),
                              (200, blocked if block_input else self.decision, None)]
            if not block_input:
                specifications += [(200, {"value": [self.scope]}, '"scope"'),
                                   (200, blocked, None)]
            mocked, _ = self.wire(*specifications)
            operation = MagicMock(return_value="output")
            with self.subTest(block_input=block_input), mocked, \
                    self.assertRaises(compliance.PolicyBlocked):
                self.client.protect_interaction("input", operation)
            self.assertEqual(operation.call_count, 0 if block_input else 1)

    def test_restrict_access_audit_is_nonblocking_but_warn_and_unknown_fail_closed(self):
        compliance.enforce_actions([{"action": "restrictAccess", "restrictionAction": "audit"}])
        for actions in (None, {}, [None], [{}], [{"action": "unknownFutureValue"}],
                        [{"action": "restrictAccess", "restrictionAction": "warn"}],
                        [{"action": "restrictAccess", "restrictionAction": "future"}],
                        [{"action": "restrictAccess"}]):
            with self.subTest(actions=actions), self.assertRaises(RuntimeError):
                compliance.enforce_actions(actions)
        for actions in (
            [{"action": "restrictAccess", "restrictionAction": "audit"},
             {"action": "restrictAccess", "restrictionAction": "block"}],
            [{"action": "restrictAccess", "restrictionAction": "block"},
             {"action": "restrictAccess", "restrictionAction": "audit"}],
        ):
            with self.assertRaises(compliance.PolicyBlocked):
                compliance.enforce_actions(actions)

    def test_scope_block_is_enforced_before_processing_or_operation(self):
        scope = {**self.scope, "policyActions": [
            {"action": "restrictAccess", "restrictionAction": "block"},
        ]}
        mocked, opener = self.wire((200, {"value": [scope]}, '"scope"'))
        operation = MagicMock()
        with mocked, self.assertRaises(compliance.PolicyBlocked):
            self.client.protect_interaction("input", operation)
        self.assertEqual(opener.open.call_count, 1)
        operation.assert_not_called()

    def test_async_acceptance_is_allowed_only_for_offline_policies(self):
        for status in (202, 204):
            for modes in (["evaluateOffline"], ["evaluateInline"],
                          ["evaluateOffline", "evaluateInline"],
                          ["evaluateInline", "evaluateOffline"]):
                mocked, _ = self.wire(
                    (200, {"value": [{**self.scope, "executionMode": mode} for mode in modes]},
                     '"scope"'),
                    (status, None, None),
                )
                with self.subTest(status=status, modes=modes), mocked:
                    if "evaluateInline" in modes:
                        with self.assertRaises(RuntimeError):
                            self.evaluate()
                    else:
                        self.evaluate()

    def test_modified_policy_recomputes_etag_and_reuses_entry_identifier(self):
        mocked, opener = self.wire(
            (200, {"value": [self.scope]}, '"first"'),
            (200, {**self.decision, "protectionScopeState": "modified"}, None),
            (200, {"value": [self.scope]}, '"second"'), (200, self.decision, None),
        )
        with mocked:
            self.evaluate()
        first, second = [opener.open.call_args_list[index].args[0] for index in (1, 3)]
        self.assertEqual(first.get_header("If-none-match"), '"first"')
        self.assertEqual(second.get_header("If-none-match"), '"second"')
        self.assertEqual(first.data, second.data)

    def test_repeated_policy_change_fails_with_bounded_requests(self):
        specs = [(200, {"value": [self.scope]}, '"scope"'),
                 (200, {**self.decision, "protectionScopeState": "modified"}, None)] * 2
        mocked, opener = self.wire(*specs)
        with mocked, self.assertRaisesRegex(RuntimeError, "changed repeatedly"):
            self.evaluate()
        self.assertEqual(opener.open.call_count, 4)

    def test_missing_or_malformed_policy_evidence_fails_closed(self):
        scopes = [
            {}, {**self.scope, "executionMode": "unknownFutureValue"},
            {**self.scope, "executionMode": []}, {**self.scope, "policyActions": None},
            {**self.scope, "activities": "uploadText,unknownFutureValue"},
            {**self.scope, "locations": [{"value": "different-app"}]},
            {**self.scope, "locations": [{"value": self.app_id, "@odata.type": None}]},
        ]
        bodies = [{"value": [scope]} for scope in scopes]
        bodies += [{}, {"value": None}, {"value": [], "@odata.nextLink": "https://example.com"}]
        for body in bodies:
            mocked, opener = self.wire((200, body, '"scope"'))
            with self.subTest(body=body), mocked, self.assertRaises(RuntimeError):
                self.evaluate()
            self.assertEqual(opener.open.call_count, 1)
        for etag in (None, "", '"scope"\r\nInjected: header'):
            mocked, opener = self.wire((200, {"value": [self.scope]}, etag))
            with mocked, self.assertRaises(RuntimeError):
                self.evaluate()
            self.assertEqual(opener.open.call_count, 1)

    def test_incomplete_or_failed_inline_decisions_do_not_allow(self):
        bodies = [{key: value for key, value in self.decision.items() if key != omitted}
                  for omitted in self.decision]
        bodies += [{**self.decision, "processingErrors": [{"message": "private-marker"}]},
                   {**self.decision, "protectionScopeState": "unknown"},
                   {**self.decision, "protectionScopeState": []}]
        for body in bodies:
            mocked, _ = self.wire((200, {"value": [self.scope]}, '"scope"'), (200, body, None))
            with self.subTest(body=body), mocked, self.assertRaises(RuntimeError) as raised:
                self.evaluate()
            self.assertNotIn("private-marker", str(raised.exception))

    def test_activity_requires_created_status_and_target_user_receipt(self):
        for status, receipt in ((200, self.receipt), (202, None), (201, {}),
                                (201, {"id": "receipt", "userId": "another-user"}),
                                (201, {"id": "", "userId": self.user_id})):
            mocked, _ = self.wire((200, {"value": []}, None), (status, receipt, None))
            with self.subTest(status=status, receipt=receipt), mocked, \
                    self.assertRaises(RuntimeError):
                self.evaluate()

    def test_transport_errors_and_malformed_json_are_sanitized(self):
        for error in (
            HTTPError("https://graph.microsoft.com", 403, "private-marker", {}, None),
            HTTPError("https://graph.microsoft.com", 302, "private-marker", {}, None),
            URLError("private-marker"), TimeoutError("private-marker"),
        ):
            with patch("compliance.build_opener") as builder:
                builder.return_value.open.side_effect = error
                with self.assertRaises(RuntimeError) as raised:
                    self.evaluate()
                self.assertNotIn("private-marker", str(raised.exception))
        for body in (b"not json", b"\xff", b"[]", b"x" * (1024 * 1024 + 1)):
            mocked, _ = self.wire((200, body, None))
            with mocked, self.assertRaises(RuntimeError):
                self.evaluate()
        self.assertIsNone(compliance.NoRedirects().redirect_request(
            None, None, 302, "redirect", {}, "https://example.com",
        ))
        self.credential.get_token.side_effect = ClientAuthenticationError("private-marker")
        with self.assertRaisesRegex(RuntimeError, "Graph authentication failed") as raised:
            self.evaluate()
        self.assertNotIn("private-marker", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
