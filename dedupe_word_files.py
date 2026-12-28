import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

WORDS_DIR = Path("words")

HEADING_WORD_RE = re.compile(r"^##\s+([^\r\n]+)", re.MULTILINE)
DATE_PREFIX_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")

ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
PARENS_RE = re.compile(r"\([^)]*\)")
MARKDOWN_WRAPPERS_RE = re.compile(r"[*_`~\"'“”‘’]+")
NON_WORD_EDGE_RE = re.compile(r"^[^a-z0-9]+|[^a-z0-9]+$")


@dataclass
class WordFileEntry:
    path: Path
    raw_heading: str
    normalized_word: str
    sort_key: tuple


def normalize_word(raw: str) -> str:
    text = unicodedata.normalize("NFKC", raw or "")
    text = ZERO_WIDTH_RE.sub("", text).strip().casefold().lower()
    text = PARENS_RE.sub("", text)
    text = MARKDOWN_WRAPPERS_RE.sub("", text)
    text = re.sub(r"\s+", "", text)
    return NON_WORD_EDGE_RE.sub("", text)


def extract_word_from_md(path: Path) -> tuple[str, str]:
    content = path.read_text(encoding="utf-8", errors="replace")
    match = HEADING_WORD_RE.search(content)
    if match:
        raw_word = match.group(1).strip()
        norm = normalize_word(raw_word)
        if norm:
            return raw_word, norm

    # Fallback if a file is missing the ## heading
    fallback_raw = path.stem
    return fallback_raw, normalize_word(fallback_raw)


def file_sort_key(path: Path) -> tuple:
    """Earliest date first (so the oldest entry is kept by default)."""
    m = DATE_PREFIX_RE.match(path.stem)
    if m:
        try:
            dt = datetime.strptime(m.group(1), "%Y-%m-%d")
            return (0, dt.timestamp(), path.name)
        except ValueError:
            pass
    return (1, path.stat().st_mtime, path.name)


def scan_word_files(words_dir: Path) -> dict[str, list[WordFileEntry]]:
    if not words_dir.exists():
        raise FileNotFoundError(f"Directory not found: {words_dir}")

    grouped: dict[str, list[WordFileEntry]] = defaultdict(list)
    for path in sorted(words_dir.glob("*.md")):
        raw_word, norm_word = extract_word_from_md(path)
        if not norm_word:
            continue
        grouped[norm_word].append(
            WordFileEntry(
                path=path,
                raw_heading=raw_word,
                normalized_word=norm_word,
                sort_key=file_sort_key(path),
            )
        )

    for entries in grouped.values():
        entries.sort(key=lambda e: e.sort_key)
    return grouped


def main():
    grouped = scan_word_files(WORDS_DIR)
    total_files = sum(len(v) for v in grouped.values())

    duplicate_groups = {w: entries for w, entries in grouped.items() if len(entries) > 1}
    files_to_delete: list[tuple[str, WordFileEntry, WordFileEntry]] = []

    for word, entries in sorted(duplicate_groups.items()):
        keeper = entries[0]
        for dup in entries[1:]:
            files_to_delete.append((word, keeper, dup))

    print(f"Scanned '{WORDS_DIR}': {total_files} markdown files across {len(grouped)} unique words.")
    print(f"Words with duplicates : {len(duplicate_groups)}")
    print(f"Duplicate files found : {len(files_to_delete)}\n")

    if not files_to_delete:
        print("No duplicate word files found. Nothing to delete.")
        return

    print("Duplicate Report (Reason -> Why it matched):")
    print("-" * 72)
    for word, keeper, dup in files_to_delete:
        if keeper.raw_heading == dup.raw_heading:
            reason = f"Exact same ## heading '{dup.raw_heading}' as {keeper.path.name}"
        elif keeper.raw_heading.lower() == dup.raw_heading.lower():
            reason = f"Case-only difference ('{dup.raw_heading}' vs '{keeper.raw_heading}' in {keeper.path.name})"
        else:
            reason = (
                f"Normalized match '{word}' "
                f"('{dup.raw_heading}' in {dup.path.name} vs '{keeper.raw_heading}' in {keeper.path.name})"
            )
        print(f"  KEEP   : {keeper.path.name}  (## {keeper.raw_heading})")
        print(f"  DELETE : {dup.path.name}  (## {dup.raw_heading})")
        print(f"  REASON : {reason}")
        print("-" * 72)

    answer = input(f"\nApprove deleting {len(files_to_delete)} duplicate file(s)? [y/N]: ").strip().lower()
    if answer not in ("y", "yes"):
        print("Cancelled. No files were deleted.")
        return

    deleted = 0
    for _, _, dup in files_to_delete:
        dup.path.unlink()
        deleted += 1
        print(f"Deleted: {dup.path}")

    print(f"\nDone. Removed {deleted} duplicate file(s).")


if __name__ == "__main__":
    main()