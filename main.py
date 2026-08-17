#!/usr/bin/env python3
"""
CTDOTEAM - Discord Quest Auto-Completer MULTI-THREAD
Cày tất cả nhiệm vụ cùng lúc - Zenith Studio Edition
"""

import requests
import time
import json
import random
import sys
import os
import re
import base64
import traceback
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from typing import Optional, List, Dict
import queue

# ── Config ─────────────────────────────────────────────────────────────────────
API_BASE = "https://discord.com/api/v9"
POLL_INTERVAL = 30          # seconds between quest scans
HEARTBEAT_INTERVAL = 15     # seconds between heartbeat calls
AUTO_ACCEPT = True
LOG_PROGRESS = True
DEBUG = False
MAX_WORKERS = 5             # Số luồng tối đa chạy cùng lúc

SUPPORTED_TASKS = [
    "WATCH_VIDEO",
    "PLAY_ON_DESKTOP",
    "STREAM_ON_DESKTOP",
    "PLAY_ACTIVITY",
    "WATCH_VIDEO_ON_MOBILE",
]


# ── Logging ────────────────────────────────────────────────────────────────────
class Colors:
    RESET  = "\033[0m"
    GREEN  = "\033[92m"
    YELLOW = "\033[93m"
    RED    = "\033[91m"
    CYAN   = "\033[96m"
    BOLD   = "\033[1m"
    DIM    = "\033[2m"
    PURPLE = "\033[95m"


def log(msg: str, level: str = "info"):
    ts = datetime.now().strftime("%H:%M:%S")
    prefix = {
        "info":     f"{Colors.CYAN}[INFO]{Colors.RESET}",
        "ok":       f"{Colors.GREEN}[  OK]{Colors.RESET}",
        "warn":     f"{Colors.YELLOW}[WARN]{Colors.RESET}",
        "error":    f"{Colors.RED}[ ERR]{Colors.RESET}",
        "progress": f"{Colors.DIM}[PROG]{Colors.RESET}",
        "debug":    f"{Colors.DIM}[DBG ]{Colors.RESET}",
        "thread":   f"{Colors.PURPLE}[THRD]{Colors.RESET}",
    }.get(level, f"[{level.upper()}]")

    if level == "debug" and not DEBUG:
        return
    if LOG_PROGRESS or level != "progress":
        print(f"{Colors.DIM}{ts}{Colors.RESET} {prefix} {msg}")


# ── Build number fetcher ───────────────────────────────────────────────────────
def fetch_latest_build_number() -> int:
    FALLBACK = 504649
    try:
        log("Đang lấy build number...", "info")
        ua = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        r = requests.get("https://discord.com/app", headers={"User-Agent": ua}, timeout=15)
        if r.status_code != 200:
            return FALLBACK

        scripts = re.findall(r'/assets/([a-f0-9]+)\.js', r.text)
        if not scripts:
            return FALLBACK

        for asset_hash in scripts[-5:]:
            try:
                ar = requests.get(
                    f"https://discord.com/assets/{asset_hash}.js",
                    headers={"User-Agent": ua}, timeout=15
                )
                m = re.search(r'buildNumber["\s:]+["\s]*(\d{5,7})', ar.text)
                if m:
                    return int(m.group(1))
            except:
                continue
        return FALLBACK
    except:
        return FALLBACK


def make_super_properties(build_number: int) -> str:
    obj = {
        "os": "Windows",
        "browser": "Discord Client",
        "release_channel": "stable",
        "client_version": "1.0.9175",
        "os_version": "10.0.26100",
        "os_arch": "x64",
        "app_arch": "x64",
        "system_locale": "en-US",
        "browser_user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 discord/1.0.9175 Chrome/128.0.6613.186 "
            "Electron/32.2.7 Safari/537.36"
        ),
        "browser_version": "32.2.7",
        "client_build_number": build_number,
        "native_build_number": 59498,
        "client_event_source": None,
    }
    return base64.b64encode(json.dumps(obj).encode()).decode()


