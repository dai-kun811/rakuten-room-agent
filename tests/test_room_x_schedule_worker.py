from __future__ import annotations

import json
import hashlib
import sqlite3
from contextlib import closing
from datetime import date, datetime
from datetime import timedelta
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from room_operation_contract import JST
from room_x_room_evidence import (
    canonical_item_url,
    detail_urls_from_hrefs,
    detail_urls_from_initial_state_scripts,
    href_contains_product,
    prioritized_card_indexes,
)
from room_x_schedule_worker import (
    _helpful_media_path,
    XScheduleError,
    build_promo_copy,
    in_publish_window,
    load_reviewed_helpful_cards,
    main as schedule_main,
    posted_database_evidence,
    prepare_daily_plan,
    release_promotion_from_evidence,
    run_once,
    publication_window_state,
    validate_profit_trial_gate,
)
from room_x_content_planner import plan_x_content, x_weighted_length


def candidate(product_url: str, label: str = "ベビーカーバッグ") -> dict[str, object]:
    return {
        "product_url": product_url,
        "normalized_url": product_url,
        "product_name": label,
        "short_product_label": label,
        "product_type": "stroller_storage",
        "title": f"{label}を選ぶ前に",
        "purchase_checkpoints": "成分 使う部位 対象月齢",
        "quality": {"status": "passed", "score": 95, "errors": []},
        "content_hash": "a" * 64,
    }


def manifest(day: date) -> dict[str, object]:
    return {
        "routine_date_jst": day.isoformat(),
        "slots": {
            "morning": {
                "status": "ready",
                "candidate": candidate("https://item.rakuten.co.jp/shop/item"),
            },
            "noon": {
                "status": "ready",
                "candidate": candidate("https://item.rakuten.co.jp/shop/item-2"),
            },
            "evening": {
                "status": "ready",
                "candidate": candidate("https://item.rakuten.co.jp/shop/item-3"),
            },
        },
    }


