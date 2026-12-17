"""Fail-closed, platform-neutral release orchestration; see DEVOPS.md."""

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from types import MappingProxyType
import zipfile

from validate_fleet import PACKAGE_FILES, scan_file, validate_manifest

ARTIFACT_NAME = "agent365-purview.zip"
METADATA_NAME = "release.json"


def require(condition):
    if not condition:
        raise ValueError("Release evidence is missing, incompatible, or failed.")


def hex_id(value, size):
    return (isinstance(value, str) and re.fullmatch(rf"[0-9a-f]{{{size}}}", value)
            and value != "0" * size)


def exact_fields(value, fields):
    require(isinstance(value, dict) and set(value) == set(fields.split()))


def identifier(value):
    require(isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,255}", value))
    scan_file("identifier", value.encode())
    return value


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def write_json(path, value):
    data = (json.dumps(value, indent=2, allow_nan=False) + "\n").encode()
    scan_file(path.name, data)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)


def validate_metadata(metadata, data):
    exact_fields(metadata, "schema_version source_commit source_run_id artifact_sha256")
    require(type(metadata["schema_version"]) is int and metadata["schema_version"] == 1)
    require(hex_id(metadata["source_commit"], 40))
    require(isinstance(metadata["source_run_id"], str)
            and re.fullmatch(r"[1-9][0-9]*", metadata["source_run_id"]))
    require(metadata["artifact_sha256"] == sha256(data))


def package_metadata(artifact, commit, run_id):
    data = artifact.read_bytes()
    metadata = {
        "schema_version": 1, "source_commit": commit,
        "source_run_id": run_id, "artifact_sha256": sha256(data),
    }
    validate_metadata(metadata, data)
    write_json(artifact.parent / METADATA_NAME, metadata)


def load_bundle(directory):
    data = (directory / ARTIFACT_NAME).read_bytes()
    metadata = json.loads((directory / METADATA_NAME).read_text())
    validate_metadata(metadata, data)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        require(len(archive.namelist()) == len(PACKAGE_FILES)
                and set(archive.namelist()) == PACKAGE_FILES)
        files = {name: archive.read(name) for name in PACKAGE_FILES}
    for name, content in files.items():
        scan_file(name, content)
    validate_manifest(json.loads(files["fleet-release.json"]),
                      files["requirements.txt"].decode(), files["demo.py"].decode(),
                      files["compliance.py"].decode())
    return metadata


def gh_api(path):
    return subprocess.run(
        ["gh", "api", path], capture_output=True, check=True, timeout=120,
    ).stdout


def verify_environment(repository, environment, default_branch):
    prefix = f"repos/{repository}/environments/{environment}"
    settings = json.loads(gh_api(prefix))
    rules = [rule for rule in settings["protection_rules"]
             if rule["type"] == "required_reviewers"]
    require(len(rules) == 1 and bool(rules[0]["reviewers"])
            and rules[0]["prevent_self_review"] is True)
    require(settings["deployment_branch_policy"] == {
        "protected_branches": False, "custom_branch_policies": True,
    })
    policies = json.loads(gh_api(prefix + "/deployment-branch-policies?per_page=100"))
    require(policies["total_count"] == 1 and len(policies["branch_policies"]) == 1)
    branch = policies["branch_policies"][0]
    require(branch["name"] == default_branch and branch["type"] == "branch")


def prepare_release(repository, run_id, default_branch, workflow_sha, operation, output):
    require(re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository))
    require(re.fullmatch(r"[1-9][0-9]*", run_id) and hex_id(workflow_sha, 40))
    require(operation in {"release", "rollback"})
    prefix = f"repos/{repository}/actions"
    run = json.loads(gh_api(f"{prefix}/runs/{run_id}"))
    require(str(run["id"]) == run_id and run["status"] == "completed"
            and run["conclusion"] == "success" and run["event"] == "push"
            and run["path"] == ".github/workflows/ci-cd.yml"
            and run["head_branch"] == default_branch
            and run["head_repository"]["full_name"] == repository)
    if operation == "release":
        require(run["head_sha"] == workflow_sha)
        verify_environment(repository, "staging", default_branch)
    verify_environment(repository, "production", default_branch)
    listing = json.loads(gh_api(f"{prefix}/runs/{run_id}/artifacts?per_page=100"))
    require(listing["total_count"] <= 100)
    artifacts = [item for item in listing["artifacts"] if item["name"] == "agent365-purview"]
    require(len(artifacts) == 1 and artifacts[0]["expired"] is False)
    artifact = artifacts[0]
    require(type(artifact["id"]) is int and artifact["id"] > 0)
    raw = gh_api(f"{prefix}/artifacts/{artifact['id']}/zip")
    require(artifact["digest"] == "sha256:" + sha256(raw))
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        require(len(archive.namelist()) == 2
                and set(archive.namelist()) == {ARTIFACT_NAME, METADATA_NAME})
        data = archive.read(ARTIFACT_NAME)
        metadata = json.loads(archive.read(METADATA_NAME))
    validate_metadata(metadata, data)
    require(metadata["source_commit"] == run["head_sha"]
            and metadata["source_run_id"] == run_id)
    output.mkdir(parents=True, exist_ok=False)
    (output / ARTIFACT_NAME).write_bytes(data)
    write_json(output / METADATA_NAME, metadata)
    load_bundle(output)
    return metadata


