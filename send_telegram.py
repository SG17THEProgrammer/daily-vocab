#!/usr/bin/env python3
"""Sends the message prepared by generate.py. Runs only AFTER the word has been
committed and pushed, so a word is never sent unless it is persisted."""
import os
import sys
from pathlib import Path

import requests

MESSAGE_FILE = Path(os.getenv("RUNNER_TEMP") or "/tmp") / "telegram_message.txt"

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

if not MESSAGE_FILE.exists():
    print("No new word today - nothing to send.")
    sys.exit(0)

resp = requests.post(
    f"https://api.telegram.org/bot{TOKEN}/sendMessage",
    data={"chat_id": CHAT_ID, "text": MESSAGE_FILE.read_text(encoding="utf-8")},
    timeout=30,
)

if resp.status_code == 200 and resp.json().get("ok"):
    print("Telegram message sent successfully!")
else:
    print(f"Telegram ERROR: {resp.status_code}\n{resp.text}")
    sys.exit(1)