from __future__ import annotations

import logging
import os
import re
import sys
import uuid
from collections import Counter
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from pathlib import Path

from fixed_rule_generator import (
    GENERATION_MODE,
    FixedRulePostGenerator,
    GenerationContext,
    HASHTAGS,
    classify_product_type,
)
from generation_report import GenerationReportItem, write_generation_reports
from product_type import room_product_identity_error
from rakuten_api import Product, RakutenApiClient, rotating_categories
from scoring import (
    ScoredProduct,
    build_selection_tiers_from_env,
    count_filter_results,
    score_all_products,
    select_products,
)
from sheets import (
    DEFAULT_REVIEW_SHEET_NAME,
    SheetsClient,
    normalize_product_url,
    parse_date,
    scored_product_to_row,
    target_sheet_for_status,
)
from room_operation_contract import JST

LOGGER = logging.getLogger("rakuten-room-agent")
POST_SLOTS = ("morning", "noon", "evening")
TARGET_READY_POSTS = len(POST_SLOTS)
WEEKLY_PRODUCT_TYPE_SOFT_CAP = 4
# Official affiliate evidence currently points to outing-support products, but
# the sample is still small.  Use this only as a tie-breaker after the rolling
# seven-day diversity signals; it must never bypass the weekly soft cap,
# quality gates, or the one-ready-item-per-product-type rule.
REVENUE_SOFT_PREFERRED_TYPES = {"stroller_storage"}
SEARCH_KEYWORDS_PER_CATEGORY = 6
# The confirmed-post history now excludes hundreds of URLs before scoring.
# Three result pages can leave fewer than three distinct, quality-safe product
# types even though later result pages remain available.  Search two more
# pages instead of weakening review, score, identity, or copy-quality gates.
SEARCH_PAGES_PER_KEYWORD = 5
# Most normal runs stop after the first three ready items.  When quality
# filtering rejects a broad first pass, keep searching without weakening any
# content rule.  The larger window lets the ready set retain distinct product
# types instead of falling back to a repeated night-use type near the boundary.
MAX_DIVERSITY_CANDIDATES = 240
SUPPORTED_ROOM_PRODUCT_TYPES = set(HASHTAGS)
EXCLUDED_ROOM_CANDIDATE_TERMS = (
    # Furusato tax listings do not expose the Rakuten ROOM post control.  They
    # can look like useful daily-stock items in search results, but cannot be
    # reliably published from ROOM.
    "ふるさと納税",
    "ペット",
    "犬用",
    "猫",
    "介護",
    "大人用",
    "大人向け",
    "大人のため",
    "成人用",
    "高齢者向け",
    "高齢者",
    "シニア向け",
    "男女兼用",
    "尿取り",
    "リハビリ",
    "医療費控除",
    "防犯",
    "監視カメラ",
    "美顔器",
    "背景布",
    "撮影用",
    "保護フィルム",
    "替えブラシ",
)
DAILY_NEED_PRODUCT_TYPES = {"wipes", "diaper", "formula", "baby_care"}
PAIN_SOLVER_PRODUCT_TYPES = {
    "swaddle",
    "nursing_support",
    "baby_bedding",
    "baby_sleep",
    "soothing_plush",
    "sleep_light",
    "stroller_storage",
}
SHADOW_FORBIDDEN_SHEETS_METHODS = frozenset(
    {"append_error", "append_products", "ensure_headers", "update_row"}
)


class ReadOnlySheetsClient:
    """Fail closed if shadow generation reaches any Sheets mutation."""

    def __init__(self, client: SheetsClient) -> None:
        self._client = client

    def __getattr__(self, name: str):
        if name in SHADOW_FORBIDDEN_SHEETS_METHODS:
            raise RuntimeError(f"Sheets write blocked in ROOM shadow mode: {name}")
        return getattr(self._client, name)



