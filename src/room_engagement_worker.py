from __future__ import annotations

import argparse
import json
import logging
import os
import random
import re
import sys
from contextlib import ExitStack
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qs, urljoin, urlparse

import requests

from room_profile_lock import RoomProfileLockTimeout, room_profile_lock
from room_engagement_state import (
    audit as audit_engagement_state,
    finish as finish_engagement_state,
    progress as state_progress,
    record_action as record_engagement_action,
    sanitized_heartbeat,
    start_gate as engagement_start_gate,
)


PROJECT_ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = PROJECT_ROOT / ".local" / "room-worker"
PROFILE_DIR = STATE_DIR / "chrome-profile"
PROFILE_LOCK_PATH = STATE_DIR / "chrome-profile.lock"
LEDGER_PATH = STATE_DIR / "engagement-ledger.jsonl"
LOG_PATH = STATE_DIR / "engagement-worker.log"
SUMMARY_PATH = STATE_DIR / "daily-routine-summary.json"
DATABASE_PATH = STATE_DIR / "operations.db"
HEARTBEAT_PATH = STATE_DIR / "engagement-heartbeat.json"
ROUTINE_SOURCE = PROJECT_ROOT / "room-routine" / "index.html"
ROUTINE_URL = "https://dai-kun811.github.io/rakuten-room-agent/"
DAILY_GOAL = 15
ENGAGEMENT_POLICY_ID = "new15_follow_and_like_latest_v1"
RESET_HOUR = 5
OWN_ROOM_ID = "tora_papa"
CAPTCHA_PATTERN = re.compile(r"captcha|ロボットではありません|画像認証", re.IGNORECASE)
API_SEARCH_TIMEOUT_SECONDS = 20
MAX_API_SEARCH_PAGES = 10
BROWSER_SEARCH_TIMEOUT_MS = 8_000
MAX_DISCOVERY_SEARCH_URLS = 20
PRIORITY_SEARCH_URLS = [
    "https://room.rakuten.co.jp/search/user?keyword=%E3%83%99%E3%83%93%E3%83%BC%E3%82%AB%E3%83%BC",
    "https://room.rakuten.co.jp/search/user?keyword=%E5%85%A5%E5%9C%92%E6%BA%96%E5%82%99",
    "https://room.rakuten.co.jp/search/user?keyword=%E6%8A%B1%E3%81%A3%E3%81%93%E7%B4%90",
    "https://room.rakuten.co.jp/search/user?keyword=%E5%87%BA%E7%94%A3%E7%A5%9D%E3%81%84",
]
SUPPLEMENTAL_SEARCH_URLS = [
    "https://room.rakuten.co.jp/search/user?keyword=%E5%87%BA%E7%94%A3%E6%BA%96%E5%82%99&rank=6%2C5%2C4%2C3",
    "https://room.rakuten.co.jp/search/user?keyword=%E3%83%99%E3%83%93%E3%83%BC%E7%94%A8%E5%93%81&rank=6%2C5%2C4%2C3",
    "https://room.rakuten.co.jp/search/user?keyword=%E5%AD%90%E8%82%B2%E3%81%A6&rank=6%2C5%2C4%2C3",
    "https://room.rakuten.co.jp/search/user?keyword=%E3%83%99%E3%83%93%E3%83%BC%E3%82%B0%E3%83%83%E3%82%BA&rank=6%2C5%2C4%2C3",
    "https://room.rakuten.co.jp/search/user?keyword=%E3%83%9E%E3%83%9E%E3%82%B0%E3%83%83%E3%82%BA&rank=6%2C5%2C4%2C3",
    "https://room.rakuten.co.jp/search/user?keyword=%E7%B5%B5%E6%9C%AC&rank=6%2C5%2C4%2C3",
    "https://room.rakuten.co.jp/search/user?keyword=%E3%82%AD%E3%83%83%E3%82%BA%E7%94%A8%E5%93%81&rank=6%2C5%2C4%2C3",
    "https://room.rakuten.co.jp/search/user?keyword=%E9%80%9A%E5%9C%92%E3%82%B0%E3%83%83%E3%82%BA&rank=6%2C5%2C4%2C3",
    "https://room.rakuten.co.jp/search/user?keyword=%E9%9B%A2%E4%B9%B3%E9%A3%9F&rank=2%2C1",
    "https://room.rakuten.co.jp/search/user?keyword=%E5%AD%90%E3%81%A9%E3%82%82%E3%81%A8%E6%9A%AE%E3%82%89%E3%81%99&rank=2%2C1",
    "https://room.rakuten.co.jp/search/user?keyword=%E7%9F%A5%E8%82%B2%E7%8E%A9%E5%85%B7&rank=2%2C1",
    "https://room.rakuten.co.jp/search/user?keyword=%E8%82%B2%E5%85%90%E4%BE%BF%E5%88%A9%E3%82%B0%E3%83%83%E3%82%BA&rank=2%2C1",
    "https://room.rakuten.co.jp/search/user?keyword=%E5%87%BA%E7%94%A3%E6%BA%96%E5%82%99&rank=2%2C1",
    "https://room.rakuten.co.jp/search/user?keyword=%E3%83%99%E3%83%93%E3%83%BC%E7%94%A8%E5%93%81&rank=2%2C1",
    "https://room.rakuten.co.jp/search/user?keyword=%E5%AD%90%E8%82%B2%E3%81%A6&rank=2%2C1",
    "https://room.rakuten.co.jp/search/user?keyword=%E3%83%99%E3%83%93%E3%83%BC%E3%82%B0%E3%83%83%E3%82%BA&rank=2%2C1",
    "https://room.rakuten.co.jp/search/user?keyword=%E7%B5%B5%E6%9C%AC&rank=2%2C1",
    "https://room.rakuten.co.jp/search/user?keyword=%E3%82%AD%E3%83%83%E3%82%BA%E7%94%A8%E5%93%81&rank=2%2C1",
    "https://room.rakuten.co.jp/search/user?keyword=%E9%9B%A2%E4%B9%B3%E9%A3%9F",
    "https://room.rakuten.co.jp/search/user?keyword=%E5%AD%90%E8%82%B2%E3%81%A6",
    "https://room.rakuten.co.jp/search/user?keyword=%E7%9F%A5%E8%82%B2%E7%8E%A9%E5%85%B7",
    "https://room.rakuten.co.jp/search/user?keyword=%E8%82%B2%E5%85%90%E4%BE%BF%E5%88%A9%E3%82%B0%E3%83%83%E3%82%BA",
    "https://room.rakuten.co.jp/search/user?keyword=%E5%87%BA%E7%94%A3%E6%BA%96%E5%82%99",
    "https://room.rakuten.co.jp/search/user?keyword=%E3%83%99%E3%83%93%E3%83%BC%E7%94%A8%E5%93%81",
    "https://room.rakuten.co.jp/search/user?keyword=%E7%B5%B5%E6%9C%AC",
    "https://room.rakuten.co.jp/search/user?keyword=%E3%82%AD%E3%83%83%E3%82%BA%E7%94%A8%E5%93%81",
]


