from __future__ import annotations

import re

from rakuten_api import Product

APPEAL_CONSUMABLE = "consumable"
APPEAL_EDUCATIONAL = "educational"
APPEAL_KIDS_CAMERA = "kids_camera"
APPEAL_SLEEP = "sleep"
APPEAL_SHOES = "shoes"
APPEAL_APPLIANCE = "appliance"
APPEAL_GIFT = "gift"
APPEAL_OUTING = "outing"
APPEAL_FEEDING = "feeding"
APPEAL_STORAGE = "storage"
APPEAL_BATH = "bath"
APPEAL_DEFAULT = "default"

ROOM_PRODUCT_TYPE_KEYWORDS = {
    "wipes": ["おしりふき", "手口ふき", "手口拭き"],
    "swaddle": ["おくるみ", "スワドル", "モロー反射", "ねくるみ"],
    "nursing_support": ["授乳サポート", "ハンズフリー授乳", "授乳クッション", "ミルクサポート", "哺乳瓶ホルダー", "おやすみたまご", "Cカーブ", "C字", "授乳用品"],
    "baby_bedding": ["抱っこ布団", "ねんねクッション", "ベビー布団", "背中スイッチ対策", "寝かしつけクッション"],
    "baby_care": ["保湿", "ベビーローション", "ベビークリーム", "ベビーオイル", "ワセリン", "爪切り", "鼻吸い", "鼻水吸引", "体温計", "ケア用品"],
    "baby_sleep": ["スリーパー", "ガーゼケット", "ベビーケット", "ナイトライト", "ベビーベッド", "寝具", "寝冷え"],
    "soothing_plush": ["寝かしつけぬいぐるみ", "プラネタリウム付きぬいぐるみ", "ぬいぐるみ", "プラネタリウム", "オルゴール", "メロディー", "心音", "投影"],
    "diaper": ["紙おむつ", "紙オムツ", "おむつ", "オムツ", "パンツタイプ", "テープタイプ", "新生児用おむつ", "おむつ替え", "おむつポーチ", "おむつストッカー", "おむつ替えシート"],
    "formula": ["粉ミルク", "液体ミルク", "フォローアップミルク"],
    "sound_blocks": ["音が鳴る積み木", "音の鳴る積み木", "音入り積み木"],
    "magnetic_blocks": ["マグネットブロック", "磁石ブロック", "磁気ブロック", "マグビルド"],
    "baby_walker_toy": ["手押し車", "ファーストウォーカー", "ベビーウォーカー", "押し車", "カタカタ", "つかまり立ち", "歩行練習"],
    "activity_cube": ["アクティビティキューブ", "ルーピング", "型はめ"],
    "ring_toy": ["リングテン", "ring10", "リング玩具", "紐通し"],
    "kids_camera": ["キッズカメラ", "子ども用カメラ"],
    "sleep_light": ["ホワイトノイズ", "授乳ライト", "寝かしつけライト"],
    "stroller_storage": ["ベビーカーバッグ", "ベビーカー用バッグ", "ベビーカー収納"],
    "wooden_blocks": ["木製積み木", "木の積み木", "積み木", "つみき", "ウッドブロック", "スタッキングブロック"],
}

DIAPER_RELATED_ACCESSORIES = [
    "おむつポーチ",
    "オムツポーチ",
    "おむつストッカー",
    "オムツストッカー",
    "おむつ替えシート",
    "オムツ替えシート",
]


def diaper_product_label(text: str) -> str:
    """Choose the sold diaper accessory identity without letting pouch SEO win.

    Some home storage baskets include both ``おむつポーチ`` and
    ``おむつストッカー`` in the listing title.  The storage identity is the
    safer description in that ambiguous case because it does not imply a
    portable pouch.
    """

    normalized = text.lower()
    if any(term in normalized for term in ["おむつ替えシート", "オムツ替えシート"]):
        return "おむつ替えシート"
    if any(term in normalized for term in ["おむつストッカー", "オムツストッカー"]):
        return "おむつストッカー"
    if any(term in normalized for term in ["おむつポーチ", "オムツポーチ"]):
        return "おむつポーチ"
    return "紙おむつ"


def baby_care_product_label(text: str) -> str:
    """Return the sold baby-care identity, preferring oil over SEO lotion terms."""

    if any(
        term in text
        for term in [
            "ベビーオイル",
            "椿油",
            "つばき油",
            "ツバキ油",
            "椿オイル",
            "つばきオイル",
            "ツバキオイル",
        ]
    ):
        return "ベビーオイル"
    if any(term in text for term in ["保湿", "ローション", "クリーム"]):
        return "ベビー保湿剤"
    if "爪" in text:
        return "ベビー爪切り"
    if "鼻" in text and "ノズル" in text:
        return "鼻吸い器用ノズル"
    if "鼻" in text:
        return "鼻吸い器"
    if "体温計" in text:
        return "ベビー体温計"
    return "ベビーケア用品"