# ── HTTP helpers ───────────────────────────────────────────────────────────────
class DiscordAPI:
    def __init__(self, token: str, build_number: int):
        self.token = token
        self.session = requests.Session()
        ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 discord/1.0.9175 Chrome/128.0.6613.186 "
            "Electron/32.2.7 Safari/537.36"
        )
        sp = make_super_properties(build_number)
        self.session.headers.update({
            "Authorization": token,
            "Content-Type": "application/json",
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
            "User-Agent": ua,
            "X-Super-Properties": sp,
            "X-Discord-Locale": "en-US",
            "X-Discord-Timezone": "Asia/Ho_Chi_Minh",
            "Origin": "https://discord.com",
            "Referer": "https://discord.com/channels/@me",
        })

    def get(self, path: str, **kwargs) -> requests.Response:
        url = f"{API_BASE}{path}"
        r = self.session.get(url, **kwargs)
        return r

    def post(self, path: str, payload: Optional[dict] = None, **kwargs) -> requests.Response:
        url = f"{API_BASE}{path}"
        r = self.session.post(url, json=payload, **kwargs)
        return r

    def validate_token(self) -> bool:
        try:
            r = self.get("/users/@me")
            if r.status_code == 200:
                user = r.json()
                log(f"Đăng nhập: {Colors.BOLD}{user.get('username', '?')}{Colors.RESET}", "ok")
                return True
            else:
                log(f"Token không hợp lệ ({r.status_code})", "error")
                return False
        except Exception as e:
            log(f"Lỗi: {e}", "error")
            return False


# ── Quest helpers ─────────────────────────────────────────────────────────────
def _get(d: Optional[dict], *keys):
    if d is None:
        return None
    for k in keys:
        if k in d:
            return d[k]
    return None


def get_task_config(quest: dict) -> Optional[dict]:
    cfg = quest.get("config", {})
    return _get(cfg, "taskConfig", "task_config", "taskConfigV2", "task_config_v2")


def get_quest_name(quest: dict) -> str:
    cfg = quest.get("config", {})
    msgs = cfg.get("messages", {})
    name = _get(msgs, "questName", "quest_name")
    if name:
        return name.strip()
    game = _get(msgs, "gameTitle", "game_title")
    if game:
        return game.strip()
    app_name = cfg.get("application", {}).get("name")
    if app_name:
        return app_name
    return f"Quest#{quest.get('id', '?')[:8]}"


def get_expires_at(quest: dict) -> Optional[str]:
    cfg = quest.get("config", {})
    return _get(cfg, "expiresAt", "expires_at")


def get_user_status(quest: dict) -> dict:
    us = _get(quest, "userStatus", "user_status")
    return us if isinstance(us, dict) else {}


def is_completable(quest: dict) -> bool:
    expires = get_expires_at(quest)
    if expires:
        try:
            exp_dt = datetime.fromisoformat(expires.replace("Z", "+00:00"))
            if exp_dt <= datetime.now(timezone.utc):
                return False
        except:
            pass

    tc = get_task_config(quest)
    if not tc or "tasks" not in tc:
        return False

    tasks = tc["tasks"]
    return any(tasks.get(t) is not None for t in SUPPORTED_TASKS)


def is_enrolled(quest: dict) -> bool:
    us = get_user_status(quest)
    return bool(_get(us, "enrolledAt", "enrolled_at"))


def is_completed(quest: dict) -> bool:
    us = get_user_status(quest)
    return bool(_get(us, "completedAt", "completed_at"))


def get_task_type(quest: dict) -> Optional[str]:
    tc = get_task_config(quest)
    if not tc or "tasks" not in tc:
        return None
    for t in SUPPORTED_TASKS:
        if tc["tasks"].get(t) is not None:
            return t
    return None


def get_seconds_needed(quest: dict) -> int:
    tc = get_task_config(quest)
    task_type = get_task_type(quest)
    if not tc or not task_type:
        return 0
    return tc["tasks"][task_type].get("target", 0)


def get_seconds_done(quest: dict) -> float:
    task_type = get_task_type(quest)
    if not task_type:
        return 0
    us = get_user_status(quest)
    progress = us.get("progress", {})
    return progress.get(task_type, {}).get("value", 0)


def get_enrolled_at(quest: dict) -> Optional[str]:
    us = get_user_status(quest)
    return _get(us, "enrolledAt", "enrolled_at")


