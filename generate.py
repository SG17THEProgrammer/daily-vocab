#!/usr/bin/env python3
"""
Daily vocabulary generator.

Guarantees:
  * used_words.txt is the source of truth. A word is only accepted if it is
    not in that file (after normalisation) and, optionally, not from the same
    word family (rhapsody / rhapsodic, persevere / perseverance ...).
  * If no unique word can be found, the script exits with an error and NOTHING
    is written or sent. A duplicate can never fall through to Telegram.
  * The word is claimed in used_words.txt immediately, before anything else.
  * Telegram is NOT sent from here. send_telegram.py runs after the git push.
"""
import json
import os
import random
import re
import sys
import time
import unicodedata
from datetime import date
from pathlib import Path

# -------------------------
# CONFIG
# -------------------------
MODEL = "openai/gpt-oss-120b"
MAX_ATTEMPTS = 25            # LLM calls before giving up
BLOCK_WORD_FAMILIES = True   # also reject derived forms of used words

USED_WORDS_FILE = Path("used_words.txt")
WORDS_DIR = Path("words")
MESSAGE_FILE = Path(os.getenv("RUNNER_TEMP") or "/tmp") / "telegram_message.txt"

# -------------------------
# NORMALISATION (same rules as dedupe_word_files.py / check_combined_vs_used.py)
# -------------------------
ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
PARENS_RE = re.compile(r"\([^)]*\)")
MARKDOWN_WRAPPERS_RE = re.compile(r"[*_`~\"'“”‘’]+")
NON_WORD_EDGE_RE = re.compile(r"^[^a-z0-9]+|[^a-z0-9]+$")
HEADING_WORD_RE = re.compile(r"^##\s+([^\r\n]+)", re.MULTILINE)
VALID_WORD_RE = re.compile(r"^[A-Za-z][A-Za-z'\-]{2,}$")


def normalize_word(raw: str) -> str:
    text = unicodedata.normalize("NFKC", raw or "")
    text = ZERO_WIDTH_RE.sub("", text).strip().casefold().lower()
    text = PARENS_RE.sub("", text)
    text = MARKDOWN_WRAPPERS_RE.sub("", text)
    text = re.sub(r"\s+", "", text)
    return NON_WORD_EDGE_RE.sub("", text)


# Crude suffix stripper: enough to catch rhapsody/rhapsodic, rigor/rigorous,
# persevere/perseverance, exasperate/exasperated, tranquil/tranquility, etc.
_SUFFIXES = sorted(
    [
        "ication", "ations", "ation", "ating", "ated", "ates", "iness", "ously", "ively", "ingly", "ities",
        "ness", "ment", "less", "ious", "ence", "ance", "ful", "ous", "ive", "ity",
        "ize", "ise", "ing", "ent", "ant", "ate", "ary", "ory", "ion", "ic", "al",
        "ed", "er", "or", "ly", "es", "s", "y", "e",
    ],
    key=len,
    reverse=True,
)


def stem(word: str) -> str:
    w = normalize_word(word)
    for _ in range(3):
        for suf in _SUFFIXES:
            if w.endswith(suf) and len(w) - len(suf) >= 4:
                w = w[: -len(suf)]
                break
        else:
            break
    return w


def duplicate_reason(word, used_norm, used_stems):
    """Return a human-readable reason if `word` must be rejected, else None."""
    n = normalize_word(word)
    if not n:
        return "empty word"
    if n in used_norm:
        return "exact duplicate"
    if BLOCK_WORD_FAMILIES:
        s = stem(n)
        if s in used_stems:
            return f"same word family as '{used_stems[s]}'"
    return None


# -------------------------
# used_words.txt  (source of truth)
# -------------------------
def append_used_word(word: str) -> None:
    word = normalize_word(word)
    needs_newline = False
    if USED_WORDS_FILE.exists() and USED_WORDS_FILE.stat().st_size > 0:
        with open(USED_WORDS_FILE, "rb") as f:
            f.seek(-1, os.SEEK_END)
            needs_newline = f.read(1) != b"\n"
    with open(USED_WORDS_FILE, "a", encoding="utf-8") as f:
        if needs_newline:  # file was hand-edited without a trailing newline
            f.write("\n")
        f.write(word + "\n")


