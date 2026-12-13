"""Local evidence ledger for ROOM/X growth and revenue review.

The store joins public content with manual observations and official Rakuten
results without claiming causal attribution.  It never connects to ROOM, X, or
Rakuten and never performs publication or engagement actions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping
from urllib.parse import unquote, urlparse

from room_operation_contract import JST
from room_x_governance import room_content_id


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STORE_ROOT = PROJECT_ROOT / ".local" / "room-worker" / "growth-metrics"
UNMEASURED = "UNMEASURED"
OBSERVATION_WINDOWS = (24, 72, 168)
CONTENT_ID_PATTERN = re.compile(r"^[a-z]+-[a-z0-9-]{6,64}$")
EXPERIMENT_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{2,63}$")
EXPERIMENT_FACTORS = {"hook", "visual", "time", "question"}
EXPERIMENT_METRICS = {"engagement_rate", "link_click_rate", "profile_visit_rate"}
X_METRICS = (
    "impressions",
    "engagements",
    "link_clicks",
    "profile_visits",
    "likes",
    "reposts",
    "replies",
    "bookmarks",
)
ROOM_METRICS = ("likes", "comments")
AFFILIATE_METRICS = (
    "clicks",
    "orders",
    "sales_yen",
    "provisional_commission_yen",
    "confirmed_commission_yen",
)
X_COST_METRICS = ("api_cost_yen", "api_cost_usd_cents")
SLOT_DUE = {
    "morning": time(8, 0),
    "noon": time(12, 0),
    "evening": time(19, 0),
}


class GrowthMetricsError(ValueError):
    """The supplied evidence is invalid, conflicting, or unsafe to infer from."""


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _sha256(value: Any) -> str:
    raw = value if isinstance(value, bytes) else _canonical_bytes(value)
    return hashlib.sha256(raw).hexdigest()


def _read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GrowthMetricsError(f"invalid JSON evidence: {Path(path).name}") from exc


def _write_once(path: Path, value: Mapping[str, Any]) -> str:
    body = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    destination = Path(path)
    if destination.exists():
        if destination.read_text(encoding="utf-8") == body:
            return "already_exists"
        raise GrowthMetricsError(f"immutable evidence conflicts: {destination.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_suffix(destination.suffix + ".tmp")
    temporary.write_text(body, encoding="utf-8")
    os.replace(temporary, destination)
    return "created"


def _parse_date(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise GrowthMetricsError(f"{field} must be YYYY-MM-DD") from exc


def _parse_datetime(value: Any, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise GrowthMetricsError(f"{field} must be an ISO timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise GrowthMetricsError(f"{field} must include a timezone")
    return parsed


def _metric(value: Any) -> int | str:
    if value == UNMEASURED:
        return UNMEASURED
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise GrowthMetricsError("metrics must be non-negative integers or UNMEASURED")
    return value


def canonical_item_url(value: Any) -> str:
    parsed = urlparse(unquote(str(value or "")))
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.scheme != "https" or parsed.netloc.lower() != "item.rakuten.co.jp" or len(parts) < 2:
        raise GrowthMetricsError("product_url must be a canonical Rakuten item URL")
    return f"https://item.rakuten.co.jp/{parts[0].lower()}/{parts[1].lower()}"


def x_content_id(document_id: str) -> str:
    value = str(document_id).strip()
    if not value:
        raise GrowthMetricsError("X document_id is missing")
    return "x-" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:20]


def _content_path(store_root: Path, content_id: str) -> Path:
    if not CONTENT_ID_PATTERN.fullmatch(content_id):
        raise GrowthMetricsError("content_id is invalid")
    return Path(store_root) / "contents" / f"{content_id}.json"


def record_x_publication(
    document: Mapping[str, Any],
    receipt: Mapping[str, Any],
    *,
    store_root: Path = STORE_ROOT,
) -> dict[str, Any]:
    document_id = str(document.get("release_id") or document.get("plan_id") or "")
    content_id = x_content_id(document_id)
    published_at = _parse_datetime(receipt.get("posted_at"), "posted_at")
    kind = str(document.get("content_kind", ""))
    if kind not in {"helpful", "promotion"}:
        raise GrowthMetricsError("X content_kind is invalid")
    entry: dict[str, Any] = {
        "version": 1,
        "content_id": content_id,
        "channel": "x",
        "content_kind": kind,
        "document_id": document_id,
        "post_id": str(receipt.get("post_id", "")),
        "post_url": str(receipt.get("post_url", "")),
        "published_at": published_at.isoformat(),
        "routine_date": str(document.get("plan_date", "")),
        "pattern_id": str(document.get("pattern_id", "")),
        "causal_attribution": False,
    }
    if kind == "promotion":
        binding = document.get("binding")
        if not isinstance(binding, Mapping):
            raise GrowthMetricsError("promotion binding is missing")
        entry.update(
            {
                "room_content_id": str(binding.get("room_content_id", "")),
                "product_url": canonical_item_url(binding.get("product_url")),
                "product_type": str(binding.get("product_type") or binding.get("category") or ""),
                "slot": str(binding.get("slot", "")),
                "content_hash": str(binding.get("content_hash", "")),
                "audience_profile_id": str(binding.get("audience_profile_id", "")),
            }
        )
    else:
        card = document.get("card")
        entry["card_id"] = str(card.get("card_id", "")) if isinstance(card, Mapping) else ""
    status = _write_once(_content_path(Path(store_root), content_id), entry)
    return {"status": status, "content_id": content_id}


def sync_x_publications(
    state_root: Path,
    *,
    store_root: Path = STORE_ROOT,
) -> dict[str, Any]:
    """Backfill durable X receipts by joining them to immutable plans/releases."""
    root = Path(state_root)
    documents: dict[str, Mapping[str, Any]] = {}
    for directory in ("plans", "releases"):
        source = root / directory
        if not source.is_dir():
            continue
        for path in sorted(source.glob("*.json")):
            value = _read_json(path)
            if not isinstance(value, Mapping):
                raise GrowthMetricsError(f"X {directory} evidence is invalid")
            document_id = str(value.get("release_id") or value.get("plan_id") or "")
            if document_id:
                documents[document_id] = value
    receipts = root / "receipts"
    if not receipts.is_dir():
        return {"created": 0, "already_exists": 0, "unmatched_receipts": []}
    created = 0
    existing = 0
    unmatched: list[str] = []
    for path in sorted(receipts.glob("*.json")):
        receipt = _read_json(path)
        if not isinstance(receipt, Mapping):
            raise GrowthMetricsError("X receipt evidence is invalid")
        document_id = str(receipt.get("document_id", ""))
        document = documents.get(document_id)
        if document is None:
            unmatched.append(path.name)
            continue
        result = record_x_publication(document, receipt, store_root=store_root)
        created += result["status"] == "created"
        existing += result["status"] == "already_exists"
    return {
        "created": created,
        "already_exists": existing,
        "unmatched_receipts": unmatched,
    }


def _latest_attempt_time(database_path: Path, routine_date: str, slot: str) -> str:
    if not Path(database_path).is_file():
        return ""
    uri = f"file:{Path(database_path).resolve().as_posix()}?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
            row = connection.execute(
                """
                SELECT COALESCE(updated_at, created_at, '')
                FROM post_attempts
                WHERE routine_date = ? AND slot = ? AND status = 'posted'
                ORDER BY updated_at DESC, rowid DESC LIMIT 1
                """,
                (routine_date, slot),
            ).fetchone()
    except sqlite3.Error:
        return ""
    return str(row[0]) if row and row[0] else ""


def _latest_manifest_from_database(database_path: Path) -> Mapping[str, Any]:
    if not Path(database_path).is_file():
        raise GrowthMetricsError("operations database was not found")
    uri = f"file:{Path(database_path).resolve().as_posix()}?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
            row = connection.execute(
                """
                SELECT payload_json
                FROM manifests
                ORDER BY routine_date DESC, revision DESC
                LIMIT 1
                """
            ).fetchone()
    except sqlite3.Error as exc:
        raise GrowthMetricsError("latest ROOM manifest could not be read from operations DB") from exc
    if not row:
        raise GrowthMetricsError("operations DB has no ROOM manifest")
    try:
        manifest = json.loads(str(row[0]))
    except json.JSONDecodeError as exc:
        raise GrowthMetricsError("operations DB manifest is invalid JSON") from exc
    if not isinstance(manifest, Mapping):
        raise GrowthMetricsError("operations DB manifest is invalid")
    return manifest


def sync_room_publications(
    manifest_path: Path | None,
    post_ledger_path: Path,
    *,
    database_path: Path | None = None,
    store_root: Path = STORE_ROOT,
) -> dict[str, Any]:
    if manifest_path is None:
        if database_path is None:
            raise GrowthMetricsError("sync-room requires a manifest or operations database")
        manifest = _latest_manifest_from_database(Path(database_path))
    else:
        manifest = _read_json(manifest_path)
    if not isinstance(manifest, Mapping) or manifest.get("schema_version") != 2:
        raise GrowthMetricsError("ROOM manifest schema must be version 2")
    routine_date = str(manifest.get("routine_date_jst", ""))
    routine_day = _parse_date(routine_date, "routine_date_jst")
    latest: dict[str, Mapping[str, Any]] = {}
    try:
        lines = Path(post_ledger_path).read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise GrowthMetricsError("post ledger could not be read") from exc
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise GrowthMetricsError("post ledger contains invalid JSON") from exc
        post_slot = str(event.get("post_slot", ""))
        prefix = f"{routine_date}:"
        if post_slot.startswith(prefix):
            latest[post_slot[len(prefix) :]] = event
    slots = manifest.get("slots")
    if not isinstance(slots, Mapping):
        raise GrowthMetricsError("ROOM manifest slots are missing")
    created = 0
    existing = 0
    ids: list[str] = []
    for slot in ("morning", "noon", "evening"):
        event = latest.get(slot)
        if not isinstance(event, Mapping) or event.get("status") != "posted":
            continue
        slot_value = slots.get(slot)
        candidate = slot_value.get("candidate") if isinstance(slot_value, Mapping) else None
        if not isinstance(candidate, Mapping):
            raise GrowthMetricsError(f"ROOM manifest candidate is missing: {slot}")
        product_url = canonical_item_url(
            candidate.get("normalized_url") or candidate.get("product_url")
        )
        content_hash = str(candidate.get("content_hash", ""))
        content_id = room_content_id(
            routine_date=routine_date,
            slot=slot,
            product_url=product_url,
            content_hash=content_hash,
        )
        attempt_time = (
            _latest_attempt_time(Path(database_path), routine_date, slot)
            if database_path is not None
            else ""
        )
        if attempt_time:
            published_at = _parse_datetime(attempt_time, "attempt time").isoformat()
            time_source = "operations_db_posted_attempt"
        else:
            published_at = datetime.combine(routine_day, SLOT_DUE[slot], tzinfo=JST).isoformat()
            time_source = "scheduled_slot_due_fallback"
        entry = {
            "version": 1,
            "content_id": content_id,
            "channel": "room",
            "content_kind": "product",
            "routine_date": routine_date,
            "slot": slot,
            "product_url": product_url,
            "product_name": str(candidate.get("product_name", "")),
            "product_type": str(candidate.get("product_type", "")),
            "title": str(candidate.get("title", "")),
            "pattern_id": str(candidate.get("structure_pattern", "")),
            "content_hash": content_hash,
            "published_at": published_at,
            "published_at_source": time_source,
            "causal_attribution": False,
        }
        status = _write_once(_content_path(Path(store_root), content_id), entry)
        created += status == "created"
        existing += status == "already_exists"
        ids.append(content_id)
    return {"created": created, "already_exists": existing, "content_ids": ids}


def import_observation(
    payload: Mapping[str, Any], *, store_root: Path = STORE_ROOT
) -> dict[str, Any]:
    if payload.get("version") != 1:
        raise GrowthMetricsError("observation version must be 1")
    content_id = str(payload.get("content_id", ""))
    content = _read_json(_content_path(Path(store_root), content_id))
    if not isinstance(content, Mapping):
        raise GrowthMetricsError("registered content is invalid")
    source = str(payload.get("source", ""))
    allowed_fields = X_METRICS if source == "x_public" else ROOM_METRICS if source == "room_public" else ()
    if not allowed_fields:
        raise GrowthMetricsError("observation source is invalid")
    if content.get("channel") != source.split("_", 1)[0]:
        raise GrowthMetricsError("observation source does not match the content channel")
    window_hours = payload.get("window_hours")
    if window_hours not in OBSERVATION_WINDOWS:
        raise GrowthMetricsError("observation window must be 24, 72, or 168 hours")
    observed_at = _parse_datetime(payload.get("observed_at"), "observed_at")
    published_at = _parse_datetime(content.get("published_at"), "published_at")
    if observed_at < published_at + timedelta(hours=int(window_hours)):
        raise GrowthMetricsError("observation was captured before its measurement window")
    raw_metrics = payload.get("metrics")
    if not isinstance(raw_metrics, Mapping) or set(raw_metrics) - set(allowed_fields):
        raise GrowthMetricsError("observation metrics contain unsupported fields")
    metrics = {field: _metric(raw_metrics.get(field, UNMEASURED)) for field in allowed_fields}
    normalized = {
        "version": 1,
        "content_id": content_id,
        "source": source,
        "window_hours": window_hours,
        "observed_at": observed_at.isoformat(),
        "metrics": metrics,
        "causal_attribution": False,
    }
    path = Path(store_root) / "observations" / content_id / f"{window_hours}-{source}.json"
    status = _write_once(path, normalized)
    return {"status": status, "content_id": content_id, "window_hours": window_hours}


def _content_entries(store_root: Path) -> list[Mapping[str, Any]]:
    root = Path(store_root) / "contents"
    if not root.is_dir():
        return []
    values = []
    for path in sorted(root.glob("*.json")):
        value = _read_json(path)
        if isinstance(value, Mapping):
            values.append(value)
    return values


def import_affiliate_snapshot(
    payload: Mapping[str, Any], *, store_root: Path = STORE_ROOT
) -> dict[str, Any]:
    if payload.get("version") != 1 or payload.get("mode") != "period_delta":
        raise GrowthMetricsError("affiliate snapshot must be version 1 period_delta")
    start = _parse_date(payload.get("period_start"), "period_start")
    end = _parse_date(payload.get("period_end"), "period_end")
    if end < start:
        raise GrowthMetricsError("affiliate period_end precedes period_start")
    raw_metrics = payload.get("metrics")
    if not isinstance(raw_metrics, Mapping) or set(raw_metrics) - set(AFFILIATE_METRICS):
        raise GrowthMetricsError("affiliate metrics contain unsupported fields")
    metrics = {field: _metric(raw_metrics.get(field, UNMEASURED)) for field in AFFILIATE_METRICS}
    contents = _content_entries(Path(store_root))
    by_product: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for content in contents:
        if content.get("channel") == "room" and content.get("product_url"):
            by_product[str(content["product_url"])].append(content)
    orders = payload.get("orders", [])
    if not isinstance(orders, list):
        raise GrowthMetricsError("affiliate orders must be a list")
    normalized_orders: list[dict[str, Any]] = []
    order_keys: set[str] = set()
    for raw in orders:
        if not isinstance(raw, Mapping):
            raise GrowthMetricsError("affiliate order must be an object")
        occurred_at = _parse_datetime(raw.get("occurred_at"), "order occurred_at")
        product_url = canonical_item_url(raw.get("product_url"))
        status = str(raw.get("status", ""))
        if status not in {"provisional", "confirmed", "rejected"}:
            raise GrowthMetricsError("affiliate order status is invalid")
        matching_content_ids = sorted(
            str(content["content_id"])
            for content in by_product.get(product_url, [])
            if _parse_datetime(content.get("published_at"), "published_at") <= occurred_at
        )
        order = {
            "occurred_at": occurred_at.isoformat(),
            "product_url": product_url,
            "sales_yen": _metric(raw.get("sales_yen", UNMEASURED)),
            "commission_yen": _metric(raw.get("commission_yen", UNMEASURED)),
            "status": status,
            "matching_room_content_ids": matching_content_ids,
            "attribution": "associated_not_causal" if matching_content_ids else "unattributed",
        }
        order_key = _sha256(order)[:20]
        if order_key in order_keys:
            raise GrowthMetricsError("affiliate snapshot contains duplicate orders")
        order_keys.add(order_key)
        order["order_key"] = order_key
        normalized_orders.append(order)
    normalized = {
        "version": 1,
        "mode": "period_delta",
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "source": "rakuten_official_manual",
        "metrics": metrics,
        "orders": normalized_orders,
        "causal_attribution": False,
    }
    key = f"{start.isoformat()}_{end.isoformat()}"
    for existing in _affiliate_entries(Path(store_root)):
        existing_start = _parse_date(existing.get("period_start"), "period_start")
        existing_end = _parse_date(existing.get("period_end"), "period_end")
        if (existing_start, existing_end) == (start, end):
            continue
        if not (end < existing_start or start > existing_end):
            raise GrowthMetricsError("affiliate period overlaps existing evidence")
    status = _write_once(Path(store_root) / "affiliate" / f"affiliate-{key}.json", normalized)
    return {"status": status, "period": key, "orders": len(normalized_orders)}


def _cost_entries(store_root: Path) -> list[Mapping[str, Any]]:
    root = Path(store_root) / "x-costs"
    if not root.is_dir():
        return []
    return [
        value
        for path in sorted(root.glob("*.json"))
        if isinstance((value := _read_json(path)), Mapping)
    ]


def import_x_cost_snapshot(
    payload: Mapping[str, Any], *, store_root: Path = STORE_ROOT
) -> dict[str, Any]:
    """Store an official billing period without mixing it into X or Rakuten metrics."""
    if payload.get("version") != 1 or payload.get("mode") != "period_delta":
        raise GrowthMetricsError("X cost snapshot must be version 1 period_delta")
    start = _parse_date(payload.get("period_start"), "period_start")
    end = _parse_date(payload.get("period_end"), "period_end")
    if end < start:
        raise GrowthMetricsError("X cost period_end precedes period_start")
    raw_metrics = payload.get("metrics")
    if not isinstance(raw_metrics, Mapping) or set(raw_metrics) - set(X_COST_METRICS):
        raise GrowthMetricsError("X cost metrics contain unsupported fields")
    metrics = {field: _metric(raw_metrics.get(field, UNMEASURED)) for field in X_COST_METRICS}
    normalized = {
        "version": 1,
        "mode": "period_delta",
        "period_start": start.isoformat(),
        "period_end": end.isoformat(),
        "source": "x_official_billing_manual",
        "metrics": metrics,
    }
    for existing in _cost_entries(Path(store_root)):
        existing_start = _parse_date(existing.get("period_start"), "period_start")
        existing_end = _parse_date(existing.get("period_end"), "period_end")
        if (existing_start, existing_end) == (start, end):
            continue
        if not (end < existing_start or start > existing_end):
            raise GrowthMetricsError("X cost period overlaps existing evidence")
    key = f"{start.isoformat()}_{end.isoformat()}"
    status = _write_once(Path(store_root) / "x-costs" / f"x-cost-{key}.json", normalized)
    return {"status": status, "period": key}


def register_experiment(
    payload: Mapping[str, Any], *, store_root: Path = STORE_ROOT
) -> dict[str, Any]:
    if payload.get("version") != 1:
        raise GrowthMetricsError("experiment version must be 1")
    experiment_id = str(payload.get("experiment_id", ""))
    if not EXPERIMENT_ID_PATTERN.fullmatch(experiment_id):
        raise GrowthMetricsError("experiment_id is invalid")
    factor = str(payload.get("factor", ""))
    changed = payload.get("changed_factors")
    if factor not in EXPERIMENT_FACTORS or changed != [factor]:
        raise GrowthMetricsError("an experiment must change exactly one approved factor")
    metric = str(payload.get("success_metric", ""))
    if metric not in EXPERIMENT_METRICS:
        raise GrowthMetricsError("experiment success_metric is invalid")
    window_hours = payload.get("window_hours")
    if window_hours not in OBSERVATION_WINDOWS:
        raise GrowthMetricsError("experiment window is invalid")
    minimum = payload.get("min_observations_per_arm")
    if isinstance(minimum, bool) or not isinstance(minimum, int) or minimum < 2:
        raise GrowthMetricsError("experiments require at least two observations per arm")
    assignments = payload.get("assignments")
    if not isinstance(assignments, Mapping) or set(assignments.values()) - {"control", "variant"}:
        raise GrowthMetricsError("experiment assignments are invalid")
    if set(assignments.values()) != {"control", "variant"}:
        raise GrowthMetricsError("experiment requires control and variant assignments")
    for content_id in assignments:
        if not _content_path(Path(store_root), str(content_id)).is_file():
            raise GrowthMetricsError("experiment references unregistered content")
    normalized = {
        "version": 1,
        "experiment_id": experiment_id,
        "factor": factor,
        "changed_factors": [factor],
        "control_value": str(payload.get("control_value", "")),
        "variant_value": str(payload.get("variant_value", "")),
        "success_metric": metric,
        "window_hours": window_hours,
        "min_observations_per_arm": minimum,
        "assignments": dict(sorted((str(k), str(v)) for k, v in assignments.items())),
        "automatic_standardization": False,
    }
    status = _write_once(
        Path(store_root) / "experiments" / f"experiment-{experiment_id}.json", normalized
    )
    return {"status": status, "experiment_id": experiment_id}


def _observation(store_root: Path, content_id: str, window_hours: int) -> Mapping[str, Any] | None:
    path = Path(store_root) / "observations" / content_id / f"{window_hours}-x_public.json"
    value = _read_json(path) if path.is_file() else None
    return value if isinstance(value, Mapping) else None


def _rate(metrics: Mapping[str, Any], metric: str) -> float | None:
    impressions = metrics.get("impressions")
    numerator_field = {
        "engagement_rate": "engagements",
        "link_click_rate": "link_clicks",
        "profile_visit_rate": "profile_visits",
    }[metric]
    numerator = metrics.get(numerator_field)
    if (
        isinstance(impressions, int)
        and impressions > 0
        and isinstance(numerator, int)
        and numerator >= 0
    ):
        return numerator / impressions
    return None


def evaluate_experiment(
    experiment_id: str, *, store_root: Path = STORE_ROOT
) -> dict[str, Any]:
    path = Path(store_root) / "experiments" / f"experiment-{experiment_id}.json"
    experiment = _read_json(path)
    if not isinstance(experiment, Mapping):
        raise GrowthMetricsError("experiment evidence is invalid")
    values: dict[str, list[tuple[tuple[int, int], float]]] = {"control": [], "variant": []}
    content_by_id = {str(item["content_id"]): item for item in _content_entries(Path(store_root))}
    for content_id, arm in experiment["assignments"].items():
        observation = _observation(Path(store_root), content_id, int(experiment["window_hours"]))
        content = content_by_id.get(content_id)
        if observation is None or content is None:
            continue
        rate = _rate(observation.get("metrics", {}), str(experiment["success_metric"]))
        if rate is None:
            continue
        published = _parse_datetime(content.get("published_at"), "published_at")
        iso = published.isocalendar()
        values[str(arm)].append(((iso.year, iso.week), rate))
    minimum = int(experiment["min_observations_per_arm"])
    enough_counts = all(len(values[arm]) >= minimum for arm in values)
    common_weeks = sorted(
        {week for week, _ in values["control"]} & {week for week, _ in values["variant"]}
    )
    if not enough_counts or len(common_weeks) < 2:
        return {
            "experiment_id": experiment_id,
            "status": "insufficient_evidence",
            "observations": {arm: len(items) for arm, items in values.items()},
            "replicated_periods": len(common_weeks),
            "automatic_standardization": False,
        }
    weekly_lift: list[bool] = []
    for week in common_weeks:
        control = [rate for item_week, rate in values["control"] if item_week == week]
        variant = [rate for item_week, rate in values["variant"] if item_week == week]
        weekly_lift.append(sum(variant) / len(variant) > sum(control) / len(control))
    return {
        "experiment_id": experiment_id,
        "status": "replicated_lift_candidate" if all(weekly_lift) else "no_replicated_lift",
        "observations": {arm: len(items) for arm, items in values.items()},
        "replicated_periods": len(common_weeks),
        "automatic_standardization": False,
    }


def _affiliate_entries(store_root: Path) -> list[Mapping[str, Any]]:
    root = Path(store_root) / "affiliate"
    if not root.is_dir():
        return []
    return [value for path in sorted(root.glob("*.json")) if isinstance((value := _read_json(path)), Mapping)]


OUTING_SUPPORT_NAME_TERMS = (
    "ヒップシート",
    "hipseat",
    "hip seat",
    "抱っこ紐",
    "抱っこひも",
    "だっこ紐",
    "だっこひも",
    "ベビーキャリア",
    "ベビーキャリー",
    "baby carrier",
    "スリング",
)


def buyer_need_cluster(content: Mapping[str, Any]) -> str:
    """Classify the sold item by buyer need without trusting a stale type label.

    Historical manifests can contain a product-type mistake.  The sold-item
    name takes precedence for carrier products so an old hip-seat order is not
    reported as wipes merely because its storage pocket mentioned wipes.
    """
    product_name = str(content.get("product_name", "")).lower()
    product_type = str(content.get("product_type", ""))
    if any(term in product_name for term in OUTING_SUPPORT_NAME_TERMS):
        return "outing_support"
    if product_type == "stroller_storage":
        return "outing_support"
    if product_type in {"wipes", "diaper", "formula"}:
        return "daily_stock"
    if product_type in {
        "swaddle",
        "nursing_support",
        "baby_bedding",
        "baby_care",
        "baby_sleep",
        "soothing_plush",
        "sleep_light",
    }:
        return "care_and_sleep"
    if product_type in {
        "sound_blocks",
        "wooden_blocks",
        "magnetic_blocks",
        "baby_walker_toy",
        "activity_cube",
        "ring_toy",
        "kids_camera",
    }:
        return "play_and_learning"
    return "UNCLASSIFIED"


def _associated_order_summary(
    entries: Iterable[Mapping[str, Any]],
    content_by_id: Mapping[str, Mapping[str, Any]],
) -> tuple[Counter[str], Counter[str], Counter[str]]:
    product_types: Counter[str] = Counter()
    need_clusters: Counter[str] = Counter()
    statuses: Counter[str] = Counter()
    for snapshot in entries:
        for order in snapshot.get("orders", []):
            status = str(order.get("status", ""))
            statuses[status or "UNKNOWN"] += 1
            if status == "rejected":
                continue
            matches = order.get("matching_room_content_ids", [])
            matched_contents = [
                content_by_id[item]
                for item in matches
                if item in content_by_id
            ]
            types = {
                str(content.get("product_type", "UNCLASSIFIED"))
                for content in matched_contents
            }
            clusters = {buyer_need_cluster(content) for content in matched_contents}
            for product_type in types or {"UNATTRIBUTED"}:
                product_types[product_type] += 1
            for cluster in clusters or {"UNATTRIBUTED"}:
                need_clusters[cluster] += 1
    return product_types, need_clusters, statuses


def build_weekly_review(
    week_start: date,
    *,
    now: datetime,
    store_root: Path = STORE_ROOT,
) -> dict[str, Any]:
    week_end = week_start + timedelta(days=6)
    contents = [
        item
        for item in _content_entries(Path(store_root))
        if week_start <= _parse_date(item.get("routine_date"), "routine_date") <= week_end
    ]
    category_counts = Counter(
        str(item.get("product_type", "UNCLASSIFIED"))
        for item in contents
        if item.get("channel") == "room"
    )
    missing: list[dict[str, Any]] = []
    for content in contents:
        published = _parse_datetime(content.get("published_at"), "published_at")
        source = f"{content['channel']}_public"
        for window in OBSERVATION_WINDOWS:
            if now >= published + timedelta(hours=window):
                path = Path(store_root) / "observations" / str(content["content_id"]) / f"{window}-{source}.json"
                if not path.is_file():
                    missing.append({"content_id": content["content_id"], "window_hours": window})
    experiment_results: list[dict[str, Any]] = []
    experiments_root = Path(store_root) / "experiments"
    if experiments_root.is_dir():
        for path in sorted(experiments_root.glob("experiment-*.json")):
            evidence = _read_json(path)
            if isinstance(evidence, Mapping) and evidence.get("experiment_id"):
                experiment_results.append(
                    evaluate_experiment(
                        str(evidence["experiment_id"]),
                        store_root=store_root,
                    )
                )
    affiliate_entries = _entries_for_period(
        _affiliate_entries(Path(store_root)),
        week_start,
        week_end,
    )
    content_by_id = {
        str(item["content_id"]): item for item in _content_entries(Path(store_root))
    }
    associated_types, associated_clusters, order_statuses = _associated_order_summary(
        affiliate_entries,
        content_by_id,
    )
    official_totals = {
        field: _covered_metric_total(
            affiliate_entries,
            field,
            start=week_start,
            end=week_end,
        )
        for field in AFFILIATE_METRICS
    }
    return {
        "version": 1,
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "content_counts": dict(Counter(str(item["channel"]) for item in contents)),
        "room_product_type_counts": dict(sorted(category_counts.items())),
        "missing_observations": missing,
        "experiment_results": experiment_results,
        "rakuten_official": {
            "period_coverage_complete": _complete_period_coverage(
                affiliate_entries,
                week_start,
                week_end,
            ),
            "totals": official_totals,
            "associated_order_product_types": dict(sorted(associated_types.items())),
            "associated_order_need_clusters": dict(sorted(associated_clusters.items())),
            "order_statuses": dict(sorted(order_statuses.items())),
            "attribution": "associated_not_causal",
        },
        "facts": True,
        "causal_winners": [],
        "decision_rule": "change_one_factor_and_require_replication",
    }


def _sales_band(value: Any) -> str:
    if not isinstance(value, int):
        return UNMEASURED
    if value < 3000:
        return "under_3000"
    if value < 10000:
        return "3000_to_9999"
    return "10000_plus"


def build_monthly_review(month: str, *, store_root: Path = STORE_ROOT) -> dict[str, Any]:
    try:
        month_start = date.fromisoformat(f"{month}-01")
    except ValueError as exc:
        raise GrowthMetricsError("month must be YYYY-MM") from exc
    next_month = (month_start.replace(day=28) + timedelta(days=4)).replace(day=1)
    entries = [
        item
        for item in _affiliate_entries(Path(store_root))
        if month_start <= _parse_date(item["period_end"], "period_end") < next_month
    ]
    totals: dict[str, int | str] = {}
    for field in AFFILIATE_METRICS:
        values = [item["metrics"].get(field) for item in entries]
        totals[field] = (
            sum(value for value in values if isinstance(value, int))
            if values and all(isinstance(value, int) for value in values)
            else UNMEASURED
        )
    content_by_id = {str(item["content_id"]): item for item in _content_entries(Path(store_root))}
    product_types, need_clusters, _order_statuses = _associated_order_summary(
        entries,
        content_by_id,
    )
    sales_bands: Counter[str] = Counter()
    confirmed_periods: set[str] = set()
    for snapshot in entries:
        snapshot_has_confirmed_order = False
        for order in snapshot.get("orders", []):
            if order.get("status") == "rejected":
                continue
            sales_bands[_sales_band(order.get("sales_yen"))] += 1
            if order.get("status") == "confirmed":
                snapshot_has_confirmed_order = True
        if snapshot_has_confirmed_order:
            confirmed_periods.add(
                f"{snapshot.get('period_start', '')}_{snapshot.get('period_end', '')}"
            )
    return {
        "version": 1,
        "month": month,
        "official_totals": totals,
        "associated_order_product_types": dict(sorted(product_types.items())),
        "associated_order_need_clusters": dict(sorted(need_clusters.items())),
        "order_sales_bands": dict(sorted(sales_bands.items())),
        "attribution": "associated_not_causal",
        "strategy_state": (
            "replication_review_allowed"
            if len(confirmed_periods) >= 2
            else "insufficient_confirmed_periods"
        ),
        "automatic_strategy_change": False,
    }


def _entries_for_period(
    entries: Iterable[Mapping[str, Any]], start: date, end: date
) -> list[Mapping[str, Any]]:
    return [
        item
        for item in entries
        if start <= _parse_date(item.get("period_start"), "period_start")
        and _parse_date(item.get("period_end"), "period_end") <= end
    ]


def _complete_period_coverage(
    entries: Iterable[Mapping[str, Any]], start: date, end: date
) -> bool:
    covered: set[date] = set()
    for item in entries:
        item_start = _parse_date(item.get("period_start"), "period_start")
        item_end = _parse_date(item.get("period_end"), "period_end")
        current = item_start
        while current <= item_end:
            covered.add(current)
            current += timedelta(days=1)
    expected = (end - start).days + 1
    return len(covered) == expected and all(
        start + timedelta(days=offset) in covered for offset in range(expected)
    )


def _covered_metric_total(
    entries: list[Mapping[str, Any]], field: str, *, start: date, end: date
) -> int | str:
    if not entries or not _complete_period_coverage(entries, start, end):
        return UNMEASURED
    values = [item.get("metrics", {}).get(field, UNMEASURED) for item in entries]
    return sum(values) if values and all(isinstance(value, int) for value in values) else UNMEASURED


def _x_metric_summary(
    contents: list[Mapping[str, Any]], *, store_root: Path
) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for window in OBSERVATION_WINDOWS:
        observations = [
            _observation(store_root, str(content["content_id"]), window)
            for content in contents
        ]
        totals: dict[str, int | str] = {}
        for field in X_METRICS:
            values = [
                observation.get("metrics", {}).get(field, UNMEASURED)
                if isinstance(observation, Mapping)
                else UNMEASURED
                for observation in observations
            ]
            totals[field] = (
                sum(values)
                if contents and all(isinstance(value, int) for value in values)
                else UNMEASURED
            )
        summary[str(window)] = {
            "content_count": len(contents),
            "observed_count": sum(isinstance(item, Mapping) for item in observations),
            "totals": totals,
        }
    return summary


def build_trial_profit_review(
    start: date, end: date, *, store_root: Path = STORE_ROOT
) -> dict[str, Any]:
    """Separate audience, official Rakuten, billing, and profit evidence."""
    if end < start:
        raise GrowthMetricsError("trial end precedes trial start")
    root = Path(store_root)
    x_contents = [
        item
        for item in _content_entries(root)
        if item.get("channel") == "x"
        and start <= _parse_date(item.get("routine_date"), "routine_date") <= end
    ]
    affiliate = _entries_for_period(_affiliate_entries(root), start, end)
    costs = _entries_for_period(_cost_entries(root), start, end)
    rakuten_totals = {
        field: _covered_metric_total(affiliate, field, start=start, end=end)
        for field in AFFILIATE_METRICS
    }
    cost_totals = {
        field: _covered_metric_total(costs, field, start=start, end=end)
        for field in X_COST_METRICS
    }
    commission = rakuten_totals["confirmed_commission_yen"]
    cost_yen = cost_totals["api_cost_yen"]
    if isinstance(commission, int) and isinstance(cost_yen, int):
        net_profit: int | str = commission - cost_yen
        threshold_state = (
            "passed" if commission >= 3 * cost_yen and net_profit >= 1000 else "failed"
        )
    else:
        net_profit = UNMEASURED
        threshold_state = UNMEASURED
    confirmed_periods = sum(
        isinstance(item.get("metrics", {}).get("confirmed_commission_yen"), int)
        for item in affiliate
    )
    repeated = confirmed_periods >= 2
    owner_review_eligible = threshold_state == "passed" and repeated
    return {
        "version": 1,
        "trial_start": start.isoformat(),
        "trial_end": end.isoformat(),
        "x_public": {
            "published_count": len(x_contents),
            "metrics_by_window_hours": _x_metric_summary(x_contents, store_root=root),
        },
        "rakuten_official": {
            "coverage_complete": _complete_period_coverage(affiliate, start, end),
            "totals": rakuten_totals,
            "confirmed_evidence_periods": confirmed_periods,
        },
        "x_api_cost": {
            "coverage_complete": _complete_period_coverage(costs, start, end),
            "totals": cost_totals,
        },
        "profit": {
            "net_profit_yen": net_profit,
            "criteria": "confirmed_commission_at_least_3x_api_cost_and_net_at_least_1000_yen",
            "threshold_state": threshold_state,
            "two_period_replication": repeated,
        },
        "attribution": "rakuten_associated_not_x_causal",
        "decision": "owner_review_eligible" if owner_review_eligible else "keep_stopped",
        "automatic_restart": False,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Maintain local ROOM/X growth evidence")
    parser.add_argument("--store-root", type=Path, default=STORE_ROOT)
    sub = parser.add_subparsers(dest="command", required=True)
    room = sub.add_parser("sync-room")
    room.add_argument("--manifest", type=Path)
    room.add_argument("--post-ledger", type=Path, required=True)
    room.add_argument("--database", type=Path)
    x_posts = sub.add_parser("sync-x")
    x_posts.add_argument("--state-root", type=Path, required=True)
    observe = sub.add_parser("import-observation")
    observe.add_argument("--input", type=Path, required=True)
    affiliate = sub.add_parser("import-affiliate")
    affiliate.add_argument("--input", type=Path, required=True)
    x_cost = sub.add_parser("import-x-cost")
    x_cost.add_argument("--input", type=Path, required=True)
    experiment = sub.add_parser("register-experiment")
    experiment.add_argument("--input", type=Path, required=True)
    evaluate = sub.add_parser("evaluate-experiment")
    evaluate.add_argument("--experiment-id", required=True)
    weekly = sub.add_parser("weekly-report")
    weekly.add_argument("--week-start", required=True)
    monthly = sub.add_parser("monthly-report")
    monthly.add_argument("--month", required=True)
    trial = sub.add_parser("trial-report")
    trial.add_argument("--start", required=True)
    trial.add_argument("--end", required=True)
    args = parser.parse_args()
    try:
        if args.command == "sync-room":
            result = sync_room_publications(
                args.manifest,
                args.post_ledger,
                database_path=args.database,
                store_root=args.store_root,
            )
        elif args.command == "sync-x":
            result = sync_x_publications(args.state_root, store_root=args.store_root)
        elif args.command == "import-observation":
            result = import_observation(_read_json(args.input), store_root=args.store_root)
        elif args.command == "import-affiliate":
            result = import_affiliate_snapshot(_read_json(args.input), store_root=args.store_root)
        elif args.command == "import-x-cost":
            result = import_x_cost_snapshot(_read_json(args.input), store_root=args.store_root)
        elif args.command == "register-experiment":
            result = register_experiment(_read_json(args.input), store_root=args.store_root)
        elif args.command == "evaluate-experiment":
            result = evaluate_experiment(args.experiment_id, store_root=args.store_root)
        elif args.command == "weekly-report":
            result = build_weekly_review(
                _parse_date(args.week_start, "week_start"),
                now=datetime.now(tz=JST),
                store_root=args.store_root,
            )
        elif args.command == "monthly-report":
            result = build_monthly_review(args.month, store_root=args.store_root)
        else:
            result = build_trial_profit_review(
                _parse_date(args.start, "start"),
                _parse_date(args.end, "end"),
                store_root=args.store_root,
            )
    except GrowthMetricsError as exc:
        print(json.dumps({"status": "stopped", "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
