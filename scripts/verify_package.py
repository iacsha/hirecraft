#!/usr/bin/env python3
"""
verify_package.py: Prove a generated application package says what the source said.

Usage:
    python verify_package.py <CompanyFolder> [CompanyFolder ...]

Why this exists
---------------
apply.py reports success on exit code and file size. Both lied once already:
cover_letter_builder.py's unconditional lines[3:] silently ate the opening two
paragraphs of any headerless draft, and the PDF still built, still looked like a
cover letter, and still reported OK. Never verify a generated document by exit
code or byte count. Extract the text and compare it to the source.

Checks performed
----------------
  1. All expected PDFs exist and are non-trivial.
  2. Cover letter: every source paragraph's opening clause survives into the PDF.
     This is the direct regression test for the truncation bug.
  3. Cover letter: word count against the WORKFLOW spec (~230 target, 280 cap).
  4. Resume (ATS + designed): every experience entry, every job title, the key
     project title and each education line appear in the extracted text.
  5. Honesty scan: flags forbidden strings anywhere in any generated PDF.
     Em dashes always; your own patterns from honesty_patterns.json (see
     honesty_patterns.example.json), e.g. claims your work history cannot back.

Exit code is 0 only when every check passes for every company given.
"""

import re
import sys
import json
from pathlib import Path

from pypdf import PdfReader

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
CONFIG_PATH = REPO_ROOT / "config.json"

with open(CONFIG_PATH, encoding="utf-8") as f:
    _cfg = json.load(f)

NAME_SLUG = _cfg["name_slug"]
JOBHUNT = Path(_cfg["jobhunt_root"])

# Strings that must never appear in a generated document. The em dash is
# built in. Everything else is personal: it depends on what your own work
# history can and cannot back, so it lives in honesty_patterns.json at the repo
# root (gitignored). Copy honesty_patterns.example.json to start.
HONESTY_PATH = REPO_ROOT / "honesty_patterns.json"
FORBIDDEN = [
    ("\u2014", "em dash (no em dashes in any generated document)"),
]
if HONESTY_PATH.exists():
    with open(HONESTY_PATH, encoding="utf-8") as f:
        for entry in json.load(f):
            FORBIDDEN.append((entry["pattern"].lower(), entry["reason"]))
else:
    print(f"NOTE: {HONESTY_PATH.name} not found; honesty scan checks em dashes only.")

COVER_WORD_TARGET = 230
COVER_WORD_CAP = 280

# Packages whose cover letter is a deliberate long-form letter rather than the
# short draft the default cap was written for, keyed by company folder name:
#   "cover_cap_overrides": {"Acme Health": 520}
# in config.json. Recording the exception keeps it a decision rather than a
# failure someone learns to ignore.
COVER_CAP_OVERRIDE = _cfg.get("cover_cap_overrides", {})


def extract(pdf_path):
    reader = PdfReader(str(pdf_path))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


# Typographic ligatures the PDF text layer emits as single codepoints.
# Without folding these, any source phrase containing "fi", "ff", "fl" and
# friends fails a literal match and the check reports content loss that is not
# there. "certified", "field", "identified" and "buffalo" all tripped this.
LIGATURES = {
    "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl",
    "ﬃ": "ffi", "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st",
}

# Hyphen and space variants that differ between the source text and the PDF
# text layer but carry no semantic difference.
PUNCT = {
    "’": "'", "‘": "'", "“": '"', "”": '"',
    "‑": "-", "‐": "-", "–": "-", "−": "-",
    "­": "", "​": "", " ": " ",
}