def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s - %(message)s",
    )
    run_id = uuid.uuid4().hex[:12]
    shadow_mode = shadow_mode_enabled()

    try:
        application_id = get_required_env("RAKUTEN_APPLICATION_ID")
        access_key = os.getenv("RAKUTEN_ACCESS_KEY")
        referer = os.getenv("RAKUTEN_REFERER")
        service_account_json = get_required_env("GOOGLE_SERVICE_ACCOUNT_JSON")
        spreadsheet_id = get_required_env("SPREADSHEET_ID")
        source_sheet_name = os.getenv("SHEET_NAME", "Sheet1")
        output_sheet_name = os.getenv("OUTPUT_SHEET_NAME", "最新版_ROOM投稿_2026-06-19以降")
        review_sheet_name = os.getenv("REVIEW_SHEET_NAME", DEFAULT_REVIEW_SHEET_NAME)

        now = datetime.now(JST)
        today = now.date()
        categories = [
            category for category, _ in rotating_categories(today, category_limit=5)
        ]
        LOGGER.info(
            "楽天ROOM商品選定を開始 run_id=%s datetime=%s output_sheet=%s categories=%s",
            run_id,
            now.isoformat(),
            output_sheet_name,
            categories,
        )
        if shadow_mode:
            LOGGER.warning(
                "ROOM_SHADOW_MODE有効: 外部書き込みを禁止し、実商品データの生成レポートだけを作成します。"
            )
        LOGGER.info(
            "外部サービス設定 access_key_configured=%s referer_configured=%s generation_mode=%s openai_api_calls=0",
            bool(access_key),
            bool(referer and referer.strip()),
            GENERATION_MODE,
        )
        LOGGER.info("OpenAI API未使用: 固定ルール生成のみで実行します。")

        sheets_client = SheetsClient(spreadsheet_id, service_account_json)
        if shadow_mode:
            sheets_client = ReadOnlySheetsClient(sheets_client)
        if not shadow_mode:
            sheets_client.ensure_headers(output_sheet_name)
            sheets_client.ensure_headers(review_sheet_name)

        rakuten_client = RakutenApiClient(
            application_id,
            access_key=access_key,
            referer=referer,
        )
        products, fetch_report = rakuten_client.fetch_products(
            target_date=today,
            keywords_per_category=SEARCH_KEYWORDS_PER_CATEGORY,
            pages_per_keyword=SEARCH_PAGES_PER_KEYWORD,
        )
        LOGGER.info(
            "楽天API取得完了 run_id=%s unique_products=%s total_api_items=%s attempts=%s failures=%s",
            run_id,
            len(products),
            fetch_report.total_items,
            len(fetch_report.attempts),
            len(fetch_report.failed_attempts),
        )

        if not products:
            reason = fetch_report.failure_summary()
            LOGGER.error("楽天APIから商品を取得できませんでした run_id=%s reason=%s", run_id, reason)
            if not shadow_mode:
                sheets_client.append_error(
                    review_sheet_name,
                    today=today,
                    run_id=run_id,
                    reason=reason,
                )
            return 0

        existing_urls = sheets_client.read_existing_urls(output_sheet_name)
        if output_sheet_name != source_sheet_name:
            existing_urls.update(sheets_client.read_existing_urls(source_sheet_name))
        blocked_urls = parse_blocked_urls(os.getenv("ROOM_BLOCKED_URLS"))
        posted_history_urls = parse_blocked_urls(os.getenv("ROOM_POSTED_HISTORY_URLS"))
        reuse_urls = parse_blocked_urls(os.getenv("ROOM_REUSE_URLS"))
        existing_urls = apply_recovery_reuse(
            existing_urls,
            reuse_urls,
            event_name=os.getenv("GITHUB_EVENT_NAME", ""),
        )
        if blocked_urls & reuse_urls:
            raise RuntimeError("Recovery URL cannot be both blocked and reusable.")
        existing_urls.update(blocked_urls)
        # A shadow/recovery run may receive a signed handoff of locally
        # confirmed POSTED URLs that are not yet present in Sheets.  Treat
        # these exactly like the canonical historical URL set: normalize
        # first, then exclude before candidate scoring and slot assignment.
        existing_urls.update(posted_history_urls)
        if blocked_urls:
            LOGGER.info(
                "復旧用の投稿不可URLを除外します run_id=%s blocked_urls=%s",
                run_id,
                len(blocked_urls),
            )
        if posted_history_urls:
            LOGGER.info(
                "過去POSTED履歴URLを候補除外へ反映します run_id=%s posted_history_urls=%s",
                run_id,
                len(posted_history_urls),
            )
        if reuse_urls:
            LOGGER.info(
                "未投稿の当日候補URLを復旧対象へ戻します run_id=%s reuse_urls=%s",
                run_id,
                len(reuse_urls),
            )
        recent_history = sheets_client.read_recent_history(
            output_sheet_name,
            today=today,
            days=30,
        )
        recent_history.extend(
            sheets_client.read_recent_history(
                review_sheet_name,
                today=today,
                days=30,
            )
        )
        recent_history = apply_recovery_history_reuse(recent_history, reuse_urls)
        deduped_products, duplicate_count = deduplicate_products(
            products,
            existing_urls=existing_urls,
        )
        eligible_products, excluded_count = exclude_non_room_candidates(deduped_products)
        LOGGER.info(
            "重複除外完了 run_id=%s existing_urls=%s removed=%s excluded_non_room=%s remaining=%s",
            run_id,
            len(existing_urls),
            duplicate_count,
            excluded_count,
            len(eligible_products),
        )

        if not eligible_products:
            reason = "楽天APIから商品は取得できましたが、既存URLまたは類似商品とすべて重複しました。"
            LOGGER.error("%s run_id=%s", reason, run_id)
            if not shadow_mode:
                sheets_client.append_error(
                    review_sheet_name,
                    today=today,
                    run_id=run_id,
                    reason=reason,
                )
            return 0

        tiers = build_selection_tiers_from_env()
        filter_counts = count_filter_results(eligible_products, tiers)
        LOGGER.info("選定条件別の候補数 run_id=%s counts=%s", run_id, filter_counts)
        candidates = select_products(
            eligible_products,
            today,
            tiers,
            limit=len(eligible_products),
        )
        selected_products = diversify_products(
            candidates,
            recent_history,
            limit=len(candidates),
            today=today,
        )
        if not selected_products:
            top_products = score_all_products(eligible_products, today)[:3]
            details = [
                {
                    "product": item.product.name[:40],
                    "score": item.total_score,
                    "type": classify_product_type(item.product),
                }
                for item in top_products
            ]
            reason = (
                "段階的な緩和条件でも選定対象が0件でした。"
                f"条件別候補数={filter_counts} 上位候補={details}"
            )
            LOGGER.error("%s run_id=%s", reason, run_id)
            if not shadow_mode:
                sheets_client.append_error(
                    review_sheet_name,
                    today=today,
                    run_id=run_id,
                    reason=reason,
                )
            return 0

        generator = FixedRulePostGenerator()
        context = GenerationContext.from_history(recent_history)
        generation_funnel = {
            "api_unique_products": len(products),
            "deduplicated_products": len(deduped_products),
            "duplicate_products_removed": duplicate_count,
            "non_room_products_removed": excluded_count,
            "eligible_products": len(eligible_products),
            "selected_products": len(selected_products),
        }
        ready_rows: list[list[object]] = []
        review_rows: list[list[object]] = []
        report_items: list[GenerationReportItem] = []
        generation_results = generate_until_ready(
            selected_products,
            generator=generator,
            context=context,
            target_ready=TARGET_READY_POSTS,
            diagnostics=generation_funnel,
        )
        LOGGER.info("生成ファネル run_id=%s funnel=%s", run_id, generation_funnel)
        all_slots_ready = (
            sum(generated.status == "ready" for _, generated in generation_results)
            == TARGET_READY_POSTS
        )
        ready_slot_index = 0
        for item, generated in generation_results:
            LOGGER.info(
                "投稿生成結果 run_id=%s product=%s score=%s demand=%s type=%s axis=%s pattern=%s quality=%s rewrites=%s status=%s generation_mode=%s quality_errors=%s",
                run_id,
                item.product.name[:50],
                item.total_score,
                item.demand_score,
                generated.analysis.product_type,
                generated.analysis.appeal_axis,
                generated.structure_pattern,
                generated.quality.score,
                generated.rewrite_count,
                generated.status,
                generated.generation_mode,
                generated.quality_errors,
            )
            row = scored_product_to_row(
                item,
                generated,
                today=today,
                run_id=run_id,
            )
            post_slot = ""
            if generated.status == "ready":
                post_slot = POST_SLOTS[ready_slot_index]
                ready_slot_index += 1
                ready_rows.append(row)
                write_sheet = output_sheet_name if all_slots_ready and not shadow_mode else ""
            else:
                review_rows.append(row)
                write_sheet = "" if shadow_mode else review_sheet_name
            report_items.append(
                GenerationReportItem(
                    scored=item,
                    generated=generated,
                    row=row,
                    write_sheet=write_sheet,
                    duplicate_result=generated.duplicate_result,
                    post_slot=post_slot,
                )
            )
        if not all_slots_ready:
            missing_slots = POST_SLOTS[len(ready_rows):]
            LOGGER.error(
                "投稿枠目標未達 run_id=%s required_slots=%s ready_slots=%s missing_slots=%s reviewed_candidates=%s total_candidates=%s",
                run_id,
                POST_SLOTS,
                POST_SLOTS[:len(ready_rows)],
                missing_slots,
                len(generation_results),
                len(selected_products),
            )

        write_generation_reports(
            Path("reports"),
            run_id=run_id,
            executed_at=now,
            generation_mode=GENERATION_MODE,
            output_sheet_name=output_sheet_name,
            review_sheet_name=review_sheet_name,
            fetch_report=fetch_report,
            items=report_items,
            required_post_slots=POST_SLOTS,
            generation_funnel=generation_funnel,
        )
        if shadow_mode:
            LOGGER.info(
                "shadow生成完了 run_id=%s ready_rows=%s review_rows=%s external_writes=0",
                run_id,
                len(ready_rows) if all_slots_ready else 0,
                len(review_rows),
            )
        else:
            sheets_client.append_products(
                output_sheet_name,
                ready_rows if all_slots_ready else [],
            )
            sheets_client.append_products(review_sheet_name, review_rows)
            LOGGER.info(
                "Googleスプレッドシート追記完了 run_id=%s ready_sheet=%s ready_rows=%s review_sheet=%s review_rows=%s",
                run_id,
                output_sheet_name,
                len(ready_rows) if all_slots_ready else 0,
                review_sheet_name,
                len(review_rows),
            )
        return 0 if all_slots_ready else 1
    except Exception:
        LOGGER.exception("処理中にエラーが発生しました run_id=%s", run_id)
        return 1