# Mixed gift sets that merely include a diaper pouch need bundle-specific
# copy.  Treating one included component as the whole sold item misstates the
# listing and can hide other size/brand constraints from the reader.
DIAPER_GIFT_BUNDLE_COMPANION_TERMS = [
    "ソックス",
    "靴下",
    "スタイ",
    "ロンパース",
    "タオル",
]


def is_mixed_diaper_gift_bundle(name_text: str) -> bool:
    normalized = str(name_text).lower()
    return (
        contains_any(normalized, ["ギフトセット", "出産祝いセット"])
        and contains_any(normalized, DIAPER_RELATED_ACCESSORIES)
        and contains_any(normalized, DIAPER_GIFT_BUNDLE_COMPANION_TERMS)
    )

BOOK_PRODUCT_TERMS = [
    "布絵本",
    "ぬのえほん",
    "仕掛け絵本",
    "しかけ絵本",
    "絵本",
]

# Prize machines and arcade-game listings often mention the plush toys that
# can be placed inside them.  Those words describe possible prizes, not the
# product being sold, so bedtime-plush copy would be factually wrong.
UNSUPPORTED_PRIZE_MACHINE_TERMS = [
    "クレーンゲーム",
    "クレーンマシン",
    "クレーンキャッチャー",
    "ufoキャッチャー",
]

# A generic plush reference in SEO text is too weak to establish a soothing
# bedtime toy.  Require the listing name itself to identify a plush/baby toy
# together with explicit bedtime features.  This still accepts the supported
# projector/music products while excluding prizes, character mentions, and
# unrelated toys whose captions happen to contain music wording.
SOOTHING_PLUSH_IDENTITY_TERMS = ["ぬいぐるみ", "ベビートイ"]
SOOTHING_PLUSH_FEATURE_TERMS = [
    "寝かしつけ",
    "プラネタリウム",
    "オルゴール",
    "メロディー",
    "心音",
    "投影",
    "音楽",
    "ライト",
]

MAGNETIC_BLOCK_ACCESSORY_TERMS = [
    "単品パーツ",
    "追加パーツ",
    "追加用",
    "ばら売り",
    "補充パック",
    "お試しパック",
]

BABY_CARE_REFILL_ONLY_TERMS = [
    "詰め替え用",
    "詰めかえ用",
    "詰替え用",
    "詰替用",
    "つめかえ用",
]

BATH_TOWEL_PRODUCT_TERMS = [
    "バスタオル",
    "バスローブ",
    "フード付きタオル",
    "タオルポンチョ",
]

UNSUPPORTED_NURSING_DEVICE_TERMS = [
    "搾乳器",
    "搾乳機",
    "さく乳器",
    "さく乳機",
    "搾乳ポンプ",
]

# Board-game listings can include broad toy SEO terms such as "積み木" even
# though the sold item is a board, pieces, and a rule book.  The current
# wooden-block copy assumes stacking and shape play, so publishing that copy
# for shogi/chess/reversi would be factually wrong.  Keep named board games in
# review until they have dedicated attributes and copy rules.
UNSUPPORTED_BOARD_GAME_TERMS = [
    "将棋",
    "しょうぎ",
    "囲碁",
    "チェス",
    "オセロ",
    "リバーシ",
    "ボードゲーム",
]

# Carrier listings commonly mention that their storage pocket can hold wipes
# or diapers.  Those are accessories carried by the product, not the product
# identity.  Until carrier-specific attributes and copy exist, keep these
# listings out of wipes/diaper automation instead of treating pocket contents
# (or a 20 kg load rating) as consumable quantities.
UNSUPPORTED_BABY_CARRIER_TERMS = [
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
]

# An "okurumi / swaddle" search result can actually be a flat blanket or
# multi-cloth.  Wearable-swaddle copy (put on, zipper, size/fit) is unsafe for
# those products.  Keep non-wearable cloths out until they have dedicated copy.
NON_WEARABLE_SWADDLE_TERMS = ["ブランケット", "マルチクロス"]
WEARABLE_SWADDLE_TERMS = ["ファスナー", "スリーパー", "モロー反射", "手が出せる", "足が出せる", "ねくるみ"]

# Generic skin-care terms such as "保湿" and "ローション" also appear in
# adult cosmetics.  Search/category context and brand names are not enough to
# claim that the sold item is for a baby, so require that audience to be
# explicit in the listing name before using baby-care copy.
GENERIC_SKINCARE_TERMS = ["保湿", "ローション", "クリーム", "ワセリン", "化粧水", "美容液"]
EXPLICIT_BABY_SKINCARE_TERMS = [
    "ベビー保湿剤",
    "ベビーケア",
    "ベビーローション",
    "ベビークリーム",
    "ベビーオイル",
    "ベビーミルク",
    "ベビーワセリン",
    "ベビー用",
    "baby lotion",
    "baby cream",
    "baby oil",
    "赤ちゃん用",
    "あかちゃん用",
    "新生児用",
    "乳児用",
    "0ヶ月",
    "0ヵ月",
    "0歳",
]
BABY_SKINCARE_PRIMARY_NAME_LIMIT = 96
STRONG_SWADDLE_IDENTITY_TERMS = ["モロー反射", "ねくるみ", "手が出せる", "足が出せる", "ファスナー"]

