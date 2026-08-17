import json
import os
import time
from typing import Optional

from config import log
from quest_worker import DiscordAPI, fetch_latest_build_number

TOKEN_FILE = "token.json"
USERS_FILE = "users.json"


def _load_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _save_json(path: str, data: dict):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def load_tokens() -> dict:
    tokens = _load_json(TOKEN_FILE)
    return tokens


def save_tokens(tokens: dict):
    _save_json(TOKEN_FILE, tokens)


def record_user(user_id: int | str, username: str, command: str):
    """Remember bot users without storing their Discord authentication token."""
    uid = str(user_id)
    users = _load_json(USERS_FILE)
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    entry = users.get(uid, {
        "user_id": uid,
        "username": username,
        "first_seen": now,
        "last_seen": now,
        "usage_count": 0,
        "commands_used": [],
    })
    entry["username"] = username
    entry["last_seen"] = now
    entry["usage_count"] = int(entry.get("usage_count", 0)) + 1
    commands = entry.get("commands_used", [])
    if command not in commands:
        commands.append(command)
    entry["commands_used"] = commands
    users[uid] = entry
    _save_json(USERS_FILE, users)


def add_token(token: str) -> tuple[bool, str, Optional[str]]:
    build_number = fetch_latest_build_number()
    api = DiscordAPI(token, build_number)
    try:
        r = api.get("/users/@me")
        if r.status_code == 200:
            user = r.json()
            user_id = str(user["id"])
            username = f"{user['username']}#{user.get('discriminator', '0')}"
            tokens = load_tokens()
            if user_id in tokens:
                return False, "Token này đã tồn tại", user_id
            tokens[user_id] = {
                "token": token,
                "username": username,
                "auto": True,
                "added_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            save_tokens(tokens)
            return True, f"Đã thêm {username} ({user_id})", user_id
        if r.status_code == 401:
            return False, "Token không hợp lệ (401)", None
        return False, f"Lỗi xác thực: HTTP {r.status_code}", None
    except Exception as e:
        return False, f"Lỗi kết nối: {e}", None


def remove_token(user_id: str) -> bool:
    tokens = load_tokens()
    if user_id in tokens:
        del tokens[user_id]
        save_tokens(tokens)
        return True
    return False


def get_token(user_id: str) -> Optional[str]:
    entry = load_tokens().get(user_id)
    return entry.get("token") if entry else None


def get_all_tokens() -> dict:
    return load_tokens()


def mask_token(token: str) -> str:
    if len(token) > 8:
        return token[:4] + "..." + token[-4:]
    return token[:4] + "..."