def deduplicate_products(
    products: list[Product],
    *,
    existing_urls: set[str],
) -> tuple[list[Product], int]:
    kept: list[Product] = []
    seen_urls = set(existing_urls)
    removed = 0
    for product in products:
        normalized_url = normalize_product_url(product.url)
        if not normalized_url or normalized_url in seen_urls:
            removed += 1
            continue
        if any(is_near_duplicate(product, other) for other in kept):
            removed += 1
            continue
        kept.append(product)
        seen_urls.add(normalized_url)
    return kept, removed


def parse_blocked_urls(value: str | None) -> set[str]:
    if not value:
        return set()
    return {
        normalized
        for normalized in (
            normalize_product_url(url.strip())
            for url in re.split(r"[\s,]+", value)
            if url.strip()
        )
        if normalized
    }


def apply_recovery_reuse(
    existing_urls: set[str],
    reuse_urls: set[str],
    *,
    event_name: str,
) -> set[str]:
    """Allow explicit, unposted same-day candidates only in a manual recovery.

    Normal scheduled runs keep the full historical URL guard. The operator
    must first prove locally that these URLs have no posted ledger state.
    """
    if not reuse_urls:
        return set(existing_urls)
    if event_name != "workflow_dispatch":
        raise RuntimeError("ROOM_REUSE_URLS is allowed only for workflow_dispatch recovery.")
    return set(existing_urls) - set(reuse_urls)