NURSING_COVER_ONLY_PATTERN = re.compile(
    r"(?:カバー[\s　]*(?:のみ|単品)|洗い替え(?:用)?[\s　]*カバー|専用[\s　]*カバー)",
    flags=re.IGNORECASE,
)

BABY_BEDDING_BASE_PATTERN = r"(?:抱っこ布団|ねんねクッション|ベビー布団)"
BABY_BEDDING_COVER_ONLY_PATTERN = re.compile(
    rf"(?:"
    rf"{BABY_BEDDING_BASE_PATTERN}[\s　・/_-]*(?:専用|交換用|替え用|替え)?[\s　・/_-]*カバー"
    rf"|(?:専用|交換用|替え用|替え)[\s　・/_-]*カバー[^\n]{{0,30}}{BABY_BEDDING_BASE_PATTERN}"
    rf")",
    flags=re.IGNORECASE,
)

# A stroller cover can contain broad search terms such as "storage", "bag",
# and "carry" even though it wraps the stroller itself rather than storing
# diapers or drinks. The stroller-storage copy assumes an organizer attached
# to the stroller, so explicit cover identities must remain review-only until
# they have dedicated attributes and copy rules.
STROLLER_COVER_IDENTITY_TERMS = [
    "ベビーカーカバー",
    "ベビーカー用カバー",
    "ベビーカー保護カバー",
    "ベビーカー収納カバー",
    "ベビーカーレインカバー",
]

ROOM_PRODUCT_TYPE_PRIORITY = [
    "swaddle",
    "nursing_support",
    "baby_care",
    "baby_sleep",
    "baby_bedding",
    "soothing_plush",
    "wipes",
    "formula",
    "diaper",
    "sound_blocks",
    "magnetic_blocks",
    "baby_walker_toy",
    "activity_cube",
    "ring_toy",
    "kids_camera",
    "sleep_light",
    "stroller_storage",
    "wooden_blocks",
]

# The search category, catch copy, and SEO description can contain parenting
# words for adjacent products.  A product may enter automatic posting only
# when the sold item's *name* independently grounds the selected ROOM type.
# These terms are intentionally narrower than the discovery keywords above:
# losing a candidate is safer than publishing an unrelated item.
ROOM_PRODUCT_NAME_IDENTITY_TERMS = {
    "wipes": ["おしりふき", "手口ふき", "手口拭き"],
    "swaddle": ["おくるみ", "スワドル", "モロー反射", "ねくるみ"],
    "nursing_support": [
        "授乳サポート",
        "ハンズフリー授乳",
        "授乳クッション",
        "授乳枕",
        "授乳用品",
        "ミルクサポート",
        "哺乳瓶ホルダー",
        "ナーシングピロー",
    ],
    "baby_bedding": ["抱っこ布団", "ねんねクッション", "ベビー布団"],
    "diaper": [
        "紙おむつ",
        "紙オムツ",
        "おむつポーチ",
        "オムツポーチ",
        "おむつストッカー",
        "オムツストッカー",
        "おむつ替えシート",
        "オムツ替えシート",
    ],
    "formula": ["粉ミルク", "液体ミルク", "フォローアップミルク"],
    "baby_walker_toy": ROOM_PRODUCT_TYPE_KEYWORDS["baby_walker_toy"],
    "activity_cube": ROOM_PRODUCT_TYPE_KEYWORDS["activity_cube"],
    "ring_toy": ROOM_PRODUCT_TYPE_KEYWORDS["ring_toy"],
    "kids_camera": ROOM_PRODUCT_TYPE_KEYWORDS["kids_camera"],
    "stroller_storage": [
        "ベビーカーバッグ",
        "ベビーカー用バッグ",
        "ベビーカー収納",
    ],
}

EXPLICIT_CHILD_AUDIENCE_TERMS = [
    "ベビー",
    "baby",
    "赤ちゃん",
    "あかちゃん",
    "新生児",
    "乳児",
    "子ども用",
    "こども用",
    "キッズ",
]

NON_PARENTING_PRODUCT_NAME_TERMS = [
    *UNSUPPORTED_PRIZE_MACHINE_TERMS,
    *UNSUPPORTED_BOARD_GAME_TERMS,
    "ペット",
    "犬用",
    "猫用",
    "大人用",
    "大人向け",
    "大人のため",
    "成人用",
    "高齢者向け",
    "高齢者",
    "シニア向け",
    "介護",
    "尿取り",
    "リハビリ",
    "防犯",
    "監視カメラ",
    "美顔器",
    "背景布",
    "撮影用",
]

EDUCATIONAL_KEYWORDS = [
    "積み木",
    "つみき",
    "ブロック",
    "レゴ",
    "デュプロ",
    "パズル",
    "知育玩具",
    "知育",
    "木のおもちゃ",
    "木製玩具",
    "型はめ",
    "ルーピング",
    "紐通し",
    "リングテン",
    "ring10",
    "リング",
    "アクティビティキューブ",
]

