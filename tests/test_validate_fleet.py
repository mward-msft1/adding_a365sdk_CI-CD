import copy
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import validate_fleet as fleet


class FleetValidationTests(unittest.TestCase):
    def setUp(self):
        self.manifest = json.loads((fleet.ROOT / "fleet-release.json").read_text())
        self.requirements = (fleet.ROOT / "requirements.txt").read_text()
        self.source = (fleet.ROOT / "demo.py").read_text()
        self.compliance_source = (fleet.ROOT / "compliance.py").read_text()

    def validate(self, manifest=None, requirements=None, source=None, compliance_source=None):
        fleet.validate_manifest(
            self.manifest if manifest is None else manifest,
            self.requirements if requirements is None else requirements,
            self.source if source is None else source,
            self.compliance_source if compliance_source is None else compliance_source,
        )

    def test_committed_manifest_matches_sdk_and_tool(self):
        self.validate()

    def test_missing_metadata_fails_closed(self):
        for key in self.manifest:
            with self.subTest(key=key):
                manifest = copy.deepcopy(self.manifest)
                del manifest[key]
                with self.assertRaises((KeyError, ValueError)):
                    self.validate(manifest)

    def test_unsafe_or_incompatible_metadata_is_rejected(self):
        mutations = (
            ("non_production", False),
            ("sdk_versions", {}),
            ("configuration", {"UNREVIEWED_SETTING": "true"}),
            ("secret_access", {"authentication": "client-secret"}),
            ("policy_binding", {"allowed_tools": ["write_tool"]}),
            ("tool_contract", {"method": "DELETE"}),
            ("tenant_eligibility", {"default": "allow", "allowed_tenants": ["*"]}),
            ("rollout", {"rings": ["broad"], "approval_required": False}),
            ("monitoring", {"signals": [], "halt_on_regression": False}),
            ("rollback", {"target": "latest"}),
            ("audit", {"required_records": []}),
        )
        for key, value in mutations:
            with self.subTest(key=key):
                manifest = copy.deepcopy(self.manifest)
                manifest[key] = value
                with self.assertRaises(ValueError):
                    self.validate(manifest)

    def test_sdk_pin_and_source_contract_drift_are_rejected(self):
        identity_version = self.manifest["sdk_versions"]["azure-identity"]
        with self.assertRaises(ValueError):
            self.validate(requirements=self.requirements.replace(
                f"azure-identity=={identity_version}", "azure-identity==0.0.0",
            ))
        with self.assertRaises(ValueError):
            self.validate(source=self.source.replace("purview_compliance_check", "write_tool"))
        for old, new in (("v1.0", "beta"), ("processContent", "unreviewedAction"),
                         ("https://graph.microsoft.com/.default", "https://example.com/.default")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                self.validate(compliance_source=self.compliance_source.replace(old, new))

    def test_reverting_both_manifest_and_requirements_to_legacy_sdk_is_rejected(self):
        manifest = copy.deepcopy(self.manifest)
        distro_version = manifest["sdk_versions"].pop("microsoft-opentelemetry")
        manifest["sdk_versions"]["microsoft-agents-a365-observability-core"] = "1.0.0"
        requirements = self.requirements.replace(
            f"microsoft-opentelemetry=={distro_version}",
            "microsoft-agents-a365-observability-core==1.0.0",
        )
        with self.assertRaises(ValueError):
            self.validate(manifest, requirements)

    def test_remote_export_and_sdk_self_telemetry_configuration_are_rejected(self):
        for key, value in self.manifest["configuration"].items():
            manifest = copy.deepcopy(self.manifest)
            manifest["configuration"][key] = "true" if value != "true" else "false"
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate(manifest)

    def test_capture_policy_is_strict_secret_free_and_disabled(self):
        for key, value in (
            ("enabled", True), ("enabled", "false"), ("mode", "raw"),
            ("sample_rate", -1), ("sample_rate", 2), ("sample_rate", float("nan")),
            ("sample_rate", True), ("allowed_destinations", ["remote"]),
            ("allowed_destinations", {"local-memory": "not-allowed"}),
            ("allowed_destinations", "local-memory"),
            ("allowed_destinations", None),
            ("retention_classification", "forever"), ("endpoint", "not-allowed"),
        ):
            manifest = copy.deepcopy(self.manifest)
            manifest["capture_policy"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.validate(manifest)
        for key in self.manifest["capture_policy"]:
            manifest = copy.deepcopy(self.manifest)
            del manifest["capture_policy"][key]
            with self.subTest(missing=key), self.assertRaises(ValueError):
                self.validate(manifest)

    def test_environment_files_are_rejected_even_when_empty(self):
        for name in (".env", ".env.local", "nested/.env.production",
                     "deployment.env", "nested/.ENV"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                fleet.scan_file(name, b"")

    def test_non_secret_placeholders_and_configuration_are_allowed(self):
        fleet.scan_file(".env.example", b"PURVIEW_USER_ID=<user-object-id>\n")
        fleet.scan_file("config.json", b'{"client_secret": "<retrieve-from-vault>"}')
        fleet.scan_file("settings.txt", b"CLIENT_SECRET=${VAULT_REFERENCE}\n")

    def test_common_credentials_are_rejected_without_echoing_values(self):
        fixtures = (
            "AK" + "IA" + "A" * 16,
            "gh" + "p_" + "a" * 36,
            "github_" + "pat_" + "b" * 60,
            "-----BEGIN " + "RSA PRIVATE KEY-----",
            "Account" + "Key=" + "c" * 30,
            'client_' + 'secret = "' + "synthetic-value" + '"',
            '{"pass' + 'word": "' + "synthetic-value" + '"}',
            "AZURE_CLIENT_" + "SECRET=" + "synthetic-value",
        )
        for value in fixtures:
            with self.subTest(kind=fixtures.index(value)):
                with self.assertRaises(ValueError) as error:
                    fleet.scan_file("payload.txt", value.encode())
                self.assertNotIn(value, str(error.exception))

    def test_example_environment_file_is_still_scanned(self):
        with self.assertRaises(ValueError):
            fleet.scan_file(".env.example", ("PASS" + "WORD=synthetic-value").encode())

    def test_prefixed_quoted_credentials_are_rejected(self):
        for name in ("AZURE_CLIENT_" + "SECRET", "SERVICE_" + "TOKEN",
                     "SERVICE_API_" + "KEY"):
            for quote in ("'", '"'):
                with self.subTest(name=name, quote=quote), self.assertRaises(ValueError):
                    fleet.scan_file(
                        "settings.txt", f"{name}={quote}synthetic-value{quote}".encode(),
                    )
                fleet.scan_file(
                    "settings.txt", f"{name}={quote}<vault-reference>{quote}".encode(),
                )

    def test_tracked_files_and_exact_artifact_are_validated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in fleet.PACKAGE_FILES:
                (root / name).write_bytes((fleet.ROOT / name).read_bytes())
            tracked = "\0".join(sorted(fleet.PACKAGE_FILES)) + "\0"
            archive = root / "release.zip"

            def package(extra=None, changed=False):
                with zipfile.ZipFile(archive, "w") as output:
                    for name in sorted(fleet.PACKAGE_FILES):
                        data = (root / name).read_bytes()
                        output.writestr(name, data + b"\n" if changed else data)
                    if extra is not None:
                        output.writestr(extra, b"")

            with patch("validate_fleet.subprocess.check_output", return_value=tracked.encode()):
                package()
                fleet.validate_repository(root, archive)
                for extra in (".env", ".env.example", "../demo.py", "extra.zip", "demo.py"):
                    with self.subTest(extra=extra), self.assertRaises(ValueError):
                        # Duplicate members must fail too.
                        if extra == "demo.py":
                            with self.assertWarns(UserWarning):
                                package(extra)
                        else:
                            package(extra)
                        fleet.validate_repository(root, archive)
                package(changed=True)
                with self.assertRaises(ValueError):
                    fleet.validate_repository(root, archive)
                with zipfile.ZipFile(archive, "w") as output:
                    output.writestr("demo.py", self.source)
                with self.assertRaises(ValueError):
                    fleet.validate_repository(root, archive)
                (root / ".env").write_text("")
                with patch("validate_fleet.subprocess.check_output",
                           return_value=(tracked + ".env\0").encode()):
                    with self.assertRaises(ValueError):
                        fleet.validate_repository(root)
                (root / "notes.txt").write_text("PASS" + "WORD=synthetic-value")
                with patch("validate_fleet.subprocess.check_output",
                           return_value=(tracked + "notes.txt\0").encode()):
                    with self.assertRaises(ValueError):
                        fleet.validate_repository(root)
                (root / "demo.py").unlink()
                (root / "demo.py").symlink_to(root / "requirements.txt")
                with self.assertRaises(ValueError):
                    fleet.validate_repository(root)

    def test_cli_failure_is_nonzero_and_sanitized(self):
        with patch("sys.argv", ["validate_fleet.py"]), \
                patch("validate_fleet.validate_repository",
                      side_effect=ValueError("sensitive detail")), \
                redirect_stderr(io.StringIO()) as output:
            self.assertEqual(fleet.main(), 1)
        self.assertNotIn("sensitive detail", output.getvalue())


if __name__ == "__main__":
    unittest.main()
