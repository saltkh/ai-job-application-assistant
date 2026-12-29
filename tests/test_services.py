from __future__ import annotations

import io
import json
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import Settings
from app.db import InMemoryRepository
from app.exporters import markdown_to_pdf_bytes
from app.llm_client import LLMClient, extract_skills_from_text
from app.parsers import (
    ParsingError,
    extract_text_from_html,
    extract_text_from_upload,
    fetch_job_from_url,
)
from app.services import JobAssistantService, NotFoundError

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestSkillExtraction(unittest.TestCase):
    def test_extracts_normalized_skills_and_aliases(self) -> None:
        text = (
            "Built Python services with FastAPI and Postgres, orchestrated workflows in n8n "
            "using OpenAI GPT-4 APIs, deployed on k8s with Docker."
        )
        skills = extract_skills_from_text(text)
        self.assertIn("Python", skills)
        self.assertIn("FastAPI", skills)
        self.assertIn("PostgreSQL", skills)
        self.assertIn("n8n", skills)
        self.assertIn("OpenAI API", skills)
        self.assertIn("Kubernetes", skills)
        self.assertIn("Docker", skills)


class TestJobAssistantService(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = InMemoryRepository()
        self.settings = Settings(llm_mode="mock")
        self.llm = LLMClient(self.settings)
        self.service = JobAssistantService(self.repo, self.llm)

        self.candidate = self.service.create_candidate(
            {
                "full_name": "Alex Rivera",
                "email": "alex@example.com",
                "headline": "Python & AI Automation Engineer",
                "cv_text": (
                    "4.5 years building Python, FastAPI, PostgreSQL, SQL, Docker, "
                    "REST APIs, n8n, and OpenAI API workflows in production."
                ),
                "skills": ["GitHub Actions"],
                "years_experience": 4.5,
            }
        )
        self.job_payload = {
            "external_id": "job-001",
            "company": "NordicAI Labs",
            "title": "AI Workflow & Backend Engineer",
            "location": "Remote (EU)",
            "work_mode": "remote",
            "salary_range": "€80k",
            "source_url": "https://example.com/jobs/1",
            "description_text": (
                "Build FastAPI backend services with PostgreSQL, n8n workflows, OpenAI API, "
                "Docker, pgvector, RAG, and Kubernetes."
            ),
            "required_skills": ["Python", "FastAPI", "PostgreSQL", "n8n", "Docker"],
            "nice_to_have_skills": ["pgvector", "RAG", "Kubernetes"],
        }

    def test_full_intake_pipeline(self) -> None:
        result = self.service.run_intake_pipeline(
            candidate_id=self.candidate["id"],
            job_payload=self.job_payload,
            generate_documents=True,
            generate_interview_prep=True,
            question_count=6,
            tone="concise",
        )

        gap = result["gap_analysis"]
        self.assertGreaterEqual(gap["match_score"], 60)
        self.assertLessEqual(gap["match_score"], 100)
        self.assertIn("Python", gap["matched_skills"])
        self.assertIn("PostgreSQL", gap["matched_skills"])
        self.assertIn("n8n", gap["matched_skills"])
        self.assertIn("Kubernetes", gap["missing_skills"])
        self.assertIn("pgvector", gap["missing_skills"])

        # Auto-transitions saved -> tailored when documents are generated
        self.assertEqual(result["application"]["status"], "tailored")
        self.assertEqual(result["application"]["match_score"], gap["match_score"])

        # Tailored CV + Cover Letter created
        doc_types = {d["doc_type"] for d in result["documents"]}
        self.assertEqual(doc_types, {"tailored_cv", "cover_letter"})
        for doc in result["documents"]:
            self.assertEqual(doc["version"], 1)
            self.assertIn("NordicAI Labs", doc["content_markdown"])

        # Interview questions include gap_probing and technical categories
        questions = result["interview_questions"]
        self.assertEqual(len(questions), 6)
        categories = {q["category"] for q in questions}
        self.assertIn("technical", categories)
        self.assertIn("gap_probing", categories)
        self.assertIn("behavioral", categories)

    def test_document_versioning_increments(self) -> None:
        job = self.service.create_job(self.job_payload)
        app = self.service.create_application(
            {"candidate_id": self.candidate["id"], "job_id": job["id"], "status": "saved", "notes": ""}
        )
        v1 = self.service.generate_documents(app["id"], doc_types=("cover_letter",), tone="concise")
        v2 = self.service.generate_documents(app["id"], doc_types=("cover_letter",), tone="enthusiastic")
        self.assertEqual(v1[0]["version"], 1)
        self.assertEqual(v2[0]["version"], 2)

    def test_status_lifecycle_history_and_followup_queue(self) -> None:
        result = self.service.run_intake_pipeline(
            candidate_id=self.candidate["id"],
            job_payload=self.job_payload,
        )
        app_id = result["application"]["id"]

        # Transition to applied with a past follow-up date so it enters the queue
        past_due = datetime.now(timezone.utc) - timedelta(hours=2)
        updated = self.service.update_application_status(
            app_id,
            status="applied",
            note="Submitted via company careers portal",
            next_followup_at=past_due,
            changed_by="candidate",
        )
        self.assertEqual(updated["status"], "applied")
        self.assertIsNotNone(updated["applied_at"])

        history = self.service.list_status_history(app_id)
        statuses = [h["to_status"] for h in history]
        self.assertEqual(statuses[0], "applied")
        self.assertIn("tailored", statuses)
        self.assertIn("saved", statuses)

        due = self.service.list_due_followups()
        self.assertEqual(len(due), 1)
        self.assertEqual(due[0]["application_id"], app_id)

        draft = self.service.draft_followup_email(app_id)
        self.assertIn("NordicAI Labs", draft["body_markdown"])
        self.assertEqual(draft["document"]["doc_type"], "followup_email")

    def test_not_found_raises(self) -> None:
        with self.assertRaises(NotFoundError):
            self.service.get_application("non-existent-id")


class TestArtifactsValidity(unittest.TestCase):
    def test_n8n_workflows_are_valid_json_with_nodes_and_connections(self) -> None:
        n8n_dir = REPO_ROOT / "n8n"
        workflow_files = sorted(n8n_dir.glob("*.json"))
        self.assertGreaterEqual(len(workflow_files), 2)
        for wf_path in workflow_files:
            data = json.loads(wf_path.read_text(encoding="utf-8"))
            self.assertIn("name", data)
            self.assertIsInstance(data["nodes"], list)
            self.assertGreater(len(data["nodes"]), 3)
            self.assertIsInstance(data["connections"], dict)
            node_names = {n["name"] for n in data["nodes"]}
            for src, conn_map in data["connections"].items():
                self.assertIn(src, node_names)
                for branch in conn_map.get("main", []):
                    for edge in branch:
                        self.assertIn(edge["node"], node_names)

    def test_sql_init_contains_expected_tables_and_views(self) -> None:
        sql = (REPO_ROOT / "db" / "init.sql").read_text(encoding="utf-8")
        for expected in (
            "CREATE TABLE IF NOT EXISTS candidates",
            "CREATE TABLE IF NOT EXISTS jobs",
            "CREATE TABLE IF NOT EXISTS applications",
            "CREATE TABLE IF NOT EXISTS gap_analyses",
            "CREATE TABLE IF NOT EXISTS tailored_documents",
            "CREATE TABLE IF NOT EXISTS interview_questions",
            "CREATE TABLE IF NOT EXISTS application_status_history",
            "CREATE TABLE IF NOT EXISTS llm_usage_logs",
            "CREATE OR REPLACE VIEW v_application_pipeline",
            "CREATE OR REPLACE VIEW v_followup_queue",
            "CREATE OR REPLACE VIEW v_llm_usage_summary",
        ):
            self.assertIn(expected, sql)

    def test_web_ui_exists(self) -> None:
        index_html = REPO_ROOT / "app" / "static" / "index.html"
        self.assertTrue(index_html.exists())
        text = index_html.read_text(encoding="utf-8")
        self.assertIn("/api/pipeline/intake", text)
        self.assertIn("/api/candidates/upload-cv", text)
        self.assertIn("/api/jobs/fetch-url", text)
        self.assertIn("/api/analytics/llm-usage", text)


class TestParsersExportersAndTelemetry(unittest.TestCase):
    def test_docx_cv_upload_extraction(self) -> None:
        buf = io.BytesIO()
        doc_xml = (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
            "<w:body>"
            "<w:p><w:r><w:t>Jane Doe - Python &amp; n8n Engineer</w:t></w:r></w:p>"
            "<w:p><w:r><w:t>Built FastAPI and PostgreSQL pipelines with OpenAI API.</w:t></w:r></w:p>"
            "</w:body></w:document>"
        )
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("word/document.xml", doc_xml)

        extracted = extract_text_from_upload("resume.docx", buf.getvalue())
        self.assertIn("Jane Doe", extracted)
        self.assertIn("PostgreSQL", extracted)
        skills = extract_skills_from_text(extracted)
        self.assertIn("FastAPI", skills)
        self.assertIn("PostgreSQL", skills)

    def test_html_extraction_and_ssrf_guard(self) -> None:
        sample_html = (
            "<html><head><title>AI Engineer - Acme</title>"
            "<style>body{color:red}</style></head>"
            "<body><script>alert(1)</script>"
            "<h1>AI Engineer</h1><p>Build Python, FastAPI, PostgreSQL and n8n automations.</p>"
            "</body></html>"
        )
        parsed = extract_text_from_html(sample_html)
        self.assertEqual(parsed["title"], "AI Engineer - Acme")
        self.assertIn("PostgreSQL", parsed["description_text"])
        self.assertNotIn("alert(1)", parsed["description_text"])

        with self.assertRaises(ParsingError):
            fetch_job_from_url("http://127.0.0.1:8000/health")
        with self.assertRaises(ParsingError):
            fetch_job_from_url("file:///etc/passwd")

    def test_markdown_to_pdf_bytes_produces_valid_multipage_pdf(self) -> None:
        long_md = "# Tailored CV\n\n## Summary\nExperienced Python & PostgreSQL engineer.\n\n"
        long_md += "\n".join(f"- Delivered automation project #{i} with FastAPI and n8n." for i in range(85))
        pdf_bytes = markdown_to_pdf_bytes("Tailored CV — NordicAI Labs", long_md)
        self.assertTrue(pdf_bytes.startswith(b"%PDF-1.4\n"))
        self.assertIn(b"%%EOF", pdf_bytes)
        self.assertIn(b"/Count 2", pdf_bytes)

    def test_llm_usage_telemetry_logged_for_pipeline(self) -> None:
        repo = InMemoryRepository()
        service = JobAssistantService(repo, LLMClient(Settings(llm_mode="mock")))
        cand = service.create_candidate(
            {
                "full_name": "Alex Rivera",
                "email": "alex@example.com",
                "headline": "Python Engineer",
                "cv_text": "Python FastAPI PostgreSQL Docker n8n OpenAI API engineer with 4 years experience.",
                "skills": [],
                "years_experience": 4.0,
            }
        )
        res = service.run_intake_pipeline(
            candidate_id=cand["id"],
            job_payload={
                "company": "NordicAI",
                "title": "Backend AI Engineer",
                "location": "Remote",
                "work_mode": "remote",
                "salary_range": "",
                "source_url": "",
                "description_text": "Requires Python, FastAPI, PostgreSQL, Docker, n8n, and Kubernetes.",
                "required_skills": [],
                "nice_to_have_skills": [],
            },
        )
        usage = service.get_llm_usage_summary()
        # 1 gap_analysis + 2 docs (tailored_cv, cover_letter) + 1 interview_prep = 4 runs
        self.assertEqual(usage["totals"]["total_runs"], 4)
        self.assertGreater(usage["totals"]["total_tokens"], 0)

        detail = service.get_application_detail(res["application"]["id"])
        self.assertEqual(detail["job"]["company"], "NordicAI")
        self.assertEqual(len(detail["documents"]), 2)
        self.assertEqual(len(detail["interview_questions"]), 6)


if __name__ == "__main__":
    unittest.main()