def read_used_file() -> list:
    if not USED_WORDS_FILE.exists():
        return []
    lines = USED_WORDS_FILE.read_text(encoding="utf-8").splitlines()
    return [n for n in (normalize_word(l) for l in lines) if n]


def archive_words() -> list:
    out = []
    for p in sorted(WORDS_DIR.glob("*.md")):
        m = HEADING_WORD_RE.search(p.read_text(encoding="utf-8", errors="replace"))
        if m:
            n = normalize_word(m.group(1))
            if n:
                out.append(n)
    return out


def load_used_words() -> set:
    """used_words.txt, plus any word found in words/*.md that is missing from it
    (those get written back so the file stays complete)."""
    from_file = set(read_used_file())
    missing = [w for w in dict.fromkeys(archive_words()) if w not in from_file]
    for w in missing:
        append_used_word(w)
        print(f"Synced missing word into used_words.txt: {w}")
    return from_file | set(missing)


# -------------------------
# PROMPTS (get more constrained the more attempts fail)
# -------------------------
ENTRY_SHAPE = """{
  "word": "",
  "meaning": "",
  "example": "",
  "difficulty": "",
  "pronunciation": "",
  "synonymn": [],
  "antonymn": []
}"""

LETTERS = "abcdefghijklmnoprstuvw"
POS = ["noun", "verb", "adjective", "adverb"]
THEMES = [
    "emotions and feelings", "science and nature", "law and politics",
    "art, music and literature", "business and work", "food and travel",
    "technology", "history", "psychology and behaviour", "everyday social life",
    "health and the body", "weather and landscape",
]


def build_prompt(attempt: int, used_words: set, rejected: list) -> str:
    tier = 0 if attempt < 3 else 1 if attempt < 6 else 2 if attempt < 10 else 3
    rnd = random.Random()

    p = ["You are an English vocabulary coach helping me improve my English day by day.", ""]
    if tier == 3:
        p += [
            "Generate 8 DIFFERENT English vocabulary words as candidates.",
            "Return ONLY valid JSON in this exact format:",
            '{"candidates": [' + ENTRY_SHAPE + ", ...8 entries...]}",
        ]
    else:
        p += [
            "Generate exactly ONE English vocabulary word.",
            "Return ONLY valid JSON in this exact format:",
            ENTRY_SHAPE,
        ]

    p += [
        "",
        "Rules:",
        "- Do not include markdown or any text outside the JSON.",
        "- Make example sentences realistic and conversational.",
        "- Give at least 3-4 synonymn and 3-4 antonymn.",
        "- The word must be a single English word (no spaces).",
        "- NEVER use a word from the ALREADY USED list below, and NEVER use any form of one",
        "  (no plural, tense, -ly, -ness, -ity, -ic, -ous or noun/adjective/verb variant of those words).",
    ]

    if tier >= 1:
        p.append(f"- The word must start with the letter '{rnd.choice(LETTERS).upper()}'.")
        p.append(f"- The word should be mainly used as a {rnd.choice(POS)}.")
    if tier >= 2:
        p.append(f"- Pick a word related to: {rnd.choice(THEMES)}.")
        p.append("- Prefer a less common but genuinely useful word; avoid overused word-list staples.")

    if rejected:
        p += ["", "REJECTED earlier in this run (do not repeat): " + ", ".join(rejected)]
    p += ["", "ALREADY USED words: " + ", ".join(sorted(used_words))]
    return "\n".join(p)


# -------------------------
# LLM CALL + PARSING
# -------------------------
def make_groq_asker():
    from openai import OpenAI  # imported lazily so the logic can be tested offline

    client = OpenAI(
        api_key=os.getenv("GROQ_API_KEY"),
        base_url="https://api.groq.com/openai/v1",
    )

    def ask(prompt: str, attempt: int) -> str:
        resp = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "user", "content": prompt}],
            temperature=1,
        )
        return resp.choices[0].message.content

    return ask


def parse_candidates(raw: str) -> list:
    text = re.sub(r"```(?:json)?", "", raw or "").strip()
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1:
        raise ValueError("no JSON object in response")
    data = json.loads(text[start : end + 1])
    if isinstance(data, dict) and isinstance(data.get("candidates"), list):
        return data["candidates"]
    if isinstance(data, dict):
        return [data]
    raise ValueError("unexpected JSON shape")