class EngagementError(RuntimeError):
    pass


@dataclass(frozen=True)
class RoutineCandidate:
    id: str
    name: str
    url: str
    tags: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class EngagementResult:
    candidate_id: str
    followed: bool
    liked: bool
    follow_status: str
    like_status: str


def extract_json_constant(source: str, name: str) -> Any:
    match = re.search(
        rf"const\s+{re.escape(name)}\s*=\s*(\[.*?\]);",
        source,
        flags=re.DOTALL,
    )
    if not match:
        raise ValueError(f"{name} was not found in the routine page.")
    return json.loads(match.group(1))


def load_routine_sources(path: Path = ROUTINE_SOURCE) -> tuple[list[RoutineCandidate], list[str]]:
    source = path.read_text(encoding="utf-8")
    raw_candidates = extract_json_constant(source, "DEFAULT_CANDIDATES")
    search_block = re.search(
        r"const\s+SEARCH_LINKS\s*=\s*(\[.*?\]);",
        source,
        flags=re.DOTALL,
    )
    if not search_block:
        raise ValueError("SEARCH_LINKS was not found in the routine page.")
    candidates = [
        RoutineCandidate(
            id=str(item["id"]),
            name=str(item.get("name", item["id"])),
            url=str(item["url"]),
            tags=tuple(str(tag) for tag in item.get("tags", [])),
            note=str(item.get("note", "")),
        )
        for item in raw_candidates
        if item.get("id") and item.get("url")
    ]
    search_urls = re.findall(r'url:\s*"(https://room\.rakuten\.co\.jp/search/user[^"]+)"', search_block.group(1))
    search_urls = list(dict.fromkeys([*PRIORITY_SEARCH_URLS, *search_urls, *SUPPLEMENTAL_SEARCH_URLS]))
    return candidates, search_urls


def routine_date(now: datetime | None = None, reset_hour: int = RESET_HOUR) -> str:
    local_now = now or datetime.now().astimezone()
    if local_now.hour < reset_hour:
        local_now -= timedelta(days=1)
    return local_now.date().isoformat()


