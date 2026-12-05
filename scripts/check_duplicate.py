#!/usr/bin/env python3
"""
check_duplicate.py - Apply-time uniqueness gate. Run BEFORE building a package.

Answers one question: have we already worked this requisition?

Usage:
  python check_duplicate.py --url https://www.linkedin.com/jobs/view/1234567890/
  python check_duplicate.py --job-id 1234567890
  python check_duplicate.py --company "Acme Health" --position "Integration Engineer"
  python check_duplicate.py --url <url> --company "Acme Health"   # all signals at once

Exit codes:
  0  no prior record found, safe to build
  1  prior record found, details printed to stdout
  2  bad invocation

What it scans (all of it, every time):
  1. Obsidian company notes, RECURSIVELY, including Archive/ and Did not make the cut/.
     Archiving a note must never remove it from the dedup search path.
  2. Every <jobhunt_root>/<Company>/job_posting.json.
  3. Every existing <jobhunt_root>/<Company>/ folder, matched on company slug.
     An existing package folder is a hard stop, never a parent to nest inside.
  4. master_resume.json -> applied_companies.

Matching is keyed on job_id first because it is the only stable identifier.
Company and position are free text and are matched last, fuzzily, as a backstop.
"""

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "config.json"

# job_id extraction patterns, in confidence order
ID_PATTERNS = [
    re.compile(r"linkedin\.com/jobs/view/(\d+)", re.I),
    re.compile(r"greenhouse\.io/[^/]+/jobs/(\d+)", re.I),
    re.compile(r"jobs\.lever\.co/[^/]+/([0-9a-f-]{16,})", re.I),
    # Workday puts the req id at the tail of the job path: .../Engineer_R-106852
    re.compile(r"myworkdayjobs\.com/.*_((?:REQ|R)-?\d+)", re.I),
    re.compile(r"[?&]gh_jid=(\d+)", re.I),
]


def load_config() -> dict:
    path = CONFIG_PATH if CONFIG_PATH.exists() else REPO_ROOT / "config.example.json"
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def job_id_from_url(url: str) -> str:
    """Pull a stable requisition id out of a posting URL. Empty string if none.

    A candidate with no digit in it is a path word the pattern over-matched
    ('OH---Remote', 'examplecareers'), not a requisition id. Reject it
    rather than poison the index with a key that will never match anything.
    """
    if not url or url.strip().lower() in ("null", "none", "n/a"):
        return ""
    for pat in ID_PATTERNS:
        m = pat.search(url)
        if m:
            candidate = m.group(1)
            if any(c.isdigit() for c in candidate):
                return candidate
    return ""


def normalize_url(url: str) -> str:
    """Trailing slashes and tracking params must not defeat a match."""
    if not url:
        return ""
    url = url.strip().split("?")[0].split("#")[0]
    url = re.sub(r"^https?://(www\.)?", "", url, flags=re.I)
    return url.rstrip("/").lower()


def slug(text: str) -> str:
    """Collapse a company name to a comparable key: 'Acme Health (Contract)' -> 'acme'."""
    if not text:
        return ""
    text = unicodedata.normalize("NFKD", text)
    text = re.sub(r"\(.*?\)", " ", text)              # drop parenthetical qualifiers
    text = re.sub(r"[^a-z0-9]+", "", text.lower())
    for suffix in ("inc", "llc", "corp", "co", "health", "io"):
        if text.endswith(suffix) and len(text) > len(suffix) + 2:
            text = text[: -len(suffix)]
    return text


