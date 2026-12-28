from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from datetime import date, timezone
import zoneinfo
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fixed_rule_generator import classify_product_type
zoneinfo.ZoneInfo = lambda _key: timezone.utc
from main import (
    POST_SLOTS,
    ReadOnlySheetsClient,
    SEARCH_KEYWORDS_PER_CATEGORY,
    SEARCH_PAGES_PER_KEYWORD,
    TARGET_READY_POSTS,
    REVENUE_SOFT_PREFERRED_TYPES,
    apply_recovery_reuse,
    apply_recovery_history_reuse,
    diversify_products,
    deduplicate_products,
    exclude_non_room_candidates,
    generate_until_ready,
    is_supported_room_product,
    parse_blocked_urls,
    selection_axis,
    shadow_mode_enabled,
)
from rakuten_api import Product
from scoring import score_product


def scored(name: str, url: str, total_score: int):
    product = Product(
        category="test",
        name=name,
        url=url,
        price=3000,
        review_count=500,
        review_average=4.6,
        caption=name,
        catchcopy=name,
        shop_name="test shop",
        image_url="https://example.com/image.jpg",
    )
    return replace(score_product(product, date(2026, 6, 19)), total_score=total_score)


class MainSelectionTest(unittest.TestCase):
    def test_shadow_mode_parser_is_explicit(self) -> None:
        for value in ("1", "true", "YES", "on"):
            self.assertTrue(shadow_mode_enabled(value))
        for value in ("", "0", "false", "shadow"):
            self.assertFalse(shadow_mode_enabled(value))

    def test_shadow_sheets_proxy_allows_reads_and_blocks_writes(self) -> None:
        class FakeSheets:
            def read_existing_urls(self, _name):
                return {"https://example.com/item"}

            def append_products(self, *_args):
                raise AssertionError("must be blocked before delegate")

        client = ReadOnlySheetsClient(FakeSheets())
        self.assertEqual(client.read_existing_urls("Sheet1"), {"https://example.com/item"})
        with self.assertRaisesRegex(RuntimeError, "write blocked"):
            client.append_products("Sheet1", [])

    def test_daily_search_uses_additional_keywords_and_pages(self) -> None:
        self.assertEqual(SEARCH_KEYWORDS_PER_CATEGORY, 6)
        self.assertEqual(SEARCH_PAGES_PER_KEYWORD, 5)

    def test_excludes_non_room_candidates_before_selection(self) -> None:
        candidates = [
            scored("パンパース 新生児 紙おむつ", "https://example.com/baby-diaper", 100).product,
            scored("ふるさと納税 おしりふき まとめ買い", "https://example.com/furusato-wipes", 99).product,
            scored("ペット おむつ 犬用 紙おむつ", "https://example.com/pet-diaper", 99).product,
            scored("大人用紙おむつ 介護 パンツ", "https://example.com/adult-diaper", 98).product,
            scored(
                "大人のための粉ミルク 高齢者 栄養補助食品",
                "https://example.com/adult-formula",
                97,
            ).product,
        ]

        kept, removed = exclude_non_room_candidates(candidates)

        self.assertEqual(removed, 4)
        self.assertEqual([item.url for item in kept], ["https://example.com/baby-diaper"])

    def test_parse_blocked_urls_normalizes_recovery_exclusions(self) -> None:
        blocked = parse_blocked_urls(
            "https://item.rakuten.co.jp/shop/item/?scid=x,\n"
            "https://item.rakuten.co.jp/shop/other/"
        )

        self.assertEqual(
            blocked,
            {
                "https://item.rakuten.co.jp/shop/item",
                "https://item.rakuten.co.jp/shop/other",
            },
        )

    def test_recovery_reuse_is_manual_only_and_keeps_other_history(self) -> None:
        existing = {"https://example.com/keep", "https://example.com/reuse"}

        self.assertEqual(
            apply_recovery_reuse(
                existing,
                {"https://example.com/reuse"},
                event_name="workflow_dispatch",
            ),
            {"https://example.com/keep"},
        )
        with self.assertRaises(RuntimeError):
            apply_recovery_reuse(
                existing,
                {"https://example.com/reuse"},
                event_name="schedule",
            )

    def test_recovery_reuse_removes_only_matching_copy_history(self) -> None:
        history = [
            {
                "商品URL": "https://item.rakuten.co.jp/shop/reuse?scid=x",
                "タイトル": "再生成対象",
            },
            {
                "正規化URL": "https://item.rakuten.co.jp/shop/keep",
                "タイトル": "保持対象",
            },
        ]

        filtered = apply_recovery_history_reuse(
            history,
            {"https://item.rakuten.co.jp/shop/reuse"},
        )

        self.assertEqual(filtered, [history[1]])

    def test_diversify_products_prefers_unique_product_types_per_day(self) -> None:
        candidates = [
            scored("おしりふき まとめ買い 80枚", "https://example.com/wipes-a", 100),
            scored("おしりふき 厚手 シート 60枚", "https://example.com/wipes-b", 99),
            scored("抱っこ布団 ねんねクッション", "https://example.com/bedding", 80),
            scored("スワドル おくるみ モロー反射", "https://example.com/swaddle", 70),
        ]

        selected = diversify_products(candidates, recent_history=[], limit=3)
        selected_types = [classify_product_type(item.product) for item in selected]

        self.assertEqual(len(selected), 3)
        self.assertEqual(selected_types.count("wipes"), 1, selected_types)
        self.assertEqual(len(set(selected_types)), 3, selected_types)

    def test_diversify_products_allows_second_same_type_only_when_needed(self) -> None:
        candidates = [
            scored("おしりふき まとめ買い 80枚", "https://example.com/wipes-a", 100),
            scored("おしりふき 厚手 シート 60枚", "https://example.com/wipes-b", 99),
            scored("抱っこ布団 ねんねクッション", "https://example.com/bedding", 80),
        ]

        selected = diversify_products(candidates, recent_history=[], limit=3)
        selected_types = [classify_product_type(item.product) for item in selected]

        self.assertEqual(len(selected), 3)
        self.assertEqual(selected_types.count("wipes"), 2, selected_types)
        self.assertEqual(selected_types.count("baby_bedding"), 1, selected_types)

    def test_diversify_products_fills_limit_when_only_one_type_exists(self) -> None:
        candidates = [
            scored(f"おしりふき 厚手 {index}", f"https://example.com/wipes-{index}", 100 - index)
            for index in range(5)
        ]

        selected = diversify_products(candidates, recent_history=[], limit=5)

        self.assertEqual(len(selected), 5)

    def test_diversify_products_prioritizes_postable_supported_types(self) -> None:
        candidates = [
            scored("キッズ 手袋 外遊び 防寒 通園", "https://example.com/gloves", 120),
            scored("マグネットブロック 48ピース 知育", "https://example.com/blocks", 80),
            scored("授乳ライト ホワイトノイズ コードレス", "https://example.com/light", 79),
            scored("紙おむつ パンツタイプ Mサイズ", "https://example.com/diaper", 78),
        ]

        selected = diversify_products(candidates, recent_history=[], limit=3)

        self.assertFalse(is_supported_room_product(candidates[0].product))
        self.assertEqual(
            [classify_product_type(item.product) for item in selected],
            ["magnetic_blocks", "sleep_light", "diaper"],
        )

    def test_parenting_words_outside_product_name_do_not_make_item_postable(self) -> None:
        unrelated = Product(
            category="育児家電",
            name="デジタル置き時計 USB充電 音量調整 インテリア用",
            url="https://example.com/unrelated-clock",
            price=2980,
            review_count=100,
            review_average=4.5,
            caption="ホワイトノイズ 授乳ライト 寝かしつけ",
            catchcopy="ホワイトノイズ 授乳ライト",
            shop_name="時計店",
            image_url="https://example.com/clock.jpg",
        )

        self.assertEqual(classify_product_type(unrelated), "sleep_light")
        self.assertFalse(is_supported_room_product(unrelated))

    def test_baby_bedding_cover_is_unsupported_before_generation(self) -> None:
        cover = scored(
            "抱っこ布団カバー 日本製 mayu ねんねクッション専用",
            "https://example.com/bedding-cover",
            100,
        )

        self.assertEqual(classify_product_type(cover.product), "unknown")
        self.assertFalse(is_supported_room_product(cover.product))

    def test_stroller_cover_is_unsupported_before_generation(self) -> None:
        cover = scored(
            (
                "ベビーカーカバー 収納 A型 B型 保管 軽量 汚れ防止 "
                "持ち運び ハンドル付き ベビーカー カバー バッグ"
            ),
            "https://example.com/stroller-cover",
            100,
        )

        self.assertEqual(classify_product_type(cover.product), "unknown")
        self.assertFalse(is_supported_room_product(cover.product))

    def test_diversify_products_mixes_daily_pain_and_discovery_axes(self) -> None:
        candidates = [
            scored("おしりふき 厚手 80枚", "https://example.com/wipes", 100),
            scored("紙おむつ パンツ Mサイズ", "https://example.com/diaper", 99),
            scored("スワドル おくるみ モロー反射", "https://example.com/swaddle", 80),
            scored("マグネットブロック 48ピース 知育", "https://example.com/blocks", 70),
        ]

        selected = diversify_products(candidates, recent_history=[], limit=3)

        self.assertEqual(
            {selection_axis(item) for item in selected},
            {"daily_need", "pain_solver", "discovery"},
        )

    def test_revenue_signal_is_soft_and_preserves_three_slot_variety(self) -> None:
        self.assertEqual(REVENUE_SOFT_PREFERRED_TYPES, {"stroller_storage"})
        candidates = [
            scored("ベビーカーバッグ 大容量 6ポケット", "https://example.com/stroller", 70),
            scored("おしりふき 厚手 80枚", "https://example.com/wipes", 100),
            scored("マグネットブロック 48ピース", "https://example.com/blocks", 90),
            scored("授乳ライト ホワイトノイズ", "https://example.com/light", 80),
        ]

        selected = diversify_products(candidates, recent_history=[], limit=TARGET_READY_POSTS)
        selected_types = [classify_product_type(item.product) for item in selected]

        self.assertEqual(len(selected), len(POST_SLOTS))
        self.assertIn("stroller_storage", selected_types)
        self.assertEqual(len(set(selected_types)), len(POST_SLOTS))

    def test_recent_variety_beats_revenue_soft_preference(self) -> None:
        candidates = [
            scored("ベビーカーバッグ 大容量 6ポケット", "https://example.com/stroller", 120),
            scored("おしりふき 厚手 80枚", "https://example.com/wipes", 100),
            scored("マグネットブロック 48ピース", "https://example.com/blocks", 90),
            scored("授乳ライト ホワイトノイズ", "https://example.com/light", 80),
        ]
        recent_history = [
            {"日付": f"2026-12-0{day}", "商品タイプ": "stroller_storage", "ステータス": "posted"}
            for day in range(4, 8)
        ]

        selected = diversify_products(
            candidates,
            recent_history,
            limit=TARGET_READY_POSTS,
            today=date(2026, 12, 8),
        )

        self.assertNotIn(
            "stroller_storage",
            [classify_product_type(item.product) for item in selected],
        )

    def test_posted_history_urls_are_normalized_for_candidate_exclusion(self) -> None:
        history = parse_blocked_urls(
            "https://item.rakuten.co.jp/maryplus/babyswaddle/?scid=x\n"
            "https://item.rakuten.co.jp/shop/other"
        )
        products = [
            scored("スワドル おくるみ", "https://item.rakuten.co.jp/maryplus/babyswaddle", 100).product,
            scored("おしりふき", "https://item.rakuten.co.jp/shop/new", 90).product,
        ]
        kept, removed = deduplicate_products(products, existing_urls=history)
        self.assertEqual(removed, 1)
        self.assertEqual([item.url for item in kept], ["https://item.rakuten.co.jp/shop/new"])

    def test_diversify_products_prefers_types_not_used_in_the_last_week(self) -> None:
        candidates = [
            scored("手口ふき 厚手 80枚", "https://example.com/wipes", 120),
            scored("キッズカメラ ゲームなし", "https://example.com/camera", 119),
            scored("ベビーカーバッグ 大容量", "https://example.com/stroller", 118),
            scored("ベビーローション 保湿", "https://example.com/care", 90),
            scored("授乳ライト ホワイトノイズ", "https://example.com/light", 89),
            scored("型はめ ルーピング アクティビティキューブ", "https://example.com/cube", 88),
        ]
        recent_history = [
            {"日付": "2026-10-04", "商品タイプ": "wipes", "ステータス": "ready"},
            {"日付": "2026-10-04", "商品タイプ": "kids_camera", "ステータス": "ready"},
            {"日付": "2026-10-03", "商品タイプ": "stroller_storage", "ステータス": "ready"},
            # Rejected rows must not make a type look recently published.
            {"日付": "2026-10-05", "商品タイプ": "baby_care", "ステータス": "needs_review"},
        ]

        selected = diversify_products(
            candidates,
            recent_history,
            limit=3,
            today=date(2026, 10, 5),
        )

        self.assertEqual(
            [classify_product_type(item.product) for item in selected],
            ["baby_care", "sleep_light", "activity_cube"],
        )

    def test_diversify_products_applies_weekly_type_cap_when_alternatives_exist(self) -> None:
        candidates = [
            scored("手口ふき 厚手 80枚", "https://example.com/wipes", 140),
            scored("キッズカメラ ゲームなし", "https://example.com/camera", 100),
            scored("ベビーカーバッグ 大容量", "https://example.com/stroller", 99),
            scored("マグネットブロック 48ピース", "https://example.com/blocks", 98),
        ]
        recent_history = [
            {"日付": f"2026-10-0{day}", "商品タイプ": "wipes", "ステータス": "posted"}
            for day in range(2, 6)
        ]

        selected = diversify_products(
            candidates,
            recent_history,
            limit=3,
            today=date(2026, 10, 6),
        )

        self.assertNotIn(
            "wipes",
            [classify_product_type(item.product) for item in selected],
        )

    def test_diversify_products_relaxes_weekly_cap_to_fill_slots(self) -> None:
        candidates = [
            scored(f"おしりふき 厚手 {index}", f"https://example.com/wipes-{index}", 100 - index)
            for index in range(3)
        ]
        recent_history = [
            {"日付": f"2026-10-0{day}", "商品タイプ": "wipes", "ステータス": "posted"}
            for day in range(2, 6)
        ]

        selected = diversify_products(
            candidates,
            recent_history,
            limit=3,
            today=date(2026, 10, 6),
        )

        self.assertEqual(len(selected), 3)

    def test_generate_until_ready_fills_all_six_post_slots(self) -> None:
        candidates = [
            scored("おしりふき 厚手 失敗1", "https://example.com/fail-1", 110),
            scored("紙おむつ パンツ 失敗2", "https://example.com/fail-2", 109),
            scored("おしりふき 厚手 80枚", "https://example.com/wipes", 100),
            scored("紙おむつ パンツ Mサイズ", "https://example.com/diaper", 99),
            scored("粉ミルク 800g", "https://example.com/formula", 98),
            scored("マグネットブロック 48ピース", "https://example.com/blocks", 97),
            scored("授乳ライト ホワイトノイズ", "https://example.com/light", 96),
            scored("ベビーローション 保湿", "https://example.com/care", 95),
        ]

        class Generated:
            def __init__(self, status: str) -> None:
                self.status = status

        class Generator:
            def __init__(self) -> None:
                self.calls = 0

            def generate(self, item, *, context, season):
                del item, context, season
                self.calls += 1
                return Generated("needs_review" if self.calls <= 2 else "ready")

        generator = Generator()
        results = generate_until_ready(
            candidates,
            generator=generator,
            context=object(),
            target_ready=TARGET_READY_POSTS,
        )

        self.assertEqual(
            POST_SLOTS,
            ("morning", "noon", "evening"),
        )
        self.assertEqual(len(results), 5)
        self.assertEqual(
            sum(generated.status == "ready" for _, generated in results),
            3,
        )

    def test_generate_until_ready_searches_beyond_former_48_candidate_window(self) -> None:
        candidates = [
            *[
                scored(f"おしりふき 厚手 {index}", f"https://example.com/wipes-{index}", 200 - index)
                for index in range(48)
            ],
            scored("おしりふき 厚手 最終", "https://example.com/ready-wipes", 100),
            scored("紙おむつ パンツ Mサイズ", "https://example.com/ready-diaper", 99),
            scored("粉ミルク 800g", "https://example.com/ready-formula", 98),
        ]

        class Generated:
            def __init__(self, status: str) -> None:
                self.status = status

        class Generator:
            def __init__(self) -> None:
                self.calls = 0

            def generate(self, item, *, context, season):
                del context, season
                self.calls += 1
                failed_wipes = (
                    "/wipes-" in item.product.url
                    and not item.product.url.endswith("ready-wipes")
                )
                return Generated("needs_review" if failed_wipes else "ready")

        generator = Generator()
        results = generate_until_ready(
            candidates,
            generator=generator,
            context=object(),
            target_ready=TARGET_READY_POSTS,
        )

        self.assertEqual(generator.calls, 51)
        self.assertEqual(
            sum(generated.status == "ready" for _, generated in results),
            3,
        )

    def test_generate_until_ready_skips_unsupported_products(self) -> None:
        candidates = [
            scored("キッズ 手袋 外遊び 防寒 通園", "https://example.com/gloves", 120),
            scored("おしりふき 厚手 80枚", "https://example.com/wipes", 100),
            scored("紙おむつ パンツ Mサイズ", "https://example.com/diaper", 99),
            scored("粉ミルク 800g", "https://example.com/formula", 98),
            scored("マグネットブロック 48ピース", "https://example.com/blocks", 97),
            scored("授乳ライト ホワイトノイズ", "https://example.com/light", 96),
            scored("ベビーローション 保湿", "https://example.com/care", 95),
        ]

        class Generated:
            status = "ready"

        class Generator:
            def __init__(self) -> None:
                self.names: list[str] = []

            def generate(self, item, *, context, season):
                del context, season
                self.names.append(item.product.name)
                return Generated()

        generator = Generator()
        results = generate_until_ready(
            candidates,
            generator=generator,
            context=object(),
            target_ready=TARGET_READY_POSTS,
        )

        self.assertEqual(len(results), TARGET_READY_POSTS)
        self.assertEqual(len(generator.names), TARGET_READY_POSTS)
        self.assertNotIn("キッズ 手袋 外遊び 防寒 通園", generator.names)

    def test_generate_until_ready_never_fills_slots_with_a_repeated_type(self) -> None:
        candidates = [
            scored(f"キッズカメラ {index}", f"https://example.com/camera-{index}", 100 - index)
            for index in range(9)
        ]

        class Generated:
            status = "ready"

        class Generator:
            def generate(self, item, *, context, season):
                del item, context, season
                return Generated()

        results = generate_until_ready(
            candidates,
            generator=Generator(),
            context=object(),
            target_ready=TARGET_READY_POSTS,
        )

        ready_types = [
            classify_product_type(item.product)
            for item, generated in results
            if generated.status == "ready"
        ]
        self.assertEqual(ready_types, ["kids_camera"])

    def test_generate_until_ready_uses_a_later_distinct_type_before_backup(self) -> None:
        candidates = [
            scored("おしりふき 厚手 80枚", "https://example.com/wipes-a", 100),
            scored("おしりふき 厚手 60枚", "https://example.com/wipes-b", 99),
            scored("マグネットブロック 48ピース 知育", "https://example.com/blocks", 80),
        ]

        class Generated:
            status = "ready"

        class Generator:
            def generate(self, item, *, context, season):
                del item, context, season
                return Generated()

        results = generate_until_ready(
            candidates,
            generator=Generator(),
            context=object(),
            target_ready=2,
        )

        self.assertEqual(
            [classify_product_type(item.product) for item, _generated in results],
            ["wipes", "magnetic_blocks"],
        )

    def test_type_queues_commit_context_only_for_three_accepted_types(self) -> None:
        candidates = [
            scored("おしりふき 厚手 失敗", "https://example.com/wipes-fail", 110),
            scored("おしりふき 厚手 80枚", "https://example.com/wipes-ready", 109),
            scored("おしりふき 厚手 60枚", "https://example.com/wipes-unused", 108),
            scored("紙おむつ パンツ Mサイズ", "https://example.com/diaper", 100),
            scored("マグネットブロック 48ピース", "https://example.com/blocks", 99),
        ]

        class Generated:
            def __init__(self, status: str, key: str) -> None:
                self.status = status
                self.key = key
                self.generation_attempts = 1
                self.attempt_error_counts = {"quality_error": 1} if status != "ready" else {}
                self.terminal_reason = "max_regeneration_exceeded" if status != "ready" else ""

        class Generator:
            def __init__(self) -> None:
                self.calls: list[str] = []

            def generate(self, item, *, context, season):
                del context, season
                self.calls.append(item.product.url)
                failed = item.product.url.endswith("wipes-fail")
                return Generated("needs_review" if failed else "ready", item.product.url)

        class Context:
            def __init__(self) -> None:
                self.remembered: list[str] = []

            def remember(self, generated) -> None:
                self.remembered.append(generated.key)

        generator = Generator()
        context = Context()
        diagnostics: dict[str, object] = {}
        results = generate_until_ready(
            candidates,
            generator=generator,
            context=context,
            target_ready=3,
            diagnostics=diagnostics,
        )

        ready = [generated.key for _item, generated in results if generated.status == "ready"]
        self.assertEqual(len(ready), 3)
        self.assertEqual(context.remembered, ready)
        self.assertNotIn("https://example.com/wipes-fail", context.remembered)
        self.assertNotIn("https://example.com/wipes-unused", generator.calls)
        self.assertEqual(diagnostics["accepted_ready"], 3)
        self.assertEqual(diagnostics["reviewed_candidates"], 1)
        self.assertEqual(diagnostics["attempt_error_counts"], {"quality_error": 1})


if __name__ == "__main__":
    unittest.main()
