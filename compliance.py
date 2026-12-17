"""User-targeted Purview Compliance Graph policy evaluation and activity submission."""

import copy
from datetime import datetime, timezone
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID, uuid4

from azure.core.exceptions import AzureError
from opentelemetry.instrumentation.utils import suppress_instrumentation

GRAPH_SCOPE = "https://graph.microsoft.com/.default"
API_VERSION = "v1.0"
OPERATION_PATHS = {
    "compute": "/users/{user_id}/dataSecurityAndGovernance/protectionScopes/compute",
    "process": "/users/{user_id}/dataSecurityAndGovernance/processContent",
    "activity": "/users/{user_id}/dataSecurityAndGovernance/activities/contentActivities",
}


def require(condition):
    if not condition:
        raise RuntimeError("Compliance Graph evidence is missing, unsupported, or failed.")


def object_id(value, setting):
    if (not isinstance(value, str)
            or not re.fullmatch(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", value)
            or UUID(value).int == 0):
        raise ValueError(f"{setting} must be a nonzero Entra object/application UUID.")
    return str(UUID(value))


def validate_configuration(user_id, app_id):
    return object_id(user_id, "PURVIEW_USER_ID"), object_id(app_id, "PURVIEW_APP_ID")


class PolicyBlocked(RuntimeError):
    def __init__(self):
        super().__init__("Purview policy blocked this operation; content was not released.")


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def enforce_actions(actions):
    require(isinstance(actions, list))
    for action in actions:
        require(isinstance(action, dict))
        require(action.get("action") == "restrictAccess")
        if action.get("restrictionAction") == "block":
            raise PolicyBlocked()
        # There is no user-warning/override UI in this template.
        require(action.get("restrictionAction") == "audit")


class PurviewComplianceClient:
    """No response/content logging, persistent cache, automatic retries, or arbitrary URLs."""

    def __init__(self, credential, user_id, app_id, device_metadata):
        self.user_id, self.app_id = validate_configuration(user_id, app_id)
        require(isinstance(device_metadata, dict))
        operating_system = device_metadata.get("operatingSystemSpecifications")
        require(isinstance(operating_system, dict)
                and all(isinstance(operating_system.get(key), str) and operating_system[key]
                        for key in ("operatingSystemPlatform", "operatingSystemVersion")))
        self.credential = credential
        self.device_metadata = copy.deepcopy(device_metadata)
        self.location = {
            "@odata.type": "microsoft.graph.policyLocationApplication",
            "value": self.app_id,
        }

    def _post(self, operation, payload, etag=None):
        require(operation in OPERATION_PATHS)
        path = OPERATION_PATHS[operation].format(user_id=self.user_id)
        headers = {"Accept": "application/json", "Content-Type": "application/json",
                   "Client-Request-Id": str(uuid4()), "Prefer": "include-unknown-enum-members"}
        if etag is not None:
            require(isinstance(etag, str) and 0 < len(etag) <= 1024
                    and "\r" not in etag and "\n" not in etag)
            headers["If-None-Match"] = etag
        # Do not let auto-instrumentation capture Graph URLs, user IDs, headers or content.
        with suppress_instrumentation():
            try:
                token = self.credential.get_token(GRAPH_SCOPE).token
            except AzureError:
                raise RuntimeError("Microsoft Graph authentication failed; check the CLI identity.") from None
            require(isinstance(token, str) and bool(token))
            request = Request(
                f"https://graph.microsoft.com/{API_VERSION}{path}",
                data=json.dumps(payload, allow_nan=False).encode(), method="POST",
                headers={**headers, "Authorization": "Bearer " + token},
            )
            try:
                with build_opener(NoRedirects()).open(request, timeout=30) as response:
                    status = response.status
                    expected = {"compute": (200,), "process": (200, 202, 204), "activity": (201,)}
                    require(status in expected[operation])
                    response_etag = response.headers.get("ETag")
                    raw = response.read(1024 * 1024 + 1)
                    require(len(raw) <= 1024 * 1024)
                    if status in (202, 204):
                        require(not raw.strip())
                        return status, None, response_etag
                    body = json.loads(raw)
            except HTTPError as error:
                raise RuntimeError(f"Compliance Graph request failed (HTTP {error.code}).") from None
            except (URLError, TimeoutError, OSError):
                raise RuntimeError("Compliance Graph connection failed; check network access.") from None
            except (ValueError, UnicodeError):
                raise RuntimeError("Compliance Graph returned invalid JSON.") from None
        require(isinstance(body, dict))
        return status, body, response_etag

    def _compute(self, activity):
        _, body, etag = self._post("compute", {
            "activities": activity, "locations": [dict(self.location)],
            "deviceMetadata": self.device_metadata,
        })
        scopes = body.get("value")
        require(isinstance(scopes, list) and not body.get("@odata.nextLink"))
        mode = None
        for scope in scopes:
            require(isinstance(scope, dict) and isinstance(scope.get("activities"), str))
            activities = {item.strip() for item in scope["activities"].split(",")}
            require(activities and activities <= {
                "uploadText", "downloadText", "uploadFile", "downloadFile",
            })
            require(isinstance(scope.get("executionMode"), str)
                    and scope["executionMode"] in {"evaluateInline", "evaluateOffline"})
            locations = scope.get("locations")
            require(isinstance(locations, list) and bool(locations))
            for location in locations:
                require(isinstance(location, dict) and location.get("value") == self.app_id)
                require(isinstance(location.get("@odata.type", ""), str)
                        and location.get("@odata.type", "").lstrip("#")
                        in {"", "microsoft.graph.policyLocationApplication"})
            if activity in activities:
                enforce_actions(scope.get("policyActions"))
                if mode != "evaluateInline":
                    mode = scope["executionMode"]
        if mode is not None:
            require(isinstance(etag, str) and 0 < len(etag) <= 1024
                    and "\r" not in etag and "\n" not in etag)
        return mode, etag

    def _content_metadata(self, text, activity, correlation_id, sequence_number):
        require(isinstance(text, str) and bool(text))
        require(activity in {"uploadText", "downloadText"})
        require(type(sequence_number) is int and sequence_number >= 0)
        correlation_id = object_id(correlation_id, "correlation_id")
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        return {
            "contentEntries": [{
                "@odata.type": "microsoft.graph.processConversationMetadata",
                "identifier": str(uuid4()), "name": "Compliance Graph template interaction",
                "correlationId": correlation_id, "sequenceNumber": sequence_number,
                "isTruncated": False, "createdDateTime": now, "modifiedDateTime": now,
                "content": {"@odata.type": "microsoft.graph.textContent", "data": text},
            }],
            "activityMetadata": {"activity": activity},
            "deviceMetadata": self.device_metadata,
            "protectedAppMetadata": {
                "name": "Compliance Graph template", "version": "1.0",
                "applicationLocation": dict(self.location),
            },
            "integratedAppMetadata": {"name": "Compliance Graph template", "version": "1.0"},
        }

    def record_activity(self, text, activity, correlation_id, sequence_number):
        metadata = self._content_metadata(text, activity, correlation_id, sequence_number)
        # ContentActivity's documented resource and official SDK serialize contentMetadata.
        _, body, _ = self._post("activity", {"contentMetadata": metadata})
        require(isinstance(body.get("id"), str) and bool(body["id"].strip()))
        require(body.get("userId") == self.user_id)

    def evaluate_text(self, text, activity, correlation_id, sequence_number):
        metadata = self._content_metadata(text, activity, correlation_id, sequence_number)
        for _ in range(2):
            mode, etag = self._compute(activity)
            if mode is None:
                self.record_activity(text, activity, correlation_id, sequence_number)
                return
            status, body, _ = self._post("process", {"contentToProcess": metadata}, etag)
            if status in (202, 204):
                require(mode == "evaluateOffline")
                return
            require(body.get("processingErrors") == [])
            enforce_actions(body.get("policyActions"))
            state = body.get("protectionScopeState")
            require(isinstance(state, str) and state in {"modified", "notModified"})
            if state == "notModified":
                return
        raise RuntimeError("Purview policy changed repeatedly; retry the interaction after review.")

    def protect_interaction(self, prompt, operation):
        """Check input before calling operation(prompt), then check output before returning it."""
        require(callable(operation))
        correlation_id = str(uuid4())
        self.evaluate_text(prompt, "uploadText", correlation_id, 0)
        result = operation(prompt)
        self.evaluate_text(result, "downloadText", correlation_id, 1)
        return result