def read_ledger(path: Path = LEDGER_PATH) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    events: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def append_ledger_event(event: dict[str, Any], path: Path = LEDGER_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def progress_by_candidate(
    events: Iterable[dict[str, Any]],
    *,
    day: str | None = None,
) -> dict[str, dict[str, bool]]:
    progress: dict[str, dict[str, bool]] = {}
    for event in events:
        if day is not None and event.get("routine_date") != day:
            continue
        candidate_id = str(event.get("candidate_id", "")).strip()
        if not candidate_id:
            continue
        current = progress.setdefault(candidate_id, {"followed": False, "liked": False})
        current["followed"] = current["followed"] or bool(event.get("followed"))
        current["liked"] = current["liked"] or bool(event.get("liked"))
    return progress


def progress_totals(progress: dict[str, dict[str, bool]]) -> tuple[int, int]:
    return (
        sum(1 for item in progress.values() if item["followed"]),
        sum(1 for item in progress.values() if item["liked"]),
    )


def followed_candidate_ids(events: Iterable[dict[str, Any]]) -> set[str]:
    """Return candidates already known to be followed from durable ledger evidence."""
    followed_ids: set[str] = set()
    for event in events:
        candidate_id = str(event.get("candidate_id", "")).strip()
        if not candidate_id:
            continue
        if bool(event.get("followed")) or str(event.get("follow_status", "")) in {
            "followed",
            "already_following",
        }:
            followed_ids.add(candidate_id)
    return followed_ids


def build_daily_candidate_queue(
    source_candidates: Iterable[RoutineCandidate],
    today_progress: dict[str, dict[str, bool]],
    *,
    excluded_ids: set[str] | None = None,
) -> list[RoutineCandidate]:
    candidates = list(source_candidates)
    known = {candidate.id: candidate for candidate in candidates}
    excluded = excluded_ids or set()
    partial_ids = [
        candidate_id
        for candidate_id, item in today_progress.items()
        if item["followed"] and not item["liked"]
    ]
    queue = [known[candidate_id] for candidate_id in partial_ids if candidate_id in known]
    queue.extend(
        candidate
        for candidate in candidates
        if candidate.id not in today_progress
        and candidate.id not in excluded
    )
    return queue


def candidates_from_events(
    events: Iterable[dict[str, Any]],
    *,
    day: str,
) -> list[RoutineCandidate]:
    candidates: dict[str, RoutineCandidate] = {}
    for event in events:
        if event.get("routine_date") != day:
            continue
        candidate = candidate_from_room_url(
            str(event.get("room_url", "")),
            str(event.get("candidate_id", "")),
        )
        if candidate is not None:
            candidates[candidate.id] = candidate
    return list(candidates.values())


def next_candidate_for_goals(
    queue: Iterable[RoutineCandidate],
    *,
    attempted: set[str],
    progress: dict[str, dict[str, bool]],
    followed: int,
    goal: int,
) -> RoutineCandidate | None:
    for candidate in queue:
        if candidate.id in attempted:
            continue
        candidate_progress = progress.get(candidate.id, {"followed": False, "liked": False})
        if followed >= goal and not candidate_progress["followed"]:
            continue
        return candidate
    return None


def candidate_from_room_url(url: str, name: str = "") -> RoutineCandidate | None:
    parsed = urlparse(url)
    if parsed.netloc.lower() != "room.rakuten.co.jp":
        return None
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) != 2 or parts[1] != "items" or parts[0] == OWN_ROOM_ID:
        return None
    candidate_id = parts[0]
    return RoutineCandidate(
        id=candidate_id,
        name=name.strip() or candidate_id,
        url=f"https://room.rakuten.co.jp/{candidate_id}/items",
        tags=("自動更新候補",),
        note="楽天ROOM公開検索から自動更新",
    )


def candidate_from_search_user(user: Any) -> RoutineCandidate | None:
    if not isinstance(user, dict):
        return None
    username = str(user.get("username", "")).strip()
    fullname = str(user.get("fullname", "")).strip()
    if not username:
        return None
    return candidate_from_room_url(
        f"https://room.rakuten.co.jp/{username}/items",
        fullname,
    )


def discover_candidates_from_api(
    search_url: str,
    *,
    exclude_ids: Iterable[str] = (),
    max_candidates: int | None = None,
    http_get: Any = requests.get,
) -> list[RoutineCandidate]:
    query = parse_qs(urlparse(search_url).query)
    base_params: dict[str, str | int] = {
        "query": query.get("keyword", [""])[0],
    }
    for source, target in (("follower", "followers"), ("items", "collects"), ("rank", "rank")):
        value = query.get(source, [""])[0]
        if value:
            base_params[target] = value

    found: dict[str, RoutineCandidate] = {}
    excluded = set(exclude_ids)
    for page in range(1, MAX_API_SEARCH_PAGES + 1):
        response = http_get(
            "https://room.rakuten.co.jp/api/user/search",
            params={**base_params, "page": page},
            headers={
                "Accept": "application/json, text/plain, */*",
                "Referer": search_url,
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
                ),
            },
            timeout=API_SEARCH_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("status") not in {"success", "next page"}:
            break
        users = payload.get("data", [])
        if not isinstance(users, list) or not users:
            break
        for user in users:
            candidate = candidate_from_search_user(user)
            if candidate is not None and candidate.id not in excluded:
                found[candidate.id] = candidate
        if max_candidates is not None and len(found) >= max_candidates:
            break
        if len(users) < 20:
            break
    return list(found.values())


