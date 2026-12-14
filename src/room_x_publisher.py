"""Fail-closed, exact-once publisher for reviewed ROOM-linked X documents."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Protocol

from room_x_api import DpapiTokenStore, XApiClient, XApiError, XPostResultUncertain
from room_x_content_planner import (
    ACTIVE_CONTENT_POLICY_VERSION,
    XContentPlanError,
    _plan_id,
    _require_plan_integrity,
)
from room_growth_metrics import GrowthMetricsError, record_x_publication
from room_operation_contract import JST
from room_x_governance import (
    XGovernanceError,
    load_publication_policy,
    validate_promotion_binding,
    validate_publication_control,
)


class PublisherClient(Protocol):
    def upload_image(self, access_token: str, path: Path) -> str: ...

    def create_media_metadata(
        self,
        access_token: str,
        *,
        media_id: str,
        alt_text: str,
    ) -> None: ...

    def create_post(
        self,
        access_token: str,
        *,
        text: str,
        paid_partnership: bool,
        media_ids: tuple[str, ...] = (),
    ) -> Mapping[str, Any]: ...


class XPublishError(RuntimeError):
    """A local release gate or durable-state failure."""


def _write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, path)


def _document_key(document: Mapping[str, Any]) -> str:
    key = str(document.get("idempotency_key", "")).strip()
    if not key.startswith("x-daily:"):
        raise XPublishError("document idempotency key is invalid")
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def _verified_existing_publication(
    claim_path: Path, receipt_path: Path, *, content_kind: str
) -> dict[str, Any]:
    try:
        claim = json.loads(claim_path.read_text(encoding="utf-8"))
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise XPublishError("existing X publication evidence cannot be verified") from exc
    post_id = str(receipt.get("post_id", "")).strip()
    if not (
        post_id
        and receipt.get("status") == "posted"
        and claim.get("state") == "posted"
        and str(claim.get("post_id", "")).strip() == post_id
        and receipt.get("content_kind") == content_kind
        and (
            content_kind != "helpful"
            or (
                claim.get("media_metadata_status") == "attached"
                and receipt.get("media_metadata_status") == "attached"
                and bool(str(receipt.get("alt_text_sha256", "")).strip())
                and receipt.get("alt_text_sha256") == claim.get("alt_text_sha256")
            )
        )
    ):
        raise XPublishError("existing X claim and receipt do not prove one posted result")
    if content_kind == "promotion" and receipt.get("paid_partnership") is not True:
        raise XPublishError("existing promotion receipt lacks Paid Partnership evidence")
    return {
        "status": "already_posted",
        "post_id": post_id,
        "evidence_verified": True,
    }


def _validate_document(
    document: Mapping[str, Any],
    *,
    today: date,
    media_path: Path | None,
    publication_policy: Mapping[str, Any],
) -> tuple[str, str, bool]:
    try:
        plan_date = date.fromisoformat(str(document.get("plan_date", "")))
    except ValueError as exc:
        raise XPublishError("document plan date is invalid") from exc
    if plan_date != today:
        raise XPublishError("only today's scheduled X document can be published")
    if publication_policy.get("active_content_policy_version") != ACTIVE_CONTENT_POLICY_VERSION:
        raise XPublishError("tracked X content policy is missing or obsolete")
    if (
        publication_policy.get("helpful_hashtag_strategy_version")
        != ACTIVE_CONTENT_POLICY_VERSION
    ):
        raise XPublishError("tracked X hashtag strategy is missing or obsolete")
    if document.get("content_policy_version") != ACTIVE_CONTENT_POLICY_VERSION:
        raise XPublishError("legacy X content is blocked from publication")
    kind = str(document.get("content_kind", ""))
    text = str(document.get("copy", "")).strip()
    if not text:
        raise XPublishError("document copy is empty")
    if kind == "promotion":
        if publication_policy.get("promotion_release_mode") == (
            "hold_until_product_specific_v3_copy_and_visual_are_reviewed"
        ):
            raise XPublishError(
                "promotion is held until product-specific v3 copy and visual are reviewed"
            )
        claimed_release_id = str(document.get("release_id", ""))
        release_payload = dict(document)
        release_payload.pop("release_id", None)
        if not claimed_release_id or _plan_id(release_payload) != claimed_release_id:
            raise XPublishError("promotion release integrity check failed")
        creative = document.get("promotion_creative_review")
        if not isinstance(creative, Mapping) or not (
            creative.get("policy_version") == ACTIVE_CONTENT_POLICY_VERSION
            and creative.get("status") == "approved"
            and creative.get("professional_designer_reviewed") is True
        ):
            raise XPublishError("promotion lacks a product-specific v3 creative review")
        binding = document.get("binding")
        if not isinstance(binding, Mapping):
            raise XPublishError("promotion release binding is missing")
        expected_copy_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if not (
            creative.get("product_id") == binding.get("product_id")
            and creative.get("product_url") == binding.get("product_url")
            and creative.get("copy_sha256") == expected_copy_hash
        ):
            raise XPublishError("promotion creative does not match the product and copy")
        expected_visual_hash = str(creative.get("visual_sha256", "")).lower()
        if media_path is None or not re.fullmatch(r"[0-9a-f]{64}", expected_visual_hash):
            raise XPublishError("promotion requires its reviewed v3 visual")
        try:
            actual_visual_hash = hashlib.sha256(Path(media_path).read_bytes()).hexdigest()
        except OSError as exc:
            raise XPublishError("promotion reviewed v3 visual cannot be read") from exc
        if actual_visual_hash != expected_visual_hash:
            raise XPublishError("promotion reviewed v3 visual hash does not match")
        if document.get("release_gate") != "passed":
            raise XPublishError("promotion release evidence has not passed")
        if not str(document.get("durable_claim_id", "")).strip() or not str(
            document.get("posted_evidence_id", "")
        ).strip():
            raise XPublishError("promotion release lacks durable claim or posted evidence")
        if document.get("room_detail_product_url") != binding.get("product_url"):
            raise XPublishError("promotion release product evidence does not match")
        if document.get("requires_paid_partnership_label") is not True or "#PR" not in text:
            raise XPublishError("promotion requires #PR and Paid Partnership disclosure")
        try:
            validate_promotion_binding(binding, publication_policy)
        except XGovernanceError as exc:
            raise XPublishError(str(exc)) from exc
        return kind, text, True
    if kind == "helpful":
        try:
            _require_plan_integrity(document)
        except XContentPlanError as exc:
            raise XPublishError(str(exc)) from exc
        card = document.get("card")
        if not isinstance(card, Mapping) or not (
            card.get("claims_reviewed") is True and card.get("original_visual_ready") is True
        ):
            raise XPublishError("helpful content is not reviewed and visual-ready")
        if not (
            card.get("creative_policy_version") == ACTIVE_CONTENT_POLICY_VERSION
            and card.get("creative_review_status") == "approved"
            and card.get("professional_designer_reviewed") is True
            and card.get("visual_mode") == "premium_editorial_gouache_papa"
            and card.get("hashtag_strategy_version") == ACTIVE_CONTENT_POLICY_VERSION
            and card.get("hashtag_decision")
            in {"specific_search_tag", "no_exact_tag_control"}
        ):
            raise XPublishError("helpful content lacks the active professional creative review")
        if media_path is None:
            raise XPublishError("helpful content requires its reviewed original visual")
        expected_visual_hash = str(card.get("visual_sha256", "")).lower()
        if not re.fullmatch(r"[0-9a-f]{64}", expected_visual_hash):
            raise XPublishError("helpful content has an invalid reviewed visual hash")
        try:
            actual_visual_hash = hashlib.sha256(Path(media_path).read_bytes()).hexdigest()
        except OSError as exc:
            raise XPublishError("helpful reviewed original visual cannot be read") from exc
        if actual_visual_hash != expected_visual_hash:
            raise XPublishError("helpful reviewed original visual hash does not match")
        if "#PR" in text or "http://" in text or "https://" in text:
            raise XPublishError("helpful content cannot contain promotion or links")
        return kind, text, False
    raise XPublishError("document content kind is unsupported")


def publish_document(
    document: Mapping[str, Any],
    *,
    state_dir: Path,
    client: PublisherClient,
    access_token: str,
    media_path: Path | None = None,
    today: date | None = None,
    publication_policy: Mapping[str, Any],
    metrics_store_root: Path | None = None,
) -> dict[str, Any]:
    current_day = today or date.today()
    kind, text, paid_partnership = _validate_document(
        document,
        today=current_day,
        media_path=media_path,
        publication_policy=publication_policy,
    )
    key = _document_key(document)
    root = Path(state_dir)
    claim_path = root / "claims" / f"{key}.json"
    receipt_path = root / "receipts" / f"{key}.json"
    uncertain_path = root / "uncertain" / f"{key}.json"
    if receipt_path.is_file():
        return _verified_existing_publication(
            claim_path, receipt_path, content_kind=kind
        )
    if uncertain_path.is_file():
        raise XPublishError("a prior X Post result is uncertain; user verification is required")
    claim_path.parent.mkdir(parents=True, exist_ok=True)
    claim = {
        "version": 1,
        "state": "claimed",
        "plan_date": str(document.get("plan_date")),
        "idempotency_key": str(document.get("idempotency_key")),
        "document_id": str(document.get("release_id") or document.get("plan_id") or ""),
        "content_kind": kind,
        "claimed_at": datetime.now(timezone.utc).isoformat(),
    }
    try:
        descriptor = os.open(claim_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    except FileExistsError as exc:
        raise XPublishError("an X publication claim already exists; automatic duplicate is stopped") from exc
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(claim, handle, ensure_ascii=False, sort_keys=True, indent=2)
        handle.write("\n")

    media_ids: tuple[str, ...] = ()
    alt_text_sha256 = ""
    try:
        if media_path is not None:
            media_id = client.upload_image(access_token, Path(media_path))
            media_ids = (media_id,)
            claim["state"] = "media_uploaded"
            claim["media_id"] = media_id
            _write_json(claim_path, claim)
            if kind == "helpful":
                card = document.get("card")
                if not isinstance(card, Mapping):
                    raise XPublishError("helpful Post card metadata is missing")
                alt_text = str(card.get("alt_text", "")).strip()
                if not alt_text:
                    raise XPublishError("helpful Post ALT text is missing")
                client.create_media_metadata(
                    access_token,
                    media_id=media_id,
                    alt_text=alt_text,
                )
                alt_text_sha256 = hashlib.sha256(alt_text.encode("utf-8")).hexdigest()
                claim["state"] = "media_metadata_attached"
                claim["media_metadata_status"] = "attached"
                claim["alt_text_sha256"] = alt_text_sha256
                _write_json(claim_path, claim)
        claim["state"] = "submitting"
        claim["submit_started_at"] = datetime.now(timezone.utc).isoformat()
        _write_json(claim_path, claim)
        result = client.create_post(
            access_token,
            text=text,
            paid_partnership=paid_partnership,
            media_ids=media_ids,
        )
    except XPostResultUncertain as exc:
        claim["state"] = "uncertain"
        claim["error"] = str(exc)
        _write_json(uncertain_path, claim)
        _write_json(claim_path, claim)
        raise XPublishError(str(exc)) from exc
    except (XApiError, OSError) as exc:
        claim["state"] = "failed_pre_submit_or_rejected"
        claim["error"] = str(exc)
        _write_json(claim_path, claim)
        raise XPublishError(str(exc)) from exc

    post_id = str(result.get("id", "")).strip()
    if not post_id:
        claim["state"] = "uncertain"
        claim["error"] = "X result did not contain a Post ID"
        _write_json(uncertain_path, claim)
        _write_json(claim_path, claim)
        raise XPublishError("X result did not contain a Post ID; automatic retry is stopped")
    receipt = {
        "version": 1,
        "status": "posted",
        "post_id": post_id,
        "post_url": f"https://x.com/i/web/status/{post_id}",
        "plan_date": str(document.get("plan_date")),
        "idempotency_key": str(document.get("idempotency_key")),
        "document_id": claim["document_id"],
        "content_kind": kind,
        "paid_partnership": paid_partnership,
        "posted_at": datetime.now(timezone.utc).isoformat(),
        "content_id": "x-" + hashlib.sha256(claim["document_id"].encode("utf-8")).hexdigest()[:20],
    }
    if kind == "helpful":
        receipt["media_metadata_status"] = "attached"
        receipt["alt_text_sha256"] = alt_text_sha256
    if kind == "promotion":
        binding = document.get("binding")
        assert isinstance(binding, Mapping)
        receipt["room_content_id"] = str(binding.get("room_content_id", ""))
    try:
        measurement = record_x_publication(
            document,
            receipt,
            store_root=metrics_store_root or (root / "growth-metrics"),
        )
        receipt["measurement_registry_status"] = measurement["status"]
    except (GrowthMetricsError, OSError) as exc:
        # The X post already exists at this point.  Record the local evidence
        # failure without raising, otherwise an operator may attempt a duplicate.
        receipt["measurement_registry_status"] = "failed"
        receipt["measurement_registry_error"] = type(exc).__name__
    _write_json(receipt_path, receipt)
    claim["state"] = "posted"
    claim["post_id"] = post_id
    _write_json(claim_path, claim)
    receipt["evidence_verified"] = True
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish one reviewed X document via the official API")
    parser.add_argument("--document", type=Path, required=True)
    parser.add_argument("--media", type=Path)
    parser.add_argument(
        "--state-dir",
        type=Path,
        default=Path(".local/room-worker/x-publisher"),
    )
    parser.add_argument(
        "--publication-policy",
        type=Path,
        default=Path("config/room-x-publication-policy.json"),
    )
    parser.add_argument(
        "--publication-control",
        type=Path,
        default=Path(".local/room-worker/x-publisher/publication-control.json"),
    )
    parser.add_argument(
        "--token-store",
        type=Path,
        default=Path(".local/room-worker/x-publisher/oauth-token.dpapi"),
    )
    args = parser.parse_args()
    try:
        document = json.loads(args.document.read_text(encoding="utf-8"))
        policy = load_publication_policy(args.publication_policy)
        validate_publication_control(
            args.publication_control,
            policy,
            now=datetime.now(tz=JST),
        )
        store = DpapiTokenStore(args.token_store)
        bundle = store.load()
        client = XApiClient()
        refreshed = client.refresh_token(
            bundle,
            client_id=os.environ.get("X_OAUTH_CLIENT_ID", ""),
            client_secret=os.environ.get("X_OAUTH_CLIENT_SECRET", ""),
        )
        if refreshed != bundle:
            store.save(refreshed)
        result = publish_document(
            document,
            state_dir=args.state_dir,
            client=client,
            access_token=refreshed.access_token,
            media_path=args.media,
            publication_policy=policy,
            metrics_store_root=args.state_dir.parent / "growth-metrics",
        )
    except (
        OSError,
        json.JSONDecodeError,
        XApiError,
        XPublishError,
        XGovernanceError,
    ) as exc:
        print(json.dumps({"status": "stopped", "reason": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
