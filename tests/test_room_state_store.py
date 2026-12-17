from __future__ import annotations

import json
import hashlib
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from room_operation_contract import (
    IncidentStatus,
    POST_SLOTS,
    ReasonCode,
    SlotStatus,
    TransitionError,
    RetryBudget,
)
from room_state_store import (
    DEFAULT_RETRY_BUDGET,
    RetryBudgetExhausted,
    RoomStateStore,
    StateConflictError,
)


NOW = datetime(2026, 10, 6, 7, 0, tzinfo=timezone.utc)


class RoomStateStoreTests(unittest.TestCase):
    def test_manifest_revision_and_posted_history_include_recovery_fences(self) -> None:
        self.store.reserve_recovery_control(
            recovery_id="production-20261009", routine_date="2026-10-09",
            old_run_id="37579267266", expected_head_sha="a" * 40,
            revision=300, owner_id="phase8", now=NOW,
        )
        self.assertEqual(self.store.next_manifest_revision(), 301)
        self.store.create_slot(
            "2026-10-08", "morning", status=SlotStatus.POSTED,
            normalized_url="https://item.rakuten.co.jp/shop/already-posted", now=NOW,
        )
        self.assertEqual(
            self.store.posted_history_urls(),
            ("https://item.rakuten.co.jp/shop/already-posted",),
        )
        self.assertEqual(
            self.store.get_recovery_control("production-20261009")["revision"], 300
        )
        self.store.reserve_recovery_control(
            recovery_id="production-20261009-quality1", routine_date="2026-10-09",
            old_run_id="37579267266", expected_head_sha="b" * 40,
            revision=301, owner_id="phase8-quality", now=NOW,
        )
        self.assertEqual(
            self.store.latest_recovery_control("2026-10-09")["revision"], 301
        )
        with self.assertRaises(RetryBudgetExhausted):
            self.store.reserve_recovery_control(
                recovery_id="production-20261009-quality2", routine_date="2026-10-09",
                old_run_id="37579267266", expected_head_sha="c" * 40,
                revision=302, owner_id="phase8-quality2", now=NOW,
            )

    def test_explicit_three_run_budget_allows_only_one_additional_recovery(self) -> None:
        budget = RetryBudget(actions_recovery_runs=3)
        for index in range(3):
            self.store.reserve_recovery_control(
                recovery_id=f"production-20261006-fix{index}",
                routine_date="2026-10-06",
                old_run_id="37579267266",
                expected_head_sha=chr(ord("a") + index) * 40,
                revision=300 + index,
                owner_id=f"phase8-{index}",
                budget=budget,
                now=NOW,
            )
        with self.assertRaises(RetryBudgetExhausted):
            self.store.reserve_recovery_control(
                recovery_id="production-20261006-fix3",
                routine_date="2026-10-06",
                old_run_id="37579267266",
                expected_head_sha="d" * 40,
                revision=303,
                owner_id="phase8-3",
                budget=budget,
                now=NOW,
            )

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.path = Path(self.temp_dir.name) / "operations.db"
        self.store = RoomStateStore(self.path)
        self.store.initialize()

    def test_database_uses_wal_full_sync_and_passes_quick_check(self) -> None:
        with closing(self.store.connect()) as connection:
            journal = connection.execute("PRAGMA journal_mode").fetchone()[0]
            synchronous = connection.execute("PRAGMA synchronous").fetchone()[0]
        self.assertEqual(str(journal).lower(), "wal")
        self.assertEqual(synchronous, 2)
        self.store.quick_check()

    def test_recovery_control_consumes_budget_once_and_checks_fence(self) -> None:
        self.store.reserve_recovery_control(
            recovery_id="recovery-20261007-01",
            routine_date="2026-10-07",
            old_run_id="37579267266",
            expected_head_sha="a" * 40,
            revision=297,
            owner_id="owner-a",
            now=NOW,
        )
        with self.assertRaises(StateConflictError):
            self.store.reserve_recovery_control(
                recovery_id="recovery-20261007-01",
                routine_date="2026-10-07",
                old_run_id="37579267266",
                expected_head_sha="a" * 40,
                revision=297,
                owner_id="owner-b",
                now=NOW,
            )
        self.store.complete_recovery_control("recovery-20261007-01", owner_id="owner-a", replacement_run_id="37625981589", now=NOW)
        control = self.store.assert_recovery_control(
            "recovery-20261007-01", expected_head_sha="a" * 40, revision=297
        )
        self.assertEqual(control["status"], "ready")
        self.assertEqual(control["replacement_run_id"], "37625981589")

    def test_preflight_recovery_can_rebind_head_without_new_budget(self) -> None:
        self.store.reserve_recovery_control(
            recovery_id="recovery-20261007-02", routine_date="2026-10-07",
            old_run_id="37579267266", expected_head_sha="a" * 40,
            revision=298, owner_id="owner-a", now=NOW,
        )
        self.store.rebind_preflight_recovery_control(
            "recovery-20261007-02", owner_id="owner-a", expected_head_sha="b" * 40, now=NOW
        )
        value = self.store.assert_recovery_control(
            "recovery-20261007-02", expected_head_sha="b" * 40, revision=298
        )
        self.assertEqual(value["budget_consumed"], 1)

    def test_pre_submit_budget_reclaim_requires_no_submit_started(self) -> None:
        incident = self.store.create_incident("2026-10-06", reason=ReasonCode.FAILED_PRE_SUBMIT, slot="morning", component="test", last_safe_state=SlotStatus.FAILED_PRE_SUBMIT.value, next_action="retry", now=NOW)
        self.store.transition_incident(incident, expected_status=IncidentStatus.OPEN, target_status=IncidentStatus.AUTO_RECOVERING, next_action="retry", now=NOW)
        self.store.consume_retry_budget(incident, budget_key="pre_submit_retries", now=NOW)
        self.store.reclaim_pre_submit_budget(incident, now=NOW)
        row = self.store.get_incident(incident)
        self.assertEqual(json.loads(row["attempts_json"]), {"pre_submit_retries": 0})

    def test_slot_transition_uses_compare_and_swap(self) -> None:
        original = self.store.create_slot("2026-10-06", "morning", now=NOW)
        ready = self.store.transition_slot(
            "2026-10-06",
            "morning",
            expected_status=SlotStatus.PENDING,
            expected_version=original.version,
            target_status=SlotStatus.READY,
            now=NOW,
        )
        self.assertEqual(ready.status, SlotStatus.READY)
        self.assertEqual(ready.version, 1)
        with self.assertRaises(StateConflictError):
            self.store.transition_slot(
                "2026-10-06",
                "morning",
                expected_status=SlotStatus.PENDING,
                expected_version=original.version,
                target_status=SlotStatus.BLOCKED,
                now=NOW,
            )

    def test_posted_slot_is_terminal(self) -> None:
        self.store.create_slot(
            "2026-10-06",
            "morning",
            status=SlotStatus.POSTED,
            normalized_url="https://item.rakuten.co.jp/shop/item-1",
            now=NOW,
        )
        record = self.store.get_slot("2026-10-06", "morning")
        assert record is not None
        with self.assertRaises(TransitionError):
            self.store.transition_slot(
                "2026-10-06",
                "morning",
                expected_status=record.status,
                expected_version=record.version,
                target_status=SlotStatus.READY,
                now=NOW,
            )

    def test_posted_product_url_is_unique_across_days(self) -> None:
        self.store.create_slot(
            "2026-10-06",
            "morning",
            status=SlotStatus.POSTED,
            normalized_url="https://item.rakuten.co.jp/shop/item-1",
            now=NOW,
        )
        with self.assertRaises(StateConflictError):
            self.store.create_slot(
                "2026-10-07",
                "noon",
                status=SlotStatus.POSTED,
                normalized_url="https://item.rakuten.co.jp/shop/item-1?x=1",
                now=NOW,
            )

    def test_uncertain_cannot_be_cleared_without_manual_resolution(self) -> None:
        record = self.store.create_slot(
            "2026-10-06", "morning", status=SlotStatus.UNCERTAIN, now=NOW
        )
        with self.assertRaises(TransitionError):
            self.store.transition_slot(
                "2026-10-06",
                "morning",
                expected_status=SlotStatus.UNCERTAIN,
                expected_version=record.version,
                target_status=SlotStatus.FAILED_PRE_SUBMIT,
                now=NOW,
            )
        cleared = self.store.transition_slot(
            "2026-10-06",
            "morning",
            expected_status=SlotStatus.UNCERTAIN,
            expected_version=record.version,
            target_status=SlotStatus.FAILED_PRE_SUBMIT,
            manual_resolution=True,
            now=NOW,
        )
        self.assertEqual(cleared.status, SlotStatus.FAILED_PRE_SUBMIT)

    def test_human_confirmed_uncertain_resolves_posted_without_repost(self) -> None:
        self.store.create_slot(
            "2026-10-07", "morning", status=SlotStatus.READY,
            normalized_url="https://item.rakuten.co.jp/example/item",
            content_hash="a" * 64, manifest_revision=297,
        )
        claimed = self.store.claim_post_attempt("2026-10-07", "morning", expected_version=0)
        self.store.advance_post_attempt(
            claimed.attempt_id, expected_slot_status=SlotStatus.CLAIMED,
            target_slot_status=SlotStatus.SUBMITTING,
            expected_attempt_status=SlotStatus.CLAIMED.value,
            target_attempt_status=SlotStatus.SUBMITTING.value, submit_started=True,
        )
        self.store.advance_post_attempt(
            claimed.attempt_id, expected_slot_status=SlotStatus.SUBMITTING,
            target_slot_status=SlotStatus.UNCERTAIN,
            expected_attempt_status=SlotStatus.SUBMITTING.value,
            target_attempt_status=SlotStatus.UNCERTAIN.value, submit_started=True,
        )
        incident = self.store.create_incident(
            "2026-10-07", reason=ReasonCode.POST_RESULT_UNCERTAIN,
            slot="morning", component="test", last_safe_state="uncertain",
            next_action="wait for human", manifest_revision=297,
        )
        self.store.transition_incident(
            incident, expected_status=IncidentStatus.OPEN,
            target_status=IncidentStatus.NEEDS_HUMAN, next_action="wait for human",
        )
        posted = self.store.resolve_uncertain_as_posted(
            "2026-10-07", "morning", evidence_source="authenticated_room",
            evidence_note="operator confirmed matching morning item; no repost",
        )
        self.assertEqual(posted.status, SlotStatus.POSTED)
        self.assertEqual(self.store.get_post_attempt(claimed.attempt_id)["status"], "posted")
        self.assertEqual(self.store.get_incident(incident)["status"], IncidentStatus.RESOLVED.value)

    def test_authenticated_absence_allows_only_one_audited_retry(self) -> None:
        self.store.create_slot(
            "2026-10-08", "morning", status=SlotStatus.READY, manifest_revision=299,
            normalized_url="https://item.rakuten.co.jp/shop/item",
            content_hash="c" * 64, product_type="test", now=NOW,
        )
        first = self.store.claim_post_attempt("2026-10-08", "morning", expected_version=0, now=NOW)
        self.store.advance_post_attempt(
            first.attempt_id, expected_slot_status=SlotStatus.CLAIMED,
            target_slot_status=SlotStatus.SUBMITTING,
            expected_attempt_status=SlotStatus.CLAIMED.value,
            target_attempt_status=SlotStatus.SUBMITTING.value, submit_started=True, now=NOW,
        )
        self.store.advance_post_attempt(
            first.attempt_id, expected_slot_status=SlotStatus.SUBMITTING,
            target_slot_status=SlotStatus.UNCERTAIN,
            expected_attempt_status=SlotStatus.SUBMITTING.value,
            target_attempt_status=SlotStatus.UNCERTAIN.value, submit_started=True, now=NOW,
        )
        incident = self.store.create_incident(
            "2026-10-08", reason=ReasonCode.POST_RESULT_UNCERTAIN,
            slot="morning", component="orchestrator", last_safe_state="uncertain",
            next_action="verify authenticated ROOM", manifest_revision=299, now=NOW,
        )
        self.store.transition_incident(
            incident, expected_status=IncidentStatus.OPEN,
            target_status=IncidentStatus.NEEDS_HUMAN, next_action="verify authenticated ROOM", now=NOW,
        )
        ready = self.store.resolve_uncertain_as_not_posted(
            "2026-10-08", "morning", evidence_source="authenticated_room_exact_comment",
            evidence_note="latest card and 117 loaded cards do not contain exact comment", now=NOW,
        )
        self.assertEqual(ready.status, SlotStatus.READY)
        old_attempt = self.store.get_post_attempt(first.attempt_id)
        self.assertEqual(old_attempt["status"], "confirmed_not_posted")
        self.assertEqual(old_attempt["submit_started"], 1)
        self.assertEqual(
            self.store.confirmed_absence_history_urls(),
            ("https://item.rakuten.co.jp/shop/item",),
        )
        self.assertEqual(self.store.get_incident(incident)["status"], IncidentStatus.RESOLVED.value)
        retry = self.store.claim_post_attempt(
            "2026-10-08", "morning", expected_version=ready.version, now=NOW
        )
        self.assertTrue(retry.idempotency_key.endswith(":retry1"))
        self.store.advance_post_attempt(
            retry.attempt_id, expected_slot_status=SlotStatus.CLAIMED,
            target_slot_status=SlotStatus.SUBMITTING,
            expected_attempt_status=SlotStatus.CLAIMED.value,
            target_attempt_status=SlotStatus.SUBMITTING.value, submit_started=True, now=NOW,
        )
        self.store.advance_post_attempt(
            retry.attempt_id, expected_slot_status=SlotStatus.SUBMITTING,
            target_slot_status=SlotStatus.UNCERTAIN,
            expected_attempt_status=SlotStatus.SUBMITTING.value,
            target_attempt_status=SlotStatus.UNCERTAIN.value, submit_started=True, now=NOW,
        )
        second_incident = self.store.create_incident(
            "2026-10-08", reason=ReasonCode.POST_RESULT_UNCERTAIN,
            slot="morning", component="orchestrator", last_safe_state="uncertain",
            next_action="verify authenticated ROOM", manifest_revision=299, now=NOW,
        )
        self.store.transition_incident(
            second_incident, expected_status=IncidentStatus.OPEN,
            target_status=IncidentStatus.NEEDS_HUMAN, next_action="verify authenticated ROOM", now=NOW,
        )
        with self.assertRaises(RetryBudgetExhausted):
            self.store.resolve_uncertain_as_not_posted(
                "2026-10-08", "morning",
                evidence_source="authenticated_room_exact_comment",
                evidence_note="second absence cannot authorize another retry", now=NOW,
            )
        posted = self.store.resolve_uncertain_as_posted(
            "2026-10-08", "morning",
            evidence_source="authenticated_room_exact_comment",
            evidence_note="retry exact comment is present; no further send", now=NOW,
        )
        self.assertEqual(posted.status, SlotStatus.POSTED)
        self.assertEqual(
            self.store.get_incident(second_incident)["status"],
            IncidentStatus.RESOLVED.value,
        )
        self.assertNotEqual(
            self.store.get_incident(incident)["fingerprint"],
            self.store.get_incident(second_incident)["fingerprint"],
        )

    def test_pre_submit_reset_preserves_failed_attempt_audit_row(self) -> None:
        self.store.create_slot(
            "2026-10-08", "noon", status=SlotStatus.READY,
            normalized_url="https://item.rakuten.co.jp/shop/noon",
            content_hash="d" * 64, now=NOW,
        )
        attempt = self.store.claim_post_attempt("2026-10-08", "noon", expected_version=0, now=NOW)
        self.store.advance_post_attempt(
            attempt.attempt_id, expected_slot_status=SlotStatus.CLAIMED,
            target_slot_status=SlotStatus.FAILED_PRE_SUBMIT,
            expected_attempt_status=SlotStatus.CLAIMED.value,
            target_attempt_status=SlotStatus.FAILED_PRE_SUBMIT.value,
            submit_started=False, now=NOW,
        )
        ready = self.store.reset_failed_pre_submit("2026-10-08", "noon", now=NOW)
        preserved = self.store.get_post_attempt(attempt.attempt_id)
        self.assertEqual(ready.status, SlotStatus.READY)
        self.assertEqual(preserved["status"], "failed_pre_submit_reclaimed")
        self.assertEqual(preserved["submit_started"], 0)
        retry = self.store.claim_post_attempt(
            "2026-10-08", "noon", expected_version=ready.version, now=NOW
        )
        self.assertNotEqual(retry.attempt_id, attempt.attempt_id)

    def test_interrupted_pre_submit_claim_recovery_is_bounded(self) -> None:
        self.store.create_slot(
            "2026-10-08", "noon", status=SlotStatus.READY,
            normalized_url="https://item.rakuten.co.jp/shop/noon",
            content_hash="e" * 64, now=NOW,
        )
        first = self.store.claim_post_attempt(
            "2026-10-08", "noon", expected_version=0, now=NOW
        )
        ready = self.store.recover_interrupted_pre_submit_claim(
            "2026-10-08", "noon", expected_version=1, now=NOW
        )
        preserved = self.store.get_post_attempt(first.attempt_id)
        self.assertEqual(ready.status, SlotStatus.READY)
        self.assertEqual(ready.version, 3)
        self.assertEqual(preserved["status"], "failed_pre_submit_reclaimed")
        self.assertEqual(preserved["submit_started"], 0)

        retry = self.store.claim_post_attempt(
            "2026-10-08", "noon", expected_version=ready.version, now=NOW
        )
        with self.assertRaisesRegex(RetryBudgetExhausted, "budget exhausted"):
            self.store.recover_interrupted_pre_submit_claim(
                "2026-10-08", "noon", expected_version=4, now=NOW
            )
        current = self.store.get_slot("2026-10-08", "noon")
        self.assertEqual(current.status, SlotStatus.CLAIMED)
        self.assertEqual(self.store.get_post_attempt(retry.attempt_id)["status"], "claimed")

    def test_slot_state_and_event_are_committed_together(self) -> None:
        self.store.create_slot("2026-10-06", "morning", now=NOW)
        with closing(self.store.connect()) as connection:
            slot_count = connection.execute("SELECT COUNT(*) FROM slots").fetchone()[0]
            event_count = connection.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        self.assertEqual(slot_count, 1)
        self.assertEqual(event_count, 1)

    def test_create_incident_deduplicates_open_fingerprint(self) -> None:
        first = self.store.create_incident(
            "2026-10-06",
            reason=ReasonCode.QUALITY_POOL_EXHAUSTED,
            slot="noon",
            component="generator",
            last_safe_state="morning_posted",
            next_action="codex diagnosis",
            now=NOW,
        )
        second = self.store.create_incident(
            "2026-10-06",
            reason=ReasonCode.QUALITY_POOL_EXHAUSTED,
            slot="noon",
            component="generator",
            last_safe_state="morning_posted",
            next_action="codex diagnosis",
            now=NOW,
        )
        self.assertEqual(first, second)
        self.store.transition_incident(
            first,
            expected_status=IncidentStatus.OPEN,
            target_status=IncidentStatus.CODEX_QUEUED,
            next_action="wait for bounded codex recovery",
            now=NOW,
        )
        other_day = self.store.create_incident(
            "2026-10-07",
            reason=ReasonCode.QUALITY_POOL_EXHAUSTED,
            slot="noon",
            component="generator",
            last_safe_state="morning_posted",
            next_action="codex diagnosis",
            now=NOW,
        )
        self.assertNotEqual(first, other_day)

    def test_legacy_import_is_idempotent_and_uses_latest_slot_event(self) -> None:
        ledger = Path(self.temp_dir.name) / "post-ledger.jsonl"
        rows = [
            {
                "post_slot": "2026-10-06:morning",
                "status": "reserved",
                "normalized_url": "https://item.rakuten.co.jp/shop/morning",
            },
            {
                "post_slot": "2026-10-06:morning",
                "status": "posted",
                "normalized_url": "https://item.rakuten.co.jp/shop/morning",
                "product_type": "wipes",
            },
            {
                "post_slot": "2026-10-06:noon",
                "status": "reserved",
                "normalized_url": "https://item.rakuten.co.jp/shop/noon",
            },
        ]
        ledger.write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n{broken",
            encoding="utf-8",
        )
        first = self.store.import_legacy_ledger(ledger, now=NOW)
        second = self.store.import_legacy_ledger(ledger, now=NOW)
        self.assertEqual(first.imported_lines, 3)
        self.assertEqual(first.malformed_lines, 1)
        self.assertEqual(second.imported_lines, 0)
        self.assertEqual(second.duplicate_lines, 3)
        self.assertEqual(second.malformed_lines, 1)
        morning = self.store.get_slot("2026-10-06", "morning")
        noon = self.store.get_slot("2026-10-06", "noon")
        assert morning is not None and noon is not None
        self.assertEqual(morning.status, SlotStatus.POSTED)
        self.assertEqual(noon.status, SlotStatus.UNCERTAIN)

    def test_legacy_missing_button_failure_is_pre_submit(self) -> None:
        ledger = Path(self.temp_dir.name) / "post-ledger.jsonl"
        ledger.write_text(
            json.dumps(
                {
                    "post_slot": "2026-10-06:evening",
                    "status": "failed",
                    "detail": "楽天商品ページにROOM投稿ボタンが見つかりません。",
                    "normalized_url": "https://item.rakuten.co.jp/shop/evening",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.store.import_legacy_ledger(ledger, now=NOW)
        evening = self.store.get_slot("2026-10-06", "evening")
        assert evening is not None
        self.assertEqual(evening.status, SlotStatus.FAILED_PRE_SUBMIT)

    def test_legacy_import_does_not_downgrade_existing_pre_submit_failure(self) -> None:
        self.store.create_slot(
            "2026-10-06", "morning", status=SlotStatus.READY,
            normalized_url="https://item.rakuten.co.jp/shop/morning", content_hash="a" * 64, now=NOW
        )
        attempt = self.store.claim_post_attempt("2026-10-06", "morning", expected_version=0, now=NOW)
        self.store.advance_post_attempt(
            attempt.attempt_id,
            expected_slot_status=SlotStatus.CLAIMED,
            target_slot_status=SlotStatus.FAILED_PRE_SUBMIT,
            expected_attempt_status=SlotStatus.CLAIMED.value,
            target_attempt_status=SlotStatus.FAILED_PRE_SUBMIT.value,
            submit_started=False,
            now=NOW,
        )
        ledger = Path(self.temp_dir.name) / "post-ledger.jsonl"
        ledger.write_text(
            json.dumps({
                "post_slot": "2026-10-06:morning",
                "status": "reserved",
                "normalized_url": "https://item.rakuten.co.jp/shop/morning",
            }) + "\n",
            encoding="utf-8",
        )
        self.store.import_legacy_ledger(ledger, now=NOW)
        current = self.store.get_slot("2026-10-06", "morning")
        assert current is not None
        self.assertEqual(current.status, SlotStatus.FAILED_PRE_SUBMIT)

    def test_legacy_six_slot_history_is_skipped_without_aborting_migration(self) -> None:
        ledger = Path(self.temp_dir.name) / "post-ledger.jsonl"
        ledger.write_text(
            "\n".join(
                [
                    json.dumps(
                        {
                            "post_slot": "2026-10-04:morning_1",
                            "status": "posted",
                            "normalized_url": "https://item.rakuten.co.jp/shop/old",
                        }
                    ),
                    json.dumps(
                        {
                            "post_slot": "2026-10-06:morning",
                            "status": "posted",
                            "normalized_url": "https://item.rakuten.co.jp/shop/current",
                        }
                    ),
                ]
            ),
            encoding="utf-8",
        )

        result = self.store.import_legacy_ledger(ledger, now=NOW)

        self.assertEqual(result.imported_lines, 1)
        self.assertEqual(result.malformed_lines, 1)
        self.assertIsNone(self.store.get_slot("2026-10-04", "morning"))
        self.assertEqual(
            self.store.get_slot("2026-10-06", "morning").status,
            SlotStatus.POSTED,
        )

    def test_backup_is_consistent_and_readable(self) -> None:
        self.store.create_slot("2026-10-06", "morning", now=NOW)
        backup_path = Path(self.temp_dir.name) / "backup" / "operations.db"
        self.store.backup_to(backup_path)
        backup = RoomStateStore(backup_path)
        backup.quick_check()
        record = backup.get_slot("2026-10-06", "morning")
        assert record is not None
        self.assertEqual(record.status, SlotStatus.PENDING)

    def test_snapshot_contains_operational_fields_but_no_secret_material(self) -> None:
        self.store.create_slot("2026-10-06", "morning", now=NOW)
        snapshot = self.store.export_snapshot("2026-10-06")
        encoded = json.dumps(snapshot, ensure_ascii=False).lower()
        self.assertEqual(snapshot["slots"]["morning"]["status"], "pending")
        for forbidden in ("authorization", "cookie", "password", "api_key"):
            self.assertNotIn(forbidden, encoded)

    def test_unknown_database_schema_version_is_rejected(self) -> None:
        with closing(self.store.connect()) as connection:
            connection.execute(
                "UPDATE metadata SET value = '999' WHERE key = 'schema_version'"
            )
        with self.assertRaises(Exception):
            self.store.initialize()

    def test_retry_budget_is_atomic_and_transitions_to_budget_exhausted(self) -> None:
        incident = self.store.create_incident(
            "2026-10-06", reason=ReasonCode.TRANSIENT_NETWORK,
            component="worker", last_safe_state="ready", next_action="retry", now=NOW,
        )
        first = self.store.consume_retry_budget(incident, budget_key="transient_attempts", now=NOW)
        second = self.store.consume_retry_budget(incident, budget_key="transient_attempts", now=NOW)
        third = self.store.consume_retry_budget(incident, budget_key="transient_attempts", now=NOW)
        self.assertEqual((first.attempt, second.attempt), (1, 2))
        self.assertTrue(second.exhausted)
        self.assertTrue(third.exhausted)
        self.assertEqual(self.store.get_incident(incident)["status"], IncidentStatus.BUDGET_EXHAUSTED.value)

    def test_incident_lease_is_exclusive_and_expires(self) -> None:
        incident = self.store.create_incident(
            "2026-10-06", reason=ReasonCode.TRANSIENT_NETWORK,
            component="worker", last_safe_state="ready", next_action="retry", now=NOW,
        )
        self.assertTrue(self.store.acquire_incident_lease(incident, owner="a", ttl_seconds=60, now=NOW))
        self.assertFalse(self.store.acquire_incident_lease(incident, owner="b", ttl_seconds=60, now=NOW))
        later = NOW.replace(minute=2)
        self.assertTrue(self.store.acquire_incident_lease(incident, owner="b", ttl_seconds=60, now=later))
        with self.assertRaises(StateConflictError):
            self.store.transition_incident(
                incident, expected_status=IncidentStatus.OPEN,
                target_status=IncidentStatus.AUTO_RECOVERING, next_action="recover",
                lease_owner="a", now=later,
            )

    def test_incident_recovery_status_path_is_bounded(self) -> None:
        incident = self.store.create_incident(
            "2026-10-06", reason=ReasonCode.CLASSIFICATION_UNSUPPORTED,
            component="generator", last_safe_state="ready", next_action="recover", now=NOW,
        )
        self.store.transition_incident(incident, expected_status=IncidentStatus.OPEN,
                                       target_status=IncidentStatus.AUTO_RECOVERING,
                                       next_action="bounded retry", now=NOW)
        self.store.transition_incident(incident, expected_status=IncidentStatus.AUTO_RECOVERING,
                                       target_status=IncidentStatus.CODEX_QUEUED,
                                       next_action="codex disabled in Phase 5", now=NOW)
        self.store.transition_incident(incident, expected_status=IncidentStatus.CODEX_QUEUED,
                                       target_status=IncidentStatus.NEEDS_HUMAN,
                                       next_action="wait for Phase 6 authorization", now=NOW)
        self.assertEqual(self.store.get_incident(incident)["status"], IncidentStatus.NEEDS_HUMAN.value)

    def test_authenticated_post_edit_resolves_quality_incident_without_rewriting_send(self) -> None:
        slot = self.store.create_slot(
            "2026-10-08", "evening", status=SlotStatus.READY,
            manifest_revision=299,
            normalized_url="https://item.rakuten.co.jp/calmisence/hipseatse",
            content_hash="a" * 64,
            product_type="wipes",
            now=NOW,
        )
        attempt = self.store.claim_post_attempt(
            "2026-10-08", "evening", expected_version=slot.version, now=NOW
        )
        self.store.advance_post_attempt(
            attempt.attempt_id,
            expected_attempt_status=SlotStatus.CLAIMED.value,
            expected_slot_status=SlotStatus.CLAIMED,
            target_slot_status=SlotStatus.SUBMITTING,
            target_attempt_status=SlotStatus.SUBMITTING.value,
            submit_started=True,
            now=NOW,
        )
        self.store.advance_post_attempt(
            attempt.attempt_id,
            expected_attempt_status=SlotStatus.SUBMITTING.value,
            expected_slot_status=SlotStatus.SUBMITTING,
            target_slot_status=SlotStatus.UNCERTAIN,
            target_attempt_status=SlotStatus.UNCERTAIN.value,
            submit_started=True,
            now=NOW,
        )
        post_result_incident = self.store.create_incident(
            "2026-10-08",
            reason=ReasonCode.POST_RESULT_UNCERTAIN,
            slot="evening",
            component="orchestrator",
            last_safe_state=SlotStatus.UNCERTAIN.value,
            manifest_revision=299,
            next_action="verify authenticated ROOM",
            now=NOW,
        )
        self.store.transition_incident(
            post_result_incident,
            expected_status=IncidentStatus.OPEN,
            target_status=IncidentStatus.NEEDS_HUMAN,
            next_action="verify authenticated ROOM",
            now=NOW,
        )
        self.store.resolve_uncertain_as_posted(
            "2026-10-08",
            "evening",
            evidence_source="authenticated_room_detail",
            evidence_note="original post is present; no repost",
            now=NOW,
        )
        incident = self.store.create_incident(
            "2026-10-08",
            reason=ReasonCode.COPY_VALIDATION_REGRESSION,
            slot="evening",
            component="generator",
            last_safe_state=SlotStatus.POSTED.value,
            manifest_revision=299,
            next_action="edit public post",
            now=NOW,
        )
        self.store.transition_incident(
            incident,
            expected_status=IncidentStatus.OPEN,
            target_status=IncidentStatus.NEEDS_HUMAN,
            next_action="edit public post",
            now=NOW,
        )

        corrected = "b" * 64
        result = self.store.record_authenticated_post_edit(
            "2026-10-08",
            "evening",
            incident_id=incident,
            public_room_url="https://room.rakuten.co.jp/tora_papa/1700396196370481",
            corrected_comment_hash=corrected,
            evidence_source="authenticated_room_detail",
            evidence_note="exact body, five tags, product link and image matched",
            now=NOW,
        )

        self.assertEqual(result.status, SlotStatus.POSTED)
        self.assertEqual(result.content_hash, "a" * 64)
        preserved_attempt = self.store.get_post_attempt(attempt.attempt_id)
        self.assertEqual(preserved_attempt["status"], SlotStatus.POSTED.value)
        self.assertEqual(preserved_attempt["content_hash"], "a" * 64)
        self.assertEqual(
            self.store.get_incident(incident)["status"], IncidentStatus.RESOLVED.value
        )
        with closing(self.store.connect()) as connection:
            event = connection.execute(
                """SELECT payload_json FROM events
                   WHERE aggregate_type = 'slot' AND aggregate_key = ?
                   AND from_status = ? AND to_status = ?
                   ORDER BY created_at DESC, rowid DESC LIMIT 1""",
                (
                    "2026-10-08:evening",
                    SlotStatus.POSTED.value,
                    SlotStatus.POSTED.value,
                ),
            ).fetchone()
        payload = json.loads(event["payload_json"])
        self.assertEqual(payload["corrected_comment_hash"], corrected)
        self.assertFalse(payload["reposted"])

    def test_previous_day_expire_and_catch_up_hold_uncertain(self) -> None:
        self.store.create_slot("2026-10-05", "morning", status=SlotStatus.READY, now=NOW)
        self.store.create_slot("2026-10-05", "noon", status=SlotStatus.UNCERTAIN, now=NOW)
        result = self.store.expire_previous_days("2026-10-06", now=NOW)
        self.assertEqual(result["expired_slots"], 1)
        self.assertEqual(self.store.get_slot("2026-10-05", "morning").status, SlotStatus.EXPIRED_UNPOSTED)
        plan = self.store.build_catch_up_plan("2026-10-06")
        self.assertEqual(plan.expired_slots, ())
        self.assertEqual(plan.human_review_slots, ("2026-10-05:noon",))
        self.assertEqual(plan.missing_today_slots, POST_SLOTS)

    def test_recurrent_incidents_can_both_resolve_without_losing_history(self) -> None:
        first = self.store.create_incident(
            "2026-10-08", reason=ReasonCode.FAILED_PRE_SUBMIT,
            slot="morning", component="orchestrator", last_safe_state="ready",
            next_action="recover", now=NOW,
        )
        self.store.transition_incident(
            first, expected_status=IncidentStatus.OPEN,
            target_status=IncidentStatus.AUTO_RECOVERING,
            next_action="retry", now=NOW,
        )
        self.store.transition_incident(
            first, expected_status=IncidentStatus.AUTO_RECOVERING,
            target_status=IncidentStatus.RESOLVED,
            next_action="resolved first", now=NOW,
        )
        second = self.store.create_incident(
            "2026-10-08", reason=ReasonCode.FAILED_PRE_SUBMIT,
            slot="morning", component="orchestrator", last_safe_state="ready",
            next_action="recover again", now=NOW,
        )
        self.store.transition_incident(
            second, expected_status=IncidentStatus.OPEN,
            target_status=IncidentStatus.AUTO_RECOVERING,
            next_action="retry again", now=NOW,
        )
        self.store.transition_incident(
            second, expected_status=IncidentStatus.AUTO_RECOVERING,
            target_status=IncidentStatus.RESOLVED,
            next_action="resolved second", now=NOW,
        )
        first_row = self.store.get_incident(first)
        second_row = self.store.get_incident(second)
        self.assertEqual(first_row["status"], IncidentStatus.RESOLVED.value)
        self.assertEqual(second_row["status"], IncidentStatus.RESOLVED.value)
        self.assertNotEqual(first_row["fingerprint"], second_row["fingerprint"])

    def test_recurrent_terminal_incidents_keep_root_cause_in_snapshot(self) -> None:
        root_fingerprints = {}
        for target in (IncidentStatus.NEEDS_HUMAN, IncidentStatus.BUDGET_EXHAUSTED):
            ids = []
            for occurrence in range(2):
                incident_id = self.store.create_incident(
                    "2026-10-08",
                    reason=ReasonCode.FAILED_PRE_SUBMIT,
                    slot="noon",
                    component=target.value,
                    last_safe_state="ready",
                    next_action=f"occurrence {occurrence}",
                    now=NOW,
                )
                self.store.transition_incident(
                    incident_id,
                    expected_status=IncidentStatus.OPEN,
                    target_status=target,
                    next_action="terminal",
                    now=NOW,
                )
                ids.append(incident_id)
            rows = [self.store.get_incident(incident_id) for incident_id in ids]
            self.assertEqual({row["status"] for row in rows}, {target.value})
            self.assertNotEqual(rows[0]["fingerprint"], rows[1]["fingerprint"])
            root_fingerprints[target.value] = {
                item["root_cause_fingerprint"]
                for item in self.store.export_snapshot("2026-10-08")["incidents"]
                if item["component"] == target.value
            }
        self.assertEqual(len(root_fingerprints[IncidentStatus.NEEDS_HUMAN.value]), 1)
        self.assertEqual(len(root_fingerprints[IncidentStatus.BUDGET_EXHAUSTED.value]), 1)

    def test_manifest_revision_updates_only_safe_slots(self) -> None:
        def manifest(revision: int, suffix: str) -> dict:
            slots = {}
            for slot in POST_SLOTS:
                url = f"https://item.rakuten.co.jp/shop/{slot}-{suffix}"
                body = f"{slot} の確認済み商品情報です。"
                slots[slot] = {"status": "ready", "candidate": {
                    "product_url": url, "normalized_url": url,
                    "product_name": f"ベビー保湿剤 ベビーローション {slot}",
                    "product_type": "baby_care", "body": body,
                    "content_hash": hashlib.sha256(body.encode()).hexdigest(),
                    "quality": {"status": "passed", "errors": []},
                }}
            return {"schema_version": 2, "routine_date_jst": "2026-10-06", "revision": revision,
                    "actions_run_id": f"run-{revision}", "head_sha": "a" * 40,
                    "generated_at": "2026-10-06T07:00:00+09:00", "slots": slots}
        self.assertEqual(self.store.accept_manifest(manifest(1, "one"), now=NOW), 1)
        slot = self.store.get_slot("2026-10-06", "morning")
        self.store.transition_slot("2026-10-06", "morning", expected_status=slot.status,
                                   expected_version=slot.version, target_status=SlotStatus.CLAIMED, now=NOW)
        self.assertEqual(self.store.accept_manifest(manifest(2, "two"), now=NOW), 2)
        self.assertEqual(self.store.get_slot("2026-10-06", "morning").status, SlotStatus.CLAIMED)
        self.assertTrue(self.store.get_slot("2026-10-06", "noon").normalized_url.endswith("noon-two"))

    def test_legacy_sync_is_idempotent_and_importable(self) -> None:
        ledger = Path(self.temp_dir.name) / "compat-ledger.jsonl"
        self.store.create_slot("2026-10-06", "morning", status=SlotStatus.POSTED,
                               normalized_url="https://item.rakuten.co.jp/shop/morning", now=NOW)
        first = self.store.sync_legacy_ledger(ledger, routine_date="2026-10-06", now=NOW)
        second = self.store.sync_legacy_ledger(ledger, routine_date="2026-10-06", now=NOW)
        self.assertEqual(first.written_lines, 1)
        self.assertEqual(second.written_lines, 0)
        self.assertEqual(self.store.import_legacy_ledger(ledger, now=NOW).imported_lines, 1)


if __name__ == "__main__":
    unittest.main()