class RoomEngagementDriver:
    def __init__(self, *, timeout_ms: int = 30_000) -> None:
        self.timeout_ms = timeout_ms

    def engage(
        self,
        page: Any,
        candidate: RoutineCandidate,
        *,
        need_follow: bool,
        need_like: bool,
    ) -> EngagementResult:
        self._prepare_page(page)
        self._goto(page, candidate.url)
        self._assert_safe_page(page)
        if need_follow and not need_like:
            return EngagementResult(
                candidate_id=candidate.id,
                followed=False,
                liked=False,
                follow_status="paired_like_already_recorded",
                like_status="goal_reached",
            )
        if need_follow:
            follow_ready, follow_status = self._can_follow(page)
            if not follow_ready:
                return EngagementResult(
                    candidate_id=candidate.id,
                    followed=False,
                    liked=False,
                    follow_status=follow_status,
                    like_status="not_new_follow",
                )
            like_ready, like_status = self._can_like_latest(page)
            if not like_ready:
                return EngagementResult(
                    candidate_id=candidate.id,
                    followed=False,
                    liked=False,
                    follow_status="follow_deferred",
                    like_status=like_status,
                )
            followed, follow_status = self._follow(page)
            if not followed or follow_status != "followed":
                return EngagementResult(
                    candidate_id=candidate.id,
                    followed=False,
                    liked=False,
                    follow_status=follow_status,
                    like_status="not_new_follow",
                )
            try:
                liked, like_status = self._like(page)
                if not liked:
                    page.wait_for_timeout(1_500)
                    liked, like_status = self._like(page)
            except Exception as exc:
                # The follow is already an external side effect. Preserve it
                # as a same-day partial pair so run() records the follow and
                # stops before another account; a later bounded resume may
                # complete only this candidate's like.
                liked = False
                like_status = f"like_exception_{type(exc).__name__}"
        elif need_like:
            # A resumed same-day partial action may complete only the like that
            # belongs to a new follow already recorded for this candidate.
            followed, follow_status = False, "paired_follow_already_recorded"
            liked, like_status = self._like(page)
        else:
            followed, follow_status = False, "goal_reached"
            liked, like_status = False, "goal_reached"
        return EngagementResult(
            candidate_id=candidate.id,
            followed=followed,
            liked=liked,
            follow_status=follow_status,
            like_status=like_status,
        )

    def _prepare_page(self, page: Any) -> None:
        page.set_default_timeout(self.timeout_ms)
        navigation_timeout_ms = max(self.timeout_ms * 2, 60_000)
        if hasattr(page, "set_default_navigation_timeout"):
            page.set_default_navigation_timeout(navigation_timeout_ms)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=self.timeout_ms)
        except Exception:
            # Rakuten pages can keep loading third-party resources after the
            # actionable ROOM controls are already available. Authentication,
            # CAPTCHA, follow, and like checks below remain the safety gates.
            pass

    def _goto(self, page: Any, url: str) -> None:
        navigation_timeout_ms = max(self.timeout_ms * 2, 60_000)
        if hasattr(page, "set_default_navigation_timeout"):
            page.set_default_navigation_timeout(navigation_timeout_ms)
        page.goto(url, wait_until="commit", timeout=navigation_timeout_ms)
        self._prepare_page(page)

    @staticmethod
    def _assert_safe_page(page: Any) -> None:
        lowered_url = page.url.lower()
        if "login" in lowered_url or "signin" in lowered_url:
            raise EngagementError("楽天ROOMのログイン状態が期限切れです。")
        password = page.locator('input[type="password"]').first
        try:
            if password.is_visible():
                raise EngagementError("楽天ROOMのログイン状態が期限切れです。")
        except EngagementError:
            raise
        except Exception:
            pass
        body_text = page.locator("body").inner_text(timeout=5_000)
        if CAPTCHA_PATTERN.search(body_text):
            raise EngagementError("楽天ROOMで画像認証が表示されたため停止しました。")

    @staticmethod
    def _action_elements(page: Any) -> list[Any]:
        locator = page.locator('button, [role="button"]')
        return [locator.nth(index) for index in range(min(locator.count(), 120))]

    def _follow_control(self, page: Any) -> tuple[Any | None, str]:
        follow_button = None
        for element in self._action_elements(page):
            try:
                if not element.is_visible():
                    continue
                text = " ".join(element.inner_text().split())
                label = " ".join((element.get_attribute("aria-label") or "").split())
            except Exception:
                continue
            combined = label or text
            if combined in {"フォロー中", "フォロー済み"}:
                return None, "already_following"
            if combined in {"フォロー", "フォローする"}:
                follow_button = element
                break
        if follow_button is None:
            return None, "follow_button_not_found"
        return follow_button, "follow_available"

    def _can_follow(self, page: Any) -> tuple[bool, str]:
        _button, status = self._follow_control(page)
        return status == "follow_available", status

    def _follow(self, page: Any) -> tuple[bool, str]:
        follow_button, status = self._follow_control(page)
        if follow_button is None:
            return False, status

        before = self._element_state(follow_button)
        follow_button.click()
        page.wait_for_timeout(800)
        after = self._element_state(follow_button)
        if after != before or "フォロー中" in " ".join(after):
            return True, "followed"
        return False, "follow_unverified"

    def _latest_like_button(self, page: Any) -> Any | None:
        like_buttons = page.locator('button:has([class*="rex-favorite-"])')
        try:
            like_buttons.first.wait_for(state="visible", timeout=self.timeout_ms)
        except Exception:
            return None

        for index in range(min(like_buttons.count(), 120)):
            element = like_buttons.nth(index)
            try:
                if not element.is_visible():
                    continue
            except Exception:
                continue
            return element
        return None

    def _can_like_latest(self, page: Any) -> tuple[bool, str]:
        element = self._latest_like_button(page)
        if element is None:
            return False, "latest_like_button_not_found"
        if "favorite-filled" in self._favorite_icon_class(element):
            return False, "latest_already_liked"
        return True, "latest_unliked"

    def _like(self, page: Any) -> tuple[bool, str]:
        element = self._latest_like_button(page)
        if element is None:
            return False, "latest_like_button_not_found"
        if "favorite-filled" in self._favorite_icon_class(element):
            return True, "already_liked_paired_post"
        before = self._element_state(element)
        element.click()
        page.wait_for_timeout(800)
        after = self._element_state(element)
        if "favorite-filled" in self._favorite_icon_class(element):
            return True, "liked"
        if after != before and "favorite-outline" not in after[3]:
            return True, "liked"
        return False, "like_unverified"

    @staticmethod
    def _favorite_icon_class(element: Any) -> str:
        try:
            icon = element.locator('[class*="rex-favorite-"]').first
            return (icon.get_attribute("class") or "").lower()
        except Exception:
            return ""

    @staticmethod
    def _element_state(element: Any) -> tuple[str, str, str, str]:
        try:
            root_class = (element.get_attribute("class") or "").lower()
            favorite_class = RoomEngagementDriver._favorite_icon_class(element)
            return (
                " ".join(element.inner_text().split()),
                " ".join((element.get_attribute("aria-label") or "").split()),
                (element.get_attribute("aria-pressed") or "").lower(),
                " ".join(part for part in (root_class, favorite_class) if part),
            )
        except Exception:
            return ("detached", "", "", "")


