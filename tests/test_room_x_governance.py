from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from room_operation_contract import JST
from room_x_governance import (
    XGovernanceError,
    load_publication_policy,
    promotion_audience_fit,
    publication_package_digest,
    room_content_id,
    validate_promotion_binding,
    validate_publication_control,
)


POLICY_PATH = Path(__file__).resolve().parents[1] / "config" / "room-x-publication-policy.json"


class RoomXGovernanceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.policy = load_publication_policy(POLICY_PATH)
        self.now = datetime(2026, 12, 2, 10, 0, tzinfo=JST)

    def _control(self, root: Path, **updates) -> Path:
        value = {
            "version": 1,
            "state": "enabled",
            "authorized_writer": "official_api",
            "incident_status": "resolved",
            "reason": "verified",
            "native_schedule": {
                "scheduled_count": 0,
                "checked_at": self.now.isoformat(),
            },
            "approval": {
                "repository": "dai-kun811/rakuten-room-agent",
                "environment": "windows-production",
                "head_sha": "a" * 40,
                "package_sha256": publication_package_digest(),
                "expires_at": "2026-12-21T23:59:59+09:00",
                "trial_end": "2026-12-21",
                "maximum_posts": 3,
            },
        }
        value.update(updates)
        path = root / "control.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return path

    def test_control_requires_enabled_single_writer_and_empty_native_queue(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            value = validate_publication_control(
                self._control(root), self.policy, now=self.now, repository_head="a" * 40
            )
            self.assertEqual(value["state"], "enabled")
            with self.assertRaisesRegex(XGovernanceError, "scheduled posts remain"):
                validate_publication_control(
                    self._control(
                        root,
                        native_schedule={
                            "scheduled_count": 1,
                            "checked_at": self.now.isoformat(),
                        },
                    ),
                    self.policy,
                    now=self.now,
                    repository_head="a" * 40,
                )

    def test_control_rejects_frozen_unresolved_and_stale_state(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(XGovernanceError, "frozen"):
                validate_publication_control(
                    self._control(root, state="frozen"), self.policy, now=self.now, repository_head="a" * 40
                )
            with self.assertRaisesRegex(XGovernanceError, "not been resolved"):
                validate_publication_control(
                    self._control(root, incident_status="open"), self.policy, now=self.now, repository_head="a" * 40
                )
            with self.assertRaisesRegex(XGovernanceError, "stale"):
                validate_publication_control(
                    self._control(
                        root,
                        native_schedule={
                            "scheduled_count": 0,
                            "checked_at": (self.now - timedelta(hours=25)).isoformat(),
                        },
                    ),
                    self.policy,
                    now=self.now,
                    repository_head="a" * 40,
                )

    def test_control_binds_repository_head_package_and_expiry(self) -> None:
        with tempfile.TemporaryDirectory(dir=Path(".local/test-tmp")) as temporary:
            root = Path(temporary)
            with self.assertRaisesRegex(XGovernanceError, "HEAD does not match"):
                validate_publication_control(
                    self._control(root), self.policy, now=self.now, repository_head="b" * 40
                )
            with self.assertRaisesRegex(XGovernanceError, "package digest"):
                validate_publication_control(
                    self._control(root),
                    self.policy,
                    now=self.now,
                    repository_head="a" * 40,
                    package_digest="b" * 64,
                )
            expired = self._control(
                root,
                approval={
                    "repository": "dai-kun811/rakuten-room-agent",
                    "environment": "windows-production",
                    "head_sha": "a" * 40,
                    "package_sha256": publication_package_digest(),
                    "expires_at": "2026-12-01T23:59:59+09:00",
                    "trial_end": "2026-12-21",
                    "maximum_posts": 3,
                },
            )
            with self.assertRaisesRegex(XGovernanceError, "expired"):
                validate_publication_control(
                    expired, self.policy, now=self.now, repository_head="a" * 40
                )

    def test_audience_gate_accepts_account_fit_and_rejects_infant_only_types(self) -> None:
        self.assertEqual(
            promotion_audience_fit(
                {"product_type": "stroller_storage", "product_name": "ベビーカーバッグ"},
                self.policy,
            ),
            (True, ""),
        )
        self.assertEqual(
            promotion_audience_fit(
                {"product_type": "baby_care", "product_name": "新生児ローション"},
                self.policy,
            )[0],
            False,
        )
        self.assertEqual(
            promotion_audience_fit(
                {"product_type": "baby_sleep", "product_name": "2歳 3歳 スリーパー"},
                self.policy,
            ),
            (True, ""),
        )

    def test_binding_requires_content_identity_and_matching_audience(self) -> None:
        content_id = room_content_id(
            routine_date="2026-12-02",
            slot="evening",
            product_url="https://item.rakuten.co.jp/shop/item",
            content_hash="a" * 64,
        )
        binding = {
            "product_name": "2歳 3歳 スリーパー",
            "product_type": "baby_sleep",
            "title": "スリーパー",
            "content_hash": "a" * 64,
            "room_content_id": content_id,
            "audience_profile_id": "x-2-to-5-v1",
            "audience_fit": True,
        }
        validate_promotion_binding(binding, self.policy)
        binding["audience_fit"] = False
        with self.assertRaisesRegex(XGovernanceError, "audience gate"):
            validate_promotion_binding(binding, self.policy)


if __name__ == "__main__":
    unittest.main()
