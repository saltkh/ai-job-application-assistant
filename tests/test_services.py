from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import Settings
from app.db import InMemoryRepository
from app.llm_client import LLMClient, extract_skills_from_text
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
            "CREATE OR REPLACE VIEW v_application_pipeline",
            "CREATE OR REPLACE VIEW v_followup_queue",
        ):
            self.assertIn(expected, sql)


if __name__ == "__main__":
    unittest.main()
