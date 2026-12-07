"""The Telegram channel (optional): talk to your agent from your phone.

Long-polls the Bot API with the standard library only. Messages from YOUR
chat id go into the inbox; everything in the outbox addressed to 'telegram'
is sent back, and approvals come with Approve / Deny buttons.

Setup: create a bot with @BotFather, then
    export AOH_TELEGRAM_TOKEN=123:abc
    export AOH_TELEGRAM_CHAT_ID=<your numeric chat id>   (message the bot, then
        open https://api.telegram.org/bot<token>/getUpdates to see it)
Messages from any other chat are ignored: the bot is yours alone.
"""
from __future__ import annotations

import asyncio
import json
import urllib.parse
import urllib.request

from aoh.config import Config
from aoh.permissions import resolve
from aoh.store import Store
from aoh.worker import ingest


class Telegram:
    def __init__(self, config: Config, log=print):
        self.api = f"https://api.telegram.org/bot{config.telegram_token}/"
        self.chat_id = str(config.telegram_chat_id)
        self.store = Store(config.db_path)          # used by the polling thread
        self.out_store = Store(config.db_path)      # used by the delivery thread
        self.log = log
        self.offset = 0

    def call(self, method: str, timeout: int = 40, **params):
        data = urllib.parse.urlencode({k: json.dumps(v) if isinstance(v, (dict, list)) else v
                                       for k, v in params.items()}).encode()
        with urllib.request.urlopen(self.api + method, data=data, timeout=timeout) as r:
            return json.loads(r.read())["result"]

    def poll_once(self):
        for update in self.call("getUpdates", offset=self.offset, timeout=25):
            self.offset = update["update_id"] + 1
            if "callback_query" in update:                       # an Approve / Deny button
                q = update["callback_query"]
                if str(q["message"]["chat"]["id"]) != self.chat_id:
                    continue
                verdict, approval_id = q["data"].split(":")
                result = resolve(self.store, int(approval_id), verdict == "approve")
                self.call("answerCallbackQuery", callback_query_id=q["id"], text=result)
                self.call("editMessageReplyMarkup", chat_id=self.chat_id,
                          message_id=q["message"]["message_id"], reply_markup={"inline_keyboard": []})
                continue
            msg = update.get("message") or {}
            if str(msg.get("chat", {}).get("id")) != self.chat_id or "text" not in msg:
                continue
            self.log(f"telegram: <- {msg['text'][:80]!r}")
            ingest(self.store, msg["text"], source="telegram")

    def deliver(self):
        for row in self.out_store.claim_outbox(("telegram",)):
            markup = {}
            if row["kind"] == "approval":
                markup = {"reply_markup": {"inline_keyboard": [[
                    {"text": "✅ Approve", "callback_data": f"approve:{row['ref']}"},
                    {"text": "⛔ Deny", "callback_data": f"deny:{row['ref']}"}]]}}
            self.call("sendMessage", chat_id=self.chat_id, text=row["text"][:4000], **markup)

    async def run(self):
        self.log("telegram: polling")
        loop = asyncio.get_running_loop()
        async def delivery_loop():
            while True:
                try:
                    await loop.run_in_executor(None, self.deliver)
                except Exception as e:
                    self.log(f"telegram: send failed: {e}")
                await asyncio.sleep(1)
        asyncio.create_task(delivery_loop())
        while True:
            try:
                await loop.run_in_executor(None, self.poll_once)
            except Exception as e:
                self.log(f"telegram: poll failed: {e}")
                await asyncio.sleep(5)
