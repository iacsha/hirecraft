#!/usr/bin/env python3
"""
backfill_job_id.py - Add job_id to existing Obsidian company notes.

The dedup gate keys on job_id. Historical notes were written before that field
existed, so the index is only as good as this backfill makes it.

Usage:
  python backfill_job_id.py --dry-run    show what would change
  python backfill_job_id.py              write the changes

Only touches notes that have a posting_url and no job_id. Never overwrites an
existing job_id. Inserts the field directly after posting_url so the frontmatter
stays readable.
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_duplicate import job_id_from_url, load_config  # noqa: E402


def process(note: Path, write: bool):
    text = note.read_text(encoding="utf-8", errors="replace")
    if not text.startswith("---"):
        return None
    end = text.find("\n---", 3)
    if end == -1:
        return None

    lines = text[3:end].splitlines()
    if any(ln.strip().startswith("job_id:") for ln in lines):
        return None

    url = ""
    idx = -1
    for i, ln in enumerate(lines):
        if ln.strip().startswith("posting_url:"):
            url = ln.partition(":")[2].strip().strip("\"'")
            idx = i
            break
    if idx == -1:
        return None

    job_id = job_id_from_url(url)
    if not job_id:
        return ("no-id", note, url)

    if write:
        lines.insert(idx + 1, f"job_id: {job_id}")
        note.write_text("---" + "\n".join(lines) + text[end:], encoding="utf-8")
    return ("ok", note, job_id)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cfg = load_config()
    vault = Path(cfg["vault_companies"])
    if not vault.is_dir():
        print(f"ERROR: vault_companies not found: {vault}")
        return 2

    added, skipped = [], []
    for note in sorted(vault.rglob("*.md")):
        res = process(note, write=not args.dry_run)
        if res is None:
            continue
        (added if res[0] == "ok" else skipped).append(res)

    verb = "would add" if args.dry_run else "added"
    print(f"{verb} job_id to {len(added)} note(s):")
    for _, note, jid in added:
        print(f"  {jid:>14}  {note.relative_to(vault)}")

    if skipped:
        print(f"\nno id extractable from posting_url ({len(skipped)}):")
        for _, note, url in skipped:
            print(f"  {note.relative_to(vault)}  <- {url or '(empty)'}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
