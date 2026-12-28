from __future__ import annotations

import os
import re
import json
import sys
import unittest
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from fixed_rule_generator import (
    BANNED_INTENTION_PHRASES,
    FixedRulePostGenerator,
    GenerationContext,
    HASHTAGS,
    MAX_GENERATION_ATTEMPTS,
    PATTERNS,
    ProductAttributes,
    add_distinctive_product_detail,
    build_candidate,
    classify_product_type,
    confirmed_feature_phrase,
    confirmation_repeat_count,
    ending_family,
    extract_attributes,
    finalize_grounded_body_length,
    hashtags_for,
    normalize_text,
    product_specific_distinctive_copy,
    stable_index,
    split_sentences,
    similarity,
    syntax_similarity,
    validate_post,
)
from llm_post_generator import OpenAIPostGenerator
from rakuten_api import Product
from scoring import score_product


def product_for(product_type: str, *, suffix: str = "") -> Product:
    data = {
        "wipes": (
            "厚手 おしりふき 80枚 20個",
            "厚手 水分量 おしりふき 80枚 20個 おむつ替え 食後",
        ),
        "swaddle": (
            "モロー反射 おくるみ スワドル 新生児",
            "モロー反射 おくるみ スワドル 新生児 夜 洗える コットン",
        ),
        "nursing_support": (
            "ハンズフリー授乳 ミルクサポート 哺乳瓶ホルダー",
            "ハンズフリー授乳 ミルクサポート 哺乳瓶ホルダー 授乳準備",
        ),
        "baby_bedding": (
            "抱っこ布団 日本製 ダブルガーゼ",
            "抱っこ布団 ねんねクッション ダブルガーゼ 綿100 洗える 背中スイッチ対策",
        ),
        "baby_care": (
            "ベビー保湿剤 ベビーローション 新生児",
            "ベビー保湿剤 ベビーローション 保湿 新生児 全身 お風呂上がり",
        ),
        "baby_sleep": (
            "ベビー スリーパー ガーゼ 寝冷え対策",
            "ベビー スリーパー ガーゼ 綿 夜 寝冷え 洗える 新生児",
        ),
        "diaper": (
            "紙おむつ パンツタイプ Mサイズ 52枚",
            "紙おむつ パンツタイプ Mサイズ 52枚 夜間交換 外出",
        ),
        "formula": (
            "粉ミルク 800g 2缶",
            "粉ミルク 800g 2缶 授乳 夜間 残量管理",
        ),
        "sound_blocks": (
            "音が鳴る木製積み木 12ピース 名入れ",
            "音が鳴る積み木 木製 12ピース 名入れ 1歳",
        ),
        "wooden_blocks": (
            "木製積み木 24ピース",
            "木製積み木 24ピース 1歳 積む 並べる",
        ),
        "magnetic_blocks": (
            "マグネットブロック 48ピース",
            "マグネットブロック 48ピース 3歳 平面 立体",
        ),
        "baby_walker_toy": (
            "木製 手押し車 ファーストウォーカー",
            "木製 手押し車 ファーストウォーカー つかまり立ち リビング",
        ),
        "activity_cube": (
            "アクティビティキューブ 型はめ ルーピング",
            "アクティビティキューブ 型はめ ルーピング 1歳",
        ),
        "ring_toy": (
            "リング玩具 紐通し 20パーツ",
            "リング玩具 紐通し 20パーツ 1歳 積む 並べる",
        ),
        "kids_camera": (
            "キッズカメラ ゲームなし スマホ転送 SDカード USB充電",
            "キッズカメラ ゲームなし スマホ転送 SDカード USB充電 5歳",
        ),
        "sleep_light": (
            "ホワイトノイズ 授乳ライト コードレス USB充電",
            "ホワイトノイズ 授乳ライト コードレス USB充電 音量",
        ),
        "soothing_plush": (
            "寝かしつけぬいぐるみ プラネタリウム メロディー",
            "寝かしつけぬいぐるみ プラネタリウム メロディー オルゴール 投影 音楽",
        ),
        "stroller_storage": (
            "ベビーカー用バッグ 軽量 防水 6ポケット",
            "ベビーカー用バッグ 軽量 防水 6ポケット 取り付け",
        ),
    }[product_type]
    return Product(
        category=product_type,
        name=f"{data[0]} {suffix}".strip(),
        url=f"https://example.com/{product_type}/{suffix or 'base'}",
        price=3980,
        review_count=500,
        review_average=4.5,
        caption=data[1],
        catchcopy=data[1],
        shop_name="テストショップ",
        image_url="https://example.com/image.jpg",
        search_keyword=product_type,
    )


def generate(product_type: str, *, context: GenerationContext | None = None):
    product = product_for(product_type)
    return FixedRulePostGenerator().generate(
        score_product(product, date(2026, 6, 16)),
        context=context or GenerationContext(),
    )