def norm(s):
    """Fold ligatures, punctuation variants and whitespace so PDF line wrapping
    and font shaping do not cause false negatives when matching a source phrase.

    Note: U+2014 (em dash) is deliberately NOT folded here. It must stay visible
    so the honesty scan can catch it."""
    for src, dst in LIGATURES.items():
        s = s.replace(src, dst)
    for src, dst in PUNCT.items():
        s = s.replace(src, dst)
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def check_cover(folder, results):
    draft = folder / "cover_letter_draft.txt"
    pdf = folder / f"{NAME_SLUG}-Cover-Letter.pdf"

    if not draft.exists():
        results.append(("SKIP", "cover letter", "no draft"))
        return
    if not pdf.exists():
        results.append(("FAIL", "cover letter", "PDF not produced"))
        return

    source = draft.read_text(encoding="utf-8")
    paras = [p for p in source.split("\n\n") if p.strip()]
    text = norm(extract(pdf))

    missing = []
    for i, p in enumerate(paras, 1):
        # First 60 chars of each paragraph is enough to prove it survived.
        probe = norm(p)[:60]
        if probe not in text:
            missing.append(f"para {i}: '{probe[:45]}...'")

    if missing:
        results.append(("FAIL", "cover letter paragraphs",
                        f"{len(missing)}/{len(paras)} missing from PDF -> " + " | ".join(missing)))
    else:
        results.append(("PASS", "cover letter paragraphs",
                        f"all {len(paras)} paragraphs present in extracted text"))

    words = len(source.split())
    cap = COVER_CAP_OVERRIDE.get(folder.name, COVER_WORD_CAP)
    note = " [long-form exception]" if cap != COVER_WORD_CAP else ""
    if words > cap:
        results.append(("FAIL", "cover letter length",
                        f"{words} words, over the {cap} hard cap{note}"))
    else:
        delta = words - COVER_WORD_TARGET
        results.append(("PASS", "cover letter length",
                        f"{words} words (target {COVER_WORD_TARGET}, cap {cap}, {delta:+d}){note}"))


def check_resume(folder, results):
    content_file = folder / "resume_content.json"
    with open(content_file, encoding="utf-8") as f:
        content = json.load(f)

    targets = []
    for exp in content["experience"]:
        targets.append(("job title", exp["title"]))
        for b in exp["bullets"]:
            targets.append(("bullet", b))
    if "key_project" in content:
        targets.append(("key project", content["key_project"]["title"]))
        for b in content["key_project"].get("bullets", []):
            targets.append(("project bullet", b))
    for ed in content.get("education", []):
        targets.append(("education", ed["title"]))
    for para in content.get("summary", []):
        targets.append(("summary", para))

    for label, filename in (("ATS", f"{NAME_SLUG}-Resume.pdf"),
                            ("designed", f"{NAME_SLUG}-Resume-Designed.pdf")):
        pdf = folder / filename
        if not pdf.exists():
            results.append(("FAIL", f"resume ({label})", "PDF not produced"))
            continue
        text = norm(extract(pdf))
        missing = []
        for kind, value in targets:
            probe = norm(value)[:55]
            if probe not in text:
                missing.append(f"{kind}: '{probe[:40]}...'")
        if missing:
            results.append(("FAIL", f"resume ({label})",
                            f"{len(missing)}/{len(targets)} source items missing -> "
                            + " | ".join(missing[:6])))
        else:
            results.append(("PASS", f"resume ({label})",
                            f"all {len(targets)} source items present in extracted text"))


def check_honesty(folder, results):
    hits = []
    for pdf in sorted(folder.glob("*.pdf")):
        text = extract(pdf).lower()
        for needle, why in FORBIDDEN:
            if needle in text:
                hits.append(f"{pdf.name}: {why}")
    if hits:
        results.append(("FAIL", "honesty scan", " | ".join(hits)))
    else:
        results.append(("PASS", "honesty scan",
                        f"{len(FORBIDDEN)} forbidden patterns, none found in any PDF"))


def verify(company):
    folder = JOBHUNT / company
    print(f"\n{'=' * 68}")
    print(f"  VERIFY | {company}")
    print(f"{'=' * 68}")

    if not folder.exists():
        print(f"  [X] folder not found: {folder}")
        return False

    results = []
    check_resume(folder, results)
    check_cover(folder, results)
    check_honesty(folder, results)

    ok = True
    for status, name, detail in results:
        mark = {"PASS": "[OK]", "FAIL": "[X] ", "SKIP": "[--]"}[status]
        print(f"  {mark} {name}: {detail}")
        if status == "FAIL":
            ok = False
    return ok


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    all_ok = True
    for company in sys.argv[1:]:
        if not verify(company):
            all_ok = False
    print(f"\n{'=' * 68}")
    print("  RESULT:", "ALL PACKAGES VERIFIED" if all_ok else "VERIFICATION FAILED")
    print(f"{'=' * 68}")
    sys.exit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
