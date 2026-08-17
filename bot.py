import discord
from discord import app_commands
from discord.ext import commands
import threading
import os
import sys
from typing import Optional

from config import log, Colors
from token_manager import (
    add_token, remove_token, get_all_tokens, mask_token, record_user
)
from quest_worker import (
    DiscordAPI, QuestAutocompleter, fetch_latest_build_number,
    is_enrolled, is_completed
)

runners: dict[str, QuestAutocompleter] = {}
stop_events: dict[str, threading.Event] = {}
threads: dict[str, threading.Thread] = {}

# Chỉ tài khoản Discord này được phép xem danh sách token.
ADMIN_USER_ID = 1390532560794292315


class QuestBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        await self.add_cog(QuestCog(self))
        await self.tree.sync()

    async def on_ready(self):
        log(f"Bot đã đăng nhập: {self.user} (ID: {self.user.id})", "ok")
        tokens = get_all_tokens()
        for user_id, data in tokens.items():
            if data.get("auto", False):
                success, msg = start_runner_for_token(user_id, data["token"])
                log(f"Auto-start {user_id}: {msg}", "info")


def start_runner_for_token(user_id: str, token: str) -> tuple[bool, str]:
    if user_id in runners and not stop_events.get(user_id, threading.Event()).is_set():
        return False, "Runner đã đang chạy"

    build_number = fetch_latest_build_number()
    api = DiscordAPI(token, build_number)
    stop_event = threading.Event()
    runner = QuestAutocompleter(api, stop_event)

    thread = threading.Thread(target=runner.run, daemon=True, name=f"quest-{user_id[:8]}")
    thread.start()

    runners[user_id] = runner
    stop_events[user_id] = stop_event
    threads[user_id] = thread
    return True, "Đã start"


def stop_runner_for_token(user_id: str) -> tuple[bool, str]:
    if user_id not in stop_events:
        return False, "Runner không tồn tại"
    if stop_events[user_id].is_set():
        return False, "Runner đã dừng"
    stop_events[user_id].set()
    return True, "Đã gửi tín hiệu dừng"