class RoomXScheduleWorkerTest(unittest.TestCase):
    def test_restart_trial_posts_only_on_reviewed_monday_thursday_cadence(self) -> None:
        with patch(
            "room_x_schedule_worker.load_publication_policy",
            return_value={
                "restart_trial": {
                    "start_date": "2026-12-14",
                    "end_date": "2026-12-21",
                    "active_weekdays": [0, 3],
                }
            },
        ):
            result = run_once(
                now=datetime(2026, 12, 15, 9, 10, tzinfo=JST),
                apply=False,
            )
        self.assertEqual(result["status"], "not_scheduled")

    def test_restart_trial_holds_saturday_promotion_before_artifact_fetch(self) -> None:
        day = date(2026, 11, 14)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary, patch(
            "room_x_schedule_worker.X_STATE_ROOT", Path(temporary)
        ), patch(
            "local_room_worker.github_token", return_value="token"
        ), patch(
            "local_room_worker.github_headers", return_value={"Authorization": "redacted"}
        ), patch(
            "room_orchestrator_worker.fetch_latest_manifest",
            return_value=({"id": "run-1"}, manifest(day)),
        ) as fetch_manifest:
            result = run_once(
                now=datetime(2026, 11, 14, 7, 10, tzinfo=JST),
                apply=False,
            )

        self.assertEqual(result["status"], "trial_not_started")
        fetch_manifest.assert_not_called()

    def test_profit_trial_gate_accepts_only_bounded_three_dollar_window(self) -> None:
        value = validate_profit_trial_gate(
            datetime(2026, 11, 20, 9, 10, tzinfo=JST),
            start_date_value="2026-11-13",
            end_date_value="2026-12-10",
            monthly_budget_value="3.00",
        )
        self.assertEqual(value["monthly_budget_usd"], "3.00")

    def test_profit_trial_gate_rejects_expired_trial(self) -> None:
        with self.assertRaisesRegex(XScheduleError, "profit review is required"):
            validate_profit_trial_gate(
                datetime(2026, 12, 11, 9, 10, tzinfo=JST),
                start_date_value="2026-11-13",
                end_date_value="2026-12-10",
                monthly_budget_value="3.00",
            )

    def test_profit_trial_gate_rejects_excess_budget_or_duration(self) -> None:
        with self.assertRaisesRegex(XScheduleError, "exceeds USD 3.00"):
            validate_profit_trial_gate(
                datetime(2026, 11, 20, 9, 10, tzinfo=JST),
                start_date_value="2026-11-13",
                end_date_value="2026-12-10",
                monthly_budget_value="3.01",
            )
        with self.assertRaisesRegex(XScheduleError, "28-day maximum"):
            validate_profit_trial_gate(
                datetime(2026, 11, 20, 9, 10, tzinfo=JST),
                start_date_value="2026-11-13",
                end_date_value="2026-12-11",
                monthly_budget_value="3.00",
            )

    def test_reviewed_catalog_contains_full_active_v3_professional_backlog(self) -> None:
        catalog = load_reviewed_helpful_cards()
        self.assertEqual(catalog["quality_policy_version"], "x-demand-proof-v3-20261204")
        self.assertEqual(len(catalog["cards"]), 4)
        self.assertEqual(
            {card["card_id"] for card in catalog["cards"]},
            {
                "compare-01-portable-toilet-seat",
                "compare-02-kids-camera",
                "compare-03-name-labels",
                "proof-02-rainy-nursery",
            },
        )
        for card in catalog["cards"]:
            self.assertTrue(card["quality_approval"]["professional_designer_reviewed"])
            self.assertEqual(card["quality_approval"]["visual_mode"], "premium_editorial_gouache_papa")
            self.assertLessEqual(len(card["hashtags"]), 1)
            self.assertEqual(card["hashtag_strategy_version"], "x-demand-proof-v3-20261204")
            self.assertIn(
                card["hashtag_decision"],
                {"specific_search_tag", "no_exact_tag_control"},
            )
            self.assertIsNone(card["question"])
            self.assertTrue(Path(card["visual_path"]).is_file())
        self.assertNotIn(
            "proof-01-nursery-print",
            {card["card_id"] for card in catalog["cards"]},
        )
        snapshot = {
            "version": 1,
            "plan_date": "2026-12-04",
            "recent_promoted_product_ids": [],
            "recent_helpful_content_hashes": [],
            "helpful_cards": catalog["cards"],
        }
        plan = plan_x_content(snapshot)
        self.assertLessEqual(x_weighted_length(plan["copy"]), 280)
        snapshot["recent_helpful_content_hashes"] = [plan["helpful_content_hash"]]
        next_plan = plan_x_content(snapshot)
        self.assertNotEqual(next_plan["helpful_content_hash"], plan["helpful_content_hash"])

    def test_catalog_hashtag_must_match_the_reviewed_strategy(self) -> None:
        catalog = json.loads(
            Path("config/room-x-helpful-cards.json").read_text(encoding="utf-8")
        )
        catalog["cards"][0]["hashtags"] = ["#育児"]
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            catalog_path = Path(temporary) / "cards.json"
            catalog_path.write_text(
                json.dumps(catalog, ensure_ascii=False), encoding="utf-8"
            )
            with self.assertRaisesRegex(XScheduleError, "diverge from strategy"):
                load_reviewed_helpful_cards(catalog_path=catalog_path)

    def test_helpful_media_must_match_the_approved_sha256(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            visual = Path(temporary) / "visual.png"
            visual.write_bytes(b"approved visual")
            digest = hashlib.sha256(visual.read_bytes()).hexdigest()
            plan = {"card": {"card_id": "card-1", "visual_sha256": digest}}
            payload = {
                "cards": [
                    {
                        "card_id": "card-1",
                        "visual_path": str(visual.resolve()),
                        "quality_approval": {"visual_sha256": digest},
                    }
                ]
            }
            self.assertEqual(_helpful_media_path(plan, payload), visual.resolve())
            visual.write_bytes(b"changed after approval")
            with self.assertRaisesRegex(XScheduleError, "hash does not match"):
                _helpful_media_path(plan, payload)

    def test_promotion_plan_preselects_morning_before_room_publication(self) -> None:
        day = date(2026, 11, 14)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            plan = prepare_daily_plan(
                now=datetime(2026, 11, 14, 7, 10, tzinfo=JST),
                manifest=manifest(day),
                cards_payload=None,
                state_root=Path(temporary),
            )
        self.assertEqual(plan["binding"]["slot"], "morning")
        self.assertTrue(plan["prepared_before_room_publication"])
        self.assertIn("#PR", plan["binding"]["promo_copy"])

    def test_promo_copy_uses_candidate_label_and_checkpoints(self) -> None:
        copy = build_promo_copy(candidate("https://item.rakuten.co.jp/shop/item"))
        self.assertIn("ベビーカーバッグ", copy)
        self.assertIn("成分・使う部位・対象月齢", copy)
        self.assertTrue(copy.endswith("#PR"))

    def test_promo_copy_accepts_production_checkpoint_list(self) -> None:
        value = candidate("https://item.rakuten.co.jp/shop/item", label="手押し車")
        value["purchase_checkpoints"] = ["対象年齢", "本体サイズ", "重さ"]
        copy = build_promo_copy(value)
        self.assertIn("対象年齢・本体サイズ・重さ", copy)
        self.assertNotIn("[", copy)
        self.assertNotIn("'", copy)
        self.assertTrue(copy.endswith("#PR"))

    def test_promotion_window_is_only_first_fifteen_minutes_after_room_slot(self) -> None:
        day = date(2026, 11, 14)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            plan = prepare_daily_plan(
                now=datetime(2026, 11, 14, 7, 10, tzinfo=JST),
                manifest=manifest(day),
                cards_payload=None,
                state_root=Path(temporary),
            )
        self.assertTrue(in_publish_window(datetime(2026, 11, 14, 8, 5, tzinfo=JST), plan))
        self.assertFalse(in_publish_window(datetime(2026, 11, 14, 8, 20, tzinfo=JST), plan))

    def test_thursday_uses_the_fifth_helpful_window(self) -> None:
        catalog = load_reviewed_helpful_cards()
        day = date(2026, 12, 10)
        plan = plan_x_content(
            {
                "version": 1,
                "plan_date": day.isoformat(),
                "recent_promoted_product_ids": [],
                "recent_helpful_content_hashes": [],
                "helpful_cards": catalog["cards"],
            }
        )
        self.assertEqual(plan["content_kind"], "helpful")
        self.assertTrue(in_publish_window(datetime(2026, 12, 10, 20, 10, tzinfo=JST), plan))
        self.assertFalse(in_publish_window(datetime(2026, 12, 10, 20, 25, tzinfo=JST), plan))

    def test_missed_helpful_window_is_explicit_and_not_planned(self) -> None:
        catalog = load_reviewed_helpful_cards()
        day = date(2026, 12, 7)
        plan = plan_x_content(
            {
                "version": 1,
                "plan_date": day.isoformat(),
                "recent_promoted_product_ids": [],
                "recent_helpful_content_hashes": [],
                "helpful_cards": catalog["cards"],
            }
        )
        state = publication_window_state(
            datetime(2026, 12, 7, 14, 29, tzinfo=JST), plan
        )
        self.assertEqual(state["state"], "missed")
        self.assertEqual(state["end"], "2026-12-07T09:25:00+09:00")

    def test_scheduler_returns_failure_exit_code_for_missed_window(self) -> None:
        with patch(
            "room_x_schedule_worker.run_once",
            return_value={"status": "window_missed", "plan_id": "plan-1"},
        ), patch.object(sys, "argv", ["room_x_schedule_worker.py"]):
            self.assertEqual(schedule_main(), 2)

    def test_helpful_plan_cannot_be_created_after_its_window(self) -> None:
        catalog = load_reviewed_helpful_cards()
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            with self.assertRaisesRegex(XScheduleError, "after its publication window"):
                prepare_daily_plan(
                    now=datetime(2026, 12, 7, 14, 29, tzinfo=JST),
                    manifest=None,
                    cards_payload=catalog,
                    state_root=Path(temporary),
                )

    def test_december_seventh_plan_uses_the_reviewed_name_label_tag(self) -> None:
        catalog = load_reviewed_helpful_cards()
        day = date(2026, 12, 7)
        plan = plan_x_content(
            {
                "version": 1,
                "plan_date": day.isoformat(),
                "recent_promoted_product_ids": [],
                "recent_helpful_content_hashes": [],
                "helpful_cards": catalog["cards"],
            }
        )
        self.assertEqual(plan["card"]["card_id"], "compare-03-name-labels")
        self.assertEqual(plan["card"]["hashtags"], ("#入園準備",))
        self.assertEqual(plan["card"]["hashtag_decision"], "specific_search_tag")
        self.assertTrue(plan["copy"].endswith("#入園準備"))

    def test_promotion_plan_cannot_be_created_after_selected_room_slot(self) -> None:
        day = date(2026, 11, 14)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            with self.assertRaisesRegex(XScheduleError, "before its ROOM slot"):
                prepare_daily_plan(
                    now=datetime(2026, 11, 14, 8, 1, tzinfo=JST),
                    manifest=manifest(day),
                    cards_payload=None,
                    state_root=Path(temporary),
                )

    def test_posted_database_evidence_requires_matching_posted_attempt(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            database = Path(temporary) / "operations.db"
            with closing(sqlite3.connect(database)) as connection:
                connection.executescript(
                    """
                    CREATE TABLE slots(routine_date TEXT, slot TEXT, status TEXT, normalized_url TEXT);
                    CREATE TABLE post_attempts(attempt_id TEXT, routine_date TEXT, slot TEXT, status TEXT, created_at TEXT);
                    INSERT INTO slots VALUES('2026-11-14','morning','posted','https://item.rakuten.co.jp/shop/item');
                    INSERT INTO post_attempts VALUES('attempt-1','2026-11-14','morning','posted','2026-11-14T08:00:00+09:00');
                    """
                )
                connection.commit()
            evidence = posted_database_evidence(
                database,
                day="2026-11-14",
                slot="morning",
                product_url="https://item.rakuten.co.jp/shop/item",
            )
        self.assertEqual(evidence["posted_evidence_id"], "attempt-1")

    def test_release_requires_exact_authenticated_room_detail_product(self) -> None:
        day = date(2026, 11, 14)
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            plan = prepare_daily_plan(
                now=datetime(2026, 11, 14, 7, 10, tzinfo=JST),
                manifest=manifest(day),
                cards_payload=None,
                state_root=root,
            )
            database = root / "operations.db"
            with closing(sqlite3.connect(database)) as connection:
                connection.executescript(
                    """
                    CREATE TABLE slots(routine_date TEXT, slot TEXT, status TEXT, normalized_url TEXT);
                    CREATE TABLE post_attempts(attempt_id TEXT, routine_date TEXT, slot TEXT, status TEXT, created_at TEXT);
                    INSERT INTO slots VALUES('2026-11-14','morning','posted','https://item.rakuten.co.jp/shop/item');
                    INSERT INTO post_attempts VALUES('attempt-1','2026-11-14','morning','posted','2026-11-14T08:00:00+09:00');
                    """
                )
                connection.commit()
            with self.assertRaisesRegex(XScheduleError, "ROOM detail evidence"):
                release_promotion_from_evidence(
                    plan,
                    database_path=database,
                    room_detail_lookup=lambda _: {
                        "room_detail_url": "https://room.rakuten.co.jp/tora_papa/1700000000000000",
                        "product_url": "https://item.rakuten.co.jp/shop/other",
                    },
                    state_root=root,
                )

    def test_room_href_helpers_accept_only_owned_detail_and_exact_item(self) -> None:
        details = detail_urls_from_hrefs(
            [
                "/tora_papa/items",
                "/tora_papa/1700000000000000",
                "https://room.rakuten.co.jp/other/1700000000000001",
            ]
        )
        self.assertEqual(details, ["https://room.rakuten.co.jp/tora_papa/1700000000000000"])
        self.assertTrue(
            href_contains_product(
                "https://example.com/click?pc=https%3A%2F%2Fitem.rakuten.co.jp%2FShop%2FItem%2F",
                "https://item.rakuten.co.jp/shop/item",
            )
        )
        self.assertEqual(
            canonical_item_url("https://item.rakuten.co.jp/Shop/Item/?scid=x"),
            "https://item.rakuten.co.jp/shop/item",
        )

    def test_current_room_cards_prioritize_matching_product_image(self) -> None:
        sources = [
            "https://shop.r10s.jp/other/cabinet/unrelated.jpg",
            "https://shop.r10s.jp/edute/cabinet/labelwood/lbw-train_1.jpg",
            "https://shop.r10s.jp/edute/cabinet/other-item.jpg",
        ]
        indexes = prioritized_card_indexes(
            "https://item.rakuten.co.jp/edute/lbw-train",
            sources,
            max_details=3,
        )
        self.assertEqual(indexes, [1, 2, 0])

    def test_authenticated_initial_state_supplies_owned_exact_detail(self) -> None:
        payload = {
            "loginStatus": {"is_login": True, "csrf_token": "not-read-by-test"},
            "userData": {
                "username": "tora_papa",
                "recent_collects": [
                    {
                        "id": "1700401044971333",
                        "item": {"url": "https://item.rakuten.co.jp/edute/lbw-train/"},
                    }
                ],
            },
        }
        script = (
            "window.__INITIAL_STATE__ = "
            + json.dumps(payload, ensure_ascii=False)
            + ';\nwindow.__REWIRED_SCHEMAS__ = ["pc"];'
        )
        details = detail_urls_from_initial_state_scripts(
            [script], "https://item.rakuten.co.jp/edute/lbw-train"
        )
        self.assertEqual(
            details,
            ["https://room.rakuten.co.jp/tora_papa/1700401044971333"],
        )

    def test_initial_state_rejects_wrong_owner(self) -> None:
        payload = {
            "loginStatus": {"is_login": True},
            "userData": {
                "username": "other",
                "recent_collects": [
                    {
                        "id": "1700401044971333",
                        "item": {"url": "https://item.rakuten.co.jp/edute/lbw-train/"},
                    }
                ],
            },
        }
        script = (
            "window.__INITIAL_STATE__ = "
            + json.dumps(payload)
            + ';\nwindow.__REWIRED_SCHEMAS__ = ["pc"];'
        )
        self.assertEqual(
            detail_urls_from_initial_state_scripts(
                [script], "https://item.rakuten.co.jp/edute/lbw-train"
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
