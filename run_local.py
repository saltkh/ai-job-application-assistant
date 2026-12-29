#!/usr/bin/env python3
"""Zero-dependency local preview server (no Docker or pip install required).

Runs the full interactive Web UI and domain backend (gap analysis, tailored CV/cover
letter generation, PDF/MD export, interview prep, application tracker, and LLM
telemetry) using Python's built-in standard library + InMemoryRepository.

Usage:
    python3 run_local.py
Then open http://127.0.0.1:8000 in your browser.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
from datetime import datetime
from email.parser import BytesParser
from email.policy import default as email_policy
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from app.config import load_settings
from app.db import InMemoryRepository
from app.exporters import markdown_to_pdf_bytes
from app.llm_client import LLMClient, extract_skills_from_text
from app.parsers import ParsingError, extract_text_from_upload, fetch_job_from_url
from app.services import JobAssistantService, NotFoundError

ROOT = Path(__file__).resolve().parent
INDEX_HTML = ROOT / "app" / "static" / "index.html"

settings = load_settings()
repo = InMemoryRepository()
llm_client = LLMClient(settings)
service = JobAssistantService(repo=repo, llm=llm_client)


def _seed_demo_data() -> None:
    sample_cv = (ROOT / "samples" / "sample_cv.md").read_text(encoding="utf-8")
    sample_jd = (ROOT / "samples" / "sample_job_description.md").read_text(encoding="utf-8")

    candidate = service.create_candidate(
        {
            "full_name": "Alex Rivera",
            "email": "alex.rivera@example.com",
            "headline": "AI Automation & Python Backend Engineer",
            "cv_text": sample_cv,
            "skills": [],
            "years_experience": 4.5,
        }
    )
    service.run_intake_pipeline(
        candidate_id=candidate["id"],
        job_payload={
            "external_id": "demo-nordicai-001",
            "company": "NordicAI Labs",
            "title": "AI Workflow & Backend Engineer",
            "location": "Berlin / Remote (EU)",
            "work_mode": "remote",
            "salary_range": "EUR 75,000 - 90,000",
            "source_url": "https://jobs.example.com/nordicai/ai-workflow-engineer",
            "description_text": sample_jd,
            "required_skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "n8n", "OpenAI API"],
            "nice_to_have_skills": ["pgvector", "RAG", "Redis", "Kubernetes"],
        },
        generate_documents=True,
        generate_interview_prep=True,
        question_count=6,
        tone="concise",
    )


def _json_default(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError(f"Not JSON serializable: {type(obj).__name__}")


def _safe_filename(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip("-").lower()
    return slug[:64] or "document"


def _parse_multipart_file(content_type: str, body: bytes) -> Tuple[str, bytes]:
    raw_msg = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
    msg = BytesParser(policy=email_policy).parsebytes(raw_msg)
    if not msg.is_multipart():
        raise ParsingError("Expected multipart/form-data file upload.")
    for part in msg.iter_parts():
        filename = part.get_filename()
        if filename:
            return filename, part.get_payload(decode=True) or b""
    raise ParsingError("No uploaded file found in request.")


class LocalAssistantHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        print(f"[local-ui] {self.address_string()} - {fmt % args}")

    def _send_json(self, status: int, payload: Any) -> None:
        data = json.dumps(payload, default=_json_default).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_bytes(
        self,
        status: int,
        data: bytes,
        content_type: str,
        filename: Optional[str] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        return self.rfile.read(length) if length > 0 else b""

    def _read_json(self) -> Dict[str, Any]:
        raw = self._read_body()
        return json.loads(raw.decode("utf-8")) if raw else {}

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            if path == "/":
                self._send_bytes(200, INDEX_HTML.read_bytes(), "text/html; charset=utf-8")
                return
            if path == "/health":
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "database": "in-memory (local preview)",
                        "llm_model": llm_client.model_name,
                    },
                )
                return
            if path == "/docs":
                self._send_bytes(
                    200,
                    (
                        b"<html><body style='font-family:sans-serif;padding:32px;'>"
                        b"<h2>Local Preview Mode</h2>"
                        b"<p>Full Swagger UI runs under FastAPI (<code>docker compose up</code> or <code>uvicorn app.main:app</code>).</p>"
                        b"<p><a href='/'>&larr; Back to Web UI Dashboard</a></p></body></html>"
                    ),
                    "text/html; charset=utf-8",
                )
                return
            if path == "/api/candidates":
                self._send_json(200, service.list_candidates())
                return
            if path == "/api/jobs":
                self._send_json(200, service.list_jobs())
                return
            if path == "/api/applications":
                status_filter = qs.get("status", [None])[0] or None
                self._send_json(200, service.list_pipeline(status=status_filter))
                return
            if path == "/api/followups/due":
                self._send_json(200, service.list_due_followups())
                return
            if path == "/api/analytics/llm-usage":
                self._send_json(200, service.get_llm_usage_summary())
                return

            m_detail = re.fullmatch(r"/api/applications/([^/]+)/detail", path)
            if m_detail:
                self._send_json(200, service.get_application_detail(m_detail.group(1)))
                return

            m_export = re.fullmatch(r"/api/applications/([^/]+)/documents/([^/]+)/export", path)
            if m_export:
                app_id, doc_id = m_export.group(1), m_export.group(2)
                fmt = (qs.get("format", ["pdf"])[0] or "pdf").lower()
                detail = service.get_application_detail(app_id)
                doc = service.get_document(app_id, doc_id)
                job = detail["job"]
                cand = detail["candidate"]
                base = _safe_filename(
                    f"{cand['full_name']}-{job['company']}-{doc['doc_type']}-v{doc['version']}"
                )
                if fmt == "md":
                    self._send_bytes(
                        200,
                        doc["content_markdown"].encode("utf-8"),
                        "text/markdown; charset=utf-8",
                        filename=f"{base}.md",
                    )
                    return
                pdf_title = f"{doc['doc_type'].replace('_', ' ').title()} — {job['title']} @ {job['company']}"
                pdf_bytes = markdown_to_pdf_bytes(pdf_title, doc["content_markdown"])
                self._send_bytes(200, pdf_bytes, "application/pdf", filename=f"{base}.pdf")
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"detail": f"Route not found: {path}"})
        except NotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"detail": str(exc)})

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")

        try:
            if path == "/api/candidates":
                self._send_json(201, service.create_candidate(self._read_json()))
                return
            if path == "/api/candidates/upload-cv":
                ctype = self.headers.get("Content-Type", "")
                filename, content = _parse_multipart_file(ctype, self._read_body())
                cv_text = extract_text_from_upload(filename, content)
                self._send_json(
                    200,
                    {
                        "filename": filename,
                        "cv_text": cv_text,
                        "extracted_skills": extract_skills_from_text(cv_text),
                        "character_count": len(cv_text),
                    },
                )
                return
            if path == "/api/jobs/fetch-url":
                body = self._read_json()
                fetched = fetch_job_from_url(body.get("url", ""))
                self._send_json(
                    200,
                    {
                        **fetched,
                        "extracted_skills": extract_skills_from_text(fetched["description_text"]),
                    },
                )
                return
            if path == "/api/pipeline/intake":
                body = self._read_json()
                result = service.run_intake_pipeline(
                    candidate_id=body["candidate_id"],
                    job_payload=body["job"],
                    generate_documents=body.get("generate_documents", True),
                    generate_interview_prep=body.get("generate_interview_prep", True),
                    question_count=int(body.get("question_count", 6)),
                    tone=body.get("tone", "concise"),
                )
                self._send_json(201, result)
                return

            m_followup = re.fullmatch(r"/api/applications/([^/]+)/followup-draft", path)
            if m_followup:
                self._send_json(200, service.draft_followup_email(m_followup.group(1)))
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"detail": f"Route not found: {path}"})
        except ParsingError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})
        except NotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})

    def do_PATCH(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")

        try:
            m_status = re.fullmatch(r"/api/applications/([^/]+)/status", path)
            if m_status:
                body = self._read_json()
                updated = service.update_application_status(
                    m_status.group(1),
                    status=body["status"],
                    note=body.get("note", ""),
                    changed_by=body.get("changed_by", "web-ui"),
                )
                self._send_json(200, updated)
                return
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": f"Route not found: {path}"})
        except NotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"detail": str(exc)})
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"detail": str(exc)})


def main() -> None:
    _seed_demo_data()
    host = os.getenv("LOCAL_HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), LocalAssistantHandler)
    print(f"AI Job Application Assistant (Local Preview) running at http://{host}:{port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
