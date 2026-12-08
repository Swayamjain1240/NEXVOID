"""The architecture PDF: `docs/08-architecture.md` -> `docs/architecture.pdf`.

`docs/02` §3 asks for "a one-page architecture PDF exported from the architecture document".
No TeX engine is installed on the machine this project was built on (`docs/19`), so
`pandoc -o foo.pdf` cannot work: pandoc writes standalone HTML here and headless Chrome's
`--print-to-pdf` renders it. Same source, one fewer dependency than a TeX distribution for a
document that is read on screen anyway.

Run:  python scripts/build_pdf.py [--source docs/08-architecture.md] [--out docs/architecture.pdf]

The script fails loudly when pandoc or a Chrome build is missing, rather than leaving an old
PDF in place looking current.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
]

STYLE = """
@page { size: A4; margin: 16mm 14mm 18mm; }
body { font: 10.5pt/1.55 -apple-system, "Segoe UI", Roboto, sans-serif; color: #16181d; }
h1 { font-size: 19pt; margin: 0 0 6pt; border-bottom: 2px solid #16181d; padding-bottom: 4pt; }
h2 { font-size: 13.5pt; margin: 16pt 0 4pt; page-break-after: avoid; }
h3 { font-size: 11.5pt; margin: 12pt 0 3pt; page-break-after: avoid; }
p, li { orphans: 3; widows: 3; }
code, pre { font-family: "Cascadia Mono", Consolas, monospace; font-size: 9pt; }
pre { background: #f4f5f7; padding: 6pt 8pt; border-left: 3px solid #c8ccd4;
      overflow-wrap: break-word; white-space: pre-wrap; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0; font-size: 9pt;
        font-variant-numeric: tabular-nums; }
th, td { border: 1px solid #c8ccd4; padding: 3pt 5pt; text-align: left; vertical-align: top; }
th { background: #eef0f3; }
blockquote { margin: 6pt 0; padding-left: 8pt; border-left: 3px solid #c8ccd4; color: #3c414b; }
hr { border: none; border-top: 1px solid #d8dce3; margin: 12pt 0; }
a { color: #16181d; text-decoration: none; }
"""


def find_chrome() -> str:
    for candidate in CHROME_CANDIDATES:
        if Path(candidate).exists():
            return candidate
    found = shutil.which("chrome") or shutil.which("google-chrome") or shutil.which("msedge")
    if found:
        return found
    raise SystemExit("no Chrome/Edge build found; install one or export the PDF from a browser")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", default="docs/08-architecture.md")
    parser.add_argument("--out", default="docs/architecture.pdf")
    options = parser.parse_args(argv)

    pandoc = shutil.which("pandoc")
    if not pandoc:
        raise SystemExit("pandoc is not installed; it writes the HTML this script prints")
    source = (ROOT / options.source).resolve()
    target = (ROOT / options.out).resolve()
    if not source.exists():
        raise SystemExit(f"no such document: {options.source}")

    # encoding is explicit: this host's console code page is cp1252 and pandoc emits UTF-8,
    # so the default decode raised mid-read and left an empty fragment for Chrome to print.
    fragment = subprocess.run(
        [pandoc, str(source), "-f", "gfm", "-t", "html5", "--wrap=none"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", check=True,
    ).stdout
    if len(fragment) < 1000:
        raise SystemExit(f"pandoc returned {len(fragment)} characters of HTML; nothing to print")
    html = (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>Atlas — architecture</title><style>{STYLE}</style></head><body>"
        f"{fragment}</body></html>"
    )
    with tempfile.TemporaryDirectory(prefix="atlas-pdf-") as tmp:
        page = Path(tmp) / "architecture.html"
        page.write_text(html, encoding="utf-8")
        target.parent.mkdir(parents=True, exist_ok=True)
        # bytes, not text: Chrome writes the PDF path to stderr in the console code page,
        # and decoding that as cp1252 raised on a path that is not plain ASCII.
        completed = subprocess.run(
            [
                find_chrome(), "--headless=new", "--disable-gpu", "--no-sandbox",
                "--no-pdf-header-footer", f"--print-to-pdf={target}", page.as_uri(),
            ],
            capture_output=True, timeout=180,
        )
    if completed.returncode != 0:
        tail = (completed.stdout + completed.stderr)[-1500:].decode("utf-8", "replace")
        print(tail, file=sys.stderr)
        raise SystemExit(f"chrome exited {completed.returncode}")
    if not target.exists() or target.read_bytes()[:5] != b"%PDF-":
        raise SystemExit(f"{options.out} was not written, or is not a PDF")
    print(f"written: {options.out} ({target.stat().st_size / 1024:.0f} KB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