def discover_candidates(
    page: Any,
    search_urls: Iterable[str],
    *,
    exclude_ids: Iterable[str] = (),
    max_candidates: int | None = None,
) -> list[RoutineCandidate]:
    logger = logging.getLogger("room-engagement-worker")
    found: dict[str, RoutineCandidate] = {}
    excluded = set(exclude_ids)
    page.set_default_timeout(BROWSER_SEARCH_TIMEOUT_MS)
    if hasattr(page, "set_default_navigation_timeout"):
        page.set_default_navigation_timeout(BROWSER_SEARCH_TIMEOUT_MS)
    for index, search_url in enumerate(search_urls):
        if index >= MAX_DISCOVERY_SEARCH_URLS:
            break
        try:
            remaining = None if max_candidates is None else max_candidates - len(found)
            api_candidates = discover_candidates_from_api(
                search_url,
                exclude_ids=excluded,
                max_candidates=remaining,
            )
        except (requests.RequestException, ValueError, TypeError):
            api_candidates = []
        fresh_api_candidates = [candidate for candidate in api_candidates if candidate.id not in excluded]
        for candidate in fresh_api_candidates:
            found[candidate.id] = candidate
        if max_candidates is not None and len(found) >= max_candidates:
            break
        if fresh_api_candidates:
            continue

        try:
            page.goto(
                search_url,
                wait_until="domcontentloaded",
                timeout=BROWSER_SEARCH_TIMEOUT_MS,
            )
            submit_user_search(page)
            for _ in range(5):
                page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                page.wait_for_timeout(700)
            links = page.locator('a[href*="/items"]')
            for link_index in range(min(links.count(), 300)):
                link = links.nth(link_index)
                try:
                    href = urljoin(page.url, link.get_attribute("href") or "")
                    name = " ".join(link.inner_text().split())
                except Exception:
                    continue
                candidate = candidate_from_room_url(href, name)
                if candidate and candidate.id not in excluded:
                    found[candidate.id] = candidate
            model_links = page.locator('a[ng-click="goToUserRoom()"]')
            for link_index in range(min(model_links.count(), 300)):
                link = model_links.nth(link_index)
                try:
                    user = link.evaluate(
                        """element => {
                            const angular = window.angular;
                            if (!angular) return null;
                            const scope = angular.element(element).scope();
                            if (!scope || !scope.user) return null;
                            return {
                                username: scope.user.username,
                                fullname: scope.user.fullname,
                            };
                        }"""
                    )
                except Exception:
                    continue
                candidate = candidate_from_search_user(user)
                if candidate and candidate.id not in excluded:
                    found[candidate.id] = candidate
        except Exception as exc:
            logger.warning("Candidate browser discovery skipped index=%s error=%s", index, type(exc).__name__)
        if max_candidates is not None and len(found) >= max_candidates:
            break
    return list(found.values())


def submit_user_search(page: Any) -> bool:
    try:
        search_input = page.locator('input[name="search_keyword"]').first
        if not search_input.is_visible():
            return False
        search_input.press("Enter")
        page.wait_for_load_state("domcontentloaded", timeout=BROWSER_SEARCH_TIMEOUT_MS)
        page.wait_for_timeout(3_000)
        return True
    except Exception:
        return False