KIDS_CAMERA_KEYWORDS = [
    "キッズカメラ",
    "カメラ",
    "写真",
    "撮影",
    "スマホ転送",
    "sdカード",
    "sd",
    "ゲームなし",
]

SLEEP_KEYWORDS = [
    "ホワイトノイズ",
    "寝かしつけ",
    "授乳ライト",
    "夜泣き",
    "胎内音",
    "睡眠",
    "安眠",
    "スピーカー",
    "録音機能",
]


def contains_any(text: str, words: list[str]) -> bool:
    return any(word.lower() in text for word in words)


def baby_skincare_primary_name(name_text: str) -> str:
    """Return the sold-item part of an SEO-heavy skincare title.

    Marketplace titles commonly append pipe-delimited search keywords.  Baby
    audience terms found only in that suffix do not establish that the actual
    lotion is a baby product.  The bounded leading segment keeps the identity
    decision fail-closed when no delimiter is present but a long SEO tail is.
    """

    primary = re.split(r"[|｜]", name_text, maxsplit=1)[0]
    return primary[:BABY_SKINCARE_PRIMARY_NAME_LIMIT]


def is_supported_soothing_plush_identity(name_text: str) -> bool:
    if contains_any(name_text, UNSUPPORTED_PRIZE_MACHINE_TERMS):
        return False
    if not contains_any(name_text, SOOTHING_PLUSH_IDENTITY_TERMS):
        return False
    if "寝かしつけ" in name_text:
        return True
    feature_count = sum(
        1 for term in SOOTHING_PLUSH_FEATURE_TERMS if term in name_text
    )
    return feature_count >= 2


def room_product_identity_error(product_name: str, product_type: str) -> str:
    """Return a fail-closed reason when the sold-item name does not ground its type."""
    name_text = str(product_name).strip().lower()
    normalized_type = str(product_type).strip()
    if not name_text:
        return "product_name_missing"
    if normalized_type not in ROOM_PRODUCT_TYPE_PRIORITY:
        return "unsupported_product_type"
    if contains_any(name_text, NON_PARENTING_PRODUCT_NAME_TERMS):
        return "non_parenting_product_identity"
    if contains_any(name_text, UNSUPPORTED_NURSING_DEVICE_TERMS):
        return "unsupported_nursing_device_identity"
    if contains_any(name_text, STROLLER_COVER_IDENTITY_TERMS):
        return "stroller_cover_identity"
    if normalized_type == "diaper" and is_mixed_diaper_gift_bundle(name_text):
        return "diaper_mixed_gift_bundle_identity"
    if normalized_type == "nursing_support" and NURSING_COVER_ONLY_PATTERN.search(
        name_text
    ):
        return "nursing_cover_only_identity"
    if BABY_BEDDING_COVER_ONLY_PATTERN.search(name_text) and "カバー付き" not in name_text:
        return "bedding_cover_only_identity"
    if normalized_type == "soothing_plush":
        return "" if is_supported_soothing_plush_identity(name_text) else "soothing_plush_identity_missing"
    if normalized_type == "baby_care":
        if contains_any(name_text, BABY_CARE_REFILL_ONLY_TERMS):
            return "baby_care_refill_only_identity"
        has_care_identity = contains_any(
            name_text,
            [
                "保湿",
                "ローション",
                "クリーム",
                "ワセリン",
                "爪切り",
                "鼻吸い",
                "鼻水吸引",
                "体温計",
                "ケア用品",
                "ヘアウォッシュ",
                "ボディウォッシュ",
                "ボディソープ",
                "保湿ミルク",
                "リッチミルク",
                "ベビーオイル",
            ],
        )
        is_generic_skincare = contains_any(name_text, GENERIC_SKINCARE_TERMS)
        primary_name = baby_skincare_primary_name(name_text)
        if (
            has_care_identity
            and is_generic_skincare
            and contains_any(primary_name, EXPLICIT_BABY_SKINCARE_TERMS)
        ):
            return ""
        if (
            has_care_identity
            and not is_generic_skincare
            and contains_any(name_text, EXPLICIT_CHILD_AUDIENCE_TERMS)
        ):
            return ""
        return "baby_care_audience_missing"
    if normalized_type == "baby_sleep":
        has_sleep_identity = contains_any(
            name_text,
            ["スリーパー", "ガーゼケット", "ベビーケット", "ベビーベッド", "寝冷え"],
        )
        if has_sleep_identity and contains_any(name_text, EXPLICIT_CHILD_AUDIENCE_TERMS):
            return ""
        return "baby_sleep_audience_missing"
    if normalized_type == "sleep_light":
        if contains_any(name_text, ["授乳ライト", "寝かしつけライト"]):
            return ""
        if "ホワイトノイズ" in name_text and contains_any(
            name_text, EXPLICIT_CHILD_AUDIENCE_TERMS
        ):
            return ""
        return "sleep_light_parenting_identity_missing"
    if normalized_type == "sound_blocks":
        has_blocks = contains_any(name_text, ["積み木", "つみき", "ブロック"])
        has_sound = contains_any(name_text, ["音が鳴る", "音の鳴る", "音入り"])
        return "" if has_blocks and has_sound else "sound_blocks_identity_missing"
    if normalized_type == "magnetic_blocks":
        has_blocks = contains_any(name_text, ["ブロック", "積み木", "つみき"])
        has_magnet = contains_any(name_text, ["マグネット", "磁石", "磁気"])
        return "" if has_blocks and has_magnet else "magnetic_blocks_identity_missing"
    if normalized_type == "wooden_blocks":
        has_blocks = contains_any(name_text, ["積み木", "つみき"])
        has_wood = contains_any(name_text, ["木製", "木の", "ウッド"])
        return "" if has_blocks and has_wood else "wooden_blocks_identity_missing"
    terms = ROOM_PRODUCT_NAME_IDENTITY_TERMS.get(normalized_type, [])
    return "" if contains_any(name_text, terms) else "product_type_not_grounded_in_name"


