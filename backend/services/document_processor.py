"""
Document text extraction for supported file types.

Supported file_type values: html, pdf, docx, pptx, txt, md
"""
from __future__ import annotations

import logging
import os
from typing import Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# File type detection
# ---------------------------------------------------------------------------

_EXT_MAP: dict[str, str] = {
    ".html": "html",
    ".htm": "html",
    ".pdf": "pdf",
    ".docx": "docx",
    ".doc": "docx",
    ".pptx": "pptx",
    ".ppt": "pptx",
    ".txt": "txt",
    ".md": "md",
    ".markdown": "md",
}

_MIME_MAP: dict[str, str] = {
    "text/html": "html",
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/msword": "docx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/vnd.ms-powerpoint": "pptx",
    "text/plain": "txt",
    "text/markdown": "md",
}


def detect_file_type(filename: str, content_type: Optional[str] = None) -> str:
    """
    Detect the canonical file type string from a filename and/or MIME type.

    Priority: file extension > MIME type > fallback to "txt".
    """
    if filename:
        _, ext = os.path.splitext(filename.lower())
        if ext in _EXT_MAP:
            return _EXT_MAP[ext]

    if content_type:
        # Strip parameters like "; charset=utf-8"
        mime = content_type.split(";")[0].strip().lower()
        if mime in _MIME_MAP:
            return _MIME_MAP[mime]

    return "txt"


# ---------------------------------------------------------------------------
# Extraction helpers
# ---------------------------------------------------------------------------

def _extract_html(content: bytes) -> str:
    try:
        from bs4 import BeautifulSoup
        import markdownify  # type: ignore

        soup = BeautifulSoup(content, "html.parser")

        # Remove script and style tags
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()

        html_str = str(soup)
        md = markdownify.markdownify(html_str, heading_style="ATX", strip=["a"])
        # Collapse excessive blank lines
        import re
        md = re.sub(r"\n{3,}", "\n\n", md)
        return md.strip()
    except Exception as exc:
        logger.error("HTML extraction failed: %s", exc)
        return content.decode("utf-8", errors="replace")


def _extract_pdf(content: bytes) -> str:
    try:
        import fitz  # PyMuPDF

        doc = fitz.open(stream=content, filetype="pdf")
        pages: list[str] = []
        for page_num in range(len(doc)):
            page = doc.load_page(page_num)
            page_text = page.get_text("text")
            if page_text.strip():
                pages.append(f"## Page {page_num + 1}\n{page_text.strip()}")
        doc.close()
        return "\n\n".join(pages)
    except Exception as exc:
        logger.error("PDF extraction failed: %s", exc)
        return ""


def _extract_docx(content: bytes) -> str:
    try:
        import io
        from docx import Document  # python-docx

        doc = Document(io.BytesIO(content))
        paragraphs: list[str] = []
        for para in doc.paragraphs:
            text = para.text.strip()
            if text:
                # Preserve heading styles as Markdown headings
                style_name = (para.style.name or "").lower()
                if "heading 1" in style_name:
                    text = f"# {text}"
                elif "heading 2" in style_name:
                    text = f"## {text}"
                elif "heading 3" in style_name:
                    text = f"### {text}"
                paragraphs.append(text)
        return "\n\n".join(paragraphs)
    except Exception as exc:
        logger.error("DOCX extraction failed: %s", exc)
        return ""


def _extract_pptx(content: bytes) -> str:
    try:
        import io
        from pptx import Presentation  # python-pptx
        from pptx.util import Pt

        prs = Presentation(io.BytesIO(content))
        slides: list[str] = []
        for slide_num, slide in enumerate(prs.slides, start=1):
            texts: list[str] = []
            for shape in slide.shapes:
                if not shape.has_text_frame:
                    continue
                for para in shape.text_frame.paragraphs:
                    para_text = " ".join(run.text for run in para.runs).strip()
                    if para_text:
                        texts.append(para_text)
            if texts:
                slide_content = "\n".join(texts)
                slides.append(f"## Slide {slide_num}\n{slide_content}")
        return "\n\n".join(slides)
    except Exception as exc:
        logger.error("PPTX extraction failed: %s", exc)
        return ""


def _extract_txt(content: bytes) -> str:
    return content.decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def extract_text(content: bytes, file_type: str) -> str:
    """
    Extract plain text (with Markdown structure where applicable) from raw
    document bytes.

    Parameters
    ----------
    content:
        Raw bytes of the file.
    file_type:
        One of: "html", "pdf", "docx", "pptx", "txt", "md".
        Use :func:`detect_file_type` to resolve this from a filename /
        Content-Type header.

    Returns
    -------
    Extracted text string.  Returns an empty string if extraction fails
    completely (errors are logged at ERROR level).
    """
    ft = file_type.lower().strip()

    if ft == "html":
        return _extract_html(content)
    elif ft == "pdf":
        return _extract_pdf(content)
    elif ft == "docx":
        return _extract_docx(content)
    elif ft == "pptx":
        return _extract_pptx(content)
    elif ft in ("txt", "md"):
        return _extract_txt(content)
    else:
        logger.warning("Unknown file_type %r — attempting utf-8 decode", file_type)
        try:
            return content.decode("utf-8", errors="replace")
        except Exception as exc:
            logger.error("Fallback utf-8 decode failed: %s", exc)
            return ""