def apply_recovery_history_reuse(
    recent_history: list[dict[str, str]],
    reuse_urls: set[str],
) -> list[dict[str, str]]:
    """Remove only explicitly reusable URLs from copy-history duplicate checks."""
    if not reuse_urls:
        return list(recent_history)
    normalized_reuse = {normalize_product_url(url) for url in reuse_urls}
    return [
        record
        for record in recent_history
        if normalize_product_url(record.get("正規化URL") or record.get("商品URL", ""))
        not in normalized_reuse
    ]


def exclude_non_room_candidates(products: list[Product]) -> tuple[list[Product], int]:
    kept = [
        product
        for product in products
        if not is_excluded_room_candidate(product)
    ]
    return kept, len(products) - len(kept)


def is_excluded_room_candidate(product: Product) -> bool:
    text = product.identity_text
    return any(term.lower() in text for term in EXCLUDED_ROOM_CANDIDATE_TERMS)


def is_near_duplicate(left: Product, right: Product) -> bool:
    left_name = normalize_product_name(left.name)
    right_name = normalize_product_name(right.name)
    similarity = SequenceMatcher(None, left_name, right_name).ratio()
    same_shop = bool(left.shop_name and left.shop_name == right.shop_name)
    same_price = left.price > 0 and left.price == right.price
    return similarity >= 0.9 or (similarity >= 0.78 and same_shop and same_price)


