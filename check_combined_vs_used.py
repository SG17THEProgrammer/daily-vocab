import asyncio
import os
import re
import json
import unicodedata
from pathlib import Path
from telethon import TelegramClient

from dotenv import load_dotenv

load_dotenv()

API_ID = os.getenv("API_ID")  
API_HASH = os.getenv("API_HASH")

SESSION_NAME = "session"
TARGET_CHAT_IDS_STR = os.getenv("TARGET_CHAT_IDS")
TARGET_CHAT_IDS = json.loads(TARGET_CHAT_IDS_STR)
USED_WORDS_FILE = Path("used_words.txt")


# 2 supported formats:
#   1. 🔤 plethora
#   2. 📘 Word: Arbitrator  (or Word: Arbitrator)
PATTERN_EMOJI = re.compile(r"🔤\s*([^\r\n]+)", re.UNICODE)
PATTERN_WORD_LABEL = re.compile(r"(?im)(?:📘\s*)?word\s*:\s*([^\r\n]+)")

ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
PARENS_RE = re.compile(r"\([^)]*\)")
MARKDOWN_WRAPPERS_RE = re.compile(r"[*_`~\"'“”‘’]+")
NON_WORD_EDGE_RE = re.compile(r"^[^a-z0-9]+|[^a-z0-9]+$")


def normalize_word(raw: str) -> str:
    text = unicodedata.normalize("NFKC", raw or "")
    text = ZERO_WIDTH_RE.sub("", text).strip().casefold().lower()
    text = PARENS_RE.sub("", text)
    text = MARKDOWN_WRAPPERS_RE.sub("", text)
    text = re.sub(r"\s+", "", text)
    return NON_WORD_EDGE_RE.sub("", text)


def extract_telegram_words(text: str) -> set[str]:
    if not text:
        return set()
    words = set()
    for pattern in (PATTERN_EMOJI, PATTERN_WORD_LABEL):
        for match in pattern.finditer(text):
            word = normalize_word(match.group(1))
            if word:
                words.add(word)
    return words


def load_used_words(path: Path) -> set[str]:
    if not path.exists():
        raise FileNotFoundError(f"Missing file: {path}")
    used = set()
    with path.open("r", encoding="utf-8") as f:
        for line in f:
            word = normalize_word(line)
            if word:
                used.add(word)
    return used


async def main():
    used_words = {normalize_word(w) for w in load_used_words(USED_WORDS_FILE) if normalize_word(w)}
    tg_words_by_chat: dict[int, set[str]] = {}

    async with TelegramClient(SESSION_NAME, API_ID, API_HASH) as client:
        for cid in TARGET_CHAT_IDS:
            entity = await client.get_entity(cid)
            found = set()
            async for msg in client.iter_messages(entity, reverse=True):
                if msg.action is not None:
                    continue
                text = (msg.raw_text or msg.message or "").lower()
                found.update(extract_telegram_words(text))
            tg_words_by_chat[cid] = found
            print(f"Chat {cid}: {len(found)} unique lowercase words")

    combined_tg_words = {w for s in tg_words_by_chat.values() for w in s}

    in_tg_not_in_used = sorted(combined_tg_words - used_words)
    in_used_not_in_tg = sorted(used_words - combined_tg_words)

    print(f"\nCombined Telegram unique words : {len(combined_tg_words)}")
    print(f"used_words.txt unique words    : {len(used_words)}")

    if not in_tg_not_in_used and not in_used_not_in_tg:
        print("\nMATCH: Both sets are identical (case-insensitive).")
        return

    if in_tg_not_in_used:
        print(f"\nIn Telegram (combined), NOT in used_words.txt ({len(in_tg_not_in_used)}):")
        for w in in_tg_not_in_used:
            chats_with_w = [cid for cid, s in tg_words_by_chat.items() if w in s]
            print(f"  - {w}  (in chats: {chats_with_w})")

    if in_used_not_in_tg:
        print(f"\nIn used_words.txt, NOT in Telegram (combined) ({len(in_used_not_in_tg)}):")
        for w in in_used_not_in_tg:
            print(f"  - {w}")


if __name__ == "__main__":
    asyncio.run(main())