"""Fill the PDF compiler's package cache. Run on the server at deploy, with network.

    cd backend
    uv run python scripts/warm_tex_cache.py

Why: the PDF jail has no network and reads the cache read-only, so any TeX file that was
never cached makes that download fail. Both cover letter templates are 11pt and need
size11.clo; nothing had ever fetched it.

It compiles one real document per built-in template (every bold, italic, accent and special
character a letter can use) with TECTONIC_BIN and TECTONIC_CACHE_DIR from the same settings
the API reads, with the network on. Then it compiles them again through the real jail, which
has no network, and fails if any of them cannot compile offline.

Run it as the Linux user the API runs as, so the cache files have the right owner.
Exit code 0 only when every template compiles offline. Prints names and sizes, never settings.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import pdf_compile  # noqa: E402
from services.cv_latex_boilerplate import warm_documents  # noqa: E402


def _dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file())


def main() -> int:
    bin_path, cache = pdf_compile.TECTONIC_BIN, pdf_compile.TECTONIC_CACHE_DIR
    if not bin_path.exists():
        print(f"tectonic binary not found at {bin_path}")
        return 2
    cache.mkdir(parents=True, exist_ok=True)
    # Only what a download needs, never the secrets in .env.
    keep = ("PATH", "HOME", "LANG", "SSL_CERT_FILE", "SSL_CERT_DIR")
    keep += ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")
    keep += ("http_proxy", "https_proxy", "no_proxy")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    env["TECTONIC_CACHE_DIR"] = str(cache)
    before = _dir_size(cache)
    failed = False
    for name, tex in warm_documents():
        with tempfile.TemporaryDirectory(prefix="jobradar_warm_") as tmp:
            (Path(tmp) / "doc.tex").write_text(tex, encoding="utf-8")
            r = subprocess.run(
                [str(bin_path), "doc.tex"],
                cwd=tmp,
                env=env,
                capture_output=True,
                text=True,
                timeout=600,
            )
            ok = r.returncode == 0 and (Path(tmp) / "doc.pdf").exists()
        print(f"{'ok  ' if ok else 'FAIL'} warm {name}")
        if not ok:
            failed = True
            print(r.stderr[-1500:])
    print(f"cache grew {before} -> {_dir_size(cache)} bytes")
    if failed:
        return 1
    check = pdf_compile.sandbox_selfcheck()
    print(f"offline check through the jail: {'ok' if check['ok'] else check['error']}")
    return 0 if check["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
