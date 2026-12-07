import hashlib
import json
import struct
import unittest
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "room-x-v3-pilot.json"
PREMIUM_SERIES_CONFIG_PATH = ROOT / "config" / "room-x-v3-premium-series.json"
ACTIVE_CARDS_PATH = ROOT / "config" / "room-x-helpful-cards.json"


def png_dimensions(path: Path) -> tuple[int, int]:
    with path.open("rb") as handle:
        header = handle.read(24)
    if len(header) != 24 or header[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"not a PNG: {path}")
    return struct.unpack(">II", header[16:24])


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class RoomXV3PilotTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        cls.premium_series = json.loads(
            PREMIUM_SERIES_CONFIG_PATH.read_text(encoding="utf-8")
        )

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

    def test_every_post_uses_the_reviewed_single_tag_or_control_strategy(self) -> None:
        expected = {
            "proof-01-nursery-print": [],
            "compare-01-portable-toilet-seat": ["#トイトレ"],
            "compare-02-kids-camera": ["#キッズカメラ"],
            "compare-03-name-labels": ["#入園準備"],
            "proof-02-rainy-nursery": [],
        }
        for post in self.config["pilot_posts"]:
            with self.subTest(post=post["post_id"]):
                self.assertIsNone(post["question"])
                self.assertEqual(post["hashtags"], expected[post["post_id"]])
                self.assertLessEqual(len(post["hashtags"]), 1)
                copy = "\n".join([post["hook"], *post["body"], *post["hashtags"]])
                self.assertLessEqual(len(copy), 280)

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

    def test_premium_series_has_four_approved_publishable_size_designs(self) -> None:
        self.assertEqual(self.premium_series["status"], "approved_for_future_publication")
        self.assertEqual(self.premium_series["visual_mode"], "premium_editorial_gouache_papa")
        self.assertEqual(len(self.premium_series["posts"]), 4)
        for post in self.premium_series["posts"]:
            with self.subTest(post=post["post_id"]):
                background_path = ROOT / post["background_path"]
                image_path = ROOT / post["output_path"]
                manifest_path = image_path.with_suffix(".manifest.json")
                self.assertTrue(background_path.is_file())
                self.assertTrue(image_path.is_file())
                self.assertEqual(png_dimensions(image_path), (1600, 900))
                background_width, background_height = png_dimensions(background_path)
                self.assertGreaterEqual(background_width, 1600)
                self.assertGreaterEqual(background_height, 900)
                manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                self.assertEqual(manifest["post_id"], post["post_id"])
                self.assertEqual(manifest["alt_text"], post["alt_text"])
                self.assertEqual(manifest["exact_copy"]["headline"], post["headline"])
                self.assertEqual(manifest["exact_copy"]["labels"], post["labels"])
                self.assertEqual(manifest["visual_mode"], self.premium_series["visual_mode"])
                self.assertFalse(manifest["provenance"]["generated_text_in_background"])
                self.assertEqual(
                    manifest["provenance"]["background_sha256"],
                    sha256_file(background_path),
                )
                self.assertEqual(
                    manifest["provenance"]["output_sha256"],
                    sha256_file(image_path),
                )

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

    def test_active_catalog_matches_all_five_approved_posts(self) -> None:
        catalog = json.loads(ACTIVE_CARDS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(catalog["content_policy_version"], self.config["policy_version"])
        self.assertEqual(len(catalog["cards"]), 5)
        posts = {item["post_id"]: item for item in self.config["pilot_posts"]}
        premium_paths = {
            item["post_id"]: item["output_path"] for item in self.premium_series["posts"]
        }
        for card in catalog["cards"]:
            with self.subTest(card=card["card_id"]):
                post = posts[card["card_id"]]
                self.assertEqual(card["hook"], post["hook"])
                self.assertEqual(card["points"], post["body"])
                self.assertEqual(card["hashtags"], post["hashtags"])
                self.assertEqual(card["question"], post["question"])
                expected_visual = (
                    premium_paths[card["card_id"]]
                    if card["card_id"] in premium_paths
                    else post["visual_path"]
                )
                self.assertEqual(card["visual_path"], expected_visual)


if __name__ == "__main__":
    unittest.main()