def sync_routine_page(
    page: Any,
    *,
    day: str,
    candidates: Iterable[RoutineCandidate],
    progress: dict[str, dict[str, bool]],
) -> None:
    payload = {
        "day": day,
        "candidates": [asdict(candidate) for candidate in candidates],
        "progress": progress,
        "storageKey": "rakutenRoomRoutine.v1",
    }
    page.goto(ROUTINE_URL, wait_until="domcontentloaded")
    page.evaluate(
        """
        payload => {
          let state;
          try {
            state = JSON.parse(localStorage.getItem(payload.storageKey) || "{}");
          } catch (_) {
            state = {};
          }
          state.candidates = Array.isArray(state.candidates) ? state.candidates : [];
          state.progress = state.progress && typeof state.progress === "object" ? state.progress : {};
          state.daily = state.daily && typeof state.daily === "object" ? state.daily : {};
          const existing = new Map(state.candidates.map(item => [item.id, item]));
          for (const item of payload.candidates) {
            existing.set(item.id, {...existing.get(item.id), ...item, source: "automated-routine"});
          }
          state.candidates = [...existing.values()];
          state.daily[payload.day] = payload.candidates.map(item => item.id);
          const now = new Date().toISOString();
          for (const [id, item] of Object.entries(payload.progress)) {
            state.progress[id] = state.progress[id] || {};
            if (item.followed) state.progress[id].followedAt = state.progress[id].followedAt || now;
            if (item.liked) state.progress[id].likedAt = state.progress[id].likedAt || now;
            if (item.followed || item.liked) state.progress[id].skippedAt = "";
          }
          state.createdAt = state.createdAt || now;
          localStorage.setItem(payload.storageKey, JSON.stringify(state));
        }
        """,
        payload,
    )


def configure_logging() -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler()],
    )


def write_and_publish_summary(summary: dict[str, Any], logger: logging.Logger) -> bool:
    SUMMARY_PATH.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        from room_progress_publisher import publish_progress

        publish_progress(summary)
        summary["published"] = True
        logger.info(
            "Public routine progress updated day=%s follow=%s like=%s completed=%s",
            summary.get("routine_date"),
            summary.get("followed"),
            summary.get("liked"),
            summary.get("completed"),
        )
    except Exception as exc:
        summary["published"] = False
        summary["publish_error"] = type(exc).__name__
        logger.error("Public routine progress update failed error=%s", type(exc).__name__)
    SUMMARY_PATH.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return bool(summary["published"])


