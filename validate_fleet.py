"""Fail-closed, offline validation of the non-production fleet release example."""

import argparse
import ast
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import zipfile

from capture import CapturePolicy

ROOT = Path(__file__).resolve().parent
PACKAGE_FILES = {"demo.py", "compliance.py", "capture.py", "requirements.txt", "fleet-release.json"}
CREDENTIAL_PATTERNS = (
    r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",
    r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b",
    r"\bgh[pousr]_[A-Za-z0-9]{36,}\b",
    r"\bgithub_pat_[A-Za-z0-9_]{50,}\b",
    r"(?i)\b(?:AccountKey|SharedAccessKey|sig)=[A-Za-z0-9%/+]{20,}={0,2}",
    r"""(?im)["']?\b(?:[a-z0-9]+_)*(?:client_secret|password|api_key|access_token|refresh_token)["']?\s*[:=]\s*["']([^"'\r\n]+)["']""",
    r"""(?m)^\s*(?:export\s+)?(?:[A-Z_]*(?:SECRET|PASSWORD|TOKEN|API_KEY))\s*=\s*["']([^"'\r\n]+)["']""",
    r"""(?m)^\s*(?:export\s+)?(?:[A-Z_]*(?:SECRET|PASSWORD|TOKEN|API_KEY))\s*=\s*([^\s"'#]+)""",
)


def require(condition):
    if not condition:
        raise ValueError("Fleet metadata or compatibility validation failed.")


def scan_file(name, data):
    """Never include file contents or matched credential values in diagnostics."""
    basename = PurePosixPath(name.replace("\\", "/")).name.lower()
    if basename == ".env" or basename.startswith(".env.") or basename.endswith(".env"):
        require(basename == ".env.example")
    text = data.decode("latin-1")
    for pattern in CREDENTIAL_PATTERNS:
        for match in re.finditer(pattern, text):
            if match.lastindex:
                value = match.group(1)
                if re.fullmatch(r"<[^<>\r\n]+>|\$\{[A-Z_][A-Z0-9_]*\}", value):
                    continue
            if match:
                raise ValueError("Potential credential detected; values are not logged.")


def validate_manifest(manifest, requirements, source, compliance_source):
    """Validate a deliberately narrow demo contract, not a production policy engine."""
    require(type(manifest["schema_version"]) is int and manifest["schema_version"] == 2)
    require(re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,63}", manifest["release_id"]))
    require(manifest["non_production"] is True)
    capture_policy = CapturePolicy.from_manifest(manifest["capture_policy"])
    require(not capture_policy.enabled)
    pins = dict(line.split("==") for line in requirements.splitlines() if line.strip())
    require(manifest["sdk_versions"] == pins)
    require("microsoft-opentelemetry" in pins)
    require(not any(name.startswith("microsoft-agents-a365-observability") for name in pins))
    require(manifest["configuration"] == {
        "ENABLE_A365_OBSERVABILITY_EXPORTER": "false",
        "APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL": "true",
        "APPLICATIONINSIGHTS_CONTROLPLANE_DISABLED": "true",
        "OTEL_EXPORTER_OTLP_ENDPOINT": "",
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "",
        "OTEL_EXPORTER_OTLP_METRICS_ENDPOINT": "",
        "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": "",
    })
    require(manifest["secret_access"] == {
        "provider": "azure-key-vault",
        "authentication": "workload-identity",
        "vault_uri": "https://<vault-name>.vault.azure.net/",
    })
    contract = manifest["tool_contract"]
    require(contract == {
        "name": "purview_compliance_check", "version": 2, "method": "POST",
        "paths": {
            "compute": "/users/{user_id}/dataSecurityAndGovernance/protectionScopes/compute",
            "process": "/users/{user_id}/dataSecurityAndGovernance/processContent",
            "activity": "/users/{user_id}/dataSecurityAndGovernance/activities/contentActivities",
        },
        "api_version": "v1.0", "token_scope": "https://graph.microsoft.com/.default",
        "response": "enforced policy instructions or validated activity receipt; no content logged",
    })
    tree = ast.parse(source)
    constants = {
        target.id: ast.literal_eval(node.value)
        for node in ast.parse(compliance_source).body if isinstance(node, ast.Assign)
        for target in node.targets if isinstance(target, ast.Name)
        and target.id in {"API_VERSION", "GRAPH_SCOPE", "OPERATION_PATHS"}
    }
    tools = [
        keyword.value.value for node in ast.walk(tree) if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name) and node.func.id == "ToolCallDetails"
        for keyword in node.keywords
        if keyword.arg == "tool_name" and isinstance(keyword.value, ast.Constant)
    ]
    require(constants == {
        "API_VERSION": contract["api_version"], "GRAPH_SCOPE": contract["token_scope"],
        "OPERATION_PATHS": contract["paths"],
    } and tools == [contract["name"]])
    require(manifest["policy_binding"] == {
        "id": "example-compliance-graph", "version": 2, "allowed_tools": [contract["name"]],
    })
    require(manifest["tenant_eligibility"] == {
        "default": "deny", "allowed_tenants": ["offline-example"],
    })
    require(manifest["rollout"] == {
        "rings": ["canary", "pilot", "broad"], "approval_required": True,
    })
    require(manifest["monitoring"] == {
        "signals": ["health", "error_rate", "latency", "policy_denials"],
        "halt_on_regression": True,
    })
    require(manifest["rollback"] == {
        "target": "last-approved-artifact", "revalidate_eligibility": True,
    })
    require(manifest["audit"] == {
        "required_records": [
            "commit", "artifact_digest", "validation_results", "approver",
            "tenant_eligibility_decision", "ring", "health_decision", "rollback",
        ],
    })


def validate_repository(root, artifact=None):
    tracked = subprocess.check_output(["git", "-C", str(root), "ls-files", "-z"])
    for name in tracked.decode().split("\0"):
        if not name:
            continue
        path = root / name
        require(path.is_file() and not path.is_symlink())
        scan_file(name, path.read_bytes())
    for name in PACKAGE_FILES:
        require(name in tracked.decode().split("\0"))
    validate_manifest(
        json.loads((root / "fleet-release.json").read_text()),
        (root / "requirements.txt").read_text(),
        (root / "demo.py").read_text(),
        (root / "compliance.py").read_text(),
    )
    if artifact is not None:
        with zipfile.ZipFile(artifact) as archive:
            names = archive.namelist()
            require(len(names) == len(PACKAGE_FILES) and set(names) == PACKAGE_FILES)
            for name in names:
                data = archive.read(name)
                scan_file(name, data)
                require(data == (root / name).read_bytes())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact", type=Path, help="Also check the exact ZIP to upload.")
    args = parser.parse_args()
    try:
        validate_repository(ROOT, args.artifact)
    except (ValueError, KeyError, TypeError, OSError, SyntaxError,
            subprocess.CalledProcessError, zipfile.BadZipFile, RuntimeError):
        print("Fleet/security gate failed; inspect files locally. No values logged.",
              file=sys.stderr)
        return 1
    print("Fleet/security gate passed (non-production example; no deployment).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