def classify_room_product_type(product: Product) -> str:
    text = product.identity_text
    name_text = product.name.lower()
    # The supported copy assumes a complete play set or a feature-equipped
    # soothing toy.  A cloth book that happens to mention a plush character,
    # or a single replacement/add-on block part, needs its own copy model.
    # Keep those products out of automatic posting until that model exists.
    if contains_any(text, BOOK_PRODUCT_TERMS):
        return "unknown"
    if contains_any(text, MAGNETIC_BLOCK_ACCESSORY_TERMS):
        return "unknown"
    if (
        contains_any(name_text, BABY_CARE_REFILL_ONLY_TERMS)
        and contains_any(name_text, ROOM_PRODUCT_TYPE_KEYWORDS["baby_care"])
    ):
        return "unknown"
    if contains_any(text, BATH_TOWEL_PRODUCT_TERMS):
        return "unknown"
    # A breast pump can contain broad terms such as "授乳用品" and
    # "ハンズフリー", but bottle-holder/cushion copy is factually wrong for
    # this medical-adjacent device. Keep the whole device class out of
    # automatic posting until it has dedicated attributes and copy rules.
    if contains_any(text, UNSUPPORTED_NURSING_DEVICE_TERMS):
        return "unknown"
    if contains_any(name_text, UNSUPPORTED_BOARD_GAME_TERMS):
        return "unknown"
    if contains_any(name_text, UNSUPPORTED_BABY_CARRIER_TERMS):
        return "unknown"
    if is_mixed_diaper_gift_bundle(name_text):
        return "unknown"
    if NURSING_COVER_ONLY_PATTERN.search(name_text):
        return "unknown"
    if contains_any(name_text, NON_WEARABLE_SWADDLE_TERMS) and not contains_any(
        name_text, WEARABLE_SWADDLE_TERMS
    ):
        return "unknown"
    # Replacement covers are accessories, not the bedding body assumed by
    # the automatic copy.  Keep an actual futon/cushion sold with a cover
    # eligible, but reject listings whose named product is the cover itself.
    if BABY_BEDDING_COVER_ONLY_PATTERN.search(name_text) and "カバー付き" not in name_text:
        return "unknown"
    if contains_any(name_text, STROLLER_COVER_IDENTITY_TERMS):
        return "unknown"
    # The listed product is formula even when a bonus pack of wipes is named
    # in the same title.  Prefer the core product named explicitly over the
    # included freebie or adjacent care terms.
    if contains_any(name_text, ROOM_PRODUCT_TYPE_KEYWORDS["formula"]):
        return "formula"
    # A stroller bag may expose a dedicated wipes pocket in its title. The
    # named bag remains the sold item, so prefer that exact identity over the
    # consumable stored inside it.
    if contains_any(name_text, ROOM_PRODUCT_NAME_IDENTITY_TERMS["stroller_storage"]):
        return "stroller_storage"
    # Prefer the product identity stated in the listing name over adjacent
    # lotion/care wording from captions. Lotion-infused wipes are still
    # wipes, not a leave-on baby moisturizer.
    if contains_any(name_text, ROOM_PRODUCT_TYPE_KEYWORDS["wipes"]) and not contains_any(
        name_text, DIAPER_RELATED_ACCESSORIES
    ):
        return "wipes"
    if contains_any(text, ROOM_PRODUCT_TYPE_KEYWORDS["sleep_light"]) and not contains_any(
        text, ROOM_PRODUCT_TYPE_KEYWORDS["soothing_plush"]
    ):
        return "sleep_light"
    # A sleeper listing can append "swaddle" as an SEO term even when the sold
    # item is plainly sleepwear. Without a swaddle-specific construction/use
    # signal the title is ambiguous, so keep it in review instead of choosing
    # a potentially misleading automatic label.
    if (
        "スリーパー" in name_text
        and "スワドル" in name_text
        and not contains_any(name_text, STRONG_SWADDLE_IDENTITY_TERMS)
    ):
        return "unknown"
    # Branded C-curve nursing cushions can list secondary uses such as a
    # baby bed or sleeper in their SEO-heavy title.  When the sold item is
    # explicitly the Oyasumi Tamago nursing cushion, keep that precise
    # identity ahead of the broader sleepwear bucket.
    if (
        "おやすみたまご" in name_text
        and "授乳クッション" in name_text
        and contains_any(name_text, ["cカーブ", "c字"])
    ):
        return "nursing_support"
    # The named Tamago Mat is a padded hug-futon body even when the listing
    # also describes its outer cloth as an okurumi/swaddle. Prefer the sold
    # bedding body over those secondary wrap terms. Other mixed
    # swaddle/hug-futon listings remain review-only.
    if "たまごマット" in name_text and "抱っこ布団" in name_text:
        return "baby_bedding"
    # Keep a genuinely explicit swaddle first when the title includes its
    # swaddle-specific identity, then handle ordinary sleeper sleepwear.
    if contains_any(name_text, ["スワドル", "モロー反射", "ねくるみ"]):
        return "swaddle"
    if contains_any(name_text, ROOM_PRODUCT_TYPE_KEYWORDS["baby_sleep"]):
        return "baby_sleep"
    if contains_any(text, ["ゴミ箱", "ごみ箱", "ダストボックス", "おむつ入れ", "オムツ入れ"]):
        return "unknown"
    # A maternity pillow can advertise nursing as one later use while the
    # listed product is still primarily a pregnancy/body pillow.  The current
    # nursing copy assumes a dedicated feeding support product, so keep the
    # mixed-purpose item in review until it has its own copy model.
    if "妊娠枕" in name_text and contains_any(name_text, ["抱き枕", "抱きまくら"]):
        return "unknown"
    if "ベビーカー" in text and ("バッグ" in text or "収納" in text):
        return "stroller_storage"
    if ("積み木" in text or "つみき" in text) and (
        "音が鳴る" in text or "音の鳴る" in text or "音入り" in text
    ):
        return "sound_blocks"
    if contains_any(text, ["マグネット", "磁石"]) and contains_any(
        text, ["ブロック", "積み木", "つみき"]
    ):
        return "magnetic_blocks"
    if contains_any(text, DIAPER_RELATED_ACCESSORIES):
        return "diaper"
    for product_type in ROOM_PRODUCT_TYPE_PRIORITY:
        if contains_any(text, ROOM_PRODUCT_TYPE_KEYWORDS[product_type]):
            if (
                product_type == "soothing_plush"
                and not is_supported_soothing_plush_identity(name_text)
            ):
                return "unknown"
            if (
                product_type == "baby_care"
                and contains_any(name_text, GENERIC_SKINCARE_TERMS)
                and not contains_any(
                    baby_skincare_primary_name(name_text),
                    EXPLICIT_BABY_SKINCARE_TERMS,
                )
            ):
                return "unknown"
            return product_type
    return "unknown"


