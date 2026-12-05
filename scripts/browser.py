"""
browser.py: find a Chromium-family browser and print HTML to PDF with it.

cover_letter_builder.py and resume_builder_ats.py render HTML to PDF through a
headless browser. Any Chromium-family browser works: Microsoft Edge, Google
Chrome or Chromium, on Windows, Linux or macOS.

Set HIRECRAFT_BROWSER to the full path of the browser binary to skip discovery.
"""

import os
import shutil
import subprocess
from pathlib import Path

CANDIDATES = [
    # Windows
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    # macOS
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
]

PATH_NAMES = [
    "msedge", "microsoft-edge", "microsoft-edge-stable",
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome",
]


def find_browser():
    """Return the path of a Chromium-family browser, or None."""
    env = os.environ.get("HIRECRAFT_BROWSER")
    if env:
        return env if os.path.exists(env) else None
    for c in CANDIDATES:
        if os.path.exists(c):
            return c
    for name in PATH_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return None


def html_to_pdf(html_path, pdf_out, timeout=40):
    """Print an HTML file to PDF headlessly. Returns the CompletedProcess.

    Raises RuntimeError when no browser is found or no PDF is produced. A PDF
    left over from an earlier run is removed first, so it can never be
    mistaken for fresh output.
    """
    browser = find_browser()
    if not browser:
        raise RuntimeError(
            "No Chromium-family browser found (Edge, Chrome or Chromium). "
            "Install one or set HIRECRAFT_BROWSER to its full path.")

    if os.path.exists(pdf_out):
        os.remove(pdf_out)

    cmd = [browser, "--headless", "--disable-gpu",
           "--run-all-compositor-stages-before-draw",
           f"--print-to-pdf={pdf_out}", "--print-to-pdf-no-header", "--no-margins"]
    # Chromium refuses to start as root without this (containers, CI).
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        cmd.append("--no-sandbox")
    cmd.append(Path(html_path).resolve().as_uri())

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if not os.path.exists(pdf_out):
        raise RuntimeError(
            f"{browser} produced no PDF.\n  stderr: {result.stderr.strip()}")
    return result