def number(value, minimum=0):
    require(type(value) in {int, float} and math.isfinite(value) and value >= minimum)
    return value


@dataclass(frozen=True)
class HealthPolicy:
    max_error_rate: float
    max_p95_latency_ms: float
    min_requests: int
    min_observation_seconds: float

    def __post_init__(self):
        require(number(self.max_error_rate) <= 1)
        require(number(self.max_p95_latency_ms) > 0)
        require(type(self.min_requests) is int and self.min_requests > 0)
        require(number(self.min_observation_seconds) > 0)

    @classmethod
    def from_environment(cls):
        return cls(
            float(os.environ["RELEASE_MAX_ERROR_RATE"]),
            float(os.environ["RELEASE_MAX_P95_LATENCY_MS"]),
            int(os.environ["RELEASE_MIN_REQUESTS"]),
            float(os.environ["RELEASE_MIN_OBSERVATION_SECONDS"]),
        )


def validate_ingestion(receipt, span_id):
    require(isinstance(receipt, dict))
    partial = receipt["partialSuccess"]
    require(isinstance(partial, dict)
            and type(partial["rejectedSpans"]) in {str, int}
            and partial["rejectedSpans"] in (0, "0")
            and not partial.get("errorMessage"))
    results = receipt["results"]
    require(isinstance(results, list) and bool(results))
    seen = set()
    for result in results:
        require(hex_id(result["spanId"], 16) and result["spanId"] not in seen)
        seen.add(result["spanId"])
        sinks = result["sinks"]
        require(isinstance(sinks, dict) and bool(sinks))
        require(all(isinstance(sink, dict) and sink.get("status") == "sent"
                    for sink in sinks.values()))
    require(span_id in seen)
    return len(results)


def validate_live(result, release):
    exact_fields(result, "application_api_ok purview_api_ok purview_policy_enforced "
                 "purview_activity_accepted trace_id span_id visible_trace_id visible_span_id "
                 "artifact_sha256 environment ingestion_span_id ingestion_response")
    require(result["application_api_ok"] is True and result["purview_api_ok"] is True
            and result["purview_policy_enforced"] is True
            and result["purview_activity_accepted"] is True
            and result["artifact_sha256"] == release["artifact_sha256"]
            and result["environment"] == release["environment"])
    require(hex_id(result["trace_id"], 32) and hex_id(result["span_id"], 16)
            and result["trace_id"] == release["validation_trace_id"]
            and hex_id(result["ingestion_span_id"], 16))
    require(result["visible_trace_id"] == result["trace_id"]
            and result["visible_span_id"] == result["span_id"])
    accepted = validate_ingestion(result["ingestion_response"], result["ingestion_span_id"])
    return {"trace_id": result["trace_id"], "span_id": result["span_id"],
            "ingestion_span_id": result["ingestion_span_id"],
            "accepted_spans": accepted, "application_api_ok": True,
            "purview_api_ok": True, "purview_policy_enforced": True,
            "purview_activity_accepted": True, "telemetry_visible": True}


def validate_health(result, release, policy):
    exact_fields(result, "artifact_sha256 environment requests errors p95_latency_ms "
                 "observation_seconds policy_violations")
    require(result["artifact_sha256"] == release["artifact_sha256"]
            and result["environment"] == release["environment"])
    requests, errors = result["requests"], result["errors"]
    require(type(requests) is int and requests >= policy.min_requests)
    require(type(errors) is int and 0 <= errors <= requests)
    require(errors / requests <= policy.max_error_rate)
    require(number(result["p95_latency_ms"]) <= policy.max_p95_latency_ms)
    require(number(result["observation_seconds"]) >= policy.min_observation_seconds)
    require(type(result["policy_violations"]) is int and result["policy_violations"] == 0)
    return result


