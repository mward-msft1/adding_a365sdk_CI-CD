"""Customer integration points. Implement against real systems before releasing.

See DEVOPS.md for exact return contracts and identity/privacy requirements.
Never return fabricated success, secrets, prompts, or raw API bodies.
"""


def authenticate(release):
    """Establish platform access using this job's federated workload identity."""
    raise NotImplementedError("Implement workload-identity authentication.")


def check_eligibility(release):
    """Check current tenant, license, authorization, policy and release eligibility."""
    raise NotImplementedError("Implement eligibility validation.")


def deploy(release):
    """Deploy release['artifact_path'] without rebuilding; return its observed digest."""
    raise NotImplementedError("Implement deployment to your platform.")


def validate(release, deployment_id):
    """Verify deployed API, Compliance Graph allow/block/activity, and Agent 365 telemetry."""
    raise NotImplementedError("Implement live API and telemetry validation.")


def monitor(release, deployment_id):
    """Query real, release-specific monitoring over the required observation window."""
    raise NotImplementedError("Implement monitoring queries.")


def authorize_rollback(release):
    """Verify prior production approval, no revocation, and current compatibility."""
    raise NotImplementedError("Implement approved rollback history lookup.")


def rollback(release):
    """Restore the approved artifact/configuration bundle without rebuilding it."""
    raise NotImplementedError("Implement rollback on your platform.")