def validate_entry(e: dict) -> dict:
    for k in ("word", "meaning", "example", "difficulty", "pronunciation", "synonymn", "antonymn"):
        if k not in e:
            raise ValueError(f"missing field '{k}'")
    word = str(e["word"]).strip()
    if not VALID_WORD_RE.match(word):
        raise ValueError(f"invalid word {word!r}")
    for k in ("synonymn", "antonymn"):
        if not isinstance(e[k], list) or len([x for x in e[k] if str(x).strip()]) < 3:
            raise ValueError(f"'{k}' needs at least 3 entries")
    out = dict(e)
    out["word"] = word.lower()
    out["synonymn"] = [str(x).strip() for x in e["synonymn"] if str(x).strip()]
    out["antonymn"] = [str(x).strip() for x in e["antonymn"] if str(x).strip()]
    return out


# -------------------------
# CORE: keep asking until a genuinely new word comes back
# -------------------------
def pick_unique_word(used_words: set, ask, sleep: float = 2.0):
    used_norm = set(used_words)
    used_stems = {stem(w): w for w in used_norm if stem(w)}
    rejected = []

    for attempt in range(MAX_ATTEMPTS):
        prompt = build_prompt(attempt, used_norm, rejected)
        try:
            candidates = parse_candidates(ask(prompt, attempt))
        except Exception as e:  # API error, bad JSON, rate limit ...
            print(f"[attempt {attempt + 1}/{MAX_ATTEMPTS}] request/parse error: {e}")
            time.sleep(sleep)
            continue

        for raw_entry in candidates:
            try:
                entry = validate_entry(raw_entry)
            except (ValueError, TypeError, AttributeError) as e:
                print(f"[attempt {attempt + 1}] skipped invalid entry: {e}")
                continue

            reason = duplicate_reason(entry["word"], used_norm, used_stems)
            if reason:
                print(f"[attempt {attempt + 1}] rejected '{entry['word']}': {reason}")
                n = normalize_word(entry["word"])
                if n not in rejected:
                    rejected.append(n)
                continue

            print(f"[attempt {attempt + 1}] accepted '{entry['word']}'")
            return entry

    return None


# -------------------------
# OUTPUT
# -------------------------
def render_markdown(e: dict) -> str:
    return f"""# Word of the Day

## {e['word']}

### Meaning
{e['meaning']}

### Example
{e['example']}

### Difficulty
{e['difficulty']}

### Pronunciation
{e['pronunciation']}

### Synonymn
{", ".join(e['synonymn'])}

### Antonymn
{", ".join(e['antonymn'])}

"""


def render_telegram(e: dict) -> str:
    return f"""
📘 Word of the Day

🔤 {e['word']}

📖 Meaning: {e['meaning']}

✏️ Example: {e['example']}

🛞 Difficulty : {e['difficulty']}

🔈 Pronunciation : {e['pronunciation']}

🧮 Synonymn : {", ".join(e['synonymn'])}

🔁 Antonymn : {", ".join(e['antonymn'])}

"""


def main() -> int:
    today = str(date.today())
    out_file = WORDS_DIR / f"{today}.md"
    MESSAGE_FILE.unlink(missing_ok=True)

    # A second run on the same day must not burn another word or re-send.
    # (To regenerate on purpose, delete today's words/*.md first.)
    if out_file.exists():
        print(f"{out_file} already exists - nothing to do.")
        return 0

    used = load_used_words()
    print(f"{len(used)} words already used.")

    entry = pick_unique_word(used, make_groq_asker())
    if entry is None:
        print(
            f"ERROR: no unique word found after {MAX_ATTEMPTS} attempts. "
            "Nothing was written or sent.",
            file=sys.stderr,
        )
        return 1

    # 1) Claim the word first, so it can never be handed out again.
    append_used_word(entry["word"])

    # 2) Archive file.
    WORDS_DIR.mkdir(exist_ok=True)
    out_file.write_text(render_markdown(entry), encoding="utf-8")
    print(f"Created {out_file}")

    # 3) Message for send_telegram.py (runs only after the git push succeeded).
    MESSAGE_FILE.write_text(render_telegram(entry), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())