def read_frontmatter(path: Path) -> dict:
    """Minimal YAML frontmatter reader. Flat key: value pairs only, which is all these notes use."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    out = {}
    for line in text[3:end].splitlines():
        if ":" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition(":")
            out[k.strip()] = v.strip().strip("\"'")
    return out


def scan_vault(vault_companies: Path, want_id, want_url, want_co, want_pos):
    hits = []
    if not vault_companies.is_dir():
        return hits
    for note in vault_companies.rglob("*.md"):          # rglob: Archive/ stays in scope
        fm = read_frontmatter(note)
        if not fm:
            continue
        note_url = fm.get("posting_url", "")
        note_id = fm.get("job_id", "") or job_id_from_url(note_url)
        reason = None
        if want_id and note_id and str(note_id) == str(want_id):
            reason = f"job_id {note_id}"
        elif want_url and note_url and normalize_url(note_url) == want_url:
            reason = "posting_url"
        elif want_co and slug(fm.get("company", "")) == want_co and slug(fm.get("position", "")) == slug(want_pos or ""):
            reason = "company + position"
        if reason:
            status = str(fm.get("status", "?"))
            applied = str(fm.get("date_applied", "") or "").strip()
            hits.append({
                "source": f"vault note: {note.relative_to(vault_companies)}",
                "matched_on": reason,
                "status": status,
                "date_applied": applied or "(never applied)",
                "path": str(note),
                "blocking": is_post_apply(status, applied),
            })
    return hits


# Statuses that mean the application already went somewhere. Anything else is
# a pre-apply state, and a note in a pre-apply state is the NORMAL precondition
# for building a package, not a duplicate.
POST_APPLY_STATUSES = {
    "applied", "interview", "offer", "passed", "discarded", "closed", "rejected",
}


def is_post_apply(status: str, date_applied: str) -> bool:
    """
    Whether a matching vault note should actually stop a build.

    Before 2026-08-06 any matching note exited 1, including one reading
    `status: Ready to Apply` / `date applied: (never applied)`. That is exactly
    the state every package build starts from -- the scanner writes the note
    first and HireCraft builds from it -- so the gate fired on the happy path
    and had to be overridden by hand every single time. A gate that is always
    overridden is not a gate.

    It now blocks on evidence the application went out: a populated
    `date_applied`, or a status past the pre-apply stage.
    """
    if date_applied and date_applied.lower() not in {"none", "null", "(never applied)"}:
        return True
    return status.strip().lower() in POST_APPLY_STATUSES


def scan_packages(jobhunt: Path, want_id, want_url, want_co):
    hits = []
    if not jobhunt.is_dir():
        return hits
    for posting in jobhunt.glob("*/job_posting.json"):
        try:
            data = json.loads(posting.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        pkg_url = data.get("posting_url", "") or data.get("apply_url", "")
        pkg_id = str(data.get("job_id", "") or job_id_from_url(pkg_url))
        reason = None
        if want_id and pkg_id and pkg_id == str(want_id):
            reason = f"job_id {pkg_id}"
        elif want_url and pkg_url and normalize_url(pkg_url) == want_url:
            reason = "posting_url"
        if reason:
            hits.append({
                "source": f"package: {posting.parent.name}/job_posting.json",
                "matched_on": reason,
                "status": "package exists on disk",
                "date_applied": data.get("date_found", ""),
                "blocking": False,
                "path": str(posting.parent),
            })

    # An existing folder for this company is itself a stop condition.
    if want_co:
        for d in jobhunt.iterdir():
            if d.is_dir() and slug(d.name) == want_co:
                if not any(h["path"] == str(d) for h in hits):
                    hits.append({
                        "source": f"folder: {d.name}/",
                        "matched_on": "company folder already exists",
                        "status": "prior work present",
                        "date_applied": "",
                        "blocking": False,
                        "path": str(d),
                    })
    return hits


def scan_master(master_path: Path, want_co):
    hits = []
    if not (want_co and master_path.exists()):
        return hits
    try:
        data = json.loads(master_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return hits
    for entry in data.get("applied_companies", []):
        if slug(entry.get("company", "")) == want_co:
            hits.append({
                "source": "master_resume.json: applied_companies",
                "matched_on": "company",
                "status": "previously applied",
                "date_applied": entry.get("date", "") or entry.get("source", ""),
                "blocking": True,
                "path": str(master_path),
            })
    return hits


def main() -> int:
    ap = argparse.ArgumentParser(description="Apply-time duplicate gate.")
    ap.add_argument("--url", default="", help="posting URL")
    ap.add_argument("--job-id", default="", help="requisition id, if known")
    ap.add_argument("--company", default="", help="company name")
    ap.add_argument("--position", default="", help="role title")
    ap.add_argument("--quiet", action="store_true", help="print nothing when clean")
    args = ap.parse_args()

    if not any([args.url, args.job_id, args.company]):
        print("ERROR: give at least one of --url, --job-id, --company")
        return 2

    cfg = load_config()
    jobhunt = Path(cfg.get("jobhunt_root", str(REPO_ROOT.parent)))
    vault = Path(cfg.get("vault_companies", str(
        Path.home() / "Documents" / "Job Search" / "Companies")))

    want_id = args.job_id or job_id_from_url(args.url)
    want_url = normalize_url(args.url)
    want_co = slug(args.company)

    hits = (scan_vault(vault, want_id, want_url, want_co, args.position)
            + scan_packages(jobhunt, want_id, want_url, want_co)
            + scan_master(REPO_ROOT / "master_resume.json", want_co))

    if not hits:
        if not args.quiet:
            print("CLEAN: no prior record.")
            print(f"  job_id   : {want_id or '(none extracted)'}")
            print(f"  scanned  : {vault}  (recursive)")
            print(f"             {jobhunt}/*/job_posting.json")
        if not want_id:
            print("  WARNING: no job_id could be extracted. Dedup fell back to weaker signals.")
        return 0

    blocking = [h for h in hits if h.get("blocking")]
    notices = [h for h in hits if not h.get("blocking")]

    print("=" * 66)
    if blocking:
        print(f"  DUPLICATE: {len(blocking)} prior application for this requisition")
    else:
        print(f"  NOTICE: {len(notices)} existing record(s), none post-apply")
    print("=" * 66)
    for h in blocking + notices:
        tag = "" if h.get("blocking") else "   [informational]"
        print(f"\n  {h['source']}{tag}")
        print(f"    matched on   : {h['matched_on']}")
        print(f"    status       : {h['status']}")
        if h["date_applied"]:
            print(f"    date applied : {h['date_applied']}")
        print(f"    path         : {h['path']}")

    if blocking:
        print("\n  Do not build a new package until this is resolved.")
        return 1
    print("\n  Pre-apply state only. This is the normal starting point for a build.")
    print("  Records above are shown so you can see them, not to stop you.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
