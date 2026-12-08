"""Quick structural probe of a printed PDF: pages, embedded fonts, and text operators.

Not a validator. It exists because a Chrome print that silently produces blank pages still
writes a plausible-looking file, and this repository prefers a number to a glance.
"""

from __future__ import annotations

import re
import sys
import zlib
from pathlib import Path

raw = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/architecture.pdf").read_bytes()
streams = re.findall(rb"stream\r?\n(.*?)endstream", raw, re.S)
inflated, text_ops = 0, 0
for stream in streams:
    try:
        data = zlib.decompress(stream.strip(b"\r\n"))
    except zlib.error:
        data = stream
    inflated += len(data)
    text_ops += data.count(b"Tj") + data.count(b"TJ")

print(f"bytes        {len(raw)}")
pages = len(re.findall(rb'/Type /Page', raw)) - len(re.findall(rb'/Type /Pages', raw))
print(f"pages        {pages}")
print(f"fonts        {raw.count(b'/Font')}")
print(f"streams      {len(streams)} ({inflated} bytes inflated)")
print(f"text ops     {text_ops}")
