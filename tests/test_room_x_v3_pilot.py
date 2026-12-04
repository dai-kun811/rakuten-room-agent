import json
import struct
import unittest
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "room-x-v3-pilot.json"
ACTIVE_CARDS_PATH = ROOT / "config" / "room-x-helpful-cards.json"


def png_dimensions(path: Path) -> tuple[int, int]:
    with path.open("rb") as handle:
        header = handle.read(24)
    if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"not a PNG: {path}")
    return struct.unpack(">II", header[16:24])


class RoomXV3PilotTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))

    def test_v3_is_active_for_future_generation(self) -> None:
        self.assertEqual(self.config["status"], "active_for_future_generation")
        self.assertEqual(self.config["activated_by_user_on"], "2026-12-04")
        self.assertFalse(
            self.config["content_mix_recommendation"]["requires_ceo_approval_before_activation"]
        )

    def test_audience_and_selection_gate_are_explicit(self) -> None:
        self.assertEqual(self.config["audience"]["min_age"], 2)
        self.assertEqual(self.config["audience"]["max_age"], 5)
        self.assertIn("体験談として書かない", self.config["audience"]["experience_rule"])
        self.assertGreaterEqual(self.config["selection_gate"]["minimum_total_score"], 20)

    def test_every_post_passes_demand_gate_and_uses_https_sources(self) -> None:
        minimum = self.config["selection_gate"]["minimum_total_score"]
        for post in self.config["pilot_posts"]:
            with self.subTest(post=post["post_id"]):
                self.assertGreaterEqual(post["score"]["total"], minimum)
                component_total = sum(
                    post["score"][name]
                    for name in self.config["selection_gate"]["dimensions"]
                )
                self.assertEqual(component_total, post["score"]["total"])
                self.assertGreaterEqual(
                    len(post["research_urls"]),
                    self.config["selection_gate"]["minimum_market_signals"],
                )
                for url in post["research_urls"]:
                    self.assertEqual(urlparse(url).scheme, "https")

    def test_promotion_eligibility_is_fail_closed(self) -> None:
        for post in self.config["pilot_posts"]:
            if post["promotion_eligible"]:
                self.assertEqual(post["product_type"], "kids_camera")
                self.assertIn("room_posted_binding", post["promotion_requires"])
                self.assertIn("paid_partnership_label", post["promotion_requires"])
            elif post["product_type"] not in {"non_commercial"}:
                self.assertTrue(post.get("promotion_block_reason"))

    def test_visual_contract_uses_mobile_readable_exact_overlay(self) -> None:
        visual = self.config["visual_system"]
        self.assertEqual(visual["canvas"], {"width": 1600, "height": 900})
        self.assertTrue(visual["exact_text_overlay"])
        self.assertTrue(visual["generated_text_in_background_forbidden"])
        self.assertGreaterEqual(visual["minimum_headline_px"], 56)
        self.assertLessEqual(visual["headline_max_japanese_chars"], 22)

    def test_rendered_pilot_has_expected_dimensions_and_manifest(self) -> None:
        post = next(
            item for item in self.config["pilot_posts"]
            if item["post_id"] == "proof-01-nursery-print"
        )
        image_path = ROOT / post["visual_path"]
        manifest_path = image_path.with_suffix(".manifest.json")
        self.assertTrue(image_path.is_file())
        self.assertEqual(png_dimensions(image_path), (1600, 900))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        self.assertEqual(manifest["post_id"], post["post_id"])
        self.assertEqual(manifest["status"], "approved_for_future_publication")
        self.assertEqual(manifest["alt_text"], post["alt_text"])
        self.assertEqual(manifest["exact_copy"]["labels"], ["未確認", "要対応", "保管"])

    def test_pop_variant_has_expected_dimensions_and_manifest(self) -> None:
        image_path = ROOT / "assets" / "x-v3" / "pilots" / "nursery-print-3way-pop.png"
        manifest_path = image_path.with_suffix(".manifest.json")
        self.assertTrue(image_path.is_file())
        self.assertEqual(png_dimensions(image_path), (1600, 900))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        self.assertEqual(manifest["post_id"], "proof-01-nursery-print")
        self.assertEqual(manifest["style"], "pop")
        self.assertEqual(manifest["exact_copy"]["labels"], ["未確認", "要対応", "保管"])

    def test_premium_papa_variant_matches_speaker_identity(self) -> None:
        image_path = ROOT / "assets" / "x-v3" / "pilots" / "nursery-print-3way-premium-papa.png"
        manifest_path = image_path.with_suffix(".manifest.json")
        background_path = ROOT / "assets" / "x-v3" / "backgrounds" / "nursery-print-premium-papa.png"
        self.assertTrue(background_path.is_file())
        self.assertTrue(image_path.is_file())
        self.assertEqual(png_dimensions(image_path), (1600, 900))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        self.assertEqual(manifest["visual_mode"], "premium_editorial_gouache_papa")
        self.assertEqual(manifest["speaker_identity"], "4歳前後の子を育てる父親")
        self.assertEqual(manifest["provenance"]["persona"], "papa")
        self.assertEqual(manifest["exact_copy"]["headline"], "「書いたのに未提出」を防ぐ")
        self.assertFalse(manifest["provenance"]["generated_text_in_background"])

    def test_primary_pilot_uses_reviewed_copy_and_no_hashtag(self) -> None:
        post = next(
            item for item in self.config["pilot_posts"]
            if item["post_id"] == "proof-01-nursery-print"
        )
        self.assertEqual(post["hashtags"], [])
        self.assertIsNone(post["question"])
        self.assertIn("次の行動", post["body"][0])
        self.assertIn("封筒3枚", post["body"][-1])
        self.assertEqual(
            post["visual_path"],
            "assets/x-v3/pilots/nursery-print-3way-premium-papa.png",
        )
        self.assertGreaterEqual(len(post["research_urls"]), 5)

    def test_active_catalog_matches_the_approved_primary_post(self) -> None:
        post = next(
            item for item in self.config["pilot_posts"]
            if item["post_id"] == "proof-01-nursery-print"
        )
        catalog = json.loads(ACTIVE_CARDS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(catalog["content_policy_version"], self.config["policy_version"])
        self.assertEqual(len(catalog["cards"]), 1)
        card = catalog["cards"][0]
        self.assertEqual(card["card_id"], post["post_id"])
        self.assertEqual(card["hook"], post["hook"])
        self.assertEqual(card["points"], post["body"])
        self.assertEqual(card["hashtags"], post["hashtags"])
        self.assertEqual(card["question"], post["question"])
        self.assertEqual(card["visual_path"], post["visual_path"])


if __name__ == "__main__":
    unittest.main()
