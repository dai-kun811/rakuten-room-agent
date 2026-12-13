from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from room_growth_metrics import (
    GrowthMetricsError,
    UNMEASURED,
    build_monthly_review,
    build_trial_profit_review,
    build_weekly_review,
    buyer_need_cluster,
    evaluate_experiment,
    import_affiliate_snapshot,
    import_observation,
    import_x_cost_snapshot,
    record_x_publication,
    register_experiment,
    sync_room_publications,
    sync_x_publications,
)
from room_operation_contract import JST


class RoomGrowthMetricsTest(unittest.TestCase):
    def _room_manifest(self, day: date, product: str = "item") -> dict:
        return {
            "schema_version": 2,
            "routine_date_jst": day.isoformat(),
            "slots": {
                "morning": {
                    "status": "ready",
                    "candidate": {
                        "normalized_url": f"https://item.rakuten.co.jp/shop/{product}",
                        "product_name": "ベビーカーバッグ",
                        "product_type": "stroller_storage",
                        "title": "ベビーカーバッグ",
                        "content_hash": "a" * 64,
                    },
                }
            },
        }

    def _sync_room(self, root: Path, day: date, product: str = "item") -> str:
        manifest = root / f"manifest-{day}.json"
        ledger = root / f"ledger-{day}.jsonl"
        manifest.write_text(json.dumps(self._room_manifest(day, product)), encoding="utf-8")
        ledger.write_text(
            json.dumps(
                {
                    "post_slot": f"{day.isoformat()}:morning",
                    "status": "posted",
                    "normalized_url": f"https://item.rakuten.co.jp/shop/{product}",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        result = sync_room_publications(manifest, ledger, store_root=root / "store")
        return result["content_ids"][0]

    def _record_x(self, root: Path, day: date, suffix: str) -> str:
        document = {
            "plan_id": f"plan-{suffix}",
            "plan_date": day.isoformat(),
            "content_kind": "helpful",
            "pattern_id": "micro_hack_v1",
            "card": {"card_id": f"card-{suffix}"},
        }
        receipt = {
            "post_id": suffix,
            "post_url": f"https://x.com/i/web/status/{suffix}",
            "posted_at": datetime.combine(day, datetime.min.time(), tzinfo=JST).isoformat(),
        }
        return record_x_publication(document, receipt, store_root=root / "store")["content_id"]

    def test_room_and_x_content_use_immutable_common_ids(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            room_id = self._sync_room(root, date(2026, 11, 30))
            x_id = self._record_x(root, date(2026, 11, 30), "1")
            self.assertTrue(room_id.startswith("room-"))
            self.assertTrue(x_id.startswith("x-"))
            second = self._sync_room(root, date(2026, 11, 30))
            self.assertEqual(second, room_id)

    def test_existing_x_receipts_can_be_backfilled(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            state = root / "x-publisher"
            (state / "plans").mkdir(parents=True)
            (state / "receipts").mkdir(parents=True)
            document = {
                "plan_id": "plan-backfill",
                "plan_date": "2026-11-30",
                "content_kind": "helpful",
                "pattern_id": "micro_hack_v1",
                "card": {"card_id": "card-backfill"},
            }
            receipt = {
                "document_id": "plan-backfill",
                "post_id": "77",
                "post_url": "https://x.com/i/web/status/77",
                "posted_at": "2026-11-30T09:00:00+09:00",
            }
            (state / "plans" / "2026-11-30.json").write_text(
                json.dumps(document), encoding="utf-8"
            )
            (state / "receipts" / "receipt.json").write_text(
                json.dumps(receipt), encoding="utf-8"
            )

            result = sync_x_publications(state, store_root=root / "store")

            self.assertEqual(result["created"], 1)
            self.assertEqual(result["unmatched_receipts"], [])

    def test_room_manifest_can_be_loaded_from_operations_database(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            day = date(2026, 12, 2)
            database = root / "operations.db"
            with closing(sqlite3.connect(database)) as connection:
                connection.executescript(
                    """
                    CREATE TABLE manifests (
                        routine_date TEXT, revision INTEGER, payload_json TEXT
                    );
                    CREATE TABLE post_attempts (
                        routine_date TEXT, slot TEXT, status TEXT,
                        created_at TEXT, updated_at TEXT
                    );
                    """
                )
                connection.execute(
                    "INSERT INTO manifests VALUES (?, ?, ?)",
                    (day.isoformat(), 1, json.dumps(self._room_manifest(day))),
                )
                connection.execute(
                    "INSERT INTO post_attempts VALUES (?, ?, ?, ?, ?)",
                    (
                        day.isoformat(),
                        "morning",
                        "posted",
                        "2026-12-02T08:01:00+09:00",
                        "2026-12-02T08:01:00+09:00",
                    ),
                )
                connection.commit()
            ledger = root / "ledger.jsonl"
            ledger.write_text(
                json.dumps(
                    {
                        "post_slot": "2026-12-02:morning",
                        "status": "posted",
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            result = sync_room_publications(
                None,
                ledger,
                database_path=database,
                store_root=root / "store",
            )

            self.assertEqual(result["created"], 1)
            stored = json.loads(
                next((root / "store" / "contents").glob("*.json")).read_text()
            )
            self.assertEqual(stored["published_at_source"], "operations_db_posted_attempt")

    def test_observations_require_due_window_and_preserve_unmeasured(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            content_id = self._record_x(root, date(2026, 11, 30), "2")
            payload = {
                "version": 1,
                "content_id": content_id,
                "source": "x_public",
                "window_hours": 24,
                "observed_at": "2026-12-01T00:00:00+09:00",
                "metrics": {"impressions": 39, "link_clicks": UNMEASURED},
            }
            result = import_observation(payload, store_root=root / "store")
            self.assertEqual(result["status"], "created")
            payload["window_hours"] = 72
            with self.assertRaisesRegex(GrowthMetricsError, "before"):
                import_observation(payload, store_root=root / "store")

    def test_affiliate_orders_are_associated_without_causal_claim(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            content_id = self._sync_room(root, date(2026, 11, 7))
            self._sync_room(root, date(2026, 11, 8))
            result = import_affiliate_snapshot(
                {
                    "version": 1,
                    "mode": "period_delta",
                    "period_start": "2026-11-07",
                    "period_end": "2026-11-07",
                    "metrics": {
                        "clicks": 2,
                        "orders": 1,
                        "sales_yen": 2980,
                        "provisional_commission_yen": 298,
                        "confirmed_commission_yen": UNMEASURED,
                    },
                    "orders": [
                        {
                            "occurred_at": "2026-11-07T18:25:00+09:00",
                            "product_url": "https://item.rakuten.co.jp/shop/item",
                            "sales_yen": 2980,
                            "commission_yen": 298,
                            "status": "provisional",
                        }
                    ],
                },
                store_root=root / "store",
            )
            self.assertEqual(result["orders"], 1)
            stored = json.loads(next((root / "store" / "affiliate").glob("*.json")).read_text())
            self.assertEqual(stored["orders"][0]["matching_room_content_ids"], [content_id])
            self.assertFalse(stored["causal_attribution"])

            with self.assertRaisesRegex(GrowthMetricsError, "overlaps"):
                import_affiliate_snapshot(
                    {
                        "version": 1,
                        "mode": "period_delta",
                        "period_start": "2026-11-07",
                        "period_end": "2026-11-08",
                        "metrics": {},
                        "orders": [],
                    },
                    store_root=root / "store",
                )

    def test_buyer_need_cluster_corrects_historical_hipseat_misclassification(self) -> None:
        self.assertEqual(
            buyer_need_cluster(
                {
                    "product_name": "ヒップシート 収納ポケット 耐荷重20kg",
                    "product_type": "wipes",
                }
            ),
            "outing_support",
        )
        self.assertEqual(
            buyer_need_cluster(
                {
                    "product_name": "厚手 おしりふき 80枚",
                    "product_type": "wipes",
                }
            ),
            "daily_stock",
        )

    def test_experiment_changes_one_factor_and_never_auto_standardizes(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            assignments = {}
            for index, day in enumerate(
                (date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 9), date(2026, 11, 10))
            ):
                content_id = self._record_x(root, day, str(index + 10))
                assignments[content_id] = "control" if index % 2 == 0 else "variant"
                import_observation(
                    {
                        "version": 1,
                        "content_id": content_id,
                        "source": "x_public",
                        "window_hours": 24,
                        "observed_at": datetime.combine(
                            day + timedelta(days=1), datetime.min.time(), tzinfo=JST
                        ).isoformat(),
                        "metrics": {
                            "impressions": 100,
                            "engagements": 5 if index % 2 == 0 else 10,
                        },
                    },
                    store_root=root / "store",
                )
            register_experiment(
                {
                    "version": 1,
                    "experiment_id": "hook-test-01",
                    "factor": "hook",
                    "changed_factors": ["hook"],
                    "control_value": "question",
                    "variant_value": "specific-scene",
                    "success_metric": "engagement_rate",
                    "window_hours": 24,
                    "min_observations_per_arm": 2,
                    "assignments": assignments,
                },
                store_root=root / "store",
            )
            result = evaluate_experiment("hook-test-01", store_root=root / "store")
            self.assertEqual(result["status"], "replicated_lift_candidate")
            self.assertFalse(result["automatic_standardization"])
            with self.assertRaisesRegex(GrowthMetricsError, "exactly one"):
                register_experiment(
                    {
                        "version": 1,
                        "experiment_id": "bad-test",
                        "factor": "hook",
                        "changed_factors": ["hook", "visual"],
                    },
                    store_root=root / "store",
                )

    def test_weekly_and_monthly_reviews_do_not_invent_winners(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            self._sync_room(root, date(2026, 11, 30))
            weekly = build_weekly_review(
                date(2026, 11, 30),
                now=datetime(2026, 12, 2, 12, 0, tzinfo=JST),
                store_root=root / "store",
            )
            self.assertEqual(weekly["causal_winners"], [])
            self.assertIn("rakuten_official", weekly)
            self.assertEqual(
                weekly["rakuten_official"]["totals"]["clicks"],
                UNMEASURED,
            )
            monthly = build_monthly_review("2026-11", store_root=root / "store")
            self.assertEqual(monthly["strategy_state"], "insufficient_confirmed_periods")
            self.assertIn("associated_order_need_clusters", monthly)
            self.assertFalse(monthly["automatic_strategy_change"])

    def test_trial_profit_review_separates_evidence_and_never_auto_restarts(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            store = Path(temporary) / "store"
            periods = (
                ("2026-11-13", "2026-11-19", 1200, 300),
                ("2026-11-20", "2026-11-26", 1200, 300),
            )
            for start, end, commission, cost in periods:
                import_affiliate_snapshot(
                    {
                        "version": 1,
                        "mode": "period_delta",
                        "period_start": start,
                        "period_end": end,
                        "metrics": {
                            "clicks": 0,
                            "orders": 0,
                            "sales_yen": 0,
                            "provisional_commission_yen": 0,
                            "confirmed_commission_yen": commission,
                        },
                        "orders": [],
                    },
                    store_root=store,
                )
                import_x_cost_snapshot(
                    {
                        "version": 1,
                        "mode": "period_delta",
                        "period_start": start,
                        "period_end": end,
                        "metrics": {"api_cost_yen": cost, "api_cost_usd_cents": 100},
                    },
                    store_root=store,
                )
            result = build_trial_profit_review(
                date(2026, 11, 13), date(2026, 11, 26), store_root=store
            )
            self.assertEqual(result["rakuten_official"]["totals"]["confirmed_commission_yen"], 2400)
            self.assertEqual(result["x_api_cost"]["totals"]["api_cost_yen"], 600)
            self.assertEqual(result["profit"]["net_profit_yen"], 1800)
            self.assertEqual(result["profit"]["threshold_state"], "passed")
            self.assertEqual(result["decision"], "owner_review_eligible")
            self.assertFalse(result["automatic_restart"])
            self.assertEqual(result["attribution"], "rakuten_associated_not_x_causal")

    def test_trial_profit_review_keeps_unknown_values_unmeasured(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            result = build_trial_profit_review(
                date(2026, 11, 13),
                date(2026, 12, 10),
                store_root=Path(temporary),
            )
            self.assertEqual(result["profit"]["net_profit_yen"], UNMEASURED)
            self.assertEqual(result["profit"]["threshold_state"], UNMEASURED)
            self.assertEqual(result["decision"], "keep_stopped")


if __name__ == "__main__":
    unittest.main()
