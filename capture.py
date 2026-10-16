"""Local, bounded custom-agent audit capture; never an SDK or Purview exporter."""

from dataclasses import asdict, dataclass
import os
import random


@dataclass(frozen=True)
class CapturePolicy:
    enabled: bool = False
    mode: str = "metadata-only"
    sample_rate: float = 1.0
    retention_classification: str = "ephemeral-memory"
    allowed_destinations: tuple = ("local-memory",)

    def __post_init__(self):
        valid = (
            type(self.enabled) is bool
            and self.mode in ("metadata-only", "redacted")
            and type(self.sample_rate) in (int, float)
            and 0 <= self.sample_rate <= 1
            and self.retention_classification == "ephemeral-memory"
            and self.allowed_destinations == ("local-memory",)
        )
        if not valid:
            raise ValueError("Invalid capture policy; no content logged.")

    @classmethod
    def from_manifest(cls, value):
        if type(value) is not dict or set(value) != set(asdict(cls())):
            raise ValueError("Invalid capture policy; no content logged.")
        if type(value["allowed_destinations"]) is not list:
            raise ValueError("Invalid capture policy; no content logged.")
        return cls(
            enabled=value["enabled"], mode=value["mode"],
            sample_rate=value["sample_rate"],
            retention_classification=value["retention_classification"],
            allowed_destinations=tuple(value["allowed_destinations"]),
        )

    @classmethod
    def from_environment(cls, environ=None):
        """Invalid overrides disable capture, without echoing configuration values."""
        env = os.environ if environ is None else environ
        try:
            flag = env.get("AGENT_CAPTURE_ENABLED", "false")
            if flag not in ("true", "false"):
                return cls()
            return cls(
                enabled=flag == "true",
                mode=env.get("AGENT_CAPTURE_MODE", "metadata-only"),
                sample_rate=float(env.get("AGENT_CAPTURE_SAMPLE_RATE", "1")),
            )
        except (ValueError, TypeError, OverflowError):
            return cls()


def minimize_content(content, field, vocabulary):
    """Only retain fixed public labels; redact ALL other values and drop other keys.

    Pattern matching cannot guarantee that free text contains no credentials.
    Do not serialize, stringify, hash, or traverse untrusted content.
    """
    if type(content) is dict:
        value = content.get(field)
        if type(value) is str and value in vocabulary:
            return {field: value}
    return {field: "[REDACTED]"}


class LocalCapture:
    """At most 100 minimized events per instance; no network, file, or console sink."""

    def __init__(self, policy=None):
        if policy is not None and type(policy) is not CapturePolicy:
            raise ValueError("Invalid capture policy; no content logged.")
        self.policy = CapturePolicy() if policy is None else policy
        self._events = []

    @property
    def events(self):
        return [
            {key: dict(value) if type(value) is dict else value
             for key, value in event.items()}
            for event in self._events
        ]

    def clear(self):
        self._events.clear()

    def record(self, *, prompt=None, response=None):
        """Best effort: a capture failure must not fail the custom-agent operation."""
        try:
            if (not self.policy.enabled or len(self._events) >= 100
                    or self.policy.sample_rate == 0):
                return False
            if random.random() >= self.policy.sample_rate:
                return False
            event = {"operation": "custom-agent", "mode": self.policy.mode}
            if self.policy.mode == "redacted":
                event["prompt"] = minimize_content(
                    prompt, "intent", ("check_readiness",),
                )
                event["response"] = minimize_content(
                    response, "outcome", ("succeeded", "failed"),
                )
            self._events.append(event)
            return True
        except Exception:
            # Never log exception text: it may contain caller-supplied data.
            return False
