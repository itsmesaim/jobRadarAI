"""A CV often shows only the word "LinkedIn" (or an icon) with the address behind it."""

import io

import docx
import fitz
import pytest
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml.shared import OxmlElement, qn
from odf.opendocument import OpenDocumentText
from odf.text import A, P

from services.cv_parser import extract_text

URL = "https://www.linkedin.com/in/someone"


def _pdf_icon() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((50, 50), "Jane Doe, engineer")
    page.insert_link(
        {"kind": fitz.LINK_URI, "from": fitz.Rect(300, 68, 316, 84), "uri": URL}
    )
    return doc.tobytes()


def _docx(in_header: bool) -> bytes:
    doc = docx.Document()
    doc.add_paragraph("Jane Doe, engineer")
    holder = doc.sections[0].header if in_header else doc
    para = holder.paragraphs[0] if in_header else doc.paragraphs[0]
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), para.part.relate_to(URL, RT.HYPERLINK, is_external=True))
    run, text = OxmlElement("w:r"), OxmlElement("w:t")
    text.text = "LinkedIn"
    run.append(text)
    link.append(run)
    para._p.append(link)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def _odt() -> bytes:
    doc = OpenDocumentText()
    para = P(text="Jane Doe ")
    para.addElement(A(href=URL, text="LinkedIn"))
    doc.text.addElement(para)
    out = io.BytesIO()
    doc.write(out)
    return out.getvalue()


@pytest.mark.parametrize(
    "extension,data",
    [
        ("pdf", _pdf_icon()),
        ("docx", _docx(in_header=False)),
        ("docx", _docx(in_header=True)),
        ("odt", _odt()),
    ],
    ids=["pdf-icon", "docx", "docx-header", "odt"],
)
def test_a_hidden_link_address_is_kept(extension, data):
    assert URL in extract_text(data, extension)