class FixedRuleGeneratorTest(unittest.TestCase):
    def test_supported_types_are_classified(self) -> None:
        for product_type in HASHTAGS:
            self.assertEqual(
                classify_product_type(product_for(product_type)),
                product_type,
            )

    def test_requested_new_product_types_are_classified(self) -> None:
        cases = [
            ("【楽天3冠】モロー反射 おくるみ スワドル 新生児", "swaddle"),
            ("スワドル 手が出せる おくるみ 新生児", "swaddle"),
            ("赤ちゃん用ねくるみ モロー反射対策", "swaddle"),
            ("ハンズフリー授乳 ママ代行ミルク屋さん", "nursing_support"),
            ("哺乳瓶ホルダー 授乳サポート", "nursing_support"),
            ("授乳クッション 新生児", "nursing_support"),
            ("抱っこ布団 日本製 ダブルガーゼ", "baby_bedding"),
            ("背中スイッチ対策 ねんねクッション", "baby_bedding"),
            ("ベビー布団 新生児用", "baby_bedding"),
            ("ベビー保湿剤 ベビーローション 新生児", "baby_care"),
            ("赤ちゃん 爪切り ケア用品", "baby_care"),
            ("鼻吸い器 鼻水吸引 ベビーケア", "baby_care"),
            ("ベビー スリーパー ガーゼ 寝冷え対策", "baby_sleep"),
            ("ナイトライト 夜のお世話 ベビー", "baby_sleep"),
            ("紙おむつ 新生児 テープタイプ", "diaper"),
            ("ベビー用おむつ パンツタイプ", "diaper"),
            ("寝かしつけぬいぐるみ プラネタリウム メロディー", "soothing_plush"),
            ("プラネタリウム付きぬいぐるみ オルゴール", "soothing_plush"),
            ("投影機能付きベビートイ 音楽 ライト", "soothing_plush"),
            ("木製 手押し車", "baby_walker_toy"),
            ("ファーストウォーカー", "baby_walker_toy"),
            ("ベビーウォーカー", "baby_walker_toy"),
            ("カタカタ 押し車", "baby_walker_toy"),
            ("つかまり立ち おもちゃ", "baby_walker_toy"),
            ("木製積み木", "wooden_blocks"),
            ("つみき", "wooden_blocks"),
            ("ウッドブロック", "wooden_blocks"),
            ("スタッキングブロック", "wooden_blocks"),
            ("マグネットブロック", "magnetic_blocks"),
            ("磁石ブロック", "magnetic_blocks"),
            ("マグビルド 磁気ブロック", "magnetic_blocks"),
            ("マグネット ブロック 72ピース", "magnetic_blocks"),
        ]
        for name, expected in cases:
            product = replace(product_for("wipes"), name=name, caption=name, catchcopy=name)
            self.assertEqual(classify_product_type(product), expected, name)

    def test_adult_skincare_brand_is_not_treated_as_baby_moisturizer(self) -> None:
        product = replace(
            product_for("baby_care"),
            name=(
                "【公式】 あかちゃんのほっぺ PureMoist 20ml 化粧水 美容液 "
                "保湿 乾燥肌 敏感肌 美白 エイジングケア 30代 40代 50代"
            ),
            caption="洗顔後に顔全体と首・デコルテへ使う高保湿化粧水",
            catchcopy="美容液処方の高保湿化粧水 赤ちゃんのほっぺ",
            shop_name="化粧水専門店",
        )

        self.assertEqual(classify_product_type(product), "unknown")

    def test_explicit_baby_skincare_name_remains_supported(self) -> None:
        product = replace(
            product_for("baby_care"),
            name="ベビーローション 0ヵ月から 顔・全身用 保湿",
            caption="入浴後の赤ちゃんの保湿ケアに使うローション",
            catchcopy="新生児用のベビー保湿剤",
        )

        self.assertEqual(classify_product_type(product), "baby_care")

    def test_generic_family_lotion_with_baby_seo_token_is_not_baby_care(self) -> None:
        product = replace(
            product_for("baby_care"),
            name=(
                "モイスチャライジングローション 236mL 保湿乳液 顔 全身 "
                "乾燥肌 敏感肌 スキンケア ベビー 低刺激 無香料 ポンプ"
            ),
            caption="弱酸性の敏感肌・乾燥肌向けフェイス＆ボディ用保湿乳液",
            catchcopy="敏感肌用スキンケアブランドの保湿乳液",
        )

        self.assertEqual(classify_product_type(product), "unknown")

    def test_generic_family_lotion_with_pipe_delimited_baby_seo_is_not_baby_care(self) -> None:
        product = replace(
            product_for("baby_care"),
            name=(
                "【公式】モイスチャライジングローション 236mL | 保湿乳液 顔 全身 "
                "乾燥肌 敏感肌 ベビー ベビーローション 低刺激 無香料"
            ),
            caption="敏感肌・乾燥肌向けフェイス＆ボディ用保湿乳液",
            catchcopy="敏感肌用スキンケアブランドの保湿乳液",
        )

        self.assertEqual(classify_product_type(product), "unknown")

    def test_nursing_pillow_cover_only_is_not_nursing_support(self) -> None:
        product = replace(
            product_for("nursing_support"),
            name="抱き枕 カバー 単品 ガーゼ 授乳クッション 洗い替え",
            caption=(
                "こちらの商品は洗い替えカバー単品です。"
                "中身のクッションは付属しておりません。"
            ),
            catchcopy="抱き枕専用カバーです",
        )

        self.assertEqual(classify_product_type(product), "unknown")

    def test_skincare_guard_does_not_reject_cream_colored_swaddle(self) -> None:
        product = replace(
            product_for("swaddle"),
            name="おくるみ スワドル クリーム色 新生児用",
            caption="コットン素材のおくるみ",
            catchcopy="夜の着替えに使うスワドル",
        )

        self.assertEqual(classify_product_type(product), "swaddle")

    def test_magnetic_learning_poster_is_not_classified_as_blocks(self) -> None:
        name = "あいうえお表 ひらがな お風呂ポスター マグネットポスター"
        product = replace(product_for("wipes"), name=name, caption=name, catchcopy=name)

        self.assertEqual(classify_product_type(product), "unknown")

    def test_shogi_set_with_block_seo_terms_is_not_classified_as_wooden_blocks(self) -> None:
        name = "はじめての しょうぎ セット 将棋盤セット 積木 木製 積み木 3歳 知育玩具"
        product = replace(
            product_for("wooden_blocks"),
            name=name,
            caption="盤・駒・遊び方ガイド付きの初心者向け将棋セット",
            catchcopy="親子で遊べるボードゲーム",
        )

        self.assertEqual(classify_product_type(product), "unknown")

    def test_magnetic_block_add_on_parts_are_not_treated_as_complete_sets(self) -> None:
        name = (
            "NEOFORMERS 磁石ブロック 単品 ばら売り 追加 お試しパック "
            "補充パック 追加用 単品パーツ ブルドーザーパーツ"
        )
        product = replace(product_for("magnetic_blocks"), name=name, catchcopy=name)

        self.assertEqual(classify_product_type(product), "unknown")

    def test_stroller_bag_with_wipes_pocket_keeps_bag_identity(self) -> None:
        product = replace(
            product_for("stroller_storage"),
            name=(
                "ベビーカーバッグ ドリンクホルダー おしりふきポケット "
                "大容量 折りたたみ 軽量 収納"
            ),
            catchcopy="おしりふきポーチと収納バッグが一つになったベビーカーバッグ",
            caption="おしりふき専用ポケットとドリンクホルダーを備えた収納バッグ",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 13)), context=GenerationContext()
        )

        self.assertEqual(generated.attributes.product_type, "stroller_storage")
        self.assertEqual(generated.status, "ready", generated.quality_errors)

    def test_cloth_book_is_not_treated_as_soothing_plush(self) -> None:
        name = (
            "しかけ 布絵本 赤ちゃん カシャカシャ 音 ベビーカー "
            "ぬいぐるみ ぬのえほん"
        )
        product = replace(product_for("soothing_plush"), name=name, catchcopy=name)

        self.assertEqual(classify_product_type(product), "unknown")

    def test_crane_game_prize_is_not_treated_as_soothing_plush(self) -> None:
        name = (
            "クレーンゲーム アーム 本体 電動 おもちゃ UFOキャッチャー "
            "クレーンマシン 景品 ぬいぐるみ お菓子 光る 音が出る"
        )
        product = replace(
            product_for("soothing_plush"),
            name=name,
            caption=(
                "クレーンキャッチャー コイン24枚付。飴やお菓子など好きな景品を入れ、"
                "楽しい音楽とともに遊ぶ家庭用ゲーム機。"
            ),
            catchcopy="電動クレーンゲーム 家庭用",
        )

        self.assertEqual(classify_product_type(product), "unknown")

    def test_generic_plush_reference_without_bedtime_identity_requires_review(self) -> None:
        name = "子供向け おもちゃ ぬいぐるみ 音が出る 光る 室内遊び"
        product = replace(
            product_for("soothing_plush"), name=name, caption=name, catchcopy=name
        )

        self.assertEqual(classify_product_type(product), "unknown")

    def test_hooded_bath_towel_is_not_treated_as_swaddle(self) -> None:
        name = (
            "フード付き バスタオル バスローブ 子供 ベビー "
            "ワンオペ ポンチョ おくるみ 風呂上がり"
        )
        product = replace(product_for("swaddle"), name=name, catchcopy=name)

        self.assertEqual(classify_product_type(product), "unknown")

    def test_flat_blanket_with_swaddle_seo_terms_is_not_wearable_swaddle(self) -> None:
        name = "モスリン ブランケット おくるみ スワドル マルチクロス 120cm"
        product = replace(product_for("swaddle"), name=name, catchcopy=name)
        self.assertEqual(classify_product_type(product), "unknown")

    def test_conflicting_gauze_layer_counts_require_review(self) -> None:
        product = replace(
            product_for("baby_sleep"),
            name="6重ガーゼ スリーパー 新生児",
            catchcopy="冬用スリーパー",
            caption="表地フランネル 裏地は綿100%の2重ガーゼ",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 1)), context=GenerationContext()
        )
        self.assertEqual(generated.status, "needs_review")
        self.assertIn(
            "source_fact_conflict: ガーゼ層数の記載が商品名と説明で一致しない",
            generated.quality_errors,
        )

    def test_related_product_gauze_layer_does_not_conflict_with_sold_item(self) -> None:
        product = replace(
            product_for("baby_sleep"),
            name="6重ガーゼ スリーパー 新生児",
            catchcopy="日本製 6重ガーゼスリーパー",
            caption=(
                "コットン100％の6重ガーゼスリーパーです。"
                "関連商品 3重ガーゼスリーパー ベビーサイズ"
            ),
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 1)), context=GenerationContext()
        )

        self.assertFalse(
            any("source_fact_conflict" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_seo_category_gauze_layers_do_not_conflict_with_sold_item(self) -> None:
        product = replace(
            product_for("baby_sleep"),
            name="フランネル スリーパー 新生児",
            catchcopy="裏地は綿100％の2重ガーゼ",
            caption=(
                "表面はフランネル、裏地は綿100％の2重ガーゼです。"
                "商品カテゴリ：6重ガーゼ 4重ガーゼ 2重ガーゼ スリーパー"
            ),
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 1)), context=GenerationContext()
        )

        self.assertFalse(
            any("source_fact_conflict" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_selectable_gauze_layer_variants_do_not_conflict(self) -> None:
        product = replace(
            product_for("baby_sleep"),
            name="スリーパー 新生児 6重 4重 ガーゼ 綿 前開き",
            catchcopy="コットン100％の6重ガーゼで通気性・保湿性に優れたスリーパー",
            caption=(
                "商品仕様 バリエーション 生地の厚さ 4重ガーゼ 6重ガーゼ。"
                "季節に合わせて選べる4重・6重ガーゼをご用意しました。"
                "本体は綿100％で、家庭の洗濯機で洗えます。"
            ),
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 13)), context=GenerationContext()
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertFalse(
            any("source_fact_conflict" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_sleeper_with_concrete_baby_care_item_still_requires_review(self) -> None:
        generated = generate("baby_sleep")
        conflicted_attributes = replace(
            generated.attributes,
            source_product_text="ガーゼ スリーパー 綿 保湿 ベビーローション",
        )

        errors = validate_post(generated, conflicted_attributes)

        self.assertTrue(any("product_type_keyword_conflict" in error for error in errors), errors)

    def test_swaddle_without_zipper_never_invents_zipper_title_or_copy(self) -> None:
        product = replace(
            product_for("swaddle"),
            name="コットン スワドル おくるみ 新生児",
            catchcopy="スワドル 素材 洗濯方法",
            caption="コットン素材のおくるみ",
        )
        for seed in range(12):
            varied = replace(product, url=f"https://example.com/swaddle/no-zipper-{seed}")
            generated = FixedRulePostGenerator().generate(
                score_product(varied, date(2026, 10, 1)), context=GenerationContext()
            )
            self.assertNotIn("ファスナー", generated.title + generated.body)

    def test_maternity_body_pillow_is_not_treated_as_dedicated_nursing_cushion(self) -> None:
        product = replace(
            product_for("nursing_support"),
            name="妊娠枕 抱き枕 C型 授乳クッション マタニティ ロング",
            caption="妊娠中の抱き枕 産後は授乳にも使える",
            catchcopy="C字型 体圧分散",
        )

        self.assertEqual(classify_product_type(product), "unknown")

    def test_nursing_cushion_seo_body_pillow_term_does_not_invent_long_pillow(self) -> None:
        product = replace(
            product_for("nursing_support"),
            name=(
                "エルゴ 授乳クッション ナチュラルカーブ ナーシングピロー "
                "新生児 授乳枕 クッション 抱き枕 硬め カバー付き"
            ),
            caption=(
                "授乳専用設計のウレタンフォームで、赤ちゃんの頭を支える高さと硬さを保つ。"
                "カバーは取り外して洗濯可能。"
            ),
            catchcopy="親子の授乳を支える専用設計の授乳クッション",
            url="https://example.com/nursing/seo-body-pillow-term",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 11, 28)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("ロング抱き枕", generated.body)
        self.assertNotIn("授乳にも使える抱き枕", generated.body)
        self.assertIn("授乳クッション", generated.title + generated.body)

    def test_breast_pump_is_not_treated_as_bottle_holder_support(self) -> None:
        product = replace(
            product_for("nursing_support"),
            name="電動さく乳器 ハンズフリー 電動搾乳器",
            caption="母乳育児向けの搾乳ポンプ",
            catchcopy="授乳用品",
        )

        self.assertEqual(classify_product_type(product), "unknown")

    def test_specific_listing_facts_survive_quality_rewrites(self) -> None:
        cases = [
            (
                replace(
                    product_for("formula"),
                    name="粉ミルク ステップ2 6〜12カ月 800g 6缶 海外通販",
                    catchcopy="粉ミルク 6〜12カ月 800g 6缶 授乳 夜間 残量管理 海外通販",
                ),
                ["6〜12カ月", "800g", "6缶", "海外通販", "賞味期限"],
            ),
            (
                replace(
                    product_for("baby_sleep"),
                    name="6重ガーゼ スリーパー 日本製 新生児",
                    catchcopy="6重ガーゼ スリーパー 綿 夜 寝冷え 洗える",
                ),
                ["6重ガーゼ", "サイズ", "素材"],
            ),
            (
                replace(
                    product_for("baby_care"),
                    name="ベビー保湿剤 250g 顔 全身 ポンプ",
                    catchcopy="ベビーローション ベビークリーム 保湿 250g 全身 ポンプ",
                ),
                ["250g", "ポンプ", "全身"],
            ),
            (
                replace(
                    product_for("swaddle"),
                    name="スワドル 新生児 綿100% 上下ファスナー",
                    catchcopy="モロー反射 スワドル 夜 綿100% ファスナー",
                ),
                ["綿100", "ファスナー", "サイズ"],
            ),
        ]
        for product, required in cases:
            generated = FixedRulePostGenerator().generate(
                score_product(product, date(2026, 10, 4)),
                context=GenerationContext(),
            )
            self.assertEqual(generated.status, "ready", (product.name, generated.quality_errors))
            for value in required:
                self.assertIn(value, generated.body, (product.name, generated.body))

    def test_formula_with_bonus_wipes_keeps_formula_identity(self) -> None:
        name = "雪印 粉ミルク 820g 4缶 おしりふき80枚付き"
        product = replace(
            product_for("formula"),
            name=name,
            caption=name,
            catchcopy=name,
        )

        self.assertEqual(classify_product_type(product), "formula")

    def test_carrier_with_wipes_storage_is_not_classified_as_wipes(self) -> None:
        for index, carrier_name in enumerate(
            (
                "ヒップシート",
                "抱っこひも",
                "だっこ紐",
                "ベビーキャリア",
                "ベビーキャリー",
                "BABY CARRIER",
                "HIP SEAT",
                "スリング",
            )
        ):
            with self.subTest(carrier_name=carrier_name):
                product = replace(
                    product_for("wipes"),
                    name=(
                        f"{carrier_name} コンパクト おむつ おしりふき "
                        "収納ポケット 耐荷重20kg"
                    ),
                    caption=(
                        "腰が座ってから使う抱っこ用品。3つのポケットに"
                        "おしりふきやおむつを収納できます。耐荷重20kgまで。"
                    ),
                    catchcopy=f"{carrier_name} 収納ポケット 20kg",
                    url=f"https://example.com/carrier/{index}",
                )

                self.assertEqual(classify_product_type(product), "unknown")

        self.assertEqual(classify_product_type(product_for("wipes")), "wipes")
        self.assertEqual(classify_product_type(product_for("diaper")), "diaper")

    def test_formula_refill_bags_never_use_can_wording(self) -> None:
        name = "森永 E赤ちゃん エコらくパック はじめてセット 800g（400g×2袋） 粉ミルク"
        for index in range(12):
            product = replace(
                product_for("formula"),
                name=name,
                caption=name,
                catchcopy=name,
                url=f"https://example.com/formula/refill-{index}",
            )
            generated = FixedRulePostGenerator().generate(
                score_product(product, date(2026, 10, 5)),
                context=GenerationContext(),
            )
            self.assertEqual(generated.status, "ready", generated.quality_errors)
            self.assertIn("袋", generated.body)
            self.assertNotIn("缶", generated.body)
            self.assertNotIn("本数", generated.title)

    def test_formula_composite_pack_uses_sale_unit_facts(self) -> None:
        name = "明治ほほえみ(2缶入×2セット(1缶780g)) 粉ミルク"
        product = replace(
            product_for("formula"),
            name=name,
            caption=name,
            catchcopy=f"{name} 授乳 夜間 残量管理",
            url="https://example.com/formula/composite-pack",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 9)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertIn("780g", generated.body)
        self.assertIn("計4缶", generated.body)
        self.assertIn("2缶入×2セット", generated.body)
        self.assertFalse(
            any("product_specific_fact_missing" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_lotion_infused_wipes_keep_wipes_identity(self) -> None:
        name = "おしりふき ベビーローション入 80枚 36個セット"
        product = replace(
            product_for("wipes"),
            name=name,
            caption="保湿ケア ベビーローション",
            catchcopy="赤ちゃんの毎日に",
        )

        self.assertEqual(classify_product_type(product), "wipes")
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 2)),
            context=GenerationContext(),
        )
        self.assertEqual(generated.status, "ready", generated.quality_errors)

        scored = score_product(product, date(2026, 10, 2))
        attributes = extract_attributes(product)
        pattern = next(value for value in PATTERNS["wipes"] if value.pattern_id == "wipes_05")
        base = build_candidate(scored, attributes, pattern, 0)
        title, body = add_distinctive_product_detail(
            base.title,
            base.body,
            scored,
            attributes,
            attempt=8,
            required_terms=pattern.title_required,
        )
        changed = replace(base, title=title, body=body)
        self.assertNotIn("買い足に", title)
        self.assertNotIn("買い足へ", body)
        self.assertEqual(validate_post(changed, attributes), [])

    def test_named_sleeper_beats_generic_care_and_okurumi_terms(self) -> None:
        name = "6重ガーゼ スリーパー ベビー おくるみ 綿 寝冷え対策"
        product = replace(
            product_for("baby_sleep"),
            name=name,
            caption="保湿性のあるガーゼ 寝冷え対策",
            catchcopy="洗い替えにも",
        )

        self.assertEqual(classify_product_type(product), "baby_sleep")
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 2)),
            context=GenerationContext(),
        )
        self.assertEqual(generated.status, "ready", generated.quality_errors)

    def test_named_sleeper_with_trailing_swaddle_seo_term_requires_review(self) -> None:
        name = (
            "厚手タイプ 本物の綿毛布スリーパー 袖なし nuQun ベビー毛布 冬 "
            "キッズ 着る毛布 スリーパー 赤ちゃん パジャマ 新生児 スワドル ベスト"
        )
        product = replace(
            product_for("baby_sleep"),
            name=name,
            caption="綿100%の袖なしスリーパー。サイズ表と洗濯表示あり。",
            catchcopy="日本製の綿毛布スリーパー",
        )

        self.assertEqual(classify_product_type(product), "unknown")

    def test_requested_non_diaper_products_do_not_become_diaper(self) -> None:
        cases = [
            "おくるみ スワドル 新生児",
            "授乳クッション",
            "抱っこ布団",
            "ベビー保湿剤 ベビーローション",
            "ベビー スリーパー ガーゼ",
            "木製手押し車",
            "木製ままごと",
            "木製パズル",
            "木製楽器",
        ]
        for name in cases:
            product = replace(product_for("wipes"), name=name, caption=name, catchcopy=name)
            self.assertNotEqual(classify_product_type(product), "diaper", name)

    def test_review_rows_do_not_pollute_generation_history(self) -> None:
        context = GenerationContext.from_history(
            [
                {"ステータス": "needs_review", "タイトル": "失敗タイトル", "投稿文": "失敗本文"},
                {"ステータス": "ERROR", "タイトル": "エラータイトル", "投稿文": "エラー本文"},
                {"ステータス": "ready", "タイトル": "投稿済みタイトル", "投稿文": "投稿済み本文"},
            ]
        )

        self.assertEqual(context.historical_titles, {"投稿済みタイトル"})
        self.assertEqual(context.historical_bodies, ["投稿済み本文"])

    def test_caption_cross_sell_terms_do_not_override_product_identity(self) -> None:
        bookshelf = Product(
            category="絵本",
            name="幅73cm 絵本ラック 本棚 おもちゃ収納",
            url="https://example.com/bookshelf",
            price=6599,
            review_count=192,
            review_average=4.64,
            caption="紙おむつ オムツ おむつ替え まとめ買い",
            catchcopy="子ども部屋の絵本収納",
            shop_name="家具店",
            image_url="https://example.com/bookshelf.jpg",
        )
        self.assertEqual(classify_product_type(bookshelf), "unknown")

    def test_caption_cross_sell_terms_do_not_pollute_baby_care_features(self) -> None:
        nozzle = Product(
            category="育児家電",
            name="鼻水吸引用 透明ロングシリコンノズル ベビースマイル用",
            url="https://example.com/nozzle",
            price=700,
            review_count=2119,
            review_average=4.36,
            caption="爪切り 体温計も取り扱っています",
            catchcopy="鼻水吸引器用 交換ノズル",
            shop_name="ベビー用品店",
            image_url="https://example.com/nozzle.jpg",
        )
        attributes = extract_attributes(nozzle)
        self.assertEqual(attributes.product_type, "baby_care")
        self.assertEqual(attributes.short_product_label, "鼻吸い器用ノズル")
        self.assertIn("nasal_aspirator", attributes.confirmed_features)
        self.assertNotIn("nail_care", attributes.confirmed_features)
        self.assertNotIn("thermometer", attributes.confirmed_features)
        generated = FixedRulePostGenerator().generate(
            score_product(nozzle, date(2026, 6, 28)),
            context=GenerationContext(),
        )
        self.assertEqual(generated.status, "ready", generated.quality_errors)

    def test_baby_oil_identity_beats_lotion_seo_terms(self) -> None:
        product = Product(
            category="ベビーケア",
            name=(
                "生の椿油 15ml 椿オイル 保湿 ローション ボディケア "
                "ヘアオイル ベビーオイル 子供 全身 肌 髪"
            ),
            url="https://example.com/baby-care/camellia-oil",
            price=1980,
            review_count=120,
            review_average=4.5,
            caption="無添加100％のベビーオイルとして使える椿油",
            catchcopy="携帯用の保湿オイル",
            shop_name="椿油店",
            image_url="https://example.com/baby-care/camellia-oil.jpg",
        )

        attributes = extract_attributes(product)
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 24)),
            context=GenerationContext(),
        )

        self.assertEqual(attributes.product_type, "baby_care")
        self.assertEqual(attributes.short_product_label, "ベビーオイル")
        self.assertIn("baby_oil", attributes.confirmed_features)
        self.assertNotIn("baby_lotion", attributes.confirmed_features)
        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertTrue(generated.title.startswith("ベビーオイル｜"))
        self.assertIn("#ベビーオイル", generated.hashtags)
        self.assertNotIn("#ベビーローション", generated.hashtags)
        self.assertIn("ベビーオイル", generated.recommendation_reason)

    def test_specific_sleep_light_beats_generic_baby_sleep_terms(self) -> None:
        product = replace(
            product_for("sleep_light"),
            name="ホワイトノイズマシン ベッドライト 授乳ライト",
            catchcopy="ナイトライト コードレス タイマー付き",
        )
        self.assertEqual(classify_product_type(product), "sleep_light")

    def test_product_name_must_independently_ground_parenting_identity(self) -> None:
        product = replace(
            product_for("sleep_light"),
            name="デジタル置き時計 USB充電 音量調整 インテリア用",
            caption="ホワイトノイズ 授乳ライト 寝かしつけ",
            catchcopy="ホワイトノイズ 授乳ライト",
        )

        self.assertEqual(classify_product_type(product), "sleep_light")
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 2)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "needs_review")
        self.assertTrue(
            any("product_identity_mismatch" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_adult_formula_cannot_generate_infant_feeding_copy(self) -> None:
        product = replace(
            product_for("formula"),
            name=(
                "ミルク生活プラス スティックタイプ 10本入×3箱セット "
                "大人のための粉ミルク 高齢者 栄養補助食品"
            ),
            caption="20g 10本 粉ミルク 栄養補助食品",
            catchcopy="大人の健康を支える粉ミルク",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 28)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "needs_review")
        self.assertTrue(
            any(
                "non_parenting_product_identity" in error
                for error in generated.quality_errors
            ),
            generated.quality_errors,
        )

    def test_sleep_light_with_night_light_overlap_stays_quality_ready(self) -> None:
        product = replace(
            product_for("sleep_light"),
            name="ホワイトノイズマシン 授乳ライト ナイトライト",
            caption="寝かしつけ前の夜のお世話に",
            catchcopy="音量調整付き",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 2)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)

    def test_diaper_compatible_trash_bin_is_not_paper_diaper(self) -> None:
        product = replace(
            product_for("diaper"),
            name="ふた付き ゴミ箱 ダストボックス オムツ入れ 収納ボックス",
            caption="おもちゃ箱 洗濯カゴ オムツ入れ",
            catchcopy="ふた付きバケツ 10L",
        )
        self.assertEqual(classify_product_type(product), "unknown")

    def test_wooden_toy_non_blocks_do_not_become_wooden_blocks(self) -> None:
        cases = [
            ("木製手押し車", "baby_walker_toy"),
            ("木製ままごと", "unknown"),
            ("木製パズル", "unknown"),
            ("木製楽器", "unknown"),
        ]
        for name, expected in cases:
            product = replace(product_for("wipes"), name=name, caption=name, catchcopy=name)
            self.assertEqual(classify_product_type(product), expected, name)

    def test_baby_bedding_replacement_covers_are_not_treated_as_bedding(self) -> None:
        cover_names = [
            "抱っこ布団カバー 日本製 ダブルガーゼ mayu ねんねクッション専用",
            "ねんねクッション専用カバー 洗い替え用",
            "ベビー布団 交換用 カバー 単品",
        ]
        for name in cover_names:
            product = replace(
                product_for("baby_bedding"),
                name=name,
                caption=name,
                catchcopy=name,
                url=f"https://example.com/bedding-cover/{len(name)}",
            )
            self.assertEqual(classify_product_type(product), "unknown", name)

        bedding_with_cover = replace(
            product_for("baby_bedding"),
            name="抱っこ布団 カバー付き 日本製 ダブルガーゼ",
            caption="抱っこ布団本体 カバー付き 洗える",
            catchcopy="抱っこ布団本体とカバーのセット",
        )
        self.assertEqual(classify_product_type(bedding_with_cover), "baby_bedding")

    def test_baby_walker_toy_posts_are_not_blocks_or_walking_claims(self) -> None:
        cases = [
            "木製 手押し車",
            "ファーストウォーカー",
            "ベビーウォーカー",
            "カタカタ 押し車",
            "つかまり立ち おもちゃ",
        ]
        forbidden = ["積み木", "歩けるようになる", "成長が早まる", "必ず", "絶対", "万能", "完璧"]
        for name in cases:
            product = replace(
                product_for("baby_walker_toy"),
                name=name,
                caption=f"{name} 木製 リビング つかまり立ち",
                catchcopy=f"{name} 木製 リビング つかまり立ち",
                url=f"https://example.com/baby-walker/{name}",
            )
            generated = FixedRulePostGenerator().generate(
                score_product(product, date(2026, 6, 16)),
                context=GenerationContext(),
            )
            self.assertEqual(generated.attributes.product_type, "baby_walker_toy")
            self.assertEqual(generated.status, "ready", generated.quality_errors)
            self.assertGreaterEqual(len(generated.body), 160, generated.body)
            self.assertLessEqual(len(generated.body), 260, generated.body)
            self.assertLessEqual(len(split_sentences(generated.body)), 3, generated.body)
            self.assertFalse(any(term in generated.body for term in forbidden), generated.body)

    def test_baby_walker_distinctive_rewrites_keep_natural_particles(self) -> None:
        product = product_for("baby_walker_toy")
        scored = score_product(product, date(2026, 10, 3))
        attributes = extract_attributes(product)
        generated = generate("baby_walker_toy")

        for attempt in range(8, MAX_GENERATION_ATTEMPTS):
            _title, body = add_distinctive_product_detail(
                generated.title,
                generated.body,
                scored,
                attributes,
                attempt=attempt,
                required_terms=("押して",),
            )
            self.assertNotIn("押して遊ぶで", body, (attempt, body))

    def test_baby_bedding_copy_uses_one_product_identity_and_concrete_pain(self) -> None:
        generated = generate("baby_bedding")

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertIn("寝かしつけ前", generated.body)
        self.assertIn("探し直す手間を減らせる", generated.body)
        self.assertNotIn("抱っこ布団・ねんねクッション", generated.body)
        self.assertNotIn("家のどこで使うか決め", generated.body)

    def test_quality_gate_rejects_known_awkward_generated_phrases(self) -> None:
        cases = [
            ("baby_walker_toy", "押して遊ぶで使う"),
            ("baby_walker_toy", "押して遊ぶで探す手間"),
            ("activity_cube", "ピース数があるタイプなら"),
        ]
        for product_type, phrase in cases:
            generated = generate(product_type)
            changed = replace(generated, body=generated.body + phrase)
            self.assertIn(
                "marketing_awkward_condition: 不自然または根拠の弱い定型表現を使用",
                validate_post(changed, changed.attributes),
                (product_type, phrase),
            )

        bedding = generate("baby_bedding")
        changed = replace(bedding, body=bedding.body + "抱っこ布団・ねんねクッション・ベビー布団なら使いやすいです。")
        self.assertIn(
            "marketing_generic_copy: 寝具の商品名列挙または一般論を使用",
            validate_post(changed, changed.attributes),
        )

    def test_six_product_specific_rewrites_stay_natural_across_attempts(self) -> None:
        product_types = [
            "activity_cube",
            "baby_walker_toy",
            "baby_care",
            "baby_sleep",
            "baby_bedding",
            "swaddle",
            "stroller_storage",
            "diaper",
            "nursing_support",
        ]
        attempts = [8, 9, 16, 24, 40, 56]
        forbidden = [
            "暮らしへ足す",
            "｜ケアに",
            "のどこへ置く",
            "必要な時に取り出し、使い終わった後に戻す",
            "使った後まで見通して",
            "を選べるアクティビティキューブなら",
            "を選べるベビーウォーカーなら",
            "必要な動きに合うか",
            "対象月齢で迷う時間を減らして",
            "場面を手がかりに",
            "使う回数を見ながら",
        ]
        for product_type in product_types:
            product = product_for(product_type)
            scored = score_product(product, date(2026, 10, 3))
            attributes = extract_attributes(product)
            pattern = PATTERNS[product_type][0]
            for attempt in attempts:
                generated = build_candidate(scored, attributes, pattern, attempt)
                self.assertFalse(
                    any(value in f"{generated.title}{generated.body}" for value in forbidden),
                    (product_type, attempt, generated.title, generated.body),
                )
                self.assertLess(generated.body.count(attributes.short_product_label), 3)
                self.assertEqual(
                    validate_post(generated, attributes),
                    [],
                    (product_type, attempt, generated.title, generated.body),
                )

    def test_vague_distinctive_titles_are_rejected(self) -> None:
        generated = generate("baby_care")
        for title in [
            "ベビー保湿剤｜暮らしへ足す",
            "ベビー保湿剤｜ケアに",
            "ベビー保湿剤｜ケア用品向け",
            "紙おむつ｜サイズに",
            "授乳クッション｜場面に使いやすい",
            "スリーパー｜ガーゼ素材のスリーパー",
        ]:
            changed = replace(generated, title=title)
            self.assertIn(
                "title_content_mismatch: 商品と利用場面が伝わらない曖昧タイトル",
                validate_post(changed, changed.attributes),
            )

    def test_walking_practice_alone_does_not_claim_standing_stage(self) -> None:
        name = "木製 手押し車 歩行練習 1歳半 対象"
        product = replace(
            product_for("baby_walker_toy"),
            name=name,
            caption=name,
            catchcopy=name,
            url="https://example.com/walker/age-grounding",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 3)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("つかまり立ち期", f"{generated.title}{generated.body}")
        self.assertNotIn("#つかまり立ち期", generated.hashtags)
        self.assertIn("対象年齢", generated.body)

    def test_block_posts_do_not_end_with_weak_room_copy(self) -> None:
        weak_phrases = [
            "確認したい",
            "確認しておきたい",
            "確かめておきたい",
            "チェックしたい",
            "見ておきたい",
            "比べたい",
            "比較したい",
            "検討したい",
            "判断したい",
            "選びたい",
            "時間を作れ",
            "動きを試しやすく",
            "使い分けられます",
            "変えられます",
            "続けやすいです",
            "同じ道具でも",
        ]
        for product_type in ["wooden_blocks", "magnetic_blocks", "baby_walker_toy", "activity_cube", "sound_blocks", "ring_toy"]:
            generated = generate(product_type)
            self.assertEqual(generated.status, "ready", generated.quality_errors)
            self.assertFalse(any(phrase in generated.body for phrase in weak_phrases), generated.body)

    def test_weak_room_copy_is_rejected(self) -> None:
        generated = generate("magnetic_blocks")
        changed = replace(generated, body=generated.body + "対象年齢を確認したいです。")
        self.assertTrue(
            any("marketing_weak_cta" in error for error in validate_post(changed, changed.attributes)),
        )

        activity_cube = generate("activity_cube")
        changed = replace(
            activity_cube,
            body=activity_cube.body
            + "対象年齢・本体サイズ・置き場所を見て、家の置き場所に収まり、今の月齢で試せる遊びがあるか確認しておきたいです。",
        )
        self.assertTrue(
            any("marketing_weak_cta" in error for error in validate_post(changed, changed.attributes)),
        )

    def test_activity_cube_copy_pushes_life_change_not_checking(self) -> None:
        generated = generate("activity_cube")
        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertIn("遊び方を増やせる", generated.body)
        for weak_phrase in ["確認しておきたい", "見ておきたい", "比べたい", "判断したい", "選びたい"]:
            self.assertNotIn(weak_phrase, generated.body)
        self.assertNotIn("ピース数があるタイプなら", generated.body)

    def test_magnetic_blocks_do_not_mix_conflicting_quantities(self) -> None:
        generated = generate("magnetic_blocks")

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertIn("48ピース", generated.body)
        self.assertNotIn("50個", generated.body)

    def test_magnetic_blocks_normalize_pcs_and_avoid_label_repetition(self) -> None:
        product = replace(
            product_for("magnetic_blocks"),
            name="マグネット ブロック 100pcs 2cm ミニフィグ8体",
            caption="マグネットブロック 100pcs 平面 立体 組み立て",
            catchcopy="マグネットブロック 100pcs 平面 立体 組み立て",
            url="https://example.com/blocks/100pcs",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 4)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertIn("100ピース", generated.body)
        self.assertLessEqual(generated.body.count("マグネットブロック"), 2)
        self.assertNotIn("マグネットブロックをマグネットブロック", generated.body)
        self.assertNotEqual(
            generated.title,
            "マグネットブロック｜マグネットブロック",
        )

    def test_magnetic_blocks_do_not_treat_absorption_counts_as_piece_counts(self) -> None:
        product = replace(
            product_for("magnetic_blocks"),
            name=(
                "磁石ブロック 強力 マグネットキューブ ブロック おもちゃ "
                "ランダム 知育玩具"
            ),
            caption=(
                "通常版 4個 吸着 強力版 6個 吸着 超強力版 7個 吸着 "
                "50pcs 100pcs 150pcs 200pcs"
            ),
            catchcopy="子供用 4個6個7個 吸着",
            url="https://example.com/blocks/absorption-counts",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 18)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("4個のマグネットブロック", generated.body)
        self.assertNotIn("6個のマグネットブロック", generated.body)
        self.assertNotIn("7個のマグネットブロック", generated.body)
        self.assertNotIn("4個のマグネットブロック", generated.recommendation_reason)
        self.assertNotIn("6個のマグネットブロック", generated.recommendation_reason)
        self.assertNotIn("7個のマグネットブロック", generated.recommendation_reason)
        self.assertNotIn("150個のマグネットブロック", generated.recommendation_reason)
        invalid_reason = replace(
            generated,
            recommendation_reason=(
                "平面から立体へ組み立てる遊びを楽しみたい家庭に合い、"
                "4個のマグネットブロックで形を組み替えられる一方、"
                "対象年齢は購入前に確認したい。"
            ),
        )
        self.assertTrue(
            any(
                "magnetic_absorption_count_misused" in error
                for error in validate_post(invalid_reason, invalid_reason.attributes)
            )
        )

    def test_magnetic_blocks_avoid_unverified_example_copy_and_add_purchase_checks(self) -> None:
        product = replace(
            product_for("magnetic_blocks"),
            name="知育玩具 マグネット ブロック 磁石 おもちゃ 100ピース MAGROCK マグロック",
            caption="マグネットブロック 100ピース 組み立て遊び",
            catchcopy="磁石でつながるブロック 100ピース",
            url="https://example.com/blocks/mag100",
        )
        scored = score_product(product, date(2026, 10, 5))
        attributes = extract_attributes(product)
        generated = generate("magnetic_blocks")
        for attempt in range(8, 24):
            title, body = add_distinctive_product_detail(
                generated.title,
                generated.body,
                scored,
                attributes,
                attempt=attempt,
            )
            changed = replace(
                generated,
                title=title,
                body=body,
                hashtags=hashtags_for(attributes, title=title, body=body),
                attributes=attributes,
            )
            self.assertNotIn("見本をまねる", body)
            self.assertTrue(
                any(term in body for term in ["対象年齢", "パーツサイズ", "互換性"]),
                body,
            )
            self.assertEqual(validate_post(changed, attributes), [], (attempt, title, body))

    def test_known_bad_repeated_or_false_enjoyment_titles_are_rejected(self) -> None:
        cases = [
            ("magnetic_blocks", "マグネットブロック｜マグネットブロック", "区切り前後で商品名だけを反復"),
            ("baby_sleep", "スリーパー｜寝冷えを楽しむ", "遊び商品ではないのに楽しむ訴求を使用"),
            ("baby_care", "ベビー保湿剤｜家族を楽しむ", "遊び商品ではないのに楽しむ訴求を使用"),
        ]
        for product_type, title, expected in cases:
            generated = generate(product_type)
            errors = validate_post(replace(generated, title=title), generated.attributes)
            self.assertTrue(any(expected in error for error in errors), (title, errors))

    def test_marketing_rewrites_do_not_turn_required_scene_terms_into_enjoyment(self) -> None:
        cases = [
            ("baby_sleep", "寝冷えを楽しむ"),
            ("baby_care", "家族を楽しむ"),
        ]
        for product_type, forbidden in cases:
            product = product_for(product_type)
            scored = score_product(product, date(2026, 10, 4))
            attributes = extract_attributes(product)
            for pattern in PATTERNS[product_type]:
                generated = build_candidate(scored, attributes, pattern, 24)
                self.assertNotIn(forbidden, generated.title, (product_type, pattern.pattern_id))
                self.assertFalse(
                    any("遊び商品ではないのに楽しむ訴求" in error for error in validate_post(generated, attributes)),
                    (product_type, pattern.pattern_id, generated.title),
                )

    def test_unconfirmed_quantity_in_body_is_rejected(self) -> None:
        generated = generate("magnetic_blocks")
        changed = replace(generated, body=generated.body + "50個でも遊べます。")

        self.assertTrue(
            any("unsupported_quantity_claim" in error for error in validate_post(changed, changed.attributes)),
        )

    def test_conflicting_block_counts_are_rejected(self) -> None:
        generated = generate("magnetic_blocks")
        attributes = replace(
            generated.attributes,
            confirmed_quantity_features=("48ピース", "50個"),
        )
        changed = replace(
            generated,
            body=generated.body + "50個のパーツとしても扱えます。",
            attributes=attributes,
        )

        self.assertTrue(
            any("quantity_conflict" in error for error in validate_post(changed, attributes)),
        )

    def test_kids_camera_copy_does_not_repeat_return_home_review_benefit(self) -> None:
        generated = generate("kids_camera")

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertLessEqual(generated.body.count("帰宅後"), 1, generated.body)
        self.assertLessEqual(generated.body.count("見返"), 1, generated.body)

    def test_kids_camera_uses_natural_feature_grammar_and_purchase_checks(self) -> None:
        product = replace(
            product_for("kids_camera"),
            name="キッズカメラPRO ゲームなし 本体80g 3200万画素 16GBSDカード付 USB充電",
            caption="子ども用カメラ ゲームなし SDカード付き USB充電",
            catchcopy="散歩や旅行で写真撮影",
            url="https://example.com/kids-camera/pro",
        )
        scored = score_product(product, date(2026, 10, 5))
        attributes = extract_attributes(product)
        feature = confirmed_feature_phrase(attributes)
        self.assertIn("SDカード付き", feature)
        self.assertIn("ゲーム機能なし", feature)
        self.assertNotIn("SDカード・ゲームなしに対応", feature)
        generated = generate("kids_camera")
        for attempt in range(8, 24):
            title, body = add_distinctive_product_detail(
                generated.title,
                generated.body,
                scored,
                attributes,
                attempt=attempt,
            )
            changed = replace(
                generated,
                title=title,
                body=body,
                hashtags=hashtags_for(attributes, title=title, body=body),
                attributes=attributes,
            )
            self.assertNotIn("話す時間が増え", body)
            self.assertTrue(
                any(term in body for term in ["対象年齢", "充電方式", "SDカード"]),
                body,
            )
            self.assertEqual(validate_post(changed, attributes), [], (attempt, title, body))

    def test_kids_camera_base_copy_uses_purchase_facts_not_predicted_conversation(self) -> None:
        product = replace(
            product_for("kids_camera"),
            name="キッズカメラ トイカメラ ゲームなし 4800万画素 USB充電 子供用カメラ",
            caption="キッズカメラ 自撮り 動画 USB充電 日本語操作画面",
            catchcopy="ゲームなしで写真撮影",
            url="https://item.rakuten.co.jp/ahanashop/camera21",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 5)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("何を撮ったか聞く時間ができ", generated.body)
        self.assertNotIn("話す時間が増え", generated.body)
        self.assertNotIn("外出後の話題が増え", generated.body)
        self.assertNotIn("話しやすく", generated.body)
        self.assertNotIn("保存方法を確認", generated.title)
        self.assertNotIn("機能を確認", generated.title)
        self.assertTrue(
            any(term in generated.body for term in ["対象年齢", "充電方式", "保存方法", "付属品"]),
            generated.body,
        )

    def test_kids_camera_late_rewrites_use_natural_photo_scenes(self) -> None:
        product = product_for("kids_camera")
        scored = score_product(product, date(2026, 10, 4))
        attributes = extract_attributes(product)
        generated = generate("kids_camera")
        forbidden = [
            "キッズカメラを選べるキッズカメラ",
            "写真を撮るのどこへ置く",
            "写真を撮るの近く",
        ]
        for attempt in [8, 16, 24, 40, 56]:
            title, body = add_distinctive_product_detail(
                generated.title,
                generated.body,
                scored,
                attributes,
                attempt=attempt,
                required_terms=("写真を撮る",),
            )
            changed = replace(generated, title=title, body=body)
            self.assertFalse(any(value in f"{title}{body}" for value in forbidden), (attempt, title, body))
            self.assertEqual(validate_post(changed, attributes), [], (attempt, title, body))

    def test_known_awkward_kids_camera_phrases_are_rejected(self) -> None:
        generated = generate("kids_camera")
        for phrase in [
            "キッズカメラを選べるキッズカメラ",
            "写真を撮るのどこへ置く",
            "写真を撮るの近く",
        ]:
            changed = replace(generated, body=generated.body + phrase)
            self.assertTrue(
                any("不自然または根拠の弱い定型表現" in error for error in validate_post(changed, changed.attributes)),
                phrase,
            )

    def test_kids_camera_does_not_claim_unconfirmed_smartphone_transfer(self) -> None:
        product = replace(
            product_for("kids_camera"),
            name="キッズカメラ ゲームなし 32GBカード付き",
            caption="キッズカメラ 写真 動画 ゲームなし 32GBカード付き",
            catchcopy="子ども用カメラ ゲームなし 写真遊び",
            url="https://example.com/kids-camera/no-transfer",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 4)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("スマホへ移せる", f"{generated.title}{generated.body}")
        self.assertNotIn("スマホ転送", f"{generated.title}{generated.body}")
        self.assertNotIn("#スマホ転送", generated.hashtags)

        unsupported = replace(
            generated,
            title="キッズカメラ｜スマホへ移せるカメラを",
        )
        self.assertTrue(
            any(
                "スマホへ移せる" in error and "根拠がない" in error
                for error in validate_post(unsupported, generated.attributes)
            )
        )

    def test_duplicate_benefit_repetition_is_rejected(self) -> None:
        generated = generate("kids_camera")
        changed = replace(
            generated,
            body=(
                "外出先で子どもが写真を撮れるキッズカメラです。"
                "撮った写真を帰宅後に親子で見返せます。"
                "帰宅後に写真を選ぶことで、外出の出来事を親子で振り返れます。"
            ),
        )

        self.assertTrue(
            any("duplicate_phrase" in error for error in validate_post(changed, changed.attributes)),
        )

    def test_repeated_took_photo_phrase_is_rejected(self) -> None:
        generated = generate("kids_camera")
        changed = replace(
            generated,
            body=(
                "【キッズカメラ｜子ども目線の写真遊び】外出先で写真を撮りたい時に使えます。"
                "撮った写真は帰宅後に親子で見返せます。"
                "撮った写真を家族で選べば、外出の出来事を振り返れます。"
            ),
        )
        self.assertTrue(
            any("duplicate_phrase" in error for error in validate_post(changed, changed.attributes))
        )

    def test_autonomous_feeding_support_requires_manual_review(self) -> None:
        product = replace(
            product_for("nursing_support"),
            name="授乳クッション セルフミルク 赤ちゃんが自分で飲む 哺乳瓶ホルダー",
            caption="ハンズフリー授乳 ママ代行 哺乳瓶ホルダー",
            catchcopy="赤ちゃんが自分で飲む授乳補助商品",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 6)),
            context=GenerationContext(),
        )
        self.assertEqual(generated.status, "needs_review")
        self.assertTrue(
            any("manual_review_required" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_normal_run_never_calls_openai(self) -> None:
        with patch.dict(os.environ, {"OPENAI_API_KEY": "secret-value"}):
            with patch("urllib.request.urlopen") as urlopen:
                generated = generate("wipes")
        urlopen.assert_not_called()
        self.assertEqual(generated.generation_mode, "fallback")
        self.assertEqual(generated.source, "固定ルール")

    def test_openai_key_does_not_change_generation_mode(self) -> None:
        with patch.dict(os.environ, {"OPENAI_API_KEY": "secret-value"}):
            generated = generate("kids_camera")
        self.assertEqual(generated.generation_mode, "fallback")
        self.assertNotIn("OpenAI", generated.source)

    def test_legacy_openai_generator_requires_explicit_double_opt_in(self) -> None:
        with patch.dict(
            os.environ,
            {
                "OPENAI_API_KEY": "secret-value",
                "USE_OPENAI": "false",
                "GENERATION_MODE": "fallback",
            },
        ):
            generator = OpenAIPostGenerator(
                api_key="secret-value",
                session=object(),
            )
        self.assertFalse(generator.enabled)

    def test_workflow_does_not_receive_openai_settings(self) -> None:
        workflow = (
            Path(__file__).resolve().parents[1] / ".github" / "workflows" / "daily.yml"
        ).read_text(encoding="utf-8")
        self.assertNotIn("OPENAI_API_KEY", workflow)
        self.assertNotIn("OPENAI_MODEL", workflow)
        self.assertIn("GENERATION_MODE: fallback", workflow)
        self.assertIn("timeout-minutes: 30", workflow)

    def test_ring_toy_rejects_magnetic_block_copy(self) -> None:
        generated = generate("ring_toy")
        generated.body += "マグネットブロックでも遊べます。"
        self.assertIn(
            "別商品または商品タイプ違いの特徴が混入",
            validate_post(generated, generated.attributes),
        )

    def test_activity_cube_rejects_wooden_block_copy(self) -> None:
        generated = generate("activity_cube")
        generated.body += "木製つみきとして並べられます。"
        self.assertIn(
            "別商品または商品タイプ違いの特徴が混入",
            validate_post(generated, generated.attributes),
        )

    def test_consumable_context_mismatches_are_rejected(self) -> None:
        cases = [
            ("wipes", "お腹を空かせた"),
            ("diaper", "授乳"),
            ("formula", "おむつ替え"),
        ]
        for product_type, phrase in cases:
            generated = generate(product_type)
            generated.body += f"{phrase}場面にも使います。"
            self.assertIn(
                "別商品または商品タイプ違いの特徴が混入",
                validate_post(generated, generated.attributes),
            )

    def test_product_type_keyword_conflict_prevents_ready(self) -> None:
        generated = generate("diaper")
        conflicted_attributes = replace(
            generated.attributes,
            source_product_text="おくるみ スワドル 新生児",
        )

        errors = validate_post(generated, conflicted_attributes)

        self.assertTrue(any("product_type_keyword_conflict" in error for error in errors), errors)

    def test_swaddle_textile_moisture_retention_is_not_baby_care_identity(self) -> None:
        product = replace(
            product_for("swaddle"),
            name="スワドル 手が出せる おくるみ 新生児 モロー反射 綿100",
            catchcopy="コットン100％ 保温 保湿 通気性 伸縮",
            caption="上下ファスナー付きの着るおくるみです。",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 1)), context=GenerationContext()
        )

        self.assertFalse(
            any("product_type_keyword_conflict" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_swaddle_with_concrete_baby_care_item_still_requires_review(self) -> None:
        generated = generate("swaddle")
        conflicted_attributes = replace(
            generated.attributes,
            source_product_text="スワドル おくるみ 綿 保湿 ベビーローション",
        )

        errors = validate_post(generated, conflicted_attributes)

        self.assertTrue(any("product_type_keyword_conflict" in error for error in errors), errors)

    def test_nursing_cushion_may_also_be_named_a_supervised_baby_bed(self) -> None:
        product = replace(
            product_for("nursing_support"),
            name="おやすみたまご 体圧分散 Cカーブ ベビークッション 授乳用品",
            catchcopy="Cカーブで支える授乳クッション ベビーベッド",
            caption="対象年齢と本体サイズ、カバーの洗濯方法、使用上の注意を確認できます。",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 13)), context=GenerationContext()
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertFalse(
            any("product_type_keyword_conflict" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_named_c_curve_nursing_cushion_wins_over_sleeper_seo_terms(self) -> None:
        product = replace(
            product_for("nursing_support"),
            name=(
                "おやすみたまごプラス 多機能Cカーブ ベッド 新生児 "
                "クッション 授乳クッション ベビーベッド スリーパー"
            ),
            catchcopy="Cカーブで支える多機能授乳クッション",
            caption=(
                "対象年齢は新生児から12ヶ月くらい。カバーは取り外して洗濯でき、"
                "授乳時は必ず大人の目が届く範囲で使用してください。"
            ),
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 16)), context=GenerationContext()
        )

        self.assertEqual(generated.attributes.product_type, "nursing_support")
        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertFalse(
            any("product_type_keyword_conflict" in error for error in generated.quality_errors),
            generated.quality_errors,
        )
        self.assertNotIn("multi_function", generated.attributes.confirmed_features)
        self.assertNotIn(
            "多機能",
            f"{generated.title}{generated.body}{generated.recommendation_reason}{' '.join(generated.hashtags)}",
        )

    def test_named_tamago_mat_hug_futon_wins_over_swaddle_seo_terms(self) -> None:
        product = replace(
            product_for("baby_bedding"),
            name=(
                "たまごマットおくるみCLOUD 抱っこ布団 日本製 おくるみ "
                "スワドル 新生児 背中スイッチ対策 ベビー"
            ),
            catchcopy="たまごマット付き抱っこ布団",
            caption=(
                "カバーはコットン100%。中芯はポリエステル100%。"
                "カバーは洗濯機で洗え、中芯は手洗いできます。"
            ),
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 16)), context=GenerationContext()
        )

        self.assertEqual(generated.attributes.product_type, "baby_bedding")
        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertFalse(
            any("product_type_keyword_conflict" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_wearable_swaddle_ignores_hug_futon_seo_term(self) -> None:
        product = replace(
            product_for("swaddle"),
            name=(
                "寝かしつけおくるみ スワドル ベビー寝袋 新生児 "
                "お昼寝用抱っこ布団 クッション"
            ),
            catchcopy="足が出ないスリーパー 寝袋 綿100",
            caption=(
                "ジッパーを上げ下げするだけで着替えられます。"
                "素材は綿100％で、家庭で洗濯できます。"
            ),
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 16)), context=GenerationContext()
        )

        self.assertEqual(generated.attributes.product_type, "swaddle")
        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertFalse(
            any("product_type_keyword_conflict" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_nursing_support_with_actual_sleeper_identity_still_requires_review(self) -> None:
        generated = generate("nursing_support")
        conflicted_attributes = replace(
            generated.attributes,
            source_product_text="授乳クッション スリーパー ベビーベッド",
        )

        errors = validate_post(generated, conflicted_attributes)

        self.assertTrue(any("product_type_keyword_conflict" in error for error in errors), errors)

    def test_explicit_formula_is_not_rejected_by_generic_nursing_category(self) -> None:
        product = replace(
            product_for("formula"),
            name="粉ミルク 800g 3缶セット 授乳用品",
            caption="粉ミルク 800g 3缶セット 授乳用品",
            catchcopy="粉ミルク まとめ買い",
            url="https://example.com/formula/nursing-category",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 1)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.attributes.product_type, "formula")
        self.assertFalse(
            any("product_type_keyword_conflict" in error for error in generated.quality_errors),
            generated.quality_errors,
        )

    def test_fabric_sound_blocks_may_also_be_described_as_plush(self) -> None:
        name = (
            "布のおもちゃ 布製 音が鳴る積み木 "
            "ふわふわアニマルブロック ぬいぐるみ 1歳"
        )
        product = replace(
            product_for("sound_blocks"),
            name=name,
            caption=name,
            catchcopy=name,
            url="https://example.com/sound-blocks/fabric-plush",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 9, 30)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.attributes.product_type, "sound_blocks")
        self.assertEqual(generated.status, "ready", generated.quality_errors)

    def test_explicit_swaddle_may_also_be_described_as_sleeper(self) -> None:
        name = "スワドル おくるみ 新生児 スリーパー コットン モロー反射"
        product = replace(
            product_for("swaddle"),
            name=name,
            caption=name,
            catchcopy=name,
            url="https://example.com/swaddle/also-sleeper",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 9, 30)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.attributes.product_type, "swaddle")
        self.assertEqual(generated.status, "ready", generated.quality_errors)

    def test_diaper_pouch_does_not_invent_portability(self) -> None:
        name = (
            "おむつポーチ L 大容量 おしりふきケース "
            "撥水 軽量 仕切り 保育園 出産祝い"
        )
        product = replace(
            product_for("diaper"),
            name=name,
            caption=name,
            catchcopy=name,
            url="https://example.com/diaper/pouch-no-portable-claim",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 9, 30)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.attributes.product_type, "diaper")
        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("持ち運びやすい", generated.body)
        self.assertNotIn("#子連れ外出", generated.hashtags)

    def test_diaper_storage_identity_wins_over_pouch_seo_term(self) -> None:
        name = (
            "収納ボックス 布 折りたたみ おむつポーチ "
            "おむつストッカー ボックス かご Mサイズ"
        )
        product = replace(
            product_for("diaper"),
            name=name,
            caption=(
                "直径23cm 高さ23cmのコットン製収納バスケット。"
                "おむつを入れてベッドサイドに置けます。"
            ),
            catchcopy="子供部屋や寝室に置く布製収納ボックス",
            url="https://example.com/diaper/storage-with-pouch-seo",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 22)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertEqual(generated.attributes.short_product_label, "おむつストッカー")
        self.assertTrue(generated.title.startswith("おむつストッカー｜"), generated.title)
        self.assertTrue(generated.body.startswith("【おむつストッカー｜"), generated.body)
        self.assertNotIn("おむつポーチ", generated.body)

    def test_mixed_gift_set_is_not_reduced_to_diaper_pouch(self) -> None:
        name = (
            "出産祝い 男の子 ベビー ギフトセット おむつポーチ "
            "ソックス 靴下 赤ちゃん"
        )
        product = replace(
            product_for("diaper"),
            name=name,
            caption="靴下1足とおむつポーチを含むギフトセット",
            catchcopy="出産祝いギフト",
            url="https://example.com/diaper/mixed-gift-set",
        )

        self.assertEqual(classify_product_type(product), "unknown")
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 20)),
            context=GenerationContext(),
        )
        self.assertEqual(generated.status, "needs_review")

    def test_nursing_cushion_copy_does_not_invent_hardness_or_height(self) -> None:
        product = replace(
            product_for("nursing_support"),
            name="授乳クッション Cカーブ 新生児 カバー付き",
            caption="本体サイズ55cm×60cm カバーは洗濯可能",
            catchcopy="授乳姿勢を支えるCカーブクッション",
            url="https://example.com/nursing/no-hardness-evidence",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 20)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("硬さ", generated.body)
        self.assertNotIn("高さ", generated.body)

    def test_walker_without_standing_claim_uses_grounded_tags_and_teaser(self) -> None:
        name = "知育玩具 MODU 室内遊び 手押し車 乗り物 1歳 2歳"
        product = replace(
            product_for("baby_walker_toy"),
            name=name,
            caption=name,
            catchcopy=name,
            url="https://example.com/walker/grounded-tags",
        )

        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 9, 30)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("#つかまり立ち期", generated.hashtags)
        self.assertTrue(generated.body.startswith("【手押し車｜押して遊ぶ室内遊び】"))

    def test_new_product_types_generate_ready_without_diaper_context(self) -> None:
        for product_type in ["swaddle", "nursing_support", "baby_bedding", "baby_care", "baby_sleep", "soothing_plush"]:
            generated = generate(product_type)
            self.assertEqual(generated.status, "ready", generated.quality_errors)
            self.assertEqual(generated.analysis.product_type, product_type)
            self.assertNotIn("#紙おむつ", generated.hashtags)
            self.assertNotIn("紙おむつ", generated.body)

    def test_required_quality_cases_classify_and_generate_safely(self) -> None:
        cases = [
            ("おくるみ モロー反射 新生児 コットン", "swaddle"),
            ("スワドル 手が出せる おくるみ 新生児", "swaddle"),
            ("ガーゼケット ベビー 綿 洗える", "baby_sleep"),
            ("紙おむつ 新生児 テープタイプ 52枚", "diaper"),
            ("おむつ替えシート 防水 持ち運び", "diaper"),
            ("授乳クッション Cカーブ 新生児 カバー洗える", "nursing_support"),
            ("Cカーブクッション 授乳用品 新生児", "nursing_support"),
            ("ベビー保湿剤 ベビーローション 新生児 全身", "baby_care"),
            ("ベビー スリーパー ガーゼ 寝冷え対策", "baby_sleep"),
        ]
        for name, expected_type in cases:
            product = replace(
                product_for("wipes"),
                name=name,
                caption=name,
                catchcopy=name,
                url=f"https://example.com/quality/{expected_type}/{stable_index(name, 100000)}",
            )
            generated = FixedRulePostGenerator().generate(
                score_product(product, date(2026, 6, 16)),
                context=GenerationContext(),
            )
            self.assertEqual(generated.attributes.product_type, expected_type, name)
            self.assertEqual(generated.status, "ready", (name, generated.body, generated.quality_errors))
            external = f"{generated.title}{generated.body}{generated.recommendation_reason}"
            for banned in ["万能", "絶対", "確実に", "治る", "防げる", "誰でも", "これ一つで完璧"]:
                self.assertNotIn(banned, external)
            if expected_type == "swaddle":
                self.assertNotIn("おむつ替え", external)
            if expected_type == "nursing_support":
                self.assertIn("授乳", external)
            if expected_type == "baby_care":
                self.assertIn("ケア", external)
            if expected_type == "baby_sleep":
                self.assertTrue(any(term in external for term in ["夜", "寝冷え", "布もの", "灯り"]))

    def test_ready_posts_start_with_listing_teaser(self) -> None:
        for product_type in HASHTAGS:
            generated = generate(product_type)
            if generated.status != "ready":
                continue
            match = re.match(r"^【([^】]+)】", generated.body)
            self.assertIsNotNone(match, (product_type, generated.body))
            self.assertLessEqual(len(match.group(1)), 35, generated.body)
            self.assertGreaterEqual(len(match.group(1)), 10, generated.body)
            self.assertTrue(
                match.group(1).startswith(f"{generated.attributes.short_product_label}｜"),
                (product_type, generated.body),
            )

    def test_ready_titles_name_the_product_type_for_list_scanning(self) -> None:
        for product_type in HASHTAGS:
            generated = generate(product_type)
            if generated.status != "ready":
                continue
            self.assertTrue(
                generated.title.startswith(generated.attributes.short_product_label),
                (product_type, generated.title),
            )

    def test_ready_posts_do_not_use_intention_phrases(self) -> None:
        for product_type in HASHTAGS:
            generated = generate(product_type)
            if generated.status != "ready":
                continue
            combined = f"{generated.title}{generated.body}"
            self.assertFalse(
                any(phrase in combined for phrase in BANNED_INTENTION_PHRASES),
                (product_type, generated.body),
            )
    def test_previous_action_run_fixture_generates_at_least_three_ready_posts(self) -> None:
        fixture_path = Path(__file__).parent / "fixtures" / "room_run_27583525520_products.json"
        items = json.loads(fixture_path.read_text(encoding="utf-8"))
        context = GenerationContext()
        posts = []
        for item in items:
            product = Product(**item)
            posts.append(
                FixedRulePostGenerator().generate(
                    score_product(product, date(2026, 6, 16)),
                    context=context,
                )
            )

        ready_posts = [post for post in posts if post.status == "ready"]
        self.assertGreaterEqual(len(ready_posts), 3, [post.quality_errors for post in posts])
        for post in posts:
            self.assertEqual(len(post.hashtags), 5, (post.title, post.hashtags, post.quality_errors))
            self.assertNotIn("授乳クッションの授乳クッション", post.body)
            self.assertNotIn("授乳クッションの授乳クッション", post.recommendation_reason)
            self.assertFalse(
                any(term in post.body for term in ["必ず寝る", "泣き止む", "安眠できる", "背中スイッチを防ぐ"]),
                post.body,
            )
        self.assertEqual(posts[0].attributes.product_type, "nursing_support")
        self.assertEqual(posts[2].attributes.product_type, "soothing_plush")
        self.assertEqual(posts[4].attributes.product_type, "soothing_plush")
        external_banned = [
            "赤ちゃんを置く",
            "寝かせる場所",
            "枕元",
            "添い寝",
            "ベッド内",
            "背中スイッチ",
            "安眠",
            "夜泣き改善",
        ]
        for post in posts:
            external = f"{post.title}{post.body}{post.recommendation_reason}{' '.join(post.hashtags)}"
            self.assertFalse(any(term in external for term in external_banned), external)
            self.assertLess(confirmation_repeat_count(post.body), 3, post.body)

    def test_soothing_plush_does_not_use_planetarium_tag_without_feature(self) -> None:
        product = replace(
            product_for("soothing_plush"),
            name="寝かしつけぬいぐるみ メロディー 音楽",
            caption="寝かしつけぬいぐるみ メロディー 音楽",
            catchcopy="寝かしつけぬいぐるみ メロディー 音楽",
            url="https://example.com/soothing/no-projector",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 6, 16)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("#プラネタリウム", generated.hashtags)

    def test_specific_review_reason_codes_are_exposed(self) -> None:
        generated = generate("soothing_plush")
        changed = replace(generated, hashtags=generated.hashtags[:3])
        errors = validate_post(changed, generated.attributes)
        self.assertTrue(any(error.startswith("hashtag_count_below_5") for error in errors), errors)

        repeated_label = f"{generated.attributes.short_product_label}の{generated.attributes.short_product_label}"
        changed = replace(generated, body=generated.body + f"{repeated_label}です。")
        errors = validate_post(changed, generated.attributes)
        self.assertTrue(any(error.startswith("duplicate_short_label") for error in errors), errors)

    def test_sleep_safety_phrases_are_hard_errors(self) -> None:
        nursing = generate("nursing_support")
        changed = replace(nursing, body=nursing.body + "赤ちゃんを一時的に寝かせる場所として使えます。")
        errors = validate_post(changed, nursing.attributes)
        self.assertTrue(any("睡眠場所" in error for error in errors), errors)

        changed = replace(nursing, body=nursing.body + "背中スイッチ対策にも触れています。")
        errors = validate_post(changed, nursing.attributes)
        self.assertTrue(any("back_switch" in error for error in errors), errors)

        plush = generate("soothing_plush")
        changed = replace(plush, title="枕元に置きたいぬいぐるみ")
        errors = validate_post(changed, plush.attributes)
        self.assertTrue(any("枕元" in error for error in errors), errors)

    def test_repeated_confirmation_and_semantic_benefits_are_rejected(self) -> None:
        generated = generate("soothing_plush")
        changed = replace(
            generated,
            body="対象年齢を確認したいです。音量を確認したいです。電源方式を見ておきたいです。",
        )
        errors = validate_post(changed, generated.attributes)
        self.assertTrue(any("確認系表現" in error for error in errors), errors)

        changed = replace(
            generated,
            body="光や音を整えたいです。光や音を寝室に合わせたいです。対象年齢を手がかりに選びたいです。",
        )
        errors = validate_post(changed, generated.attributes)
        self.assertTrue(any("同一ベネフィット" in error for error in errors), errors)

    def test_title_and_body_type_mismatch_is_rejected(self) -> None:
        generated = generate("ring_toy")
        generated.structure_pattern = "activity_cube_01"
        errors = validate_post(generated, generated.attributes)
        self.assertIn("pattern_idが商品タイプと不一致", errors)

    def test_duplicate_title_regenerates(self) -> None:
        product = product_for("wipes")
        patterns = PATTERNS["wipes"]
        start = stable_index(product.url, len(patterns))
        context = GenerationContext(used_titles={patterns[start].title})
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 6, 16)),
            context=context,
        )
        self.assertGreaterEqual(generated.rewrite_count, 1)
        self.assertEqual(generated.status, "ready")

    def test_exact_body_and_opening_duplicates_regenerate(self) -> None:
        first = generate("formula")
        context = GenerationContext(
            historical_bodies=[first.body],
            historical_titles={first.title},
        )
        second = FixedRulePostGenerator().generate(
            score_product(product_for("formula"), date(2026, 6, 16)),
            context=context,
        )
        self.assertGreaterEqual(second.rewrite_count, 1)
        self.assertNotEqual(first.body, second.body)

    def test_unconfirmed_sound_and_name_option_are_rejected(self) -> None:
        generated = generate("wooden_blocks")
        for phrase, feature in [("音が鳴る", "sound"), ("名入れ対応", "name_option")]:
            changed = replace(generated, body=generated.body + f"{phrase}商品です。")
            errors = validate_post(changed, changed.attributes)
            self.assertTrue(
                any(feature in error for error in errors),
                errors,
            )

    def test_product_name_noise_is_removed_and_residual_is_rejected(self) -> None:
        noisy = product_for("wipes")
        noisy = replace(
            noisy,
            name="【楽天1位】★ おしりふき 80枚 20個 送料無料 テストショップ",
        )
        attributes = extract_attributes(noisy)
        self.assertNotIn("楽天1位", attributes.normalized_product_name)
        self.assertNotIn("送料無料", attributes.normalized_product_name)
        generated = generate("wipes")
        generated.body += "楽天1位の商品です。"
        self.assertIn("禁止表現を使用", validate_post(generated, generated.attributes))

    def test_invalid_sentence_start_is_rejected(self) -> None:
        generated = generate("wipes")
        for prefix in ["、", "!", "＜"]:
            changed = replace(generated, body=prefix + generated.body)
            self.assertIn(
                "文頭が読点または記号",
                validate_post(changed, changed.attributes),
            )

    def test_maximum_regeneration_marks_needs_review(self) -> None:
        with patch(
            "fixed_rule_generator.validate_post",
            return_value=["同一タイトル"],
        ):
            generated = generate("wipes")
        self.assertEqual(generated.status, "needs_review")
        self.assertEqual(generated.rewrite_count, MAX_GENERATION_ATTEMPTS - 1)
        self.assertIn(
            f"最大{MAX_GENERATION_ATTEMPTS}回の再生成で品質条件を満たせない",
            generated.quality_errors,
        )

    def test_phase9_quality_failure_fixture_has_no_short_body_and_more_grounded_titles(self) -> None:
        fixture_path = Path(__file__).parent / "fixtures" / "phase9_quality_failure_20261026.json"
        fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
        variant_count = fixture["variant_count"]
        for baseline in fixture["baseline"]:
            attributes = extract_attributes(product_for(baseline["product_type"]))
            variants = [
                product_specific_distinctive_copy(
                    attributes,
                    teaser="",
                    variant=variant,
                )
                for variant in range(variant_count)
            ]
            generated = [value for value in variants if value is not None]
            bodies = [body for _title, body in generated]
            titles = {title for title, _body in generated}
            base_titles = {title for title, _body in generated[:4]}
            grounded_titles = {
                value
                for use_case in attributes.confirmed_use_cases[:2]
                for checkpoint in attributes.purchase_checkpoints[:3]
                for value in (
                    f"{attributes.short_product_label}｜{use_case}に合わせて{checkpoint}を確認",
                    (
                        f"{attributes.short_product_label}｜{checkpoint}を見て{use_case}を整える"
                        if "準備" in use_case or "周り" in use_case
                        else f"{attributes.short_product_label}｜{checkpoint}を見て{use_case}に備える"
                    ),
                )
                if normalize_text(attributes.short_product_label)
                not in normalize_text(value.split("｜", 1)[1])
            }
            self.assertEqual(len(generated), variant_count, baseline)
            self.assertTrue(all(150 <= len(body) <= 260 for body in bodies), baseline)
            self.assertGreater(len(titles), baseline["unique_titles"], baseline)
            self.assertTrue(titles.issubset(base_titles | grounded_titles), baseline)
            label = attributes.short_product_label
            for title in titles:
                parts = title.split("｜", 1)
                self.assertEqual(len(parts), 2, title)
                self.assertNotIn(normalize_text(label), normalize_text(parts[1]), title)
            self.assertNotIn("スリーパー｜スリーパーと素材を確認", titles)
            self.assertNotIn("スワドル｜モロー反射とサイズを確認", titles)

    def test_awkward_product_label_repetition_is_rejected(self) -> None:
        generated = generate("baby_sleep")
        changed = replace(
            generated,
            title="スリーパー｜スリーパーと素材を確認",
        )
        self.assertIn(
            "title_content_mismatch: 区切り後で商品名を不自然に反復",
            validate_post(changed, changed.attributes),
        )

    def test_wearable_and_care_types_reject_body_label_repetition(self) -> None:
        for product_type in (
            "stroller_storage",
            "nursing_support",
            "baby_care",
            "baby_sleep",
            "swaddle",
        ):
            with self.subTest(product_type=product_type):
                generated = generate(product_type)
                label = generated.attributes.short_product_label
                changed = replace(generated, body=generated.body + label * 3)
                self.assertIn(
                    "duplicate_short_label: 本文で商品名を3回以上反復",
                    validate_post(changed, changed.attributes),
                )

    def test_final_length_repair_refuses_to_invent_without_grounded_checkpoints(self) -> None:
        attributes = replace(
            extract_attributes(product_for("baby_care")),
            purchase_checkpoints=(),
        )
        short_body = "保湿用品を置く場所に迷います。毎日の流れに合うか見ておきたいです。"
        self.assertLess(len(short_body), 150)
        self.assertEqual(
            finalize_grounded_body_length(short_body, attributes),
            short_body,
        )

    def test_final_length_repair_does_not_create_third_product_label(self) -> None:
        attributes = extract_attributes(product_for("baby_sleep"))
        label = attributes.short_product_label
        short_body = (
            f"【{label}｜夜の着替え準備】夜に使う布ものはサイズが気になりますよね。"
            f"{label}なら商品ページの素材を確認できます。"
            "サイズ表と洗濯表示を読み、今の体格と家庭の手入れに合うか判断できます。"
            "寝る前に着せる物で迷う時間を減らせる一枚です。"
        )

        repaired = finalize_grounded_body_length(short_body, attributes, variant=1)

        self.assertGreaterEqual(len(repaired), 150)
        self.assertLessEqual(repaired.count(label), 2)

    def test_baby_sleep_hashtag_fallback_still_produces_five_tags(self) -> None:
        product = replace(
            product_for("baby_sleep"),
            name="ベビー スリーパー",
            caption="ベビー スリーパー 夜",
            catchcopy="ベビー スリーパー 夜",
        )
        attributes = extract_attributes(product)

        tags = hashtags_for(
            attributes,
            body="【スリーパー｜夜の準備】夜に着せる一枚を選びます。",
            title="スリーパー｜夜の準備",
        )

        self.assertEqual(tags, ["#スリーパー", "#夜の育児", "#ベビー寝具", "#寝る前準備", "#とらパパ厳選"])

    def test_identical_variant_cycle_stops_before_the_64_attempt_ceiling(self) -> None:
        product = product_for("wipes")
        scored = score_product(product, date(2026, 10, 26))
        attributes = extract_attributes(product)
        pattern = PATTERNS[attributes.product_type][0]
        repeated = build_candidate(scored, attributes, pattern, 0)
        with patch("fixed_rule_generator.build_candidate", return_value=repeated), patch(
            "fixed_rule_generator.validate_post", return_value=["同一タイトル"]
        ):
            generated = FixedRulePostGenerator().generate(
                scored,
                context=GenerationContext(),
            )
        self.assertEqual(generated.status, "needs_review")
        self.assertEqual(generated.terminal_reason, "variant_space_exhausted")
        self.assertEqual(generated.attempted_variant_count, 1)
        self.assertEqual(generated.generation_attempts, 1)
        self.assertLess(generated.rewrite_count, MAX_GENERATION_ATTEMPTS - 1)

    def test_generator_does_not_commit_context_before_candidate_acceptance(self) -> None:
        context = GenerationContext()
        generated = FixedRulePostGenerator().generate(
            score_product(product_for("wipes"), date(2026, 10, 26)),
            context=context,
        )
        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertEqual(context.used_titles, set())
        self.assertEqual(context.used_bodies, [])
        context.remember(generated)
        self.assertIn(generated.title, context.used_titles)

    def test_distinctive_rewrite_prioritizes_product_and_use_case_without_price_anchor(self) -> None:
        generated = generate("wooden_blocks")
        title, body = add_distinctive_product_detail(
            generated.title,
            generated.body,
            score_product(product_for("wooden_blocks"), date(2026, 7, 17)),
            generated.attributes,
        )

        self.assertNotIn("円台", title)
        self.assertNotIn("円台", body)
        self.assertTrue(title.startswith(generated.attributes.short_product_label))
        self.assertNotIn("レビュー", title)
        self.assertNotIn("レビュー", body)
        self.assertIn(len(split_sentences(body)), {3, 4})
        changed = replace(generated, title=title, body=body)
        self.assertNotIn("禁止表現を使用", validate_post(changed, changed.attributes))

    def test_distinctive_rewrite_keeps_concrete_marketing_ending(self) -> None:
        generated = generate("baby_sleep")
        title, body = add_distinctive_product_detail(
            generated.title,
            generated.body,
            score_product(product_for("baby_sleep"), date(2026, 7, 25)),
            generated.attributes,
        )
        changed = replace(generated, title=title, body=body)

        errors = validate_post(changed, changed.attributes)

        self.assertFalse(any("marketing_weak_cta" in error for error in errors), errors)

    def test_distinctive_rewrite_attempts_produce_safe_low_similarity_bodies(self) -> None:
        generated = generate("magnetic_blocks")
        scored = score_product(product_for("magnetic_blocks"), date(2026, 8, 3))
        variants = [
            add_distinctive_product_detail(
                generated.title,
                generated.body,
                scored,
                generated.attributes,
                attempt=attempt,
            )
            for attempt in range(8, 16)
        ]

        self.assertEqual(len({body for _title, body in variants}), 8)
        self.assertLess(similarity(variants[0][1], variants[1][1]), 0.75)
        for title, body in variants:
            changed = replace(generated, title=title, body=body)
            self.assertEqual(validate_post(changed, changed.attributes), [])

    def test_late_distinctive_rewrite_keeps_scene_grammar_natural(self) -> None:
        generated = generate("baby_sleep")
        title, body = add_distinctive_product_detail(
            generated.title,
            generated.body,
            score_product(product_for("baby_sleep"), date(2026, 10, 1)),
            generated.attributes,
            attempt=56,
        )

        self.assertNotIn("にの支度", body)
        self.assertNotIn("中にの支度", body)
        self.assertIn("寝る前", f"{title}{body}")
        self.assertNotIn("必要な時に取り出し、使い終わった後に戻す", body)
        self.assertEqual(
            validate_post(replace(generated, title=title, body=body), generated.attributes),
            [],
        )
        self.assertNotIn("があるもの", title)

    def test_late_baby_sleep_rewrite_keeps_specific_reader_pain(self) -> None:
        generated = generate("baby_sleep")
        title, body = add_distinctive_product_detail(
            generated.title,
            generated.body,
            score_product(product_for("baby_sleep"), date(2026, 10, 2)),
            generated.attributes,
            attempt=63,
        )
        changed = replace(generated, title=title, body=body)

        errors = validate_post(changed, changed.attributes)
        self.assertFalse(any("marketing_missing_pain" in error for error in errors), errors)

    def test_early_baby_sleep_rewrite_uses_a_natural_scene(self) -> None:
        generated = generate("baby_sleep")
        pattern = next(value for value in PATTERNS["baby_sleep"] if value.pattern_id == "baby_sleep_02")
        title, body = add_distinctive_product_detail(
            generated.title,
            generated.body,
            score_product(product_for("baby_sleep"), date(2026, 10, 2)),
            generated.attributes,
            attempt=8,
            required_terms=pattern.title_required,
        )
        changed = replace(generated, title=title, body=body)

        self.assertNotIn("寝冷えへ", body)
        self.assertEqual(validate_post(changed, changed.attributes), [])

    def test_distinctive_rewrites_keep_product_specific_scene_grammar(self) -> None:
        cases = [
            ("magnetic_blocks", "magnetic_blocks_02", 9),
            ("wipes", "wipes_07", 10),
            ("sleep_light", "sleep_light_02", 9),
        ]
        forbidden = ["組み立てで使う時間", "残りの前後", "洗い替えを選ぶ時"]
        for product_type, pattern_id, attempt in cases:
            product = product_for(product_type)
            scored = score_product(product, date(2026, 10, 2))
            attributes = extract_attributes(product)
            pattern = next(value for value in PATTERNS[product_type] if value.pattern_id == pattern_id)
            base = build_candidate(scored, attributes, pattern, 0)
            title, body = add_distinctive_product_detail(
                base.title,
                base.body,
                scored,
                attributes,
                attempt=attempt,
                required_terms=pattern.title_required,
            )
            changed = replace(base, title=title, body=body)
            self.assertFalse(any(value in body for value in forbidden), (product_type, body))
            self.assertEqual(validate_post(changed, attributes), [], (product_type, title, body))

    def test_distinctive_title_uses_purchase_decision_not_vague_existence(self) -> None:
        generated = generate("baby_walker_toy")
        title, _body = add_distinctive_product_detail(
            generated.title,
            generated.body,
            score_product(product_for("baby_walker_toy"), date(2026, 10, 1)),
            generated.attributes,
            attempt=24,
        )

        self.assertTrue(any(value in title for value in ["押して遊べる", "リビング", "室内遊び"]), title)
        self.assertNotIn("暮らしへ足す", title)
        self.assertNotIn("があるもの", title)

    def test_distinctive_scene_stays_with_the_product_use_case(self) -> None:
        generated = generate("swaddle")
        _title, body = add_distinctive_product_detail(
            generated.title,
            generated.body,
            score_product(product_for("swaddle"), date(2026, 10, 1)),
            generated.attributes,
            attempt=56,
        )

        self.assertNotIn("食後", body)
        self.assertNotIn("帰宅後", body)
        self.assertTrue(
            any(
                scene in body
                for scene in [
                    "寝る前",
                    "夜の支度",
                    "お風呂上がり",
                    "洗濯物",
                    "着替え",
                    "寝室",
                    "洗い替え",
                ]
            ),
            body,
        )

    def test_distinctive_rewrite_preserves_each_pattern_required_term(self) -> None:
        product = product_for("magnetic_blocks")
        scored = score_product(product, date(2026, 8, 25))
        attributes = extract_attributes(product)

        for pattern in PATTERNS["magnetic_blocks"]:
            base = build_candidate(scored, attributes, pattern, 0)
            title, body = add_distinctive_product_detail(
                base.title,
                base.body,
                scored,
                attributes,
                attempt=15,
                required_terms=pattern.title_required,
            )
            changed = replace(base, title=title, body=body)
            errors = validate_post(changed, changed.attributes)
            self.assertFalse(
                any("タイトルと本文の商品タイプ不一致" in error for error in errors),
                (pattern.pattern_id, errors, title, body),
            )

    def test_distinctive_rewrite_does_not_repeat_long_real_product_labels(self) -> None:
        product = replace(
            product_for("nursing_support"),
            name="授乳クッション セルフミルク 哺乳瓶ホルダー 赤ちゃん 安定サポート",
            caption="授乳クッション セルフミルク 哺乳瓶ホルダー ハンズフリー授乳",
            catchcopy="授乳クッション 哺乳瓶ホルダー ハンズフリー授乳",
            price=2880,
        )
        scored = score_product(product, date(2026, 8, 25))
        generated = FixedRulePostGenerator().generate(
            scored,
            context=GenerationContext(),
        )
        pattern = next(
            pattern
            for pattern in PATTERNS["nursing_support"]
            if pattern.pattern_id == generated.structure_pattern
        )
        title, body = add_distinctive_product_detail(
            generated.title,
            generated.body,
            scored,
            generated.attributes,
            attempt=15,
            required_terms=pattern.title_required,
        )
        changed = replace(generated, title=title, body=body)
        errors = validate_post(changed, changed.attributes)

        self.assertFalse(any("duplicate_phrase" in error for error in errors), errors)

    def test_distinctive_rewrite_recovers_after_all_base_patterns_are_historical(self) -> None:
        product = product_for("wooden_blocks")
        scored = score_product(product, date(2026, 7, 26))
        attributes = extract_attributes(product)
        patterns = PATTERNS[attributes.product_type]
        start = stable_index(product.url, len(patterns))
        previous = [
            build_candidate(
                scored,
                attributes,
                patterns[(start + attempt) % len(patterns)],
                attempt,
            )
            for attempt in range(len(patterns))
        ]
        context = GenerationContext(
            historical_titles={post.title for post in previous},
            historical_bodies=[post.body for post in previous],
        )

        generated = FixedRulePostGenerator().generate(scored, context=context)

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertGreaterEqual(generated.rewrite_count, len(patterns))
        self.assertNotIn("円台", generated.title)
        self.assertNotIn("円台", generated.body)

    def test_distinctive_rewrites_do_not_exhaust_after_repeated_similar_products(self) -> None:
        context = GenerationContext()
        generated_posts = []

        for index in range(1, 19):
            product = replace(
                product_for("wipes", suffix=str(index)),
                price=3_000 + index * 137,
            )
            generated = FixedRulePostGenerator().generate(
                score_product(product, date(2026, 9, 16)),
                context=context,
            )
            generated_posts.append(generated)
            if generated.status == "ready":
                context.remember(generated)

        self.assertTrue(
            all(post.status == "ready" for post in generated_posts),
            [post.quality_errors for post in generated_posts],
        )
        self.assertTrue(any(post.rewrite_count >= 16 for post in generated_posts))

    def test_mismatched_hashtags_are_rejected(self) -> None:
        generated = generate("ring_toy")
        generated.hashtags = HASHTAGS["kids_camera"]
        errors = validate_post(generated, generated.attributes)
        self.assertTrue(
            any(
                "ハッシュタグの根拠がない" in error
                or "確認済み属性から生成したハッシュタグと不一致" in error
                for error in errors
            ),
            errors,
        )

    def test_more_than_three_checkpoints_are_rejected(self) -> None:
        generated = generate("wipes")
        attributes = replace(
            generated.attributes,
            purchase_checkpoints=("枚数", "個数", "価格", "収納場所"),
        )
        self.assertIn(
            "購入前確認点が4つ以上",
            validate_post(generated, attributes),
        )

    def test_all_ready_posts_have_five_grounded_hashtags(self) -> None:
        for product_type in HASHTAGS:
            generated = generate(product_type)
            self.assertEqual(generated.status, "ready", generated.quality_errors)
            self.assertEqual(len(generated.hashtags), 5)
            self.assertEqual(generated.hashtags[-1], "#とらパパ厳選")
            self.assertEqual(generated.tag_evidence_result, "OK")
            self.assertLessEqual(generated.quality.score, 95)

    def test_hand_wipes_keep_product_specific_label_and_hashtags(self) -> None:
        product = replace(
            product_for("wipes"),
            name="手口ふき 厚手 60枚 12個",
            caption="手口ふき 厚手 水分量 60枚 12個 食後 外出",
            catchcopy="手口ふき 厚手 水分量 60枚 12個 食後 外出",
            url="https://example.com/wipes/hand",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 6, 16)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertEqual(generated.attributes.short_product_label, "手口ふき")
        self.assertIn("手口ふき", generated.body)
        self.assertNotIn("おしりふき", generated.body)
        self.assertEqual(generated.hashtags[0], "#手口ふき")

    def test_hand_wipes_include_sheet_and_pack_counts(self) -> None:
        product = replace(
            product_for("wipes"),
            name="手口ふき 厚手 6枚入 12パック ミニサイズ 携帯用",
            caption="手口ふき 厚手 6枚入 12パック ミニサイズ 携帯用",
            catchcopy="手口ふき 厚手 6枚入 12パック ミニサイズ 携帯用",
            url="https://example.com/wipes/mini-packs",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 5)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertIn("6枚", generated.body)
        self.assertIn("12パック", generated.body)

    def test_hand_wipes_use_per_pack_count_instead_of_total_count(self) -> None:
        product = replace(
            product_for("wipes"),
            name="手口拭き 大容量 2400枚 (80枚入×30個セット) ノンアルコール",
            caption="純水99%の手口ふき。80枚入り×30個（総数2400枚）。食後にも使えます。",
            catchcopy="手口拭き 大容量 2400枚 (80枚入×30個セット)",
            url="https://example.com/wipes/total-and-per-pack",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 28)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertIn("80枚入り×30個", generated.body)
        self.assertNotIn("2400枚入り×30個", generated.body)
        invalid = replace(
            generated,
            body=generated.body.replace("80枚入り×30個", "2400枚入り×30個"),
        )
        self.assertTrue(
            any(
                "1パック枚数と個数" in error
                for error in validate_post(invalid, generated.attributes)
            )
        )

    def test_hand_wipes_copy_avoids_colliding_context_and_abstract_panic_claims(self) -> None:
        product = replace(
            product_for("wipes"),
            name="手口ふき 厚手 80枚入り 8個 水99% 無香料",
            caption="食後や外出先に使う手口ふき 80枚 8個",
            catchcopy="厚手の手口ふき まとめ買い",
            url="https://item.rakuten.co.jp/chinavi/0514-bwip-lid",
        )
        attributes = extract_attributes(product)
        for variant in range(32):
            result = product_specific_distinctive_copy(
                attributes,
                teaser="【手口ふき｜食後や外出先】",
                variant=variant,
            )
            self.assertIsNotNone(result)
            _title, body = result or ("", "")
            self.assertNotIn("朝の支度前は、食後", body)
            self.assertNotIn("配分に迷", body)
            self.assertNotIn("探して焦る", body)
            self.assertNotIn("分けて置けば、必要な場所から取り出せ", body)
            self.assertNotIn("使う場所ごとに分けておくと", body)
            self.assertTrue(
                any(term in body for term in ["1パック", "セット総数", "収納場所", "使用量"]),
                body,
            )

    def test_diaper_storage_distinctive_copy_stays_home_storage_specific(self) -> None:
        name = "おむつストッカー 大容量 収納ボックス 布 折りたたみ Lサイズ"
        product = replace(
            product_for("diaper"),
            name=name,
            caption=name,
            catchcopy=name,
            url="https://example.com/diaper/home-storage",
        )
        attributes = extract_attributes(product)
        result = product_specific_distinctive_copy(
            attributes,
            teaser="",
            variant=9,
        )

        self.assertIsNotNone(result)
        title, body = result or ("", "")
        self.assertTrue(title.startswith("おむつストッカー｜"), title)
        self.assertIn("大容量", body)
        self.assertIn("収納", body)
        self.assertNotIn("外出前", body)

    def test_diaper_unit_price_is_not_treated_as_pack_quantity(self) -> None:
        product = replace(
            product_for("diaper"),
            name=(
                "[1枚19.37円〜] 紙おむつ パンツ M L XLサイズ "
                "3個 6個 12個セット"
            ),
            caption=(
                "Mサイズ50枚 Lサイズ42枚 XLサイズ36枚 "
                "3個 6個 12個セット"
            ),
            catchcopy="通気性と足回りギャザー サイズとセット数を選択",
            url="https://item.rakuten.co.jp/example/diaper-variants",
        )
        attributes = extract_attributes(product)
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 15)),
            context=GenerationContext(),
        )

        self.assertNotIn("1枚", attributes.confirmed_quantity_features)
        self.assertEqual(confirmed_feature_phrase(attributes), "パンツタイプの紙おむつ")
        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("1枚入り", generated.body)
        self.assertNotIn("1枚入り", generated.recommendation_reason)

    def test_stroller_storage_required_term_uses_natural_title(self) -> None:
        product = replace(
            product_for("stroller_storage"),
            name="ベビーカーバッグ ドリンクホルダー 小物入れ 手元収納",
            caption="ベビーカー用バッグ 外出中の小物を手元へ",
            catchcopy="ベビーカー周りの荷物整理",
        )
        result = product_specific_distinctive_copy(
            extract_attributes(product),
            teaser="",
            variant=0,
            required_terms=("手元",),
        )

        self.assertIsNotNone(result)
        title, _ = result or ("", "")
        self.assertEqual(title, "ベビーカーバッグ｜外出中の小物を手元に")
        self.assertNotIn("手元を確認", title)

    def test_stroller_storage_titles_lead_with_scene_instead_of_confirmation(self) -> None:
        attributes = extract_attributes(product_for("stroller_storage"))
        for variant in range(16):
            result = product_specific_distinctive_copy(
                attributes,
                teaser="",
                variant=variant,
            )
            self.assertIsNotNone(result)
            title, body = result or ("", "")
            self.assertNotIn("取り付け条件を確認", title)
            self.assertTrue(
                any(term in body for term in ["取り付け", "容量", "対応機種", "本体サイズ"]),
                body,
            )

    def test_baby_care_three_item_set_names_each_care_step(self) -> None:
        product = replace(
            product_for("baby_care"),
            name="ベビー スターターセット3 ヘアウォッシュ280ml ボディウォッシュ450ml リッチミルク350g",
            caption="ベビーケア ヘアウォッシュ ボディウォッシュ ベビーローション 保湿ミルク 3品セット",
            catchcopy="ヘアウォッシュ ボディウォッシュ ベビーローション 保湿ミルク スターターセット",
            url="https://example.com/baby-care/starter-3",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 4)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertEqual(generated.attributes.short_product_label, "ベビーケアセット")
        self.assertTrue(generated.title.startswith("ベビーケアセット｜"), generated.title)
        self.assertTrue(generated.body.startswith("【ベビーケアセット｜"), generated.body)
        self.assertIn("ヘア", generated.body)
        self.assertIn("ボディ", generated.body)
        self.assertIn("保湿", generated.body)
        self.assertIn("3品", generated.body)
        self.assertNotIn("保湿アイテムを一つ", generated.body)

    def test_baby_care_four_item_set_keeps_fact_matched_count(self) -> None:
        product = replace(
            product_for("baby_care"),
            name="リッチミルク＋ベビーローション＋ボディウォッシュ＋ヘアウォッシュ 4品セット",
            caption="ベビーケア スターターセット 保湿と洗浄",
            catchcopy="ヘア ボディ ローション ミルクのセット",
            url="https://example.com/baby-care/starter-4",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 4)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertEqual(generated.attributes.short_product_label, "ベビーケアセット")
        self.assertTrue(generated.title.startswith("ベビーケアセット｜"), generated.title)
        self.assertTrue(generated.body.startswith("【ベビーケアセット｜"), generated.body)
        self.assertIn("4品", f"{generated.title}{generated.body}")
        self.assertNotIn("3品", f"{generated.title}{generated.body}")
        for term in ["ヘア", "ボディ", "ローション", "ミルク"]:
            self.assertIn(term, generated.body)

    def test_baby_care_set_without_explicit_item_count_does_not_invent_one(self) -> None:
        product = replace(
            product_for("baby_care"),
            name="ベビーケア スターターセット ヘアウォッシュ ボディウォッシュ 保湿ケア",
            caption="赤ちゃんの入浴と保湿に使うセット",
            catchcopy="お風呂上がりまでまとめて準備",
            url="https://example.com/baby-care/starter-unknown",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 4)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertIsNone(re.search(r"\d+品", f"{generated.title}{generated.body}"))

    def test_baby_lotion_refill_is_not_posted_without_refill_specific_copy(self) -> None:
        product = replace(
            product_for("baby_care"),
            name=(
                "【2個セット】ベビーミルクローション うるおいプラス "
                "詰めかえ用2回分 500g×2個 0ヵ月〜 ベビーローション "
                "スキンケア ボディケア 保湿"
            ),
            caption="赤ちゃんの肌に使う保湿ローションの詰めかえ用です。",
            catchcopy="",
            url="https://example.com/baby-care/lotion-refill-2",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 10, 9)),
            context=GenerationContext(),
        )

        self.assertEqual(classify_product_type(product), "unknown")
        self.assertEqual(generated.status, "needs_review")

    def test_baby_cream_pump_keeps_grounded_capacity_without_full_body_claim(self) -> None:
        product = replace(
            product_for("baby_care"),
            name="ポンプタイプ 無香料 ベビークリーム 保湿 低刺激 200g",
            caption="赤ちゃんの毎日の保湿ケアに使うポンプ式ベビークリームです。",
            catchcopy="ベビークリーム 200g ポンプ 無香料",
            url="https://example.com/baby-care/cream-pump-200g",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(product, date(2026, 12, 12)),
            context=GenerationContext(),
        )

        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertIn("200g", generated.body)
        self.assertIn("ポンプ", generated.body)
        self.assertNotIn("全身", generated.body)

    def test_unsupported_title_scene_is_rejected(self) -> None:
        generated = generate("activity_cube")
        changed = replace(
            generated,
            title="雨の日に遊びを切り替える",
            body=generated.body.replace("雨の日", "家で"),
        )
        self.assertIn(
            "タイトルの使用場面「雨の日」が本文にない",
            validate_post(changed, changed.attributes),
        )

    def test_unsupported_birthday_title_and_tag_are_rejected(self) -> None:
        generated = generate("kids_camera")
        changed = replace(
            generated,
            title="誕生日に選ぶキッズカメラ",
            hashtags=[*generated.hashtags[:-2], "#誕生日プレゼント", generated.hashtags[-1]],
        )
        errors = validate_post(changed, changed.attributes)
        self.assertIn("タイトルの誕生日訴求に商品情報の根拠がない", errors)
        self.assertIn("ハッシュタグの根拠がない: #誕生日プレゼント", errors)

    def test_unconfirmed_wood_and_night_hashtags_are_rejected(self) -> None:
        ring = generate("ring_toy")
        ring_changed = replace(
            ring,
            hashtags=[*ring.hashtags[:-2], "#木のおもちゃ", ring.hashtags[-1]],
        )
        self.assertIn(
            "ハッシュタグの根拠がない: #木のおもちゃ",
            validate_post(ring_changed, ring_changed.attributes),
        )

        diaper = generate("diaper")
        diaper_changed = replace(
            diaper,
            title="紙おむつの残量を整えたい",
            body=diaper.body.replace("夜", "毎日"),
            hashtags=[*diaper.hashtags[:-2], "#夜のおむつ替え", diaper.hashtags[-1]],
        )
        self.assertIn(
            "ハッシュタグの根拠がない: #夜のおむつ替え",
            validate_post(diaper_changed, diaper_changed.attributes),
        )

    def test_recommendation_reason_type_mismatch_and_truncation_are_rejected(self) -> None:
        wipes = generate("wipes")
        wrong_type = replace(
            wipes,
            recommendation_reason="外出時の荷物整理に合い、ベビーカーバッグへ収納できる一方、取り付け方法は確認したい。",
        )
        self.assertIn(
            "おすすめ理由の商品タイプが本文と一致しない",
            validate_post(wrong_type, wrong_type.attributes),
        )

        diaper = generate("diaper")
        truncated = replace(
            diaper,
            recommendation_reason="紙おむつサイズ5を管理しやすい一方、枚数は確認したい。",
        )
        self.assertIn(
            "おすすめ理由の商品名が途中で切れている",
            validate_post(truncated, truncated.attributes),
        )

    def test_product_name_only_title_is_rejected(self) -> None:
        generated = generate("wooden_blocks")
        changed = replace(generated, title=generated.attributes.short_product_label)
        self.assertIn(
            "タイトルが商品名の言い換えだけ",
            validate_post(changed, changed.attributes),
        )

    def test_structure_similarity_detects_same_sentence_skeleton(self) -> None:
        left = (
            "家遊びの内容が同じになりがちです。"
            "積み木なら、音を楽しめますし、配置すると遊び方を変えられます。"
            "親子で形の違いを見つける時間にもつながります。"
            "対象年齢とサイズを確認して選びたいです。"
        )
        right = (
            "外出写真の内容が同じになりがちです。"
            "カメラなら、撮影を楽しめますし、転送すると見返し方を変えられます。"
            "親子で写真の違いを見つける時間にもつながります。"
            "対象年齢と充電方式を確認して選びたいです。"
        )
        self.assertGreaterEqual(syntax_similarity(left, right), 0.75)

    def test_fourth_identical_ending_is_rejected(self) -> None:
        generated = generate("formula")
        body = "".join(split_sentences(generated.body)[:-1]) + "容量を確認して選びたいです。"
        generated = replace(generated, body=body)
        ending = ending_family(body)
        self.assertTrue(ending)
        context = GenerationContext(ending_counts={ending: 3})
        self.assertTrue(
            any("締め語尾" in error for error in validate_post(generated, generated.attributes, context)),
        )

    def test_same_run_mixes_three_and_four_sentence_posts(self) -> None:
        product_types = [
            "wipes",
            "diaper",
            "formula",
            "sound_blocks",
            "wooden_blocks",
            "magnetic_blocks",
            "activity_cube",
            "ring_toy",
            "kids_camera",
            "sleep_light",
            "stroller_storage",
            "wipes",
            "diaper",
            "kids_camera",
            "stroller_storage",
        ]
        context = GenerationContext()
        posts = []
        for index, product_type in enumerate(product_types):
            item = replace(
                product_for(product_type, suffix=str(index)),
                url=f"https://example.com/mixed/{index}",
            )
            posts.append(
                FixedRulePostGenerator().generate(
                    score_product(item, date(2026, 6, 16)),
                    context=context,
                )
            )

        three_count = sum(post.sentence_form == "3文型" for post in posts)
        four_count = sum(post.sentence_form == "4文型" for post in posts)
        self.assertTrue(all(post.status == "ready" for post in posts), [post.quality_errors for post in posts])
        self.assertGreaterEqual(three_count, 6)
        self.assertGreaterEqual(four_count, 4)
        self.assertLessEqual(three_count, 11)
        self.assertLessEqual(four_count, 9)
        self.assertTrue(all(post.structure_similarity < 0.75 for post in posts))

    def test_generated_posts_do_not_use_requested_awkward_phrases(self) -> None:
        awkward_phrases = [
            "水分量の記載がある",
            "声をかけやすい内容",
            "場面へ遊びを広げる",
            "毎晩の準備",
            "コードレスの機器",
            "一度見せ合う時間",
            "子どもが扱える大きさか考えたい",
        ]
        for product_type in HASHTAGS:
            generated = generate(product_type)
            self.assertFalse(
                any(phrase in generated.body for phrase in awkward_phrases),
                generated.body,
            )

    def test_phase3_quality_repairs_generalize_to_alternate_listings(self) -> None:
        cases = [
            (
                "diaper",
                "フェルト おむつストッカー 大容量 折りたたみ 仕切り付き",
                "おむつストッカー 大容量 折りたたみ 仕切り 容量 本体サイズ 家庭用",
            ),
            (
                "baby_bedding",
                "ベビー布団 コットン100 洗濯可能",
                "ベビー布団 コットン100 洗濯 本体サイズ 寝かしつけ",
            ),
            (
                "baby_care",
                "ベビークリーム 保湿 ポンプ 250ml 全身用",
                "ベビークリーム 保湿 ポンプ 250ml 顔 全身 成分",
            ),
            (
                "baby_sleep",
                "ベビー 4重ガーゼ スリーパー コットン 洗える",
                "4重ガーゼ スリーパー コットン 洗える 通年 サイズ",
            ),
            (
                "formula",
                "液体ミルク 125ml 12本 常温保存",
                "液体ミルク 125ml 12本 常温保存 賞味期限 授乳",
            ),
            (
                "formula",
                "フォローアップミルク 830g 2缶 9〜36カ月",
                "フォローアップミルク 830g 2缶 9〜36カ月 賞味期限",
            ),
            (
                "sound_blocks",
                "音の鳴る積み木 10ピース 木製",
                "音の鳴る積み木 10ピース 木製 対象年齢 1歳",
            ),
            (
                "kids_camera",
                "子ども用カメラ SDカード付き USB充電",
                "子ども用カメラ SDカード付き USB充電 6歳",
            ),
        ]
        context = GenerationContext()
        generated_posts = []
        for index, (product_type, name, details) in enumerate(cases):
            item = replace(
                product_for(product_type, suffix=f"phase3-{index}"),
                name=name,
                caption=details,
                catchcopy=details,
                url=f"https://example.com/phase3-generalization/{index}",
            )
            generated = FixedRulePostGenerator().generate(
                score_product(item, date(2026, 10, 6)),
                context=context,
            )
            self.assertEqual(generated.status, "ready", (name, generated.quality_errors))
            self.assertEqual(len(generated.hashtags), 5, (name, generated.hashtags))
            self.assertEqual(
                len(generated.attributes.confirmed_features),
                len(set(generated.attributes.confirmed_features)),
                name,
            )
            generated_posts.append(generated)

        storage = generated_posts[0]
        self.assertIn("#家の収納", storage.hashtags)
        self.assertNotIn("外出", f"{storage.title}{storage.body}")
        self.assertNotIn("ケア用品", f"{storage.title}{storage.body}")

        liquid_formula = generated_posts[4]
        self.assertIn("12本", liquid_formula.body)
        self.assertNotIn("セットのセット", liquid_formula.body)

        sound_blocks = generated_posts[6]
        self.assertEqual(sound_blocks.body.count("10ピース"), 1)

        camera = generated_posts[7]
        self.assertIn("SDカード付き", camera.body)
        self.assertIn("#SDカード", camera.hashtags)

    def test_bare_sd_card_does_not_claim_inclusion_or_support(self) -> None:
        item = replace(
            product_for("kids_camera", suffix="bare-sd"),
            name="キッズカメラ SDカード USB充電",
            caption="キッズカメラ SDカード USB充電 5歳",
            catchcopy="キッズカメラ SDカード USB充電 5歳",
        )
        generated = FixedRulePostGenerator().generate(
            score_product(item, date(2026, 10, 6)),
            context=GenerationContext(),
        )
        self.assertEqual(generated.status, "ready", generated.quality_errors)
        self.assertNotIn("#SDカード", generated.hashtags)
        self.assertNotIn("SDカード付き", generated.body)
        self.assertNotIn("SDカード対応", generated.body)

    def test_each_type_has_at_least_eight_coherent_patterns(self) -> None:
        for product_type, patterns in PATTERNS.items():
            self.assertGreaterEqual(len(patterns), 8, product_type)
            self.assertEqual(
                len({pattern.pattern_id for pattern in patterns}),
                len(patterns),
            )


if __name__ == "__main__":
    unittest.main()