# ── Quest Worker (Chạy trong luồng riêng) ─────────────────────────────────────
class QuestWorker:
    def __init__(self, api: DiscordAPI, quest: dict):
        self.api = api
        self.quest = quest
        self.completed = False
        self.error = None

    def run(self):
        """Chạy hoàn thành quest trong luồng riêng"""
        name = get_quest_name(self.quest)
        qid = self.quest["id"]
        task_type = get_task_type(self.quest)

        if not task_type:
            log(f" {name} - Task không hỗ trợ", "warn")
            return

        log(f" [THREAD] Bắt đầu: {Colors.BOLD}{name}{Colors.RESET} ({task_type})", "thread")

        try:
            if task_type in ("WATCH_VIDEO", "WATCH_VIDEO_ON_MOBILE"):
                self._complete_video()
            elif task_type in ("PLAY_ON_DESKTOP", "STREAM_ON_DESKTOP"):
                self._complete_heartbeat()
            elif task_type == "PLAY_ACTIVITY":
                self._complete_activity()
            else:
                log(f"️ {name} - Task không hỗ trợ: {task_type}", "warn")
                return

            self.completed = True
            log(f" [THREAD] Hoàn thành: {Colors.BOLD}{name}{Colors.RESET}", "thread")

        except Exception as e:
            self.error = str(e)
            log(f" [THREAD] Lỗi {name}: {e}", "error")

    def _complete_video(self):
        """Hoàn thành WATCH_VIDEO"""
        name = get_quest_name(self.quest)
        qid = self.quest["id"]
        seconds_needed = get_seconds_needed(self.quest)
        seconds_done = get_seconds_done(self.quest)
        enrolled_at_str = get_enrolled_at(self.quest)

        if enrolled_at_str:
            enrolled_ts = datetime.fromisoformat(enrolled_at_str.replace("Z", "+00:00")).timestamp()
        else:
            enrolled_ts = time.time()

        log(f" Video: {name} ({seconds_done:.0f}/{seconds_needed}s)", "thread")

        speed = 10
        max_future = 15

        while seconds_done < seconds_needed:
            max_allowed = (time.time() - enrolled_ts) + max_future
            diff = max_allowed - seconds_done
            timestamp = seconds_done + speed

            if diff >= speed:
                try:
                    r = self.api.post(f"/quests/{qid}/video-progress", {
                        "timestamp": min(seconds_needed, timestamp + random.random())
                    })
                    if r.status_code == 200:
                        body = r.json()
                        if body.get("completed_at"):
                            return
                        seconds_done = min(seconds_needed, timestamp)
                        log(f"  [{name}] {seconds_done:.0f}/{seconds_needed}s", "progress")
                    elif r.status_code == 429:
                        retry_after = r.json().get("retry_after", 5)
                        time.sleep(retry_after + 1)
                        continue
                except:
                    pass

            if timestamp >= seconds_needed:
                break
            time.sleep(2)

        try:
            self.api.post(f"/quests/{qid}/video-progress", {"timestamp": seconds_needed})
        except:
            pass

    def _complete_heartbeat(self):
        """Hoàn thành PLAY_ON_DESKTOP / STREAM_ON_DESKTOP"""
        name = get_quest_name(self.quest)
        qid = self.quest["id"]
        task_type = get_task_type(self.quest)
        seconds_needed = get_seconds_needed(self.quest)
        seconds_done = get_seconds_done(self.quest)

        pid = random.randint(1000, 30000)
        log(f" {task_type}: {name} (còn {max(0, int(seconds_needed - seconds_done))}s)", "thread")

        while seconds_done < seconds_needed:
            try:
                r = self.api.post(f"/quests/{qid}/heartbeat", {
                    "stream_key": f"call:0:{pid}",
                    "terminal": False,
                })

                if r.status_code == 200:
                    body = r.json()
                    progress_data = body.get("progress", {})
                    if progress_data and task_type in progress_data:
                        seconds_done = progress_data[task_type].get("value", seconds_done)
                    log(f"  [{name}] {seconds_done:.0f}/{seconds_needed}s", "progress")

                    if body.get("completed_at") or seconds_done >= seconds_needed:
                        return

                elif r.status_code == 429:
                    retry_after = r.json().get("retry_after", 10)
                    time.sleep(retry_after + 1)
                    continue

            except:
                pass

            time.sleep(HEARTBEAT_INTERVAL)

        try:
            self.api.post(f"/quests/{qid}/heartbeat", {
                "stream_key": f"call:0:{pid}",
                "terminal": True,
            })
        except:
            pass

    def _complete_activity(self):
        """Hoàn thành PLAY_ACTIVITY"""
        name = get_quest_name(self.quest)
        qid = self.quest["id"]
        seconds_needed = get_seconds_needed(self.quest)
        seconds_done = get_seconds_done(self.quest)

        log(f"️ Activity: {name} (còn {max(0, int(seconds_needed - seconds_done))}s)", "thread")
        stream_key = "call:0:1"

        while seconds_done < seconds_needed:
            try:
                r = self.api.post(f"/quests/{qid}/heartbeat", {
                    "stream_key": stream_key,
                    "terminal": False,
                })

                if r.status_code == 200:
                    body = r.json()
                    progress_data = body.get("progress", {})
                    if progress_data and "PLAY_ACTIVITY" in progress_data:
                        seconds_done = progress_data["PLAY_ACTIVITY"].get("value", seconds_done)
                    log(f"  [{name}] {seconds_done:.0f}/{seconds_needed}s", "progress")

                    if body.get("completed_at") or seconds_done >= seconds_needed:
                        break

                elif r.status_code == 429:
                    retry_after = r.json().get("retry_after", 10)
                    time.sleep(retry_after + 1)
                    continue

            except:
                pass

            time.sleep(HEARTBEAT_INTERVAL)

        try:
            self.api.post(f"/quests/{qid}/heartbeat", {
                "stream_key": stream_key,
                "terminal": True,
            })
        except:
            pass