def diversify_products(
    candidates: list[ScoredProduct],
    recent_history: list[dict[str, str]],
    *,
    limit: int,
    today: date | None = None,
) -> list[ScoredProduct]:
    # Review-sheet rows record rejected candidates, not public ROOM content.
    # Counting them as recent posts lets a large failed run distort the next
    # day's mix, so only ready/published-compatible rows influence diversity.
    diversity_history = [
        record
        for record in recent_history
        if not record.get("ステータス")
        or record.get("ステータス") in {"ready", "posted"}
    ]
    recent_types = Counter(
        record.get("商品タイプ", "")
        for record in diversity_history
        if record.get("商品タイプ")
    )
    recent_axes = Counter(
        selection_axis_for_type(record.get("商品タイプ", ""))
        for record in diversity_history
        if record.get("商品タイプ")
    )
    seven_day_types: Counter[str] = Counter()
    last_used_ordinal: dict[str, int] = {}
    if today is not None:
        cutoff = today - timedelta(days=6)
        for record in diversity_history:
            product_type = record.get("商品タイプ", "")
            row_date = parse_date(record.get("日付", ""))
            if not product_type or row_date is None:
                continue
            if row_date >= cutoff:
                seven_day_types[product_type] += 1
            last_used_ordinal[product_type] = max(
                last_used_ordinal.get(product_type, 0),
                row_date.toordinal(),
            )
    ranked = sorted(
        candidates,
        key=lambda item: (
            0 if is_supported_room_product(item.product) else 1,
            seven_day_types[classify_product_type(item.product)],
            last_used_ordinal.get(classify_product_type(item.product), 0),
            0
            if classify_product_type(item.product) in REVENUE_SOFT_PREFERRED_TYPES
            else 1,
            recent_types[classify_product_type(item.product)],
            recent_axes[selection_axis(item)],
            -item.total_score,
        ),
    )
    selected: list[ScoredProduct] = []
    selected_types: Counter[str] = Counter()
    selected_axes: Counter[str] = Counter()

    def add_with_limits(
        max_per_type: int,
        max_per_axis: int,
        *,
        respect_weekly_soft_cap: bool,
    ) -> None:
        for item in ranked:
            if len(selected) >= limit:
                return
            if item in selected:
                continue
            product_type = classify_product_type(item.product)
            axis = selection_axis(item)
            if (
                respect_weekly_soft_cap
                and seven_day_types[product_type] >= WEEKLY_PRODUCT_TYPE_SOFT_CAP
            ):
                continue
            if (
                selected_types[product_type] >= max_per_type
                or selected_axes[axis] >= max_per_axis
            ):
                continue
            selected.append(item)
            selected_types[product_type] += 1
            selected_axes[axis] += 1

    # Put one daily-need item, one explicit pain solver, and one discovery
    # item near the top whenever the available products permit it.  Later
    # passes retain recovery capacity without forcing a weak candidate.
    # Prefer types used fewer than four times in the rolling seven-day window.
    # This is intentionally a soft cap: later passes relax it so diversity can
    # never cause a missing daily slot when the candidate pool is narrow.
    add_with_limits(1, 1, respect_weekly_soft_cap=True)
    add_with_limits(1, 2, respect_weekly_soft_cap=True)
    add_with_limits(2, 2, respect_weekly_soft_cap=True)
    add_with_limits(1, 1, respect_weekly_soft_cap=False)
    add_with_limits(1, 2, respect_weekly_soft_cap=False)
    add_with_limits(2, 2, respect_weekly_soft_cap=False)
    for item in ranked:
        if len(selected) >= limit:
            break
        if item not in selected:
            selected.append(item)
    return selected


def is_supported_room_product(product: Product) -> bool:
    product_type = classify_product_type(product)
    return (
        product_type in SUPPORTED_ROOM_PRODUCT_TYPES
        and not room_product_identity_error(product.name, product_type)
    )


def selection_axis_for_type(product_type: str) -> str:
    if product_type in DAILY_NEED_PRODUCT_TYPES:
        return "daily_need"
    if product_type in PAIN_SOLVER_PRODUCT_TYPES:
        return "pain_solver"
    return "discovery"