def room_product_label(product: Product, product_type: str | None = None) -> str:
    product_type = product_type or classify_room_product_type(product)
    text = product.identity_text
    if product_type == "wipes":
        return "手口ふき" if contains_any(text, ["手口ふき", "手口拭き"]) else "おしりふき"
    return {
        "diaper": diaper_product_label(text),
        "formula": "粉ミルク" if "粉ミルク" in text else "液体ミルク" if "液体ミルク" in text else "ミルク",
        "swaddle": "スワドル" if "スワドル" in text else "おくるみ",
        "nursing_support": "ハンズフリー授乳サポート" if "ハンズフリー" in text else "授乳サポート",
        "baby_care": baby_care_product_label(text),
        "baby_sleep": "スリーパー" if "スリーパー" in text else "ガーゼケット" if "ガーゼケット" in text else "ナイトライト" if "ナイトライト" in text else "ベビー寝具",
        "baby_bedding": "抱っこ布団" if "抱っこ布団" in text else "ねんねクッション" if "ねんねクッション" in text else "ベビー布団",
        "soothing_plush": "プラネタリウムぬいぐるみ" if "プラネタリウム" in text else "寝かしつけぬいぐるみ",
        "sound_blocks": "音が鳴る積み木",
        "baby_walker_toy": "手押し車",
        "wooden_blocks": "木製積み木",
        "magnetic_blocks": "マグネットブロック",
        "activity_cube": "アクティビティキューブ",
        "ring_toy": "リング玩具",
        "kids_camera": "キッズカメラ",
        "sleep_light": "ホワイトノイズ付きライト" if "ホワイトノイズ" in text else "授乳ライト",
        "stroller_storage": "ベビーカーバッグ",
    }.get(product_type, "")


