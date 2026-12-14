from __future__ import annotations

import json
import hashlib
from datetime import date
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from room_x_api import XApiError, XPostResultUncertain
from room_x_content_planner import _plan_id, plan_x_content, release_promotion
from room_x_publisher import XPublishError, publish_document
from room_x_governance import load_publication_policy


POLICY = load_publication_policy(
    Path(__file__).resolve().parents[1] / "config" / "room-x-publication-policy.json"
)
TEST_PROMOTION_POLICY = {
    **POLICY,
    "promotion_release_mode": "test_reviewed_v3_packet",
}
PROMO_MEDIA_BYTES = b"reviewed-v3-promotion-visual"
HELPFUL_MEDIA_BYTES = b"reviewed-v3-helpful-visual"


class FakeClient:
    def __init__(self, *, uncertain: bool = False):
        self.uncertain = uncertain
        self.uploads: list[Path] = []
        self.metadata: list[dict[str, str]] = []
        self.posts: list[dict[str, object]] = []

    def upload_image(self, access_token: str, path: Path) -> str:
        self.uploads.append(path)
        return "media-1"

    def create_media_metadata(self, access_token: str, **payload) -> None:
        self.metadata.append(payload)

    def create_post(self, access_token: str, **payload):
        self.posts.append(payload)
        if self.uncertain:
            raise XPostResultUncertain("uncertain")
        return {"id": "123456789"}


class RejectingMetadataClient(FakeClient):
    def create_media_metadata(self, access_token: str, **payload) -> None:
        raise XApiError("ALT rejected")


def promotion_document(day: date) -> dict[str, object]:
    plan = plan_x_content(
        {
            "version": 1,
            "plan_date": day.isoformat(),
            "recent_promoted_product_ids": [],
            "room_candidates": [
                {
                    "slot": "morning",
                    "product_id": "shop/item",
                    "product_url": "https://item.rakuten.co.jp/shop/item",
                    "title": "対象商品",
                    "category": "育児用品",
                    "quality_score": 95,
                    "ready": True,
                    "review_reasons": [],
                    "promo_copy": "朝の準備を整えやすい育児用品です。 #PR",
                    "product_name": "ベビーカーバッグ",
                    "product_type": "stroller_storage",
                    "content_hash": "a" * 64,
                    "room_content_id": "room-content-1",
                    "audience_profile_id": "x-2-to-5-v1",
                    "audience_fit": True,
                }
            ],
        }
    )
    document = release_promotion(
        plan,
        {
            "status": "posted",
            "slot": "morning",
            "product_id": "shop/item",
            "product_url": "https://item.rakuten.co.jp/shop/item",
            "room_detail_product_url": "https://item.rakuten.co.jp/shop/item",
            "posted_evidence_id": "evidence-1",
            "room_detail_url": "https://room.rakuten.co.jp/tora_papa/1700000000000000",
        },
        durable_claim={
            "claim_id": "claim-1",
            "state": "claimed",
            "idempotency_key": plan["idempotency_key"],
            "plan_id": plan["plan_id"],
        },
    )
    document["promotion_creative_review"] = {
        "policy_version": "x-demand-proof-v3-20261204",
        "status": "approved",
        "professional_designer_reviewed": True,
        "product_id": document["binding"]["product_id"],
        "product_url": document["binding"]["product_url"],
        "copy_sha256": hashlib.sha256(document["copy"].encode("utf-8")).hexdigest(),
        "visual_sha256": hashlib.sha256(PROMO_MEDIA_BYTES).hexdigest(),
    }
    payload = dict(document)
    payload.pop("release_id", None)
    document["release_id"] = _plan_id(payload)
    return document


def promotion_visual(root: Path) -> Path:
    path = root / "promotion.png"
    path.write_bytes(PROMO_MEDIA_BYTES)
    return path