# ── Core logic ─────────────────────────────────────────────────────────────────
class QuestAutocompleter:
    def __init__(self, api: DiscordAPI):
        self.api = api
        self.completed_ids: set = set()
        self.threads = []

    # ── Fetch quests ───────────────────────────────────────────────────────────
    def fetch_quests(self) -> list:
        try:
            r = self.api.get("/quests/@me")
            if r.status_code == 200:
                data = r.json()
                if isinstance(data, dict):
                    return data.get("quests", [])
                elif isinstance(data, list):
                    return data
                return []
            elif r.status_code == 429:
                retry_after = r.json().get("retry_after", 10)
                log(f"Rate limit – chờ {retry_after}s", "warn")
                time.sleep(retry_after)
                return self.fetch_quests()
            else:
                log(f"Lỗi fetch: {r.status_code}", "warn")
                return []
        except Exception as e:
            log(f"Error fetching quests: {e}", "error")
            return []

    # ── Auto-accept ────────────────────────────────────────────────────────────
    def enroll_quest(self, quest: dict) -> bool:
        name = get_quest_name(quest)
        qid = quest["id"]

        for attempt in range(1, 4):
            try:
                r = self.api.post(f"/quests/{qid}/enroll", {
                    "location": 11,
                    "is_targeted": False,
                    "metadata_raw": None,
                    "metadata_sealed": None,
                    "traffic_metadata_raw": quest.get("traffic_metadata_raw"),
                    "traffic_metadata_sealed": quest.get("traffic_metadata_sealed"),
                })

                if r.status_code == 429:
                    retry_after = r.json().get("retry_after", 5)
                    time.sleep(retry_after + 1)
                    continue

                if r.status_code in (200, 201, 204):
                    log(f" Đã nhận: {Colors.BOLD}{name}{Colors.RESET}", "ok")
                    return True

                return False

            except:
                return False

        return False

    def auto_accept(self, quests: list) -> list:
        if not AUTO_ACCEPT:
            return quests

        unaccepted = [
            q for q in quests
            if not is_enrolled(q) and not is_completed(q) and is_completable(q)
        ]

        if not unaccepted:
            return quests

        log(f" Tìm thấy {len(unaccepted)} quest chưa nhận", "info")

        for q in unaccepted:
            self.enroll_quest(q)
            time.sleep(1)

        time.sleep(2)
        return self.fetch_quests()

    # ── Process all quests in parallel ────────────────────────────────────────
    def process_all_quests(self, quests: list):
        """Xử lý tất cả quest cùng lúc với đa luồng"""
        actionable = [
            q for q in quests
            if is_enrolled(q) and not is_completed(q) and is_completable(q)
            and q.get("id") not in self.completed_ids
        ]

        if not actionable:
            log(" Không có quest nào cần hoàn thành", "info")
            return

        log(f" Bắt đầu {len(actionable)} quest cùng lúc với {MAX_WORKERS} luồng!", "info")

        # Tạo worker cho từng quest
        workers = []
        for q in actionable:
            worker = QuestWorker(self.api, q)
            workers.append(worker)

        # Chạy đa luồng
        with ThreadPoolExecutor(max_workers=min(MAX_WORKERS, len(workers))) as executor:
            futures = {executor.submit(w.run): w for w in workers}

            for future in as_completed(futures):
                worker = futures[future]
                try:
                    future.result()
                    if worker.completed:
                        self.completed_ids.add(worker.quest["id"])
                        log(f" Hoàn thành: {Colors.BOLD}{get_quest_name(worker.quest)}{Colors.RESET}", "ok")
                except Exception as e:
                    log(f" Lỗi khi chạy thread: {e}", "error")

        log(f" Hoàn thành {len([w for w in workers if w.completed])}/{len(workers)} quest!", "ok")

    # ── Main loop ──────────────────────────────────────────────────────────────
    def run(self):
        log("=" * 60, "info")
        log(f"{Colors.BOLD}{Colors.PURPLE}Discord Quest Auto-Completer MULTI-THREAD v4.0{Colors.RESET}", "info")
        log(f" Auto-accept: {' BẬT' if AUTO_ACCEPT else ' TẮT'}", "info")
        log(f" Số luồng: {Colors.BOLD}{MAX_WORKERS}{Colors.RESET}", "info")
        log(f" Poll interval: {POLL_INTERVAL}s", "info")
        log("=" * 60, "info")

        cycle = 0
        while True:
            cycle += 1
            log(f"──  Quét lần #{cycle} ──", "info")

            quests = self.fetch_quests()
            total = len(quests)

            if not quests:
                log(" Không có quest nào", "info")
            else:
                enrolled_count = sum(1 for q in quests if is_enrolled(q))
                completed_count = sum(1 for q in quests if is_completed(q))
                completable_count = sum(1 for q in quests if is_completable(q))

                log(
                    f" Tổng: {total} |  Enrolled: {enrolled_count} | "
                    f"️ Completed: {completed_count} |  Completable: {completable_count}",
                    "info"
                )

                # Auto-accept
                quests = self.auto_accept(quests)

                # Process all quests in parallel
                self.process_all_quests(quests)

            log(f"\n Chờ {POLL_INTERVAL}s... (Ctrl+C để dừng)\n", "info")
            time.sleep(POLL_INTERVAL)


# ── Entry point ────────────────────────────────────────────────────────────────
def main():
    print(f"""
{Colors.BOLD}{Colors.PURPLE}╔══════════════════════════════════════════════╗
║     Discord Quest Auto-Completer v4.0       ║
║   CÀY ALL NHIỆM VỤ CÙNG LÚC             ║
║   Multi-Thread - Tăng tốc 5x             ║
╚══════════════════════════════════════════════╝{Colors.RESET}
""")

    if len(sys.argv) > 1:
        token = sys.argv[1].strip()
    elif os.path.exists(".token"):
        with open(".token", "r") as f:
            token = f.read().strip()
        log(" Đọc token từ file .token", "info")
    else:
        token = input(f"{Colors.BOLD} Nhập Discord Token: {Colors.RESET}").strip()

    if not token:
        log(" Token trống – thoát.", "error")
        sys.exit(1)

    build_number = fetch_latest_build_number()
    api = DiscordAPI(token, build_number)

    if not api.validate_token():
        sys.exit(1)

    completer = QuestAutocompleter(api)

    try:
        completer.run()
    except KeyboardInterrupt:
        print()
        log("⏹️ Đã dừng.", "info")
        sys.exit(0)


if __name__ == "__main__":
    main()