def classify_product_type(product: Product) -> str:
    text = product.text

    if contains_any(text, SLEEP_KEYWORDS):
        return APPEAL_SLEEP
    if contains_any(text, KIDS_CAMERA_KEYWORDS):
        return APPEAL_KIDS_CAMERA
    if contains_any(text, EDUCATIONAL_KEYWORDS):
        return APPEAL_EDUCATIONAL
    if contains_any(text, ["お風呂", "沐浴", "バスチェア", "バスマット", "湯上がり", "ワンオペ入浴"]):
        return APPEAL_BATH
    if contains_any(text, ["ベビーカー", "抱っこ紐", "マザーズバッグ", "チャイルドシート", "外出", "旅行", "帰省"]):
        return APPEAL_OUTING
    if is_gift_candidate(product):
        return APPEAL_GIFT
    if contains_any(text, ["おしりふき", "おむつ", "ティッシュ", "消耗", "詰め替え", "シート", "ミルク"]):
        return APPEAL_CONSUMABLE
    if contains_any(text, ["靴", "シューズ", "スニーカー", "サンダル", "上履き", "保育園", "通園"]):
        return APPEAL_SHOES
    if contains_any(text, ["離乳食", "食器", "エプロン", "マグ", "フードカッター", "保存容器", "ベビーチェア"]):
        return APPEAL_FEEDING
    if contains_any(text, ["収納", "絵本棚", "ラック", "ストッカー", "片づけ", "おもちゃ箱"]):
        return APPEAL_STORAGE
    if contains_any(text, ["ブレンダー", "掃除機", "家電", "タイマー", "時短", "自動"]):
        return APPEAL_APPLIANCE
    if product.category in {"知育玩具", "おうち遊び", "本"}:
        return APPEAL_EDUCATIONAL
    if product.category in {"子ども靴", "キッズ用品"}:
        return APPEAL_SHOES
    if product.category in {"ベビー用消耗品"}:
        return APPEAL_CONSUMABLE
    if product.category in {"ベビー用品"}:
        return APPEAL_DEFAULT
    return APPEAL_DEFAULT


def is_gift_candidate(product: Product) -> bool:
    text = product.text
    has_gift_word = contains_any(text, ["ギフト", "プレゼント", "出産祝い", "誕生日"])
    has_practical_reason = contains_any(
        text,
        ["おむつ", "タオル", "食器", "ブランケット", "実用", "すぐ使える", "セット"],
    )
    return has_gift_word and has_practical_reason


