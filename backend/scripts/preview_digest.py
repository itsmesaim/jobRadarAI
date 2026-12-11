"""Render the 'Apply soon' digest with sample data and open it in a browser.

    uv run python -m scripts.preview_digest            # writes + opens HTML
    uv run python -m scripts.preview_digest --no-open  # just writes files

Writes apply_digest.html and apply_digest.txt to a temp folder. Resize the
browser below 480px to check the mobile stacking.
"""

import sys
import tempfile
import webbrowser
from pathlib import Path

from services.digest_email import render_html, render_text, sample_digest, subject

out = Path(tempfile.gettempdir()) / "jobradar-digest-preview"
out.mkdir(exist_ok=True)
d = sample_digest()
(out / "apply_digest.html").write_text(render_html(d), encoding="utf-8")
(out / "apply_digest.txt").write_text(render_text(d), encoding="utf-8")
print(f"Subject: {subject(d)}\n{out / 'apply_digest.html'}\n{out / 'apply_digest.txt'}")
if "--no-open" not in sys.argv:
    webbrowser.open((out / "apply_digest.html").as_uri())
