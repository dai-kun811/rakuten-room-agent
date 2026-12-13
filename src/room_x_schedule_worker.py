"""Schedule-aware ROOM/X coordinator.

The worker prepares one immutable daily document, waits for exact ROOM
publication evidence on promotion days, and delegates the final API call to
``room_x_publisher``.  It never falls back to a different item or late post.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from room_operation_contract import JST
from room_x_api import DpapiTokenStore, XApiClient, XApiError
from room_x_content_planner import (
    ACTIVE_CONTENT_POLICY_VERSION,
    HELPFUL_PATTERN_BY_WEEKDAY,
    HELPFUL_QUALITY_POLICY_VERSION,
    PROMO_WEEKDAYS,
    XContentPlanError,
    _require_plan_integrity,
    plan_x_content,
    release_promotion,
)
from room_x_publisher import XPublishError, publish_document
from room_x_governance import (
    XGovernanceError,
    load_publication_policy,
    promotion_audience_fit,
    room_content_id,
    validate_publication_control,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATE_ROOT = PROJECT_ROOT / ".local" / "room-worker"
X_STATE_ROOT = STATE_ROOT / "x-publisher"
DATABASE_PATH = STATE_ROOT / "operations.db"
HELPFUL_CARDS_PATH = PROJECT_ROOT / "config" / "room-x-helpful-cards.json"
HELPFUL_APPROVALS_PATH = PROJECT_ROOT / "config" / "room-x-helpful-approvals.json"
HASHTAG_STRATEGY_PATH = PROJECT_ROOT / "config" / "room-x-hashtag-strategy.json"
TOKEN_STORE_PATH = X_STATE_ROOT / "oauth-token.dpapi"
PUBLICATION_POLICY_PATH = PROJECT_ROOT / "config" / "room-x-publication-policy.json"
PUBLICATION_CONTROL_PATH = X_STATE_ROOT / "publication-control.json"
PROMO_SLOT_TIMES = {
    "morning": time(8, 5),
    "noon": time(12, 5),
    "evening": time(19, 5),
}
ROOM_SLOT_DUE_TIMES = {
    "morning": time(8, 0),
    "noon": time(12, 0),
    "evening": time(19, 0),
}
HELPFUL_TIMES = {
    0: time(9, 10),   # Monday morning
    2: time(20, 10),  # Wednesday evening
    3: time(20, 10),  # Thursday evening
    4: time(9, 10),   # Friday morning
    6: time(20, 10),  # Sunday evening
}
WINDOW_MINUTES = 15
MIN_REVIEWED_HELPFUL_CARDS = 5
MAX_TRIAL_DAYS = 28
MAX_APPROVED_MONTHLY_BUDGET_USD = Decimal("3.00")
ROOM_GENERATION_WORKFLOW = "room-fenced-recovery.yml"
ROOM_GENERATION_ARTIFACT_PREFIX = "room-fenced-recovery-"


class XScheduleError(RuntimeError):
    """A scheduling, input, or evidence gate failure."""


def load_reviewed_helpful_cards(
    catalog_path: Path = HELPFUL_CARDS_PATH,
    approvals_path: Path = HELPFUL_APPROVALS_PATH,
    hashtag_strategy_path: Path = HASHTAG_STRATEGY_PATH,
) -> dict[str, Any]:
    """Load cards only with approvals issued under the current quality policy."""
    try:
        catalog = json.loads(Path(catalog_path).read_text(encoding="utf-8"))
        approvals = json.loads(Path(approvals_path).read_text(encoding="utf-8"))
        hashtag_strategy = json.loads(
            Path(hashtag_strategy_path).read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise XScheduleError("reviewed helpful card catalog cannot be read") from exc
    cards = catalog.get("cards")
    approval_cards = approvals.get("cards")
    hashtag_rules = hashtag_strategy.get("cards")
    if catalog.get("version") != 1 or not isinstance(cards, list):
        raise XScheduleError("helpful card catalog is invalid")
    if (
        approvals.get("version") != 1
        or approvals.get("policy_version") != HELPFUL_QUALITY_POLICY_VERSION
        or not isinstance(approval_cards, Mapping)
    ):
        raise XScheduleError("helpful creative approvals are missing or obsolete")
    if catalog.get("content_policy_version") != ACTIVE_CONTENT_POLICY_VERSION:
        raise XScheduleError("helpful card catalog uses an obsolete content policy")
    if (
        hashtag_strategy.get("version") != 1
        or hashtag_strategy.get("policy_version") != ACTIVE_CONTENT_POLICY_VERSION
        or hashtag_strategy.get("maximum_hashtags_per_post") != 1
        or hashtag_strategy.get("placement") != "final_line"
        or not isinstance(hashtag_rules, Mapping)
    ):
        raise XScheduleError("helpful hashtag strategy is missing or obsolete")
    forbidden_tags = hashtag_strategy.get("forbidden_generic_tags")
    if not isinstance(forbidden_tags, list) or any(
        not isinstance(item, str) for item in forbidden_tags
    ):
        raise XScheduleError("helpful hashtag exclusions are invalid")
    try:
        publication_policy = load_publication_policy(PUBLICATION_POLICY_PATH)
        configured_minimum = int(publication_policy.get("minimum_reviewed_helpful_cards", 0))
    except (XGovernanceError, TypeError, ValueError) as exc:
        raise XScheduleError("reviewed helpful backlog policy is invalid") from exc
    if configured_minimum < MIN_REVIEWED_HELPFUL_CARDS:
        raise XScheduleError("reviewed helpful backlog policy is below the safety minimum")
    if len(cards) < configured_minimum:
        raise XScheduleError(
            f"reviewed helpful backlog requires at least {configured_minimum} cards"
        )
    merged_cards: list[dict[str, Any]] = []
    for value in cards:
        if not isinstance(value, Mapping):
            raise XScheduleError("helpful card catalog contains an invalid card")
        card_id = str(value.get("card_id", ""))
        approval = approval_cards.get(card_id)
        if not isinstance(approval, Mapping):
            raise XScheduleError(f"helpful card lacks quality approval: {card_id}")
        hashtag_rule = hashtag_rules.get(card_id)
        if not isinstance(hashtag_rule, Mapping):
            raise XScheduleError(f"helpful card lacks hashtag strategy: {card_id}")
        decision = str(hashtag_rule.get("decision", ""))
        reason = str(hashtag_rule.get("reason", "")).strip()
        configured_tag = hashtag_rule.get("tag")
        expected_hashtags = [] if configured_tag is None else [str(configured_tag)]
        if decision not in {"specific_search_tag", "no_exact_tag_control"} or not reason:
            raise XScheduleError(f"helpful card has an invalid hashtag decision: {card_id}")
        if decision == "specific_search_tag" and len(expected_hashtags) != 1:
            raise XScheduleError(f"helpful card requires one search tag: {card_id}")
        if decision == "no_exact_tag_control" and expected_hashtags:
            raise XScheduleError(f"helpful control card must not use a tag: {card_id}")
        if value.get("hashtags") != expected_hashtags:
            raise XScheduleError(f"helpful card hashtags diverge from strategy: {card_id}")
        if any(tag in forbidden_tags for tag in expected_hashtags):
            raise XScheduleError(f"helpful card uses a forbidden generic tag: {card_id}")
        merged = dict(value)
        merged["quality_approval"] = dict(approval)
        merged["hashtag_strategy_version"] = ACTIVE_CONTENT_POLICY_VERSION
        merged["hashtag_decision"] = decision
        merged["hashtag_reason"] = reason
        merged_cards.append(merged)
    retired_ids = set()
    restart_trial = publication_policy.get("restart_trial")
    if isinstance(restart_trial, Mapping):
        raw_evidence = restart_trial.get("retired_card_evidence", [])
        if not isinstance(raw_evidence, list) or any(
            not isinstance(item, Mapping)
            or item.get("status") != "posted_native"
            or not str(item.get("post_id", "")).isdigit()
            or not str(item.get("post_url", "")).startswith("https://x.com/torao_akanavi/status/")
            for item in raw_evidence
        ):
            raise XScheduleError("restart trial retired helpful-card evidence is invalid")
        raw_retired = [str(item.get("card_id", "")) for item in raw_evidence]
        if not isinstance(raw_retired, list) or any(
            not isinstance(item, str) or not item.strip() for item in raw_retired
        ):
            raise XScheduleError("restart trial retired helpful cards are invalid")
        retired_ids = set(raw_retired)
    merged_cards = [card for card in merged_cards if card["card_id"] not in retired_ids]
    if not merged_cards:
        raise XScheduleError("restart trial has no non-duplicate reviewed helpful cards")
    payload = dict(catalog)
    payload["quality_policy_version"] = HELPFUL_QUALITY_POLICY_VERSION
    payload["cards"] = merged_cards
    return payload


def validate_profit_trial_gate(
    now: datetime,
    *,
    start_date_value: str,
    end_date_value: str,
    monthly_budget_value: str,
) -> dict[str, str]:
    """Require a bounded, explicitly budgeted trial before any X API write.

    The gate is deliberately local and fail-closed.  The matching spend limit
    and disabled auto-recharge must still be configured in X Developer Console;
    this prevents the publisher from running with a broader local approval.
    """
    try:
        start_date = date.fromisoformat(start_date_value)
        end_date = date.fromisoformat(end_date_value)
    except ValueError as exc:
        raise XScheduleError("X profit trial start/end dates are not configured") from exc
    if end_date < start_date:
        raise XScheduleError("X profit trial end date precedes its start date")
    if (end_date - start_date).days + 1 > MAX_TRIAL_DAYS:
        raise XScheduleError("X profit trial exceeds the approved 28-day maximum")
    try:
        monthly_budget = Decimal(monthly_budget_value)
    except InvalidOperation as exc:
        raise XScheduleError("X approved monthly budget is invalid") from exc
    if not monthly_budget.is_finite() or monthly_budget <= 0:
        raise XScheduleError("X approved monthly budget must be positive")
    if monthly_budget > MAX_APPROVED_MONTHLY_BUDGET_USD:
        raise XScheduleError("X approved monthly budget exceeds USD 3.00")
    local_date = now.astimezone(JST).date()
    if local_date < start_date:
        raise XScheduleError("X profit trial has not started")
    if local_date > end_date:
        raise XScheduleError("X profit trial has ended; profit review is required")
    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "monthly_budget_usd": format(monthly_budget, ".2f"),
    }


def _atomic_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _product_id(url: str) -> str:
    parsed = urlparse(url)
    parts = [part for part in parsed.path.split("/") if part]
    if parsed.scheme != "https" or parsed.netloc.lower() != "item.rakuten.co.jp" or len(parts) < 2:
        raise XScheduleError("manifest product URL is not a canonical Rakuten item URL")
    return "/".join(parts[:2]).lower()


def _canonical_product_url(url: str) -> str:
    return f"https://item.rakuten.co.jp/{_product_id(url)}"


def build_promo_copy(candidate: Mapping[str, Any]) -> str:
    label = str(candidate.get("short_product_label", "")).strip()
    raw_checkpoints = candidate.get("purchase_checkpoints", "")
    if isinstance(raw_checkpoints, (list, tuple)):
        checkpoint_values = [str(item) for item in raw_checkpoints]
    else:
        checkpoint_values = str(raw_checkpoints).replace(",", " ").replace("・", " ").split()
    checkpoints = [
        value.strip(" ・、,")
        for value in checkpoint_values
        if value.strip(" ・、,")
    ][:3]
    if not label or len(checkpoints) < 2:
        raise XScheduleError("promotion candidate lacks a product label or purchase checkpoints")
    checks = "・".join(checkpoints)
    category = str(candidate.get("product_type", "")).strip().lower()
    if category in {"baby_care", "baby_skincare", "baby_bath"}:
        scene = "赤ちゃんに使うものだから"
    elif category in {"feeding", "nursing", "baby_food"}:
        scene = "授乳や食事で使うものだから"
    elif category in {"sleep", "bedding", "swaddle"}:
        scene = "毎日のねんねで使うものだから"
    elif category in {"outing", "travel", "stroller"}:
        scene = "子連れ外出で使うものだから"
    else:
        scene = "育児で繰り返し使うものだから"
    identity = str(
        candidate.get("normalized_url") or candidate.get("product_url") or label
    ).encode("utf-8")
    hooks = (
        f"{label}選び、最初に比べたい3項目。",
        f"{label}で迷ったら、まず確認したい3項目。",
        f"買う前に見落としたくない、{label}の3チェック。",
    )
    hook = hooks[int(hashlib.sha256(identity).hexdigest()[:2], 16) % len(hooks)]
    return (
        f"{hook}\n"
        f"見るのは「{checks}」。{scene}、使う場面に合うかを先に確認しました。\n"
        "#育児グッズ #PR"
    )


def snapshot_from_manifest(
    manifest: Mapping[str, Any],
    *,
    recent_promoted_product_ids: tuple[str, ...] = (),
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    policy = dict(policy or load_publication_policy(PUBLICATION_POLICY_PATH))
    audience = policy.get("promotion_audience")
    if not isinstance(audience, Mapping):
        raise XScheduleError("X promotion audience policy is missing")
    day = str(manifest.get("routine_date_jst", ""))
    try:
        date.fromisoformat(day)
    except ValueError as exc:
        raise XScheduleError("manifest routine date is invalid") from exc
    slots = manifest.get("slots")
    if not isinstance(slots, Mapping):
        raise XScheduleError("manifest slots are missing")
    candidates = []
    for slot in ("morning", "noon", "evening"):
        value = slots.get(slot)
        if not isinstance(value, Mapping):
            raise XScheduleError(f"manifest slot is missing: {slot}")
        candidate = value.get("candidate")
        if not isinstance(candidate, Mapping):
            continue
        quality = candidate.get("quality")
        quality = quality if isinstance(quality, Mapping) else {}
        errors = quality.get("errors", [])
        if not isinstance(errors, list):
            errors = ["invalid_quality_errors"]
        audience_fit, audience_reason = promotion_audience_fit(candidate, policy)
        review_reasons = [str(item) for item in errors if str(item).strip()]
        if audience_reason:
            review_reasons.append(audience_reason)
        product_url = _canonical_product_url(
            str(candidate.get("normalized_url") or candidate.get("product_url") or "")
        )
        content_hash = str(candidate.get("content_hash", "")).strip()
        if not re.fullmatch(r"[0-9a-fA-F]{64}", content_hash):
            review_reasons.append("content_hash_invalid")
        candidates.append(
            {
                "slot": slot,
                "product_id": _product_id(product_url),
                "product_url": product_url,
                "title": str(candidate.get("title", "")),
                "category": str(candidate.get("product_type", "")),
                "product_name": str(candidate.get("product_name", "")),
                "product_type": str(candidate.get("product_type", "")),
                "content_hash": content_hash,
                "room_content_id": room_content_id(
                    routine_date=day,
                    slot=slot,
                    product_url=product_url,
                    content_hash=content_hash,
                ),
                "audience_profile_id": str(audience.get("profile_id", "")),
                "audience_fit": audience_fit,
                "quality_score": int(quality.get("score", 0)),
                "ready": (
                    value.get("status") == "ready"
                    and quality.get("status") == "passed"
                    and audience_fit
                    and not review_reasons
                ),
                "review_reasons": review_reasons,
                "promo_copy": build_promo_copy(candidate),
            }
        )
    return {
        "version": 1,
        "plan_date": day,
        "recent_promoted_product_ids": list(recent_promoted_product_ids),
        "room_candidates": candidates,
    }


def helpful_snapshot(day: date, cards_payload: Mapping[str, Any]) -> dict[str, Any]:
    cards = cards_payload.get("cards")
    if cards_payload.get("version") != 1 or not isinstance(cards, list):
        raise XScheduleError("helpful card catalog is invalid")
    return {
        "version": 1,
        "plan_date": day.isoformat(),
        "recent_promoted_product_ids": [],
        "recent_helpful_content_hashes": [],
        "helpful_cards": cards,
    }


def recent_plan_history(state_root: Path, *, before: date) -> tuple[tuple[str, ...], tuple[str, ...]]:
    promoted: list[str] = []
    helpful_hashes: list[str] = []
    plans_dir = Path(state_root) / "plans"
    if not plans_dir.is_dir():
        return (), ()
    for path in sorted(plans_dir.glob("*.json"), reverse=True)[:30]:
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            plan_day = date.fromisoformat(str(value.get("plan_date", "")))
        except (OSError, json.JSONDecodeError, ValueError):
            raise XScheduleError("stored X plan history is invalid")
        if plan_day >= before:
            continue
        binding = value.get("binding")
        if value.get("content_kind") == "promotion" and isinstance(binding, Mapping):
            promoted.append(str(binding.get("product_id", "")))
        if value.get("content_kind") == "helpful":
            helpful_hashes.append(str(value.get("helpful_content_hash", "")))
    return (
        tuple(item for item in promoted if item),
        tuple(item for item in helpful_hashes if item),
    )


def store_immutable(path: Path, value: Mapping[str, Any], *, id_field: str) -> dict[str, Any]:
    if path.is_file():
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing.get(id_field) != value.get(id_field):
            raise XScheduleError(f"immutable {path.name} conflicts with the current input")
        return existing
    _atomic_json(path, value)
    return dict(value)


def acquire_release_claim(path: Path, plan: Mapping[str, Any]) -> dict[str, Any]:
    claim = {
        "version": 1,
        "claim_id": hashlib.sha256(
            f"{plan['idempotency_key']}:{plan['plan_id']}".encode("utf-8")
        ).hexdigest()[:24],
        "state": "claimed",
        "idempotency_key": plan["idempotency_key"],
        "plan_id": plan["plan_id"],
        "claimed_at": datetime.now(tz=JST).isoformat(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    except FileExistsError:
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing.get("plan_id") != plan.get("plan_id"):
            raise XScheduleError("release claim conflicts with the immutable plan")
        return existing
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(claim, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")
    return claim


def posted_database_evidence(
    database_path: Path,
    *,
    day: str,
    slot: str,
    product_url: str,
) -> dict[str, str]:
    uri = f"file:{Path(database_path).resolve().as_posix()}?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
            connection.row_factory = sqlite3.Row
            with closing(
                connection.execute(
                    """
                    SELECT s.status, s.normalized_url, a.attempt_id, a.status AS attempt_status
                    FROM slots s
                    JOIN post_attempts a
                      ON a.routine_date = s.routine_date AND a.slot = s.slot
                    WHERE s.routine_date = ? AND s.slot = ?
                    ORDER BY a.created_at DESC, a.rowid DESC LIMIT 1
                    """,
                    (day, slot),
                )
            ) as cursor:
                row = cursor.fetchone()
    except sqlite3.Error as exc:
        raise XScheduleError("ROOM operations database could not be read") from exc
    if row is None or row["status"] != "posted" or row["attempt_status"] != "posted":
        raise XScheduleError("matching ROOM slot is not posted")
    if str(row["normalized_url"]) != product_url:
        raise XScheduleError("posted ROOM slot does not match the prepared product")
    return {
        "status": "posted",
        "slot": slot,
        "product_url": product_url,
        "posted_evidence_id": str(row["attempt_id"]),
    }


def in_publish_window(now: datetime, plan: Mapping[str, Any]) -> bool:
    return publication_window_state(now, plan)["state"] == "open"


def publication_window_state(now: datetime, plan: Mapping[str, Any]) -> dict[str, str]:
    """Return an explicit schedule state; a missed window is never "planned"."""
    local = now.astimezone(JST)
    if str(plan.get("plan_date")) != local.date().isoformat():
        return {"state": "wrong_day", "start": "", "end": ""}
    if plan.get("content_kind") == "promotion":
        binding = plan.get("binding")
        if not isinstance(binding, Mapping) or binding.get("slot") not in PROMO_SLOT_TIMES:
            return {"state": "invalid_plan", "start": "", "end": ""}
        target = PROMO_SLOT_TIMES[str(binding["slot"])]
    elif plan.get("content_kind") == "helpful":
        target = HELPFUL_TIMES.get(local.weekday())
        if target is None:
            return {"state": "invalid_plan", "start": "", "end": ""}
    else:
        return {"state": "invalid_plan", "start": "", "end": ""}
    start = datetime.combine(local.date(), target, tzinfo=JST)
    end = start + timedelta(minutes=WINDOW_MINUTES)
    state = "waiting" if local < start else "open" if local < end else "missed"
    return {"state": state, "start": start.isoformat(), "end": end.isoformat()}


def prepare_daily_plan(
    *,
    now: datetime,
    manifest: Mapping[str, Any] | None,
    cards_payload: Mapping[str, Any] | None,
    state_root: Path = X_STATE_ROOT,
    policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    day = now.astimezone(JST).date()
    plan_path = Path(state_root) / "plans" / f"{day.isoformat()}.json"
    if plan_path.is_file():
        try:
            existing = json.loads(plan_path.read_text(encoding="utf-8"))
            _require_plan_integrity(existing)
        except (OSError, json.JSONDecodeError, XContentPlanError) as exc:
            raise XScheduleError("stored daily X plan failed integrity validation") from exc
        if existing.get("content_policy_version") != ACTIVE_CONTENT_POLICY_VERSION:
            raise XScheduleError("stored daily X plan uses a legacy content policy")
        return existing
    promoted, helpful_hashes = recent_plan_history(Path(state_root), before=day)
    if day.weekday() in PROMO_WEEKDAYS:
        if manifest is None:
            raise XScheduleError("promotion day requires today's ROOM manifest")
        snapshot = snapshot_from_manifest(
            manifest,
            recent_promoted_product_ids=promoted,
            policy=policy,
        )
    else:
        if cards_payload is None:
            raise XScheduleError("helpful day requires the reviewed card catalog")
        snapshot = helpful_snapshot(day, cards_payload)
        snapshot["recent_helpful_content_hashes"] = list(helpful_hashes)
    try:
        plan = plan_x_content(snapshot)
    except XContentPlanError as exc:
        raise XScheduleError(str(exc)) from exc
    if plan.get("content_kind") == "promotion":
        binding = plan.get("binding")
        slot = str(binding.get("slot", "")) if isinstance(binding, Mapping) else ""
        due = ROOM_SLOT_DUE_TIMES.get(slot)
        if due is None or now.astimezone(JST).time().replace(tzinfo=None) >= due:
            raise XScheduleError("promotion plan was not prepared before its ROOM slot")
    elif publication_window_state(now, plan)["state"] == "missed":
        raise XScheduleError("helpful plan cannot be created after its publication window")
    return store_immutable(plan_path, plan, id_field="plan_id")


def release_promotion_from_evidence(
    plan: Mapping[str, Any],
    *,
    database_path: Path,
    room_detail_lookup: Callable[[str], Mapping[str, str]],
    state_root: Path = X_STATE_ROOT,
) -> dict[str, Any]:
    binding = plan.get("binding")
    if not isinstance(binding, Mapping):
        raise XScheduleError("promotion binding is missing")
    day = str(plan["plan_date"])
    release_path = Path(state_root) / "releases" / f"{day}.json"
    if release_path.is_file():
        return json.loads(release_path.read_text(encoding="utf-8"))
    evidence = posted_database_evidence(
        database_path,
        day=day,
        slot=str(binding["slot"]),
        product_url=str(binding["product_url"]),
    )
    room_evidence = room_detail_lookup(str(binding["product_url"]))
    evidence.update(
        {
            "product_id": str(binding["product_id"]),
            "room_detail_url": str(room_evidence.get("room_detail_url", "")),
            "room_detail_product_url": str(room_evidence.get("product_url", "")),
        }
    )
    claim = acquire_release_claim(
        Path(state_root) / "release-claims" / f"{day}.json", plan
    )
    try:
        release = release_promotion(plan, evidence, durable_claim=claim)
    except XContentPlanError as exc:
        raise XScheduleError(str(exc)) from exc
    return store_immutable(release_path, release, id_field="release_id")


def publish_scheduled_document(
    document: Mapping[str, Any],
    *,
    now: datetime,
    state_root: Path,
    media_path: Path | None,
    token_store_path: Path,
    client_id: str,
    client_secret: str,
    publication_policy: Mapping[str, Any],
    publication_control_path: Path,
) -> dict[str, Any]:
    if not in_publish_window(now, document):
        raise XScheduleError("current time is outside the scheduled X publication window")
    validate_publication_control(
        publication_control_path,
        publication_policy,
        now=now,
    )
    store = DpapiTokenStore(token_store_path)
    bundle = store.load()
    client = XApiClient()
    refreshed = client.refresh_token(
        bundle, client_id=client_id, client_secret=client_secret, now=now.astimezone(timezone.utc)
    )
    if refreshed != bundle:
        store.save(refreshed)
    return publish_document(
        document,
        state_dir=state_root,
        client=client,
        access_token=refreshed.access_token,
        media_path=media_path,
        today=now.astimezone(JST).date(),
        publication_policy=publication_policy,
        metrics_store_root=Path(state_root).parent / "growth-metrics",
    )


def _helpful_media_path(plan: Mapping[str, Any], cards_payload: Mapping[str, Any]) -> Path:
    card = plan.get("card")
    if not isinstance(card, Mapping):
        raise XScheduleError("helpful plan card is missing")
    card_id = str(card.get("card_id", ""))
    for item in cards_payload.get("cards", []):
        if isinstance(item, Mapping) and str(item.get("card_id", "")) == card_id:
            approval = item.get("quality_approval")
            if not isinstance(approval, Mapping):
                raise XScheduleError("helpful visual lacks quality approval")
            expected_hash = str(approval.get("visual_sha256", "")).lower()
            if expected_hash != str(card.get("visual_sha256", "")).lower():
                raise XScheduleError("helpful visual approval does not match the plan")
            value = Path(str(item.get("visual_path", "")))
            path = value if value.is_absolute() else PROJECT_ROOT / value
            if not path.is_file():
                raise XScheduleError("reviewed helpful visual is missing")
            actual_hash = hashlib.sha256(path.read_bytes()).hexdigest()
            if actual_hash != expected_hash:
                raise XScheduleError("reviewed helpful visual hash does not match")
            return path
    raise XScheduleError("helpful plan card is missing from the reviewed catalog")


def run_once(*, now: datetime, apply: bool) -> dict[str, Any]:
    from local_room_worker import github_headers, github_token
    from room_orchestrator_worker import fetch_latest_manifest
    from room_x_room_evidence import find_room_detail_for_product

    local = now.astimezone(JST)
    publication_policy = load_publication_policy(PUBLICATION_POLICY_PATH)
    restart_trial = publication_policy.get("restart_trial")
    if not isinstance(restart_trial, Mapping):
        raise XScheduleError("X restart trial policy is missing")
    try:
        restart_start = date.fromisoformat(str(restart_trial.get("start_date", "")))
        restart_end = date.fromisoformat(str(restart_trial.get("end_date", "")))
    except ValueError as exc:
        raise XScheduleError("X restart trial dates are invalid") from exc
    if local.date() < restart_start:
        return {"status": "trial_not_started", "start_date": restart_start.isoformat()}
    if local.date() > restart_end:
        return {"status": "trial_complete", "end_date": restart_end.isoformat()}
    active_weekdays = restart_trial.get("active_weekdays")
    if not isinstance(active_weekdays, list) or any(
        isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 6
        for value in active_weekdays
    ):
        raise XScheduleError("X restart trial weekdays are invalid")
    if local.weekday() not in active_weekdays:
        return {
            "status": "not_scheduled",
            "reason": "data-driven helpful-only restart cadence",
        }
    if local.weekday() in PROMO_WEEKDAYS:
        raise XScheduleError("X promotions remain held during the helpful-only restart trial")
    if apply:
        validate_publication_control(
            PUBLICATION_CONTROL_PATH,
            publication_policy,
            now=local,
        )
        validate_profit_trial_gate(
            local,
            start_date_value=os.environ.get("X_TRIAL_START_DATE", ""),
            end_date_value=os.environ.get("X_TRIAL_END_DATE", ""),
            monthly_budget_value=os.environ.get("X_APPROVED_MONTHLY_BUDGET_USD", ""),
        )
    cards_payload = None
    manifest = None
    existing_plan_path = X_STATE_ROOT / "plans" / f"{local.date().isoformat()}.json"
    if local.weekday() not in PROMO_WEEKDAYS:
        cards_payload = load_reviewed_helpful_cards()
    elif not existing_plan_path.is_file():
        import requests

        with requests.Session() as session:
            _, manifest = fetch_latest_manifest(
                session,
                headers=github_headers(github_token()),
                now=local,
                workflow_file=ROOM_GENERATION_WORKFLOW,
                artifact_name_prefix=ROOM_GENERATION_ARTIFACT_PREFIX,
            )
    plan = prepare_daily_plan(
        now=local,
        manifest=manifest,
        cards_payload=cards_payload,
        state_root=X_STATE_ROOT,
        policy=publication_policy,
    )
    window = publication_window_state(local, plan)
    if window["state"] == "waiting":
        return {
            "status": "planned_waiting",
            "plan_id": plan["plan_id"],
            "window_start": window["start"],
            "window_end": window["end"],
        }
    if window["state"] != "open":
        return {
            "status": "window_missed",
            "plan_id": plan["plan_id"],
            "window_start": window["start"],
            "window_end": window["end"],
        }
    document: Mapping[str, Any] = plan
    media_path = None
    if plan.get("content_kind") == "promotion":
        document = release_promotion_from_evidence(
            plan,
            database_path=DATABASE_PATH,
            room_detail_lookup=lambda product_url: find_room_detail_for_product(
                product_url,
                profile_dir=STATE_ROOT / "chrome-profile",
                profile_lock_path=STATE_ROOT / "chrome-profile.lock",
                headless=True,
            ),
        )
    else:
        assert cards_payload is not None
        media_path = _helpful_media_path(plan, cards_payload)
    if not apply:
        return {
            "status": "ready_not_published",
            "document_id": document.get("release_id") or document.get("plan_id"),
        }
    return publish_scheduled_document(
        document,
        now=local,
        state_root=X_STATE_ROOT,
        media_path=media_path,
        token_store_path=TOKEN_STORE_PATH,
        client_id=os.environ.get("X_OAUTH_CLIENT_ID", ""),
        client_secret=os.environ.get("X_OAUTH_CLIENT_SECRET", ""),
        publication_policy=publication_policy,
        publication_control_path=PUBLICATION_CONTROL_PATH,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare and publish the scheduled reviewed X content")
    parser.add_argument("--apply", action="store_true", help="allow the official X API create call")
    args = parser.parse_args()
    try:
        result = run_once(now=datetime.now(tz=JST), apply=args.apply)
    except (
        XScheduleError,
        XContentPlanError,
        XApiError,
        XPublishError,
        XGovernanceError,
    ) as exc:
        print(json.dumps({"status": "stopped", "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 2 if result.get("status") == "window_missed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