def product_display_name(product: Product, product_type: str | None = None) -> str:
    text = product.text
    if product_type is None:
        product_type = classify_product_type(product)

    if product_type == APPEAL_KIDS_CAMERA:
        if "ゲームなし" in text:
            return "ゲームなしのキッズカメラ"
        if "スマホ転送" in text:
            return "スマホ転送できるキッズカメラ"
        return "キッズカメラ"
    if product_type == APPEAL_SLEEP:
        if "授乳ライト" in text and "ホワイトノイズ" in text:
            return "ホワイトノイズ付きの寝かしつけライト"
        if "授乳ライト" in text:
            return "授乳ライト"
        return "ホワイトノイズマシン"
    if product_type == APPEAL_EDUCATIONAL:
        if "アクティビティキューブ" in text:
            if "名入れ" in text:
                return "名入れ対応のアクティビティキューブ"
            return "アクティビティキューブ"
        if "紐通し" in text or "リングテン" in text or "ring10" in text or "リング" in text:
            return "遊び方を変えられるリング玩具"
        if "積み木" in text or "つみき" in text:
            if "音" in text and ("木製" in text or "木のおもちゃ" in text):
                return "音が鳴る木製つみき"
            return "木製つみき"
        if "木のおもちゃ" in text or "木製" in text:
            return "木のおもちゃ"
        if "ブロック" in text:
            if "マグネット" in text or "磁石" in text:
                return "マグネット知育ブロック"
            return "形を変えて遊べるブロック"
        return "知育玩具"
    if product_type == APPEAL_CONSUMABLE:
        for keyword in ["夜用おむつ", "おむつ", "おしりふき", "粉ミルク", "ミルク", "ティッシュ"]:
            if keyword in text:
                return keyword

    cleaned = strip_promotional_claims(product.name)
    cleaned = re.sub(r"[\[\]【】()（）]", " ", cleaned)
    cleaned = re.sub(r"[★☆◆◇■□●○◎※♪]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return "この商品"
    if len(cleaned) <= 18:
        return cleaned
    return keyword_display_name(cleaned, product_type)


def strip_promotional_claims(text: str) -> str:
    cleaned = text
    for pattern in [
        r"口コミ\s*[\d,]+\s*件",
        r"レビュー\s*[\d,]+\s*件",
        r"楽天\s*1位",
        r"\d+\s*冠",
        r"No\.?\s*1",
        r"ランキング\s*(?:1位|上位)",
    ]:
        cleaned = re.sub(pattern, " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?:高評価|売れている|大人気|人気)", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def keyword_display_name(name: str, product_type: str) -> str:
    if product_type == APPEAL_CONSUMABLE:
        for keyword in ["夜用おむつ", "おむつ", "おしりふき", "粉ミルク", "ミルク", "ティッシュ"]:
            if keyword in name:
                return keyword
    if product_type == APPEAL_SHOES:
        if "上履き" in name:
            return "園用の上履き"
        if "シューズ" in name or "靴" in name:
            return "キッズシューズ"
    if product_type == APPEAL_OUTING:
        if "ベビーカー" in name and "バッグ" in name:
            return "ベビーカー用バッグ"
        if "ベビーカー" in name:
            return "ベビーカーグッズ"
    if product_type == APPEAL_FEEDING:
        if "エプロン" in name:
            return "離乳食エプロン"
        if "ベビーチェア" in name:
            return "ベビーチェア"
        return "離乳食グッズ"
    if product_type == APPEAL_STORAGE:
        if "ラック" in name:
            return "おもちゃ収納ラック"
        return "おもちゃ収納"
    if product_type == APPEAL_BATH:
        if "バスチェア" in name:
            return "ベビーバスチェア"
        if "バスマット" in name:
            return "ベビーバスマット"
        return "お風呂グッズ"
    return name[:18].rstrip()


def purchase_checkpoints(product: Product, product_type: str | None = None) -> str:
    text = product.text
    if product_type is None:
        product_type = classify_product_type(product)
    checks: list[str] = []

    if product_type == APPEAL_EDUCATIONAL:
        if "アクティビティキューブ" in text:
            return "対象年齢・サイズ・置き場所"
        if contains_any(text, ["紐通し", "リングテン", "ring10", "リング"]):
            return "対象年齢・パーツ数・収納場所"
        return "対象年齢・パーツの大きさ・収納場所"

    if product_type == APPEAL_KIDS_CAMERA:
        checks.append("対象年齢")
        if contains_any(text, ["サイズ", "小型"]):
            checks.append("サイズ")
        if contains_any(text, ["軽量", "重さ", "g"]):
            checks.append("重さ")
        checks.append("充電方式")
        if contains_any(text, ["sd", "sdカード"]):
            checks.append("SDカード容量")
        if contains_any(text, ["スマホ転送", "転送"]):
            checks.append("スマホ転送の方法")
        if contains_any(text, ["ゲームなし", "ゲーム"]):
            checks.append("ゲーム機能の有無")
        if "保証" in text:
            checks.append("保証内容")
        preferred = ["対象年齢"]
        preferred.append("スマホ転送の方法" if "スマホ転送の方法" in checks else "SDカード容量")
        preferred.append("充電方式")
        return "・".join(dict.fromkeys(preferred[:3]))

    if product_type == APPEAL_SLEEP:
        checks.extend(["音の種類", "音量調整"])
        if contains_any(text, ["ライト", "授乳ライト"]):
            checks.append("ライト機能")
        if contains_any(text, ["電源", "usb", "充電", "コードレス"]):
            checks.append("電源方式")
        else:
            checks.append("設置場所")
        if contains_any(text, ["持ち運び", "携帯", "小型"]):
            checks.append("持ち運びやすさ")
        if contains_any(text, ["サイズ", "cm"]):
            checks.append("サイズ")
        preferred = ["音量調整"]
        if "ライト機能" in checks:
            preferred.append("ライト機能")
        preferred.append("電源方式" if "電源方式" in checks else "設置場所")
        return "・".join(dict.fromkeys(preferred[:3]))

    if product_type == APPEAL_CONSUMABLE:
        return "容量・価格・置き場所"

    if product_type == APPEAL_SHOES:
        checks.append("サイズ")
        if contains_any(text, ["1歳", "2歳", "3歳", "対象年齢", "年齢"]):
            checks.append("対象年齢")
        checks.append("履き心地")
        return "・".join(dict.fromkeys(checks))

    if product_type == APPEAL_OUTING:
        checks.append("持ち運び")
        if contains_any(text, ["収納", "バッグ", "置き場所"]):
            checks.append("収納しやすさ")
        checks.append("取り出しやすさ")
        return "・".join(dict.fromkeys(checks))

    if product_type == APPEAL_FEEDING:
        checks.append("洗う手間")
        if contains_any(text, ["収納", "置き場所"]):
            checks.append("置き場所")
        checks.append("食卓での使い方")
        return "・".join(dict.fromkeys(checks))

    if product_type == APPEAL_STORAGE:
        checks.append("置き場所")
        checks.append("収納量")
        checks.append("子どもの戻しやすさ")
        return "・".join(dict.fromkeys(checks))

    if product_type == APPEAL_BATH:
        return "対象月齢・設置場所・手入れ"

    if product_type == APPEAL_APPLIANCE:
        checks.append("電源方式")
        checks.append("置き場所")
        checks.append("手入れ")
        return "・".join(dict.fromkeys(checks))

    if product_type == APPEAL_GIFT:
        checks.append("対象年齢")
        checks.append("内容量")
        checks.append("ギフト包装")
        return "・".join(dict.fromkeys(checks))

    return "使う場面"
