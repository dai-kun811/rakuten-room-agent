"""Fail-closed, offline planning for ROOM-linked X content.

This module plans content and validates release evidence.  It never connects to
X, never clicks the X UI, and never publishes a post.  Production delivery must
use a separately approved official X connection.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any, Mapping
from urllib.parse import urlparse


SLOTS = ("morning", "noon", "evening")
SLOT_ORDER = {slot: index for index, slot in enumerate(SLOTS)}
ACTIVE_CONTENT_POLICY_VERSION = "x-demand-proof-v3-20261204"
AUDIENCE_PROFILE_ID = "x-2-to-5-v1"
PROMO_WEEKDAYS = {1, 5}  # Tuesday, Saturday: five helpful / two promotion days.
HELPFUL_PATTERNS = (
    "demand_proof_v3",
    "buy_before_comparison_v3",
)
HELPFUL_PATTERN_BY_WEEKDAY = {
    0: "demand_proof_v3",
    2: "demand_proof_v3",
    3: "buy_before_comparison_v3",
    4: "demand_proof_v3",
    6: "buy_before_comparison_v3",
}
HELPFUL_QUALITY_POLICY_VERSION = ACTIVE_CONTENT_POLICY_VERSION
HELPFUL_HASHTAG_STRATEGY_VERSION = ACTIVE_CONTENT_POLICY_VERSION
MIN_PROMO_QUALITY = 85
MAX_X_TEXT_LENGTH = 280
FORBIDDEN_CLAIMS = (
    "絶対",
    "必ず",
    "最強",
    "治る",
    "完治",
    "確実に",
    "効果絶大",
    "発達に効く",
    "発達が早くなる",
    "頭が良くなる",
    "医師不要",
    "薬不要",
    "100%",
)
URL_PATTERN = re.compile(r"https?://[^\s]+")
OWN_ROOM_DETAIL_PATTERN = re.compile(r"^/tora_papa/\d+/?$")


class XContentPlanError(ValueError):
    """A fail-closed validation error."""


@dataclass(frozen=True)
class RoomCandidate:
    slot: str
    product_id: str
    product_url: str
    title: str
    category: str
    quality_score: int
    ready: bool
    review_reasons: tuple[str, ...]
    promo_copy: str
    product_name: str
    product_type: str
    content_hash: str
    room_content_id: str
    audience_profile_id: str
    audience_fit: bool


@dataclass(frozen=True)
class HelpfulCard:
    card_id: str
    pattern_id: str
    hook: str
    points: tuple[str, ...]
    caution: str
    question: str
    hashtags: tuple[str, ...]
    hashtag_strategy_version: str
    hashtag_decision: str
    hashtag_reason: str
    source_urls: tuple[str, ...]
    audience_profile_id: str
    demand_score: int
    claims_reviewed: bool
    original_visual_ready: bool
    creative_policy_version: str
    creative_review_status: str
    creative_reviewed_at: str
    visual_sha256: str
    professional_designer_reviewed: bool
    visual_mode: str
    alt_text: str


def _canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _text(value: Any, field: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise XContentPlanError(f"{field} is required")
    return text


def _https_url(value: Any, field: str) -> str:
    url = _text(value, field)
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise XContentPlanError(f"{field} must be a public HTTPS URL")
    return url


def _candidate(value: Mapping[str, Any]) -> RoomCandidate:
    if not isinstance(value, Mapping):
        raise XContentPlanError("each ROOM candidate must be an object")
    slot = str(value.get("slot", ""))
    if slot not in SLOT_ORDER:
        raise XContentPlanError("candidate slot is invalid")
    quality = value.get("quality_score")
    if isinstance(quality, bool) or not isinstance(quality, int) or not 0 <= quality <= 100:
        raise XContentPlanError("quality_score must be an integer from 0 to 100")
    ready = value.get("ready")
    if not isinstance(ready, bool):
        raise XContentPlanError("ready must be boolean")
    reasons = value.get("review_reasons", [])
    if not isinstance(reasons, list) or any(not str(item).strip() for item in reasons):
        raise XContentPlanError("review_reasons must be a list of non-empty values")
    promo_copy = _text(value.get("promo_copy"), "promo_copy")
    if "#PR" not in promo_copy:
        raise XContentPlanError("promo_copy must include #PR")
    if any(token in promo_copy for token in FORBIDDEN_CLAIMS):
        raise XContentPlanError("promo_copy contains a forbidden claim")
    if any(token in promo_copy.lower() for token in ("http://", "https://", "www.", "t.co/", "room.rakuten.co.jp")):
        raise XContentPlanError("promo_copy must not embed a URL before ROOM publication")
    if x_weighted_length(promo_copy) + 1 + 23 > MAX_X_TEXT_LENGTH:
        raise XContentPlanError("promo_copy leaves no room for the ROOM URL")
    return RoomCandidate(
        slot=slot,
        product_id=_text(value.get("product_id"), "product_id"),
        product_url=_https_url(value.get("product_url"), "product_url"),
        title=_text(value.get("title"), "title"),
        category=_text(value.get("category"), "category"),
        quality_score=quality,
        ready=ready,
        review_reasons=tuple(str(item).strip() for item in reasons),
        promo_copy=promo_copy,
        product_name=_text(value.get("product_name") or value.get("title"), "product_name"),
        product_type=_text(value.get("product_type") or value.get("category"), "product_type"),
        content_hash=_text(value.get("content_hash") or value.get("product_id"), "content_hash"),
        room_content_id=_text(
            value.get("room_content_id") or f"legacy-room:{value.get('product_id', '')}",
            "room_content_id",
        ),
        audience_profile_id=_text(
            value.get("audience_profile_id") or "legacy-unspecified",
            "audience_profile_id",
        ),
        audience_fit=value.get("audience_fit", True) is True,
    )


def _helpful_card(value: Mapping[str, Any]) -> HelpfulCard:
    if not isinstance(value, Mapping):
        raise XContentPlanError("each helpful card must be an object")
    pattern_id = str(value.get("pattern_id", ""))
    if pattern_id not in HELPFUL_PATTERNS:
        raise XContentPlanError("helpful pattern is invalid")
    points = value.get("points")
    if not isinstance(points, list) or not 2 <= len(points) <= 4:
        raise XContentPlanError("helpful points must contain two to four items")
    cleaned_points = tuple(_text(item, "helpful point") for item in points)
    source_urls = value.get("source_urls")
    if not isinstance(source_urls, list) or len(source_urls) < 2:
        raise XContentPlanError("helpful source_urls must contain market and engagement evidence")
    sources = tuple(_https_url(item, "helpful source URL") for item in source_urls)
    approval = value.get("quality_approval")
    if not isinstance(approval, Mapping):
        raise XContentPlanError("helpful card lacks a versioned quality approval")
    creative_policy_version = _text(
        approval.get("policy_version"), "creative policy version"
    )
    creative_review_status = _text(
        approval.get("status"), "creative review status"
    )
    creative_reviewed_at = _text(
        approval.get("reviewed_at"), "creative reviewed_at"
    )
    visual_sha256 = _text(approval.get("visual_sha256"), "visual_sha256").lower()
    professional_designer_reviewed = approval.get("professional_designer_reviewed") is True
    visual_mode = _text(approval.get("visual_mode"), "visual_mode")
    if creative_policy_version != HELPFUL_QUALITY_POLICY_VERSION:
        raise XContentPlanError("helpful card quality approval uses an obsolete policy")
    if creative_review_status != "approved":
        raise XContentPlanError("helpful card has not passed creative review")
    try:
        reviewed_on = date.fromisoformat(creative_reviewed_at)
    except ValueError as exc:
        raise XContentPlanError("creative reviewed_at must be an ISO date") from exc
    if reviewed_on < date(2026, 12, 4):
        raise XContentPlanError("helpful card creative review predates the current policy")
    if not re.fullmatch(r"[0-9a-f]{64}", visual_sha256):
        raise XContentPlanError("visual_sha256 must be a SHA-256 digest")
    question = str(value.get("question") or "").strip()
    caution = str(value.get("caution") or "").strip()
    raw_hashtags = value.get("hashtags", [])
    if (
        not isinstance(raw_hashtags, list)
        or len(raw_hashtags) > 1
        or any(not re.fullmatch(r"#[^\s#]+", str(item).strip()) for item in raw_hashtags)
    ):
        raise XContentPlanError("helpful hashtags must contain zero or one valid tag")
    hashtags = tuple(str(item).strip() for item in raw_hashtags)
    hashtag_strategy_version = _text(
        value.get("hashtag_strategy_version"), "hashtag strategy version"
    )
    hashtag_decision = _text(value.get("hashtag_decision"), "hashtag decision")
    hashtag_reason = _text(value.get("hashtag_reason"), "hashtag reason")
    if hashtag_strategy_version != HELPFUL_HASHTAG_STRATEGY_VERSION:
        raise XContentPlanError("helpful card hashtag strategy is obsolete")
    if hashtag_decision == "specific_search_tag":
        if len(hashtags) != 1:
            raise XContentPlanError("specific-search hashtag strategy requires one tag")
    elif hashtag_decision == "no_exact_tag_control":
        if hashtags:
            raise XContentPlanError("no-tag control strategy cannot include a hashtag")
    else:
        raise XContentPlanError("helpful card hashtag decision is invalid")
    audience_profile_id = _text(value.get("audience_profile_id"), "audience_profile_id")
    if audience_profile_id != AUDIENCE_PROFILE_ID:
        raise XContentPlanError("helpful card uses the wrong audience profile")
    score = value.get("score")
    if not isinstance(score, Mapping):
        raise XContentPlanError("helpful card demand score is missing")
    demand_score = score.get("total")
    if isinstance(demand_score, bool) or not isinstance(demand_score, int) or demand_score < 20:
        raise XContentPlanError("helpful card does not pass the demand score gate")
    alt_text = _text(value.get("alt_text"), "alt_text")
    card = HelpfulCard(
        card_id=_text(value.get("card_id"), "card_id"),
        pattern_id=pattern_id,
        hook=_text(value.get("hook"), "hook"),
        points=cleaned_points,
        caution=caution,
        question=question,
        hashtags=hashtags,
        hashtag_strategy_version=hashtag_strategy_version,
        hashtag_decision=hashtag_decision,
        hashtag_reason=hashtag_reason,
        source_urls=sources,
        audience_profile_id=audience_profile_id,
        demand_score=demand_score,
        claims_reviewed=value.get("claims_reviewed") is True,
        original_visual_ready=value.get("original_visual_ready") is True,
        creative_policy_version=creative_policy_version,
        creative_review_status=creative_review_status,
        creative_reviewed_at=creative_reviewed_at,
        visual_sha256=visual_sha256,
        professional_designer_reviewed=professional_designer_reviewed,
        visual_mode=visual_mode,
        alt_text=alt_text,
    )
    if not card.claims_reviewed:
        raise XContentPlanError("helpful claims must be reviewed")
    if not card.original_visual_ready:
        raise XContentPlanError("an original helpful visual is required")
    if not card.professional_designer_reviewed:
        raise XContentPlanError("helpful visual requires professional designer review")
    if card.visual_mode != "premium_editorial_gouache_papa":
        raise XContentPlanError("helpful visual does not use the approved premium mode")
    combined = "\n".join(
        item for item in (card.hook, *card.points, card.caution, card.question, *card.hashtags) if item
    )
    if any(token in combined for token in FORBIDDEN_CLAIMS):
        raise XContentPlanError("helpful card contains a forbidden claim")
    if "#PR" in combined or "http://" in combined or "https://" in combined:
        raise XContentPlanError("helpful copy must not contain promotion or links")
    if card.question and not card.question.endswith(("？", "?")):
        raise XContentPlanError("helpful question must be complete when used")
    if sum(combined.count(mark) for mark in ("？", "?")) > 1:
        raise XContentPlanError("helpful card may contain at most one question")
    return card


def render_helpful_copy(card: HelpfulCard) -> str:
    sections = [card.hook, *card.points]
    if card.caution:
        sections.append(card.caution)
    if card.question:
        sections.append(card.question)
    sections.extend(card.hashtags)
    text = "\n".join(sections)
    if x_weighted_length(text) > MAX_X_TEXT_LENGTH:
        raise XContentPlanError("helpful copy exceeds the X text limit")
    return text


def _plan_id(payload: Mapping[str, Any]) -> str:
    return _sha256(_canonical_bytes(payload))[:16]


def _require_plan_integrity(plan: Mapping[str, Any]) -> None:
    claimed_plan_id = str(plan.get("plan_id", ""))
    payload = dict(plan)
    payload.pop("plan_id", None)
    if not claimed_plan_id or _plan_id(payload) != claimed_plan_id:
        raise XContentPlanError("plan integrity check failed")


def _helpful_content_hash(card: HelpfulCard) -> str:
    return _sha256(
        _canonical_bytes(
            {
                "pattern_id": card.pattern_id,
                "hook": card.hook,
                "points": card.points,
                "caution": card.caution,
                "question": card.question,
                "hashtags": card.hashtags,
            }
        )
    )


def x_weighted_length(text: str) -> int:
    """Return a conservative X-compatible weighted length.

    URLs count as 23 characters. ASCII and X's common single-weight Unicode
    ranges count as one; other code points, including Japanese and emoji, count
    as two. Uncommon characters therefore fail closed rather than overflowing.
    """

    def weighted_segment(segment: str) -> int:
        return sum(
            1
            if ord(character) <= 0x10FF
            or 0x2000 <= ord(character) <= 0x200D
            or 0x2010 <= ord(character) <= 0x201F
            or 0x2032 <= ord(character) <= 0x2037
            else 2
            for character in segment
        )

    length = 0
    position = 0
    for match in URL_PATTERN.finditer(text):
        length += weighted_segment(text[position : match.start()])
        length += 23
        position = match.end()
    return length + weighted_segment(text[position:])


def plan_x_content(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    """Create an immutable offline daily plan from a validated snapshot."""

    if not isinstance(snapshot, Mapping):
        raise XContentPlanError("snapshot must be an object")
    if snapshot.get("version") != 1:
        raise XContentPlanError("snapshot version must be 1")
    try:
        plan_date = date.fromisoformat(str(snapshot.get("plan_date")))
    except ValueError as exc:
        raise XContentPlanError("plan_date must be YYYY-MM-DD") from exc

    recent_ids = snapshot.get("recent_promoted_product_ids", [])
    if not isinstance(recent_ids, list):
        raise XContentPlanError("recent_promoted_product_ids must be a list")
    recent = {str(item) for item in recent_ids}

    if plan_date.weekday() in PROMO_WEEKDAYS:
        raw_candidates = snapshot.get("room_candidates")
        if not isinstance(raw_candidates, list):
            raise XContentPlanError("room_candidates must be a list")
        candidates = [_candidate(item) for item in raw_candidates]
        product_ids = [item.product_id for item in candidates]
        if len(product_ids) != len(set(product_ids)):
            raise XContentPlanError("room candidates must use unique product IDs")
        eligible = [
            item
            for item in candidates
            if item.ready
            and not item.review_reasons
            and item.quality_score >= MIN_PROMO_QUALITY
            and item.product_id not in recent
            and item.audience_fit
        ]
        eligible.sort(key=lambda item: (SLOT_ORDER[item.slot], -item.quality_score, item.product_id))
        if not eligible:
            raise XContentPlanError("no eligible ROOM candidate for the promotional post")
        binding = next(
            {
                "slot": item.slot,
                "product_id": item.product_id,
                "product_url": item.product_url,
                "title": item.title,
                "category": item.category,
                "quality_score": item.quality_score,
                "promo_copy": item.promo_copy,
                "product_name": item.product_name,
                "product_type": item.product_type,
                "content_hash": item.content_hash,
                "room_content_id": item.room_content_id,
                "audience_profile_id": item.audience_profile_id,
                "audience_fit": item.audience_fit,
            }
            for item in eligible
        )
        plan: dict[str, Any] = {
            "version": 1,
            "content_policy_version": ACTIVE_CONTENT_POLICY_VERSION,
            "plan_date": plan_date.isoformat(),
            "content_kind": "promotion",
            "pattern_id": "promotion_pending_v3_creative_review",
            "prepared_before_room_publication": True,
            "binding": binding,
            "release_gate": "matching_room_ledger_posted",
            "target_release_delay_minutes": 10,
            "requires_pr_hashtag": True,
            "requires_paid_partnership_label": True,
            "delivery": {
                "automatic_publish": False,
                "status": "held_for_product_specific_v3_creative_review",
                "required_controls": [
                    "paid_partnership_label",
                    "professional_designer_review",
                    "reviewed_visual_sha256",
                ],
            },
        }
    else:
        raw_cards = snapshot.get("helpful_cards")
        if not isinstance(raw_cards, list) or not raw_cards:
            raise XContentPlanError("helpful_cards must not be empty")
        cards = [_helpful_card(item) for item in raw_cards]
        card_ids = [item.card_id for item in cards]
        if len(card_ids) != len(set(card_ids)):
            raise XContentPlanError("helpful cards must use unique card IDs")
        raw_recent_hashes = snapshot.get("recent_helpful_content_hashes")
        if not isinstance(raw_recent_hashes, list):
            raise XContentPlanError("recent_helpful_content_hashes must be a list")
        recent_helpful_hashes = {str(item) for item in raw_recent_hashes}
        matching = sorted(
            (
                item
                for item in cards
                if _helpful_content_hash(item) not in recent_helpful_hashes
            ),
            key=lambda item: (-item.demand_score, item.card_id),
        )
        if not matching:
            raise XContentPlanError("no non-duplicate reviewed helpful card for the scheduled pattern")
        selected = matching[0]
        helpful_content_hash = _helpful_content_hash(selected)
        plan = {
            "version": 1,
            "content_policy_version": ACTIVE_CONTENT_POLICY_VERSION,
            "plan_date": plan_date.isoformat(),
            "content_kind": "helpful",
            "pattern_id": selected.pattern_id,
            "card": asdict(selected),
            "copy": render_helpful_copy(selected),
            "helpful_content_hash": helpful_content_hash,
            "release_gate": "reviewed_card_and_original_visual_ready",
            "requires_pr_hashtag": False,
            "requires_paid_partnership_label": False,
            "contains_room_link": False,
            "delivery": {
                "automatic_publish": False,
                "status": "official_x_connection_required",
            },
        }

    plan["idempotency_key"] = f"x-daily:{plan_date.isoformat()}"
    plan["plan_id"] = _plan_id(plan)
    return plan


def release_promotion(
    plan: Mapping[str, Any],
    evidence: Mapping[str, Any],
    *,
    durable_claim: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind a prepared promotional copy to exact posted ROOM evidence."""

    if not isinstance(plan, Mapping) or not isinstance(evidence, Mapping):
        raise XContentPlanError("plan and evidence must be objects")
    if not isinstance(durable_claim, Mapping):
        raise XContentPlanError("durable claim must be an object")
    _require_plan_integrity(plan)
    if plan.get("content_kind") != "promotion":
        raise XContentPlanError("release evidence is only valid for a promotional plan")
    claim_id = _text(durable_claim.get("claim_id"), "claim_id")
    if (
        durable_claim.get("state") != "claimed"
        or durable_claim.get("idempotency_key") != plan.get("idempotency_key")
        or durable_claim.get("plan_id") != plan.get("plan_id")
    ):
        raise XContentPlanError("an atomic durable claim for this plan is required")
    if evidence.get("status") != "posted":
        raise XContentPlanError("ROOM evidence must be posted")
    evidence_slot = str(evidence.get("slot", ""))
    evidence_product_id = str(evidence.get("product_id", ""))
    evidence_product_url = _https_url(evidence.get("product_url"), "evidence product_url")
    room_detail_product_url = _https_url(
        evidence.get("room_detail_product_url"),
        "room_detail_product_url",
    )
    posted_evidence_id = _text(evidence.get("posted_evidence_id"), "posted_evidence_id")
    room_detail_url = _https_url(evidence.get("room_detail_url"), "room_detail_url")
    parsed_room = urlparse(room_detail_url)
    if (
        parsed_room.netloc.lower() != "room.rakuten.co.jp"
        or parsed_room.params
        or parsed_room.query
        or parsed_room.fragment
        or not OWN_ROOM_DETAIL_PATTERN.fullmatch(parsed_room.path)
    ):
        raise XContentPlanError("room_detail_url must be the owned ROOM detail URL")

    binding = plan.get("binding")
    if not isinstance(binding, Mapping) or not (
        binding.get("slot") == evidence_slot
        and binding.get("product_id") == evidence_product_id
        and binding.get("product_url") == evidence_product_url
    ):
        raise XContentPlanError("ROOM evidence does not match a prepared binding")
    if room_detail_product_url != binding.get("product_url"):
        raise XContentPlanError("ROOM detail evidence does not match the prepared product")
    copy = f"{str(binding['promo_copy']).strip()}\n{room_detail_url}"
    if x_weighted_length(copy) > MAX_X_TEXT_LENGTH:
        raise XContentPlanError("released promotional copy exceeds the X text limit")
    release = {
        "version": 1,
        "content_policy_version": plan.get("content_policy_version"),
        "plan_id": plan.get("plan_id"),
        "plan_date": plan.get("plan_date"),
        "content_kind": "promotion",
        "binding": binding,
        "copy": copy,
        "room_detail_url": room_detail_url,
        "room_detail_product_url": room_detail_product_url,
        "posted_evidence_id": posted_evidence_id,
        "idempotency_key": plan.get("idempotency_key"),
        "durable_claim_id": claim_id,
        "release_gate": "passed",
        "requires_paid_partnership_label": True,
        "delivery": {
            "automatic_publish": False,
            "status": "official_x_connection_required",
            "required_controls": ["paid_partnership_label"],
        },
    }
    release["release_id"] = _plan_id(release)
    return release