def run_stage(directory, environment, operation, policy, adapter, evidence_path):
    require(environment in {"staging", "production"} and operation in {"release", "rollback"})
    require(operation != "rollback" or environment == "production")
    report = {"environment": environment, "operation": operation,
              "status": "failed", "phase": "artifact",
              "workflow_run_id": os.environ.get("GITHUB_RUN_ID"),
              "workflow_run_attempt": os.environ.get("GITHUB_RUN_ATTEMPT"),
              "started_at": datetime.now(timezone.utc).isoformat()}
    try:
        metadata = load_bundle(directory)
        release = MappingProxyType({
            **metadata, "environment": environment, "operation": operation,
            "artifact_path": str((directory / ARTIFACT_NAME).resolve()),
            "validation_trace_id": secrets.token_hex(16),
            "started_at": report["started_at"],
        })
        report.update(metadata)
        report["validation_trace_id"] = release["validation_trace_id"]
        report["phase"] = "policy"
        if policy is None:
            policy = HealthPolicy.from_environment()
        require(isinstance(policy, HealthPolicy))
        report["health_policy"] = asdict(policy)
        report["phase"] = "authenticate"
        adapter.authenticate(release)
        report["phase"] = "eligibility"
        eligibility = adapter.check_eligibility(release)
        exact_fields(eligibility, "eligible reference")
        require(eligibility["eligible"] is True)
        report["eligibility_reference"] = identifier(eligibility["reference"])
        if operation == "rollback":
            report["phase"] = "rollback-authorization"
            approval = adapter.authorize_rollback(release)
            exact_fields(approval, "previously_approved compatible revoked reference")
            require(approval["previously_approved"] is True and approval["compatible"] is True
                    and approval["revoked"] is False)
            report["rollback_reference"] = identifier(approval["reference"])
        report["phase"] = operation
        deployed = (adapter.rollback(release) if operation == "rollback"
                    else adapter.deploy(release))
        exact_fields(deployed, "deployment_id artifact_sha256")
        require(deployed["artifact_sha256"] == release["artifact_sha256"])
        deployment_id = identifier(deployed["deployment_id"])
        report["deployment_id"] = deployment_id
        # An adapter must not change the bundle it received before or during deployment.
        require(load_bundle(directory) == metadata)
        report["phase"] = "live-validation"
        report["validation"] = validate_live(adapter.validate(release, deployment_id), release)
        report["phase"] = "monitor"
        report["health"] = validate_health(adapter.monitor(release, deployment_id), release, policy)
        require(load_bundle(directory) == metadata)
        report["status"] = "passed"
        report["phase"] = "complete"
    finally:
        report["finished_at"] = datetime.now(timezone.utc).isoformat()
        write_json(evidence_path, report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    package = commands.add_parser("package")
    package.add_argument("--artifact", type=Path, required=True)
    package.add_argument("--commit", required=True)
    package.add_argument("--run-id", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("--repository", required=True)
    prepare.add_argument("--run-id", required=True)
    prepare.add_argument("--default-branch", required=True)
    prepare.add_argument("--workflow-sha", required=True)
    prepare.add_argument("--operation", choices=("release", "rollback"), required=True)
    prepare.add_argument("--output", type=Path, required=True)
    stage = commands.add_parser("stage")
    stage.add_argument("--bundle", type=Path, required=True)
    stage.add_argument("--environment", choices=("staging", "production"), required=True)
    stage.add_argument("--operation", choices=("release", "rollback"), required=True)
    stage.add_argument("--evidence", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "package":
            package_metadata(args.artifact, args.commit, args.run_id)
        elif args.command == "prepare":
            prepare_release(args.repository, args.run_id, args.default_branch,
                            args.workflow_sha, args.operation, args.output)
        else:
            import devops_adapter
            run_stage(args.bundle, args.environment, args.operation,
                      None, devops_adapter, args.evidence)
    except Exception:  # Customer/platform exceptions can contain credentials or response bodies.
        print(f"Release {args.command} gate failed; inspect sanitized stage evidence "
              "(if created) and verify local configuration/adapter logic. "
              "No exception values logged.", file=sys.stderr)
        return 1
    print(f"Release {args.command} gate passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
