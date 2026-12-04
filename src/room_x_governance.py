"""Fail-closed publication governance shared by every official X writer.

The tracked policy defines the only allowed writer and the account audience.
The untracked control file is an operator attestation: it records whether X is
frozen and whether the native X scheduled queue was checked and found empty.
Missing, stale, or conflicting state always stops publication.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from room_operation_contract import JST


POLICY_VERSION = 1
CONTROL_VERSION = 1
CONTROL_MAX_AGE = timedelta(hours=24)
AUTHORIZED_WRITER = "official_api"
ACTIVE_CONTENT_POLICY_VERSION = "x-demand-proof-v3-20261204"
AGE_TOKEN = re.compile(r"(?<!\d)([0-9]|10)(?:歳|才|さい)(?!\d)", re.IGNORECASE)


class XGovernanceError(RuntimeError):
    """Publication governance is absent, stale, or contradictory."""


def _read_json(path: Path, label: str) -> Mapping[str, Any]:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise XGovernanceError(f"{label} could not be read") from exc
    if not isinstance(value, Mapping):
        raise XGovernanceError(f"{label} must be an object")
    return value


def load_publication_policy(path: Path) -> dict[str, Any]:
    value = dict(_read_json(path, "X publication policy"))
    if value.get("version") != POLICY_VERSION:
        raise XGovernanceError("X publication policy version is unsupported")
    if value.get("authorized_writer") != AUTHORIZED_WRITER:
        raise XGovernanceError("X publication policy must authorize only official_api")
    if value.get("native_scheduled_posts_allowed") is not False:
        raise XGovernanceError("native X scheduled posts must be disabled for the API writer")
    if value.get("active_content_policy_version") != ACTIVE_CONTENT_POLICY_VERSION:
        raise XGovernanceError("X active content policy is missing or obsolete")
    if value.get("legacy_content_policy_action") != "reject":
        raise XGovernanceError("legacy X content must be rejected")
    audience = value.get("promotion_audience")
    if not isinstance(audience, Mapping):
        raise XGovernanceError("X promotion audience policy is missing")
    if not str(audience.get("profile_id", "")).strip():
        raise XGovernanceError("X promotion audience profile_id is missing")
    for field in (
        "always_allowed_product_types",
        "age_evidence_product_types",
        "blocked_product_types",
    ):
        items = audience.get(field)
        if not isinstance(items, list) or any(not str(item).strip() for item in items):
            raise XGovernanceError(f"X promotion audience {field} is invalid")
    min_age = audience.get("min_age")
    max_age = audience.get("max_age")
    if (
        isinstance(min_age, bool)
        or isinstance(max_age, bool)
        or not isinstance(min_age, int)
        or not isinstance(max_age, int)
        or not 0 <= min_age <= max_age <= 18
    ):
        raise XGovernanceError("X promotion audience age range is invalid")
    return value


def _parse_timestamp(value: Any, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise XGovernanceError(f"{field} must be an ISO timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise XGovernanceError(f"{field} must include a timezone")
    return parsed


def validate_publication_control(
    path: Path,
    policy: Mapping[str, Any],
    *,
    now: datetime,
) -> dict[str, Any]:
    """Require an enabled, fresh, single-writer control before any X write."""

    value = dict(_read_json(path, "X publication control"))
    if value.get("version") != CONTROL_VERSION:
        raise XGovernanceError("X publication control version is unsupported")
    if value.get("state") != "enabled":
        reason = str(value.get("reason", "publication is frozen")).strip()
        raise XGovernanceError(f"X publication is frozen: {reason}")
    if value.get("authorized_writer") != policy.get("authorized_writer"):
        raise XGovernanceError("X publication writer conflicts with the tracked policy")
    if value.get("incident_status") != "resolved":
        raise XGovernanceError("X publication incident has not been resolved")
    native = value.get("native_schedule")
    if not isinstance(native, Mapping):
        raise XGovernanceError("native X schedule attestation is missing")
    count = native.get("scheduled_count")
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise XGovernanceError("native X scheduled_count is invalid")
    if count != 0:
        raise XGovernanceError("native X scheduled posts remain; the API writer stays stopped")
    checked_at = _parse_timestamp(native.get("checked_at"), "native schedule checked_at")
    current = now if now.tzinfo is not None else now.replace(tzinfo=JST)
    age = current.astimezone(JST) - checked_at.astimezone(JST)
    if age < timedelta(0) or age > CONTROL_MAX_AGE:
        raise XGovernanceError("native X schedule attestation is stale")
    return value


def _candidate_text(candidate: Mapping[str, Any]) -> str:
    evidence = candidate.get("source_evidence")
    evidence = evidence if isinstance(evidence, Mapping) else {}
    return " ".join(
        str(value)
        for value in (
            candidate.get("product_name", ""),
            candidate.get("title", ""),
            evidence.get("caption", ""),
            evidence.get("catchcopy", ""),
        )
        if str(value).strip()
    )


def promotion_audience_fit(
    candidate: Mapping[str, Any], policy: Mapping[str, Any]
) -> tuple[bool, str]:
    """Return whether a ROOM candidate fits the account's declared X audience."""

    audience = policy.get("promotion_audience")
    if not isinstance(audience, Mapping):
        raise XGovernanceError("X promotion audience policy is missing")
    product_type = str(candidate.get("product_type", "")).strip()
    blocked = {str(item) for item in audience.get("blocked_product_types", [])}
    always = {str(item) for item in audience.get("always_allowed_product_types", [])}
    age_evidence = {str(item) for item in audience.get("age_evidence_product_types", [])}
    if not product_type:
        return False, "x_audience_product_type_missing"
    if product_type in blocked:
        return False, "x_audience_product_type_blocked"
    if product_type in always:
        return True, ""
    if product_type not in age_evidence:
        return False, "x_audience_product_type_not_approved"
    ages = {int(match.group(1)) for match in AGE_TOKEN.finditer(_candidate_text(candidate))}
    min_age = int(audience["min_age"])
    max_age = int(audience["max_age"])
    if not any(min_age <= age <= max_age for age in ages):
        return False, "x_audience_age_evidence_missing"
    return True, ""


def room_content_id(
    *, routine_date: str, slot: str, product_url: str, content_hash: str
) -> str:
    payload = f"{routine_date}:{slot}:{product_url}:{content_hash}".encode("utf-8")
    return "room-" + hashlib.sha256(payload).hexdigest()[:20]


def validate_promotion_binding(
    binding: Mapping[str, Any], policy: Mapping[str, Any]
) -> None:
    required = (
        "product_name",
        "product_type",
        "content_hash",
        "room_content_id",
        "audience_profile_id",
    )
    if any(not str(binding.get(field, "")).strip() for field in required):
        raise XGovernanceError("X promotion binding lacks product identity metadata")
    audience = policy.get("promotion_audience")
    if not isinstance(audience, Mapping) or binding.get("audience_profile_id") != audience.get(
        "profile_id"
    ):
        raise XGovernanceError("X promotion binding uses the wrong audience profile")
    candidate = {
        "product_name": binding.get("product_name"),
        "product_type": binding.get("product_type"),
        "title": binding.get("title"),
        "source_evidence": binding.get("source_evidence", {}),
    }
    fit, reason = promotion_audience_fit(candidate, policy)
    if not fit or binding.get("audience_fit") is not True:
        raise XGovernanceError(f"X promotion audience gate failed: {reason}")


def write_publication_control(path: Path, value: Mapping[str, Any]) -> None:
    """Atomically write an operator-supplied control document."""

    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, destination)