def helpful_document(day: date) -> dict[str, object]:
    return plan_x_content(
        {
            "version": 1,
            "plan_date": day.isoformat(),
            "recent_promoted_product_ids": [],
            "recent_helpful_content_hashes": [],
            "helpful_cards": [
                {
                    "card_id": "friday-1",
                    "pattern_id": "demand_proof_v3",
                    "hook": "朝の準備を一か所にまとめる工夫",
                    "points": ["前夜に袋を置く", "使った物を同じ場所へ戻す"],
                    "caution": "家庭の動線に合わせて無理なく調整してください。",
                    "question": None,
                    "hashtags": [],
                    "hashtag_strategy_version": "x-demand-proof-v3-20261204",
                    "hashtag_decision": "no_exact_tag_control",
                    "hashtag_reason": "No exact search tag is used in this fixture.",
                    "source_urls": ["https://example.org/source", "https://example.org/benchmark"],
                    "audience_profile_id": "x-2-to-5-v1",
                    "score": {"total": 24},
                    "alt_text": "父親と子どもが朝の持ち物を一か所にまとめるイラスト。",
                    "claims_reviewed": True,
                    "original_visual_ready": True,
                    "quality_approval": {
                        "policy_version": "x-demand-proof-v3-20261204",
                        "status": "approved",
                        "reviewed_at": "2026-12-04",
                        "visual_sha256": hashlib.sha256(HELPFUL_MEDIA_BYTES).hexdigest(),
                        "professional_designer_reviewed": True,
                        "visual_mode": "premium_editorial_gouache_papa",
                    },
                }
            ],
        }
    )


