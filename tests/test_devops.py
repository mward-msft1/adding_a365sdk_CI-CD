import copy
from contextlib import redirect_stderr
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch
import zipfile

import devops
import devops_adapter

ROOT = Path(devops.__file__).parent
COMMIT = "a" * 40
TRACE = "b" * 32
SPAN = "c" * 16
POLICY_ENV = {
    "RELEASE_MAX_ERROR_RATE": "0.01", "RELEASE_MAX_P95_LATENCY_MS": "500",
    "RELEASE_MIN_REQUESTS": "100", "RELEASE_MIN_OBSERVATION_SECONDS": "60",
}


class DevOpsTests(unittest.TestCase):
    def setUp(self):
        challenge = patch("devops.secrets.token_hex", return_value=TRACE)
        challenge.start()
        self.addCleanup(challenge.stop)
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.bundle = self.root / "bundle"
        self.bundle.mkdir()
        with zipfile.ZipFile(self.bundle / devops.ARTIFACT_NAME, "w") as archive:
            for name in sorted(devops.PACKAGE_FILES):
                archive.writestr(name, (ROOT / name).read_bytes())
        devops.package_metadata(self.bundle / devops.ARTIFACT_NAME, COMMIT, "100")
        self.metadata = devops.load_bundle(self.bundle)
        self.release = {**self.metadata, "environment": "staging", "operation": "release",
                        "validation_trace_id": TRACE}
        self.policy = devops.HealthPolicy(0.01, 500, 100, 60)
        self.receipt = {
            "partialSuccess": {"rejectedSpans": 0, "errorMessage": ""},
            "results": [{"spanId": SPAN, "sinks": {"sentinel": {"status": "sent"}}}],
        }
        self.live = {
            "application_api_ok": True, "purview_api_ok": True,
            "purview_policy_enforced": True, "purview_activity_accepted": True,
            "trace_id": TRACE, "span_id": SPAN,
            "visible_trace_id": TRACE, "visible_span_id": SPAN,
            "artifact_sha256": self.metadata["artifact_sha256"], "environment": "staging",
            "ingestion_span_id": SPAN, "ingestion_response": self.receipt,
        }
        self.health = {
            "artifact_sha256": self.metadata["artifact_sha256"], "environment": "staging",
            "requests": 100, "errors": 1, "p95_latency_ms": 500,
            "observation_seconds": 60, "policy_violations": 0,
        }
        self.adapter = Mock(spec=devops_adapter)
        self.adapter.check_eligibility.return_value = {"eligible": True, "reference": "eligibility-1"}
        deployed = {"deployment_id": "deployment-1",
                    "artifact_sha256": self.metadata["artifact_sha256"]}
        self.adapter.deploy.return_value = deployed
        self.adapter.rollback.return_value = deployed
        self.adapter.validate.return_value = self.live
        self.adapter.monitor.return_value = self.health
        self.adapter.authorize_rollback.return_value = {
            "previously_approved": True, "compatible": True,
            "revoked": False, "reference": "approval-1",
        }
        self.evidence = self.root / "evidence.json"

    def stage(self, **kwargs):
        return devops.run_stage(self.bundle, kwargs.get("environment", "staging"),
                                kwargs.get("operation", "release"),
                                kwargs.get("policy", self.policy),
                                kwargs.get("adapter", self.adapter), self.evidence)

    def api_responses(self):
        raw = io.BytesIO()
        with zipfile.ZipFile(raw, "w") as archive:
            for name in (devops.ARTIFACT_NAME, devops.METADATA_NAME):
                archive.writestr(name, (self.bundle / name).read_bytes())
        raw = raw.getvalue()
        run = {
            "id": 100, "status": "completed", "conclusion": "success", "event": "push",
            "path": ".github/workflows/ci-cd.yml", "head_branch": "main",
            "head_repository": {"full_name": "example/repo"}, "head_sha": COMMIT,
        }
        artifact = {"id": 200, "name": "agent365-purview", "expired": False,
                    "digest": "sha256:" + hashlib.sha256(raw).hexdigest()}
        return run, {"total_count": 1, "artifacts": [artifact]}, raw

    def prepare(self, run, listing, raw, operation="release", workflow_sha=COMMIT):
        with patch("devops.verify_environment"), \
                patch("devops.gh_api", side_effect=[json.dumps(run).encode(),
                                               json.dumps(listing).encode(), raw]):
            return devops.prepare_release("example/repo", "100", "main", workflow_sha,
                                          operation, self.root / "prepared")

    def test_prepare_verifies_ci_and_both_archive_and_payload_digests(self):
        self.assertEqual(self.prepare(*self.api_responses()), self.metadata)
        self.assertEqual(devops.load_bundle(self.root / "prepared"), self.metadata)

    def test_environment_requires_reviewers_no_self_review_and_exact_default_branch(self):
        settings = {
            "protection_rules": [{"type": "required_reviewers", "reviewers": [{"id": 1}],
                                  "prevent_self_review": True}],
            "deployment_branch_policy": {
                "protected_branches": False, "custom_branch_policies": True,
            },
        }
        branches = {"total_count": 1, "branch_policies": [{"name": "main", "type": "branch"}]}

        def verify(config, policies):
            with patch("devops.gh_api", side_effect=[json.dumps(config).encode(),
                                                    json.dumps(policies).encode()]):
                devops.verify_environment("example/repo", "production", "main")

        verify(settings, branches)
        for field, value in (("reviewers", []), ("prevent_self_review", False)):
            config = copy.deepcopy(settings)
            config["protection_rules"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify(config, branches)
        for config in ({**settings, "protection_rules": []},
                       {**settings, "deployment_branch_policy": None}):
            with self.assertRaises(ValueError):
                verify(config, branches)
        for branch in ({"name": "*", "type": "branch"}, {"name": "main", "type": "tag"}):
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                verify(settings, {**branches, "branch_policies": [branch]})

    def test_missing_environment_protection_stops_before_artifact_promotion(self):
        run, _, _ = self.api_responses()
        with patch("devops.gh_api", return_value=json.dumps(run).encode()) as api, \
                patch("devops.verify_environment", side_effect=ValueError("not protected")), \
                self.assertRaises(ValueError):
            devops.prepare_release("example/repo", "100", "main", COMMIT, "release",
                                   self.root / "prepared")
        self.assertEqual(api.call_count, 1)
        self.assertFalse((self.root / "prepared").exists())

    def test_prepare_rejects_untrusted_ci_provenance(self):
        for key, value in (
            ("id", 101), ("status", "in_progress"), ("conclusion", "failure"),
            ("event", "pull_request"), ("head_branch", "feature"),
            ("path", ".github/workflows/unreviewed.yml"), ("head_sha", "d" * 40),
            ("head_repository", {"full_name": "untrusted/fork"}),
        ):
            run, listing, raw = self.api_responses()
            run[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.prepare(run, listing, raw)

    def test_prepare_rejects_expired_ambiguous_and_corrupt_archives(self):
        for mutation in ("expired", "duplicate", "digest", "bytes"):
            run, listing, raw = self.api_responses()
            if mutation == "expired":
                listing["artifacts"][0]["expired"] = True
            elif mutation == "duplicate":
                listing["artifacts"] *= 2
                listing["total_count"] = 2
            elif mutation == "digest":
                listing["artifacts"][0]["digest"] = "sha256:" + "0" * 64
            else:
                raw += b"changed"
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self.prepare(run, listing, raw)

    def test_rollback_allows_older_ci_but_still_checks_authorization(self):
        self.assertEqual(self.prepare(*self.api_responses(), operation="rollback",
                                      workflow_sha="d" * 40), self.metadata)
        self.live["environment"] = self.health["environment"] = "production"
        report = self.stage(environment="production", operation="rollback")
        self.assertEqual(report["status"], "passed")
        self.adapter.deploy.assert_not_called()
        self.adapter.rollback.assert_called_once()
        self.assertEqual([call[0] for call in self.adapter.mock_calls],
                         ["authenticate", "check_eligibility", "authorize_rollback",
                          "rollback", "validate", "monitor"])

    def test_stage_runs_ordered_gates_and_persists_only_minimized_evidence(self):
        report = self.stage()
        self.assertEqual(report["status"], "passed")
        self.assertEqual(report["artifact_sha256"], self.metadata["artifact_sha256"])
        self.assertEqual(report["validation"]["trace_id"], TRACE)
        self.assertEqual([call[0] for call in self.adapter.mock_calls],
                         ["authenticate", "check_eligibility", "deploy", "validate", "monitor"])
        saved = self.evidence.read_text()
        self.assertNotIn("ingestion_response", saved)
        self.assertNotIn("sinks", saved)
        self.assertNotIn("artifact_path", saved)
        self.assertEqual(json.loads(saved), report)

    def test_missing_policy_or_unimplemented_adapter_fails_before_deployment(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaises(KeyError):
            self.stage(policy=None)
        self.adapter.authenticate.assert_not_called()
        self.assertEqual(json.loads(self.evidence.read_text())["phase"], "policy")
        with self.assertRaises(NotImplementedError):
            self.stage(adapter=devops_adapter)
        report = json.loads(self.evidence.read_text())
        self.assertEqual((report["status"], report["phase"]), ("failed", "authenticate"))

    def test_ineligible_release_and_unapproved_rollback_never_mutate_deployment(self):
        self.adapter.check_eligibility.return_value["eligible"] = False
        with self.assertRaises(ValueError):
            self.stage()
        self.adapter.deploy.assert_not_called()
        self.adapter.check_eligibility.return_value["eligible"] = True
        for key, value in (("previously_approved", False), ("compatible", False), ("revoked", True)):
            self.adapter.authorize_rollback.return_value[key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.stage(environment="production", operation="rollback")
            self.adapter.authorize_rollback.return_value[key] = not value
        self.adapter.rollback.assert_not_called()

    def test_ingestion_rejects_http_success_with_rejected_or_unrouted_sinks(self):
        for status in ("rejected", "not_routed", "", None):
            receipt = copy.deepcopy(self.receipt)
            receipt["results"][0]["sinks"]["sentinel"]["status"] = status
            with self.subTest(status=status), self.assertRaises(ValueError):
                devops.validate_ingestion(receipt, SPAN)

    def test_ingestion_requires_real_matching_span_and_complete_acceptance(self):
        for receipt in (
            {}, {"partialSuccess": {"rejectedSpans": 1}, "results": self.receipt["results"]},
            {**self.receipt, "results": []},
            {**self.receipt, "results": [{"spanId": SPAN, "sinks": {}}]},
            {**self.receipt, "results": self.receipt["results"] * 2},
            {**self.receipt, "partialSuccess": {"rejectedSpans": False}},
        ):
            with self.subTest(receipt=receipt), self.assertRaises((ValueError, KeyError)):
                devops.validate_ingestion(receipt, SPAN)
        with self.assertRaises(ValueError):
            devops.validate_ingestion(self.receipt, "d" * 16)
        self.receipt["partialSuccess"]["rejectedSpans"] = "0"
        self.assertEqual(devops.validate_ingestion(self.receipt, SPAN), 1)

    def test_live_validation_binds_api_visibility_and_telemetry_to_release(self):
        for key, value in (
            ("application_api_ok", False), ("purview_api_ok", False),
            ("purview_policy_enforced", False), ("purview_activity_accepted", False),
            ("artifact_sha256", "d" * 64), ("environment", "production"),
            ("visible_trace_id", "d" * 32), ("visible_span_id", "d" * 16),
            ("trace_id", "0" * 32), ("span_id", "0" * 16),
            ("ingestion_span_id", "d" * 16),
        ):
            result = {**self.live, key: value}
            with self.subTest(key=key), self.assertRaises(ValueError):
                devops.validate_live(result, self.release)
        stale = {**self.live, "trace_id": "d" * 32, "visible_trace_id": "d" * 32}
        with self.assertRaises(ValueError):
            devops.validate_live(stale, self.release)
        old_contract = {key: value for key, value in self.live.items()
                        if key not in {"purview_policy_enforced", "purview_activity_accepted"}}
        with self.assertRaises(ValueError):
            devops.validate_live(old_contract, self.release)
        self.live["application_api_ok"] = False
        with self.assertRaises(ValueError):
            self.stage()
        self.adapter.monitor.assert_not_called()
        self.assertEqual(json.loads(self.evidence.read_text())["phase"], "live-validation")

    def test_health_thresholds_missing_data_and_wrong_release_stop_promotion(self):
        for key, value in (
            ("requests", 0), ("requests", True), ("errors", 2), ("errors", 101),
            ("errors", -1), ("p95_latency_ms", 501), ("p95_latency_ms", float("nan")),
            ("observation_seconds", 59), ("observation_seconds", float("inf")),
            ("policy_violations", 1), ("artifact_sha256", "d" * 64),
            ("environment", "production"),
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                devops.validate_health({**self.health, key: value}, self.release, self.policy)
        health = dict(self.health)
        del health["errors"]
        with self.assertRaises(ValueError):
            devops.validate_health(health, self.release, self.policy)
        self.health["errors"] = 2
        with self.assertRaises(ValueError):
            self.stage()
        self.assertEqual(json.loads(self.evidence.read_text())["status"], "failed")

    def test_invalid_or_placeholder_health_policy_has_no_permissive_default(self):
        for key, value in (
            ("RELEASE_MAX_ERROR_RATE", "nan"), ("RELEASE_MAX_ERROR_RATE", "1.1"),
            ("RELEASE_MAX_P95_LATENCY_MS", "0"), ("RELEASE_MIN_REQUESTS", "0"),
            ("RELEASE_MIN_OBSERVATION_SECONDS", "inf"),
            ("RELEASE_MIN_OBSERVATION_SECONDS", "<observation-seconds>"),
        ):
            with self.subTest(key=key), patch.dict(os.environ, {**POLICY_ENV, key: value}), \
                    self.assertRaises(ValueError):
                devops.HealthPolicy.from_environment()

    def test_adapter_cannot_rewrite_release_identity_or_change_payload(self):
        def mutate_context(release):
            release["artifact_sha256"] = "d" * 64
        self.adapter.authenticate.side_effect = mutate_context
        with self.assertRaises(TypeError):
            self.stage()
        self.adapter.authenticate.side_effect = None
        def mutate_payload(release):
            with Path(release["artifact_path"]).open("ab") as output:
                output.write(b"changed")
            return self.adapter.deploy.return_value
        self.adapter.deploy.side_effect = mutate_payload
        with self.assertRaises(ValueError):
            self.stage()
        self.adapter.validate.assert_not_called()

    def test_cli_sanitizes_adapter_errors_and_records_failed_phase(self):
        argv = ["devops.py", "stage", "--bundle", str(self.bundle), "--environment", "staging",
                "--operation", "release", "--evidence", str(self.evidence)]
        with patch("sys.argv", argv), patch.dict(os.environ, POLICY_ENV), \
                patch("devops_adapter.authenticate", side_effect=RuntimeError("private-marker")), \
                redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(devops.main(), 1)
        self.assertNotIn("private-marker", errors.getvalue() + self.evidence.read_text())
        self.assertIn("gate failed", errors.getvalue())
        self.assertEqual(json.loads(self.evidence.read_text())["phase"], "authenticate")


if __name__ == "__main__":
    unittest.main()