def run(*, apply: bool, goal: int, min_delay: float, max_delay: float, headless: bool,
        now: datetime | None = None) -> int:
    configure_logging()
    logger = logging.getLogger("room-engagement-worker")
    current = (now or datetime.now().astimezone())
    day = routine_date(current)
    gate = engagement_start_gate(DATABASE_PATH, now=current, goal=goal)
    gate_status = str(gate["status"])
    if gate_status in {"not_due", "skipped", "already_complete", "busy"}:
        followed = int(gate.get("followed", 0))
        liked = int(gate.get("liked", 0))
        summary = {"routine_date": day, "policy_id": ENGAGEMENT_POLICY_ID,
                   "followed": followed, "liked": liked, "goal": goal,
                   "attempted": 0, "failures": 0, "completed": gate_status == "already_complete",
                   "status": gate_status, "skip_reason": gate.get("reason", "")}
        if not apply:
            return 0
        if gate_status == "busy":
            # Another owner is authoritative.  Do not release its claim,
            # overwrite its heartbeat, or publish an incomplete summary.
            logger.info("Engagement skipped because another owner is active")
            return 0
        final_status = "completed" if summary["completed"] else gate_status
        error_code = "" if final_status == "completed" else str(gate.get("reason", ""))
        if gate_status == "skipped":
            finish_engagement_state(
                DATABASE_PATH,
                routine_date=day,
                followed=followed,
                liked=liked,
                goal=goal,
                status="skipped",
                error_code=error_code,
                now=current,
            )
        sanitized_heartbeat(
            HEARTBEAT_PATH,
            role="engagement",
            status=final_status,
            routine_date=day,
            now=current,
            error_code=error_code,
        )
        return 0 if write_and_publish_summary(summary, logger) else 1
    sanitized_heartbeat(
        HEARTBEAT_PATH,
        role="engagement",
        status=gate_status,
        routine_date=day,
        now=current,
        error_code=str(gate.get("reason", "")),
    )
    source_candidates, search_urls = load_routine_sources()
    events = read_ledger()
    known_followed_ids = followed_candidate_ids(events)
    today_progress = state_progress(DATABASE_PATH, day)
    legacy_progress = progress_by_candidate(events, day=day)
    for candidate_id, item in legacy_progress.items():
        today_progress.setdefault(candidate_id, {"followed": False, "liked": False})
        today_progress[candidate_id]["followed"] |= item["followed"]
        today_progress[candidate_id]["liked"] |= item["liked"]
    followed, liked = progress_totals(today_progress)
    if followed >= goal and liked >= goal:
        logger.info("Daily engagement goal already complete follow=%s like=%s", followed, liked)
        if not apply:
            return 0
        completed_at = current
        finish_engagement_state(
            DATABASE_PATH,
            routine_date=day,
            followed=followed,
            liked=liked,
            goal=goal,
            status="completed",
            error_code="",
            now=completed_at,
        )
        sanitized_heartbeat(
            HEARTBEAT_PATH,
            role="engagement",
            status="completed",
            routine_date=day,
            now=completed_at,
        )
        summary = {
            "routine_date": day,
            "policy_id": ENGAGEMENT_POLICY_ID,
            "followed": followed,
            "liked": liked,
            "goal": goal,
            "attempted": 0,
            "failures": 0,
            "completed": True,
            "status": "completed",
            "error_code": "",
        }
        return 0 if write_and_publish_summary(summary, logger) else 1
    if not apply:
        logger.info(
            "Dry run day=%s candidates=%s follow=%s/%s like=%s/%s",
            day,
            len(source_candidates),
            followed,
            goal,
            liked,
            goal,
        )
        return 0
    if not PROFILE_DIR.exists():
        logger.error("ROOM browser profile is missing.")
        finish_engagement_state(DATABASE_PATH, routine_date=day, followed=followed, liked=liked,
                                goal=goal, status="needs_human", error_code="profile_missing", now=current)
        sanitized_heartbeat(HEARTBEAT_PATH, role="engagement", status="needs_human", routine_date=day,
                            now=current, error_code="profile_missing")
        return 1

    from playwright.sync_api import sync_playwright

    attempted: set[str] = set()
    known = {candidate.id: candidate for candidate in source_candidates}
    for candidate in candidates_from_events(events, day=day):
        known[candidate.id] = candidate
    queue = build_daily_candidate_queue(
        known.values(),
        today_progress,
        excluded_ids=known_followed_ids,
    )
    driver = RoomEngagementDriver()
    failures = 0
    run_error_code = ""
    needs_human = False
    try:
        profile_context = room_profile_lock(PROFILE_LOCK_PATH, timeout_seconds=0)
        profile_context.__enter__()
    except RoomProfileLockTimeout as exc:
        logger.info("Engagement skipped because ROOM profile is busy error=%s", type(exc).__name__)
        sanitized_heartbeat(HEARTBEAT_PATH, role="engagement", status="skipped", routine_date=day,
                            now=current, error_code="chrome_profile_busy")
        finish_engagement_state(DATABASE_PATH, routine_date=day, followed=followed, liked=liked,
                                goal=goal, status="skipped", error_code="chrome_profile_busy", now=current)
        summary = {"routine_date": day, "policy_id": ENGAGEMENT_POLICY_ID,
                   "followed": followed, "liked": liked, "goal": goal,
                   "attempted": 0, "failures": 0, "completed": False, "status": "skipped",
                   "skip_reason": "chrome_profile_busy"}
        return 0 if write_and_publish_summary(summary, logger) else 1
    try:
        with ExitStack() as stack:
            playwright = stack.enter_context(sync_playwright())
            context = playwright.chromium.launch_persistent_context(
                str(PROFILE_DIR),
                channel="chrome",
                headless=headless,
            )
            stack.callback(context.close)
            work_page = context.new_page()
            routine_page = context.new_page()
            initial_batch = list(today_progress)
            initial_batch.extend(
                candidate.id for candidate in queue if candidate.id not in initial_batch
            )
            batch_candidates = [known[candidate_id] for candidate_id in initial_batch[:goal] if candidate_id in known]
            try:
                sync_routine_page(
                    routine_page,
                    day=day,
                    candidates=batch_candidates,
                    progress=today_progress,
                )
            except Exception as exc:
                logger.warning("Routine page initial sync failed error=%s", type(exc).__name__)

            while followed < goal or liked < goal:
                candidate = next_candidate_for_goals(
                    queue,
                    attempted=attempted,
                    progress=today_progress,
                    followed=followed,
                    goal=goal,
                )
                if candidate is None:
                    completed_or_attempted_ids = set(today_progress)
                    completed_or_attempted_ids.update(known_followed_ids)
                    completed_or_attempted_ids.update(attempted)
                    discovered = discover_candidates(
                        work_page,
                        search_urls,
                        exclude_ids=completed_or_attempted_ids,
                        max_candidates=max(goal - followed, goal - liked),
                    )
                    for item in discovered:
                        known[item.id] = item
                        if item.id not in attempted and not (
                            today_progress.get(item.id, {}).get("followed")
                            and today_progress.get(item.id, {}).get("liked")
                        ):
                            queue.append(item)
                    candidate = next_candidate_for_goals(
                        queue,
                        attempted=attempted,
                        progress=today_progress,
                        followed=followed,
                        goal=goal,
                    )
                if candidate is None:
                    logger.error("Candidate pool was exhausted before reaching the daily goal.")
                    break

                attempted.add(candidate.id)
                candidate_progress = today_progress.get(candidate.id, {"followed": False, "liked": False})
                need_follow = followed < goal and not candidate_progress["followed"]
                need_like = liked < goal and not candidate_progress["liked"]
                try:
                    result = driver.engage(
                        work_page,
                        candidate,
                        need_follow=need_follow,
                        need_like=need_like,
                    )
                    event = {
                        "timestamp": datetime.now().astimezone().isoformat(),
                        "routine_date": day,
                        "candidate_id": candidate.id,
                        "room_url": candidate.url,
                        "followed": candidate_progress["followed"] or result.followed,
                        "liked": candidate_progress["liked"] or result.liked,
                        "follow_status": result.follow_status,
                        "like_status": result.like_status,
                    }
                    append_ledger_event(event)
                    record_engagement_action(
                        DATABASE_PATH, routine_date=day, candidate_id=candidate.id,
                        room_url=candidate.url, followed=event["followed"], liked=event["liked"],
                        follow_status=result.follow_status, like_status=result.like_status,
                    )
                    events.append(event)
                    # SQLite is authoritative for resumability; retain the
                    # legacy projection only as a compatibility supplement.
                    today_progress = state_progress(DATABASE_PATH, day)
                    legacy_progress = progress_by_candidate(events, day=day)
                    for progress_id, progress_item in legacy_progress.items():
                        today_progress.setdefault(progress_id, {"followed": False, "liked": False})
                        today_progress[progress_id]["followed"] |= progress_item["followed"]
                        today_progress[progress_id]["liked"] |= progress_item["liked"]
                    followed, liked = progress_totals(today_progress)
                    logger.info(
                        "Engagement progress candidate=%s follow=%s/%s like=%s/%s",
                        candidate.id,
                        followed,
                        goal,
                        liked,
                        goal,
                    )
                    if result.followed and not result.liked:
                        logger.error(
                            "Paired latest-post like did not complete candidate=%s; stopping before another follow",
                            candidate.id,
                        )
                        failures += 1
                        run_error_code = "paired_like_incomplete"
                        needs_human = True
                        break
                except EngagementError as exc:
                    logger.error("Engagement stopped candidate=%s error=%s", candidate.id, str(exc))
                    failures += 1
                    message = str(exc)
                    if "画像認証" in message or "CAPTCHA" in message.upper():
                        run_error_code = "captcha"
                        needs_human = True
                        break
                    if "ログイン状態" in message or "ログイン" in message:
                        run_error_code = "auth_required"
                        needs_human = True
                        break
                    run_error_code = "engagement_error"
                except Exception as exc:
                    logger.error(
                        "Engagement failed candidate=%s error=%s",
                        candidate.id,
                        type(exc).__name__,
                    )
                    failures += 1

                if followed < goal or liked < goal:
                    delay = random.uniform(min_delay, max_delay)
                    work_page.wait_for_timeout(int(delay * 1_000))

            final_ids = list(today_progress)
            final_candidates = [known[candidate_id] for candidate_id in final_ids if candidate_id in known]
            try:
                sync_routine_page(
                    routine_page,
                    day=day,
                    candidates=final_candidates,
                    progress=today_progress,
                )
                routine_page.reload(wait_until="domcontentloaded")
            except Exception as exc:
                logger.warning("Routine page final sync failed error=%s", type(exc).__name__)
    except Exception as exc:
        logger.error("Engagement worker stopped unexpectedly error=%s", type(exc).__name__)
        failures += 1
        run_error_code = "worker_error"
    finally:
        profile_context.__exit__(None, None, None)

    completed_at = datetime.now().astimezone()
    finish_engagement_state(
        DATABASE_PATH, routine_date=day, followed=followed, liked=liked, goal=goal,
        status=("completed" if followed >= goal and liked >= goal else ("needs_human" if needs_human else "partial")),
        error_code="" if followed >= goal and liked >= goal else (run_error_code or "goal_not_reached"),
        now=completed_at,
    )
    final_status = "completed" if followed >= goal and liked >= goal else ("needs_human" if needs_human else "partial")
    sanitized_heartbeat(HEARTBEAT_PATH, role="engagement", status=final_status, routine_date=day,
                        now=completed_at, error_code="" if final_status == "completed" else (run_error_code or "goal_not_reached"))
    summary = {
        "routine_date": day,
        "policy_id": ENGAGEMENT_POLICY_ID,
        "followed": followed,
        "liked": liked,
        "goal": goal,
        "attempted": len(attempted),
        "failures": failures,
        "completed": followed >= goal and liked >= goal,
        "status": final_status,
        "error_code": "" if final_status == "completed" else (run_error_code or "goal_not_reached"),
    }
    published = write_and_publish_summary(summary, logger)
    return 0 if summary["completed"] and published else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Automate the daily Rakuten ROOM follow/like routine.")
    parser.add_argument("--apply", action="store_true", help="Perform follow and like actions.")
    parser.add_argument("--goal", type=int, default=DAILY_GOAL)
    parser.add_argument("--min-delay", type=float, default=12.0)
    parser.add_argument("--max-delay", type=float, default=25.0)
    parser.add_argument("--headful", action="store_true")
    args = parser.parse_args()
    if not (1 <= args.goal <= DAILY_GOAL):
        parser.error(f"--goal must be between 1 and {DAILY_GOAL}")
    if args.min_delay < 0 or args.max_delay < args.min_delay:
        parser.error("Invalid delay range")
    return run(
        apply=args.apply,
        goal=args.goal,
        min_delay=args.min_delay,
        max_delay=args.max_delay,
        headless=not args.headful,
        now=datetime.now().astimezone(),
    )


if __name__ == "__main__":
    sys.exit(main())