class RoomXPublisherTest(unittest.TestCase):
    def test_production_policy_holds_promotion_until_v3_visual_review(self) -> None:
        day = date(2026, 11, 14)  # Saturday
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            client = FakeClient()
            with self.assertRaisesRegex(XPublishError, "held until product-specific"):
                publish_document(
                    promotion_document(day),
                    state_dir=Path(temporary),
                    client=client,
                    access_token="secret",
                    today=day,
                    publication_policy=POLICY,
                    media_path=promotion_visual(Path(temporary)),
                )
        self.assertEqual(client.posts, [])

    def test_helpful_post_requires_and_uploads_reviewed_visual(self) -> None:
        day = date(2026, 11, 13)  # Friday
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            visual = Path(temporary) / "card.png"
            visual.write_bytes(HELPFUL_MEDIA_BYTES)
            client = FakeClient()
            result = publish_document(
                helpful_document(day),
                state_dir=Path(temporary) / "state",
                client=client,
                access_token="secret",
                media_path=visual,
                today=day,
                publication_policy=POLICY,
            )
        self.assertEqual(result["status"], "posted")
        self.assertEqual(client.posts[0]["media_ids"], ("media-1",))
        self.assertFalse(client.posts[0]["paid_partnership"])
        self.assertEqual(
            client.metadata,
            [
                {
                    "media_id": "media-1",
                    "alt_text": "父親と子どもが朝の持ち物を一か所にまとめるイラスト。",
                }
            ],
        )
        self.assertEqual(result["media_metadata_status"], "attached")
        self.assertEqual(
            result["alt_text_sha256"],
            hashlib.sha256(
                "父親と子どもが朝の持ち物を一か所にまとめるイラスト。".encode("utf-8")
            ).hexdigest(),
        )

    def test_helpful_alt_rejection_stops_before_post_creation(self) -> None:
        day = date(2026, 11, 13)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            visual = Path(temporary) / "card.png"
            visual.write_bytes(HELPFUL_MEDIA_BYTES)
            client = RejectingMetadataClient()
            with self.assertRaisesRegex(XPublishError, "ALT rejected"):
                publish_document(
                    helpful_document(day),
                    state_dir=Path(temporary) / "state",
                    client=client,
                    access_token="secret",
                    media_path=visual,
                    today=day,
                    publication_policy=POLICY,
                )
        self.assertEqual(client.posts, [])

    def test_duplicate_returns_receipt_without_second_api_call(self) -> None:
        day = date(2026, 11, 14)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            state = Path(temporary)
            first_client = FakeClient()
            media = promotion_visual(state)
            publish_document(
                promotion_document(day),
                state_dir=state,
                client=first_client,
                access_token="secret",
                today=day,
                publication_policy=TEST_PROMOTION_POLICY,
                media_path=media,
            )
            second_client = FakeClient()
            result = publish_document(
                promotion_document(day),
                state_dir=state,
                client=second_client,
                access_token="secret",
                today=day,
                publication_policy=TEST_PROMOTION_POLICY,
                media_path=media,
            )
        self.assertEqual(result["status"], "already_posted")
        self.assertTrue(result["evidence_verified"])
        self.assertEqual(second_client.posts, [])

    def test_existing_receipt_without_matching_posted_claim_stops(self) -> None:
        day = date(2026, 11, 14)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            state = Path(temporary)
            media = promotion_visual(state)
            publish_document(
                promotion_document(day),
                state_dir=state,
                client=FakeClient(),
                access_token="secret",
                today=day,
                publication_policy=TEST_PROMOTION_POLICY,
                media_path=media,
            )
            claim_path = next((state / "claims").glob("*.json"))
            claim = json.loads(claim_path.read_text(encoding="utf-8"))
            claim["post_id"] = "different"
            claim_path.write_text(json.dumps(claim), encoding="utf-8")
            client = FakeClient()
            with self.assertRaisesRegex(XPublishError, "do not prove one posted result"):
                publish_document(
                    promotion_document(day),
                    state_dir=state,
                    client=client,
                    access_token="secret",
                    today=day,
                    publication_policy=TEST_PROMOTION_POLICY,
                    media_path=media,
                )
            self.assertEqual(client.posts, [])

    def test_uncertain_result_blocks_automatic_retry(self) -> None:
        day = date(2026, 11, 14)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            state = Path(temporary)
            media = promotion_visual(state)
            with self.assertRaisesRegex(XPublishError, "uncertain"):
                publish_document(
                    promotion_document(day),
                    state_dir=state,
                    client=FakeClient(uncertain=True),
                    access_token="secret",
                    today=day,
                    publication_policy=TEST_PROMOTION_POLICY,
                    media_path=media,
                )
            with self.assertRaisesRegex(XPublishError, "user verification"):
                publish_document(
                    promotion_document(day),
                    state_dir=state,
                    client=FakeClient(),
                    access_token="secret",
                    today=day,
                    publication_policy=TEST_PROMOTION_POLICY,
                    media_path=media,
                )
            self.assertEqual(len(list((state / "uncertain").glob("*.json"))), 1)

    def test_wrong_day_fails_before_creating_claim(self) -> None:
        scheduled = date(2026, 11, 14)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            state = Path(temporary)
            media = promotion_visual(state)
            with self.assertRaisesRegex(XPublishError, "today"):
                publish_document(
                    promotion_document(scheduled),
                    state_dir=state,
                    client=FakeClient(),
                    access_token="secret",
                    today=date(2026, 11, 15),
                    publication_policy=TEST_PROMOTION_POLICY,
                    media_path=media,
                )
            self.assertFalse((state / "claims").exists())

    def test_tampered_promotion_release_fails_before_creating_claim(self) -> None:
        day = date(2026, 11, 14)
        document = promotion_document(day)
        document["copy"] = "差し替えられた本文 #PR"
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            state = Path(temporary)
            media = promotion_visual(state)
            with self.assertRaisesRegex(XPublishError, "integrity"):
                publish_document(
                    document,
                    state_dir=state,
                    client=FakeClient(),
                    access_token="secret",
                    today=day,
                    publication_policy=TEST_PROMOTION_POLICY,
                    media_path=media,
                )
            self.assertFalse((state / "claims").exists())

    def test_promotion_creative_must_match_exact_product_and_copy(self) -> None:
        day = date(2026, 11, 14)
        document = promotion_document(day)
        document["promotion_creative_review"]["product_id"] = "shop/other"
        payload = dict(document)
        payload.pop("release_id", None)
        document["release_id"] = _plan_id(payload)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            state = Path(temporary)
            with self.assertRaisesRegex(XPublishError, "does not match the product and copy"):
                publish_document(
                    document,
                    state_dir=state,
                    client=FakeClient(),
                    access_token="secret",
                    today=day,
                    publication_policy=TEST_PROMOTION_POLICY,
                    media_path=promotion_visual(state),
                )
            self.assertFalse((state / "claims").exists())

    def test_helpful_without_visual_fails_closed(self) -> None:
        day = date(2026, 11, 13)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            with self.assertRaisesRegex(XPublishError, "requires"):
                publish_document(
                    helpful_document(day),
                    state_dir=Path(temporary),
                    client=FakeClient(),
                    access_token="secret",
                    today=day,
                    publication_policy=POLICY,
                )

    def test_helpful_visual_hash_mismatch_fails_closed(self) -> None:
        day = date(2026, 11, 13)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            visual = Path(temporary) / "card.png"
            visual.write_bytes(b"tampered")
            with self.assertRaisesRegex(XPublishError, "hash does not match"):
                publish_document(
                    helpful_document(day),
                    state_dir=Path(temporary) / "state",
                    client=FakeClient(),
                    access_token="secret",
                    media_path=visual,
                    today=day,
                    publication_policy=POLICY,
                )


if __name__ == "__main__":
    unittest.main()