def selection_axis(item: ScoredProduct) -> str:
    product_type = classify_product_type(item.product)
    if product_type in DAILY_NEED_PRODUCT_TYPES or item.daily_use_score >= 6:
        return "daily_need"
    if product_type in PAIN_SOLVER_PRODUCT_TYPES or item.pain_solution_score >= 6:
        return "pain_solver"
    return "discovery"


def generate_until_ready(
    candidates: list[ScoredProduct],
    *,
    generator: FixedRulePostGenerator,
    context: GenerationContext,
    target_ready: int,
    diagnostics: dict[str, object] | None = None,
):
    """Generate the required quality-safe posts from supported product types.

    A product can fail the text-quality rules after the initial product
    selection has been diversified.  Keep looking through a bounded set of
    candidates for another ready product type without using a same-type backup.
    Unsupported types cannot produce fact-grounded copy, so do not spend the
    generation budget on them.  This protects the actual posted set, not
    merely the input ranking.
    """
    accepted: list[tuple[ScoredProduct, object]] = []
    reviewed: list[tuple[ScoredProduct, object]] = []
    supported_candidates = [
        candidate for candidate in candidates if is_supported_room_product(candidate.product)
    ]
    candidate_window = supported_candidates[:MAX_DIVERSITY_CANDIDATES]
    queues: dict[str, list[ScoredProduct]] = {}
    for item in candidate_window:
        queues.setdefault(classify_product_type(item.product), []).append(item)
    initial_queue_sizes = {
        product_type: len(queue) for product_type, queue in queues.items()
    }

    accepted_types: set[str] = set()
    generated_count = 0
    # Visit one candidate from each product type per round.  A deep run of one
    # type can no longer consume the generation window before other grounded
    # types are evaluated.  There is intentionally no same-type slot fallback.
    while len(accepted) < target_ready:
        progressed = False
        for product_type, queue in queues.items():
            if product_type in accepted_types or not queue:
                continue
            progressed = True
            item = queue.pop(0)
            generated = generator.generate(
                item,
                context=context,
                season="",
            )
            generated_count += 1
            if generated.status != "ready":
                reviewed.append((item, generated))
                continue
            accepted.append((item, generated))
            accepted_types.add(product_type)
            if hasattr(context, "remember"):
                context.remember(generated)
            if len(accepted) >= target_ready:
                break
        if not progressed:
            break

    if diagnostics is not None:
        error_counts: Counter[str] = Counter()
        terminal_counts: Counter[str] = Counter()
        attempts_total = 0
        for _item, generated in [*accepted, *reviewed]:
            attempts_total += int(getattr(generated, "generation_attempts", 0))
            error_counts.update(getattr(generated, "attempt_error_counts", {}))
            terminal_reason = str(getattr(generated, "terminal_reason", ""))
            if terminal_reason:
                terminal_counts[terminal_reason] += 1
        diagnostics.update(
            {
                "input_candidates": len(candidates),
                "supported_candidate_window": len(candidate_window),
                "supported_candidates_total": len(supported_candidates),
                "unsupported_candidates_filtered": len(candidates) - len(supported_candidates),
                "supported_candidates_outside_window": len(supported_candidates) - len(candidate_window),
                "product_type_queue_sizes": initial_queue_sizes,
                "generated_candidates": generated_count,
                "accepted_ready": len(accepted),
                "reviewed_candidates": len(reviewed),
                "generation_attempts": attempts_total,
                "attempt_error_counts": dict(sorted(error_counts.items())),
                "terminal_reason_counts": dict(sorted(terminal_counts.items())),
            }
        )
    return [*accepted, *reviewed]


def normalize_product_name(name: str) -> str:
    normalized = re.sub(r"[\[\]【】()（）★☆◆◇■□●○◎※♪]", " ", name.lower())
    normalized = re.sub(
        r"(送料無料|ポイント\d+倍|楽天\d+位|ランキング\d+位|セール|限定|大人気|人気)",
        " ",
        normalized,
    )
    return re.sub(r"[^0-9a-zぁ-んァ-ヶ一-龠]+", "", normalized)


def get_required_env(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise RuntimeError(f"必須の環境変数が設定されていません: {name}")
    return value


def shadow_mode_enabled(value: str | None = None) -> bool:
    raw = os.getenv("ROOM_SHADOW_MODE", "") if value is None else value
    return raw.strip().lower() in {"1", "true", "yes", "on"}


if __name__ == "__main__":
    sys.exit(main())