class QuestCog(commands.Cog):
    def __init__(self, bot: QuestBot):
        self.bot = bot

    @app_commands.command(name="add_token", description="Thêm Discord user token để auto-complete quest")
    @app_commands.describe(token="Discord user token")
    async def add_token_cmd(self, interaction: discord.Interaction, token: str):
        record_user(interaction.user.id, str(interaction.user), "add_token")
        await interaction.response.defer(ephemeral=True)
        success, msg, user_id = add_token(token)
        if success and user_id:
            start_success, start_msg = start_runner_for_token(user_id, token)
            await interaction.followup.send(f"{msg}\n{start_msg}", ephemeral=True)
        else:
            await interaction.followup.send(msg, ephemeral=True)

    @app_commands.command(name="remove_token", description="Xóa token khỏi danh sách quản lý")
    @app_commands.describe(user_id="User ID của token cần xóa")
    async def remove_token_cmd(self, interaction: discord.Interaction, user_id: str):
        record_user(interaction.user.id, str(interaction.user), "remove_token")
        stop_runner_for_token(user_id)
        if remove_token(user_id):
            runners.pop(user_id, None)
            stop_events.pop(user_id, None)
            threads.pop(user_id, None)
            await interaction.response.send_message(f"Đã xóa token `{user_id}`", ephemeral=True)
        else:
            await interaction.response.send_message(f"Không tìm thấy token `{user_id}`", ephemeral=True)

    @app_commands.command(name="list_tokens", description="Liệt kê token đang quản lý")
    async def list_tokens_cmd(self, interaction: discord.Interaction):
        if interaction.user.id != ADMIN_USER_ID:
            await interaction.response.send_message(
                "Bạn không có quyền sử dụng lệnh này.", ephemeral=True
            )
            return
        record_user(interaction.user.id, str(interaction.user), "list_tokens")
        tokens = get_all_tokens()
        if not tokens:
            await interaction.response.send_message("Không có token nào", ephemeral=True)
            return
        lines = []
        for uid, data in tokens.items():
            running = "RUNNING" if uid in runners and not stop_events.get(uid, threading.Event()).is_set() else "STOPPED"
            masked = mask_token(data["token"])
            lines.append(f"{running} `{uid}` | {data['username']} | {masked}")
        await interaction.response.send_message(
            "**Token đang quản lý:**\n" + "\n".join(lines),
            ephemeral=True
        )

    @app_commands.command(name="status", description="Xem trạng thái quest của token")
    @app_commands.describe(user_id="User ID (để trống để xem tất cả)")
    async def status_cmd(self, interaction: discord.Interaction, user_id: Optional[str] = None):
        record_user(interaction.user.id, str(interaction.user), "status")
        await interaction.response.defer(ephemeral=True)
        tokens = get_all_tokens()
        if not tokens:
            await interaction.followup.send("Không có token nào", ephemeral=True)
            return

        if user_id:
            if user_id not in tokens:
                await interaction.followup.send(f"Không tìm thấy token `{user_id}`", ephemeral=True)
                return
            tokens_to_check = {user_id: tokens[user_id]}
        else:
            tokens_to_check = tokens

        msg_parts = []
        for uid, data in tokens_to_check.items():
            running = "RUNNING" if uid in runners and not stop_events.get(uid, threading.Event()).is_set() else "STOPPED"
            try:
                build_number = fetch_latest_build_number()
                api = DiscordAPI(data["token"], build_number)
                r = api.get("/quests/@me")
                if r.status_code == 200:
                    quests = r.json().get("quests", [])
                    total = len(quests)
                    enrolled = sum(1 for q in quests if is_enrolled(q))
                    completed = sum(1 for q in quests if is_completed(q))
                    msg_parts.append(
                        f"{running} **{data['username']}** (`{uid}`)\n"
                        f"  Tổng: {total} | Đã nhận: {enrolled} | Hoàn thành: {completed}"
                    )
                else:
                    msg_parts.append(f"{running} **{data['username']}** (`{uid}`)\n  Lỗi API: HTTP {r.status_code}")
            except Exception as e:
                msg_parts.append(f"{running} **{data['username']}** (`{uid}`)\n  Lỗi: {e}")

        await interaction.followup.send("\n".join(msg_parts), ephemeral=True)

    @app_commands.command(name="start", description="Bắt đầu auto-complete quest cho token")
    @app_commands.describe(user_id="User ID (để trống để start tất cả)")
    async def start_cmd(self, interaction: discord.Interaction, user_id: Optional[str] = None):
        record_user(interaction.user.id, str(interaction.user), "start")
        await interaction.response.defer(ephemeral=True)
        tokens = get_all_tokens()
        if not tokens:
            await interaction.followup.send("Không có token nào", ephemeral=True)
            return

        if user_id:
            if user_id not in tokens:
                await interaction.followup.send(f"Không tìm thấy token `{user_id}`", ephemeral=True)
                return
            success, msg = start_runner_for_token(user_id, tokens[user_id]["token"])
            await interaction.followup.send(f"Token `{user_id}`: {msg}", ephemeral=True)
        else:
            results = []
            for uid, data in tokens.items():
                success, msg = start_runner_for_token(uid, data["token"])
                results.append(f"`{uid}`: {msg}")
            await interaction.followup.send("\n".join(results), ephemeral=True)

    @app_commands.command(name="stop", description="Dừng auto-complete quest cho token")
    @app_commands.describe(user_id="User ID (để trống để dừng tất cả)")
    async def stop_cmd(self, interaction: discord.Interaction, user_id: Optional[str] = None):
        record_user(interaction.user.id, str(interaction.user), "stop")
        if user_id:
            success, msg = stop_runner_for_token(user_id)
            await interaction.response.send_message(f"Token `{user_id}`: {msg}", ephemeral=True)
        else:
            for uid in list(stop_events.keys()):
                stop_runner_for_token(uid)
            await interaction.response.send_message("Đã dừng tất cả runner", ephemeral=True)


def get_bot_token() -> str:
    token = os.getenv("DISCORD_BOT_TOKEN", "").strip()
    if token:
        return token

    # Simple .env fallback; no third-party dotenv dependency required.
    if os.path.exists(".env"):
        try:
            with open(".env", "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    key, value = line.split("=", 1)
                    if key.strip() == "DISCORD_BOT_TOKEN":
                        token = value.strip().strip("\"'")
                        if token:
                            return token
        except OSError:
            pass

    if os.path.exists(".token.bot"):
        try:
            with open(".token.bot", "r", encoding="utf-8") as f:
                token = f.read().strip()
            if token:
                return token
        except OSError:
            pass

    log("Không tìm thấy DISCORD_BOT_TOKEN. Đặt biến môi trường hoặc .env", "error")
    sys.exit(1)


def main():
    token = get_bot_token()
    bot = QuestBot()
    bot.run(token)


if __name__ == "__main__":
    main()
