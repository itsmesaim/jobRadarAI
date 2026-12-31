"""PDF tests were skipped in CI, so a broken template passed."""

import os
import shutil

import pytest

from services import pdf_compile


@pytest.mark.skipif(not os.environ.get("CI"), reason="only CI must have the engine")
def test_ci_has_the_latex_engine_and_its_sandbox():
    assert pdf_compile.TECTONIC_BIN.exists(), "CI did not install Tectonic"
    assert shutil.which("bwrap"), "CI did not install bubblewrap"
    for tool in ("pdftotext", "pdffonts"):  # without them the PDF text tests skip
        assert shutil.which(tool), "CI did not install poppler-utils"
