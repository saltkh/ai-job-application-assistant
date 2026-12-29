from __future__ import annotations

import html
import io
import ipaddress
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from typing import Dict


class ParsingError(ValueError):
    """Raised when an uploaded CV file or job URL cannot be parsed."""


def extract_text_from_docx(content: bytes) -> str:
    """Extract readable paragraph text from a .docx archive using stdlib only."""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            xml_bytes = zf.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as exc:
        raise ParsingError("Invalid DOCX file: missing word/document.xml") from exc

    root = ET.fromstring(xml_bytes)
    paragraphs = []
    for elem in root.iter():
        if elem.tag.endswith("}p"):
            texts = [t.text for t in elem.iter() if t.tag.endswith("}t") and t.text]
            line = "".join(texts).strip()
            if line:
                paragraphs.append(line)
    text = "\n".join(paragraphs).strip()
    if not text:
        raise ParsingError("DOCX file contained no extractable text.")
    return text


def extract_text_from_pdf(content: bytes) -> str:
    """Extract text from a PDF using pypdf when installed."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise ParsingError(
            "PDF parsing requires 'pypdf'. Install requirements.txt or upload .docx/.md/.txt."
        ) from exc

    try:
        reader = PdfReader(io.BytesIO(content))
        pages = [(page.extract_text() or "").strip() for page in reader.pages]
    except Exception as exc:
        raise ParsingError(f"Could not read PDF file: {exc}") from exc

    text = "\n\n".join(p for p in pages if p).strip()
    if not text:
        raise ParsingError("PDF file contained no selectable text (scanned image PDFs need OCR).")
    return text


def extract_text_from_upload(filename: str, content: bytes) -> str:
    """Extract plain text from .pdf, .docx, .md, or .txt CV uploads."""
    if not content:
        raise ParsingError("Uploaded file is empty.")

    lower_name = (filename or "").lower()
    if lower_name.endswith(".pdf"):
        return extract_text_from_pdf(content)
    if lower_name.endswith(".docx"):
        return extract_text_from_docx(content)
    if lower_name.endswith((".md", ".markdown", ".txt")):
        text = content.decode("utf-8", errors="replace").strip()
        if len(text) < 20:
            raise ParsingError("Uploaded CV text is too short (minimum 20 characters).")
        return text

    raise ParsingError("Unsupported file format. Please upload .pdf, .docx, .md, or .txt.")


def _validate_public_http_url(url: str) -> str:
    """Prevent SSRF by allowing only public http/https URLs."""
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ParsingError("URL must start with http:// or https:// and include a hostname.")

    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.endswith(".local"):
        raise ParsingError("Local or internal URLs are not permitted.")

    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
                raise ParsingError("Private or internal network addresses are not permitted.")
    except socket.gaierror:
        # Allow DNS resolution errors to surface cleanly on fetch rather than failing validation
        pass

    return url.strip()


def extract_text_from_html(raw_html: str) -> Dict[str, str]:
    """Strip HTML tags/scripts/styles and return clean page title + body text."""
    title_match = re.search(r"<title[^>]*>([\s\S]*?)</title>", raw_html, re.IGNORECASE)
    title = html.unescape(re.sub(r"\s+", " ", title_match.group(1)).strip()) if title_match else ""

    cleaned = re.sub(r"<(script|style|noscript|svg|header|footer|nav)[^>]*>[\s\S]*?</\1>", " ", raw_html, flags=re.IGNORECASE)
    cleaned = re.sub(r"</?(p|div|li|br|h[1-6]|tr|section|article)[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(cleaned)

    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in cleaned.splitlines()]
    non_empty = [line for line in lines if len(line) > 2]
    body = "\n".join(non_empty)
    return {"title": title[:160], "description_text": body[:12000]}


def fetch_job_from_url(url: str, timeout: int = 15) -> Dict[str, str]:
    """Fetch a public job posting URL and return extracted title + description text."""
    safe_url = _validate_public_http_url(url)
    req = urllib.request.Request(
        safe_url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (compatible; AIJobApplicationAssistant/1.0; +https://github.com/saltkh)"
            )
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            content_type = resp.headers.get("Content-Type", "")
            raw = resp.read(512_000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        raise ParsingError(f"Could not fetch URL (HTTP {exc.code}). Paste the job text instead.") from exc
    except urllib.error.URLError as exc:
        raise ParsingError(f"Could not connect to URL: {exc.reason}") from exc

    if "html" in content_type.lower() or "<html" in raw.lower():
        extracted = extract_text_from_html(raw)
    else:
        extracted = {"title": "", "description_text": raw.strip()[:12000]}

    if len(extracted["description_text"]) < 40:
        raise ParsingError(
            "Page returned very little readable text (it may require JavaScript login). "
            "Please paste the job description directly."
        )

    return {
        "source_url": safe_url,
        "page_title": extracted["title"],
        "description_text": extracted["description_text"],
    }
