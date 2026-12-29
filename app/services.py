from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

from app.db import Repository
from app.llm_client import LLMClient, extract_skills_from_text


class NotFoundError(LookupError):
    """Raised when a requested entity does not exist."""


class JobAssistantService:
    """Core domain service combining PostgreSQL tracking and LLM generation."""

    def __init__(self, repo: Repository, llm: LLMClient) -> None:
        self.repo = repo
        self.llm = llm

    # ------------------------------------------------------------------
    # Candidates & Jobs
    # ------------------------------------------------------------------
    def create_candidate(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        enriched = dict(payload)
        enriched["skills"] = extract_skills_from_text(
            payload["cv_text"], payload.get("skills", ())
        )
        return self.repo.create_candidate(enriched)

    def get_candidate(self, candidate_id: str) -> Dict[str, Any]:
        candidate = self.repo.get_candidate(candidate_id)
        if not candidate:
            raise NotFoundError(f"Candidate {candidate_id} not found")
        return candidate

    def list_candidates(self) -> List[Dict[str, Any]]:
        return self.repo.list_candidates()

    def create_job(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        enriched = dict(payload)
        if not enriched.get("required_skills"):
            enriched["required_skills"] = extract_skills_from_text(payload["description_text"])
        return self.repo.create_job(enriched)

    def get_job(self, job_id: str) -> Dict[str, Any]:
        job = self.repo.get_job(job_id)
        if not job:
            raise NotFoundError(f"Job {job_id} not found")
        return job

    def list_jobs(self) -> List[Dict[str, Any]]:
        return self.repo.list_jobs()

    # ------------------------------------------------------------------
    # Applications & Status Lifecycle
    # ------------------------------------------------------------------
    def create_application(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        self.get_candidate(payload["candidate_id"])
        self.get_job(payload["job_id"])
        return self.repo.create_or_get_application(payload)

    def get_application(self, application_id: str) -> Dict[str, Any]:
        app = self.repo.get_application(application_id)
        if not app:
            raise NotFoundError(f"Application {application_id} not found")
        return app

    def update_application_status(
        self,
        application_id: str,
        *,
        status: str,
        note: str = "",
        next_followup_at: Optional[datetime] = None,
        changed_by: str = "user",
    ) -> Dict[str, Any]:
        current = self.get_application(application_id)
        now = datetime.now(timezone.utc)

        applied_at = current["applied_at"]
        followup = next_followup_at
        if status == "applied" and applied_at is None:
            applied_at = now
            if followup is None and current["next_followup_at"] is None:
                followup = now + timedelta(days=7)

        updated = self.repo.update_application(
            application_id,
            status=status,
            applied_at=applied_at,
            next_followup_at=followup,
            notes=note or current["notes"],
            changed_by=changed_by,
            history_note=note,
        )
        if not updated:
            raise NotFoundError(f"Application {application_id} not found")
        return updated

    def list_status_history(self, application_id: str) -> List[Dict[str, Any]]:
        self.get_application(application_id)
        return self.repo.list_status_history(application_id)

    def _record_last_llm_usage(self, application_id: Optional[str]) -> None:
        if self.llm.last_usage:
            self.repo.log_llm_usage(application_id, self.llm.last_usage)

    # ------------------------------------------------------------------
    # 1. CV-to-Job Gap Analysis
    # ------------------------------------------------------------------
    def run_gap_analysis(self, application_id: str) -> Dict[str, Any]:
        app = self.get_application(application_id)
        candidate = self.get_candidate(app["candidate_id"])
        job = self.get_job(app["job_id"])

        analysis = self.llm.analyze_gap(candidate, job)
        self._record_last_llm_usage(application_id)
        saved = self.repo.save_gap_analysis(
            application_id,
            {
                "match_score": int(analysis["match_score"]),
                "summary": str(analysis["summary"]),
                "matched_skills": list(analysis.get("matched_skills", [])),
                "missing_skills": list(analysis.get("missing_skills", [])),
                "transferable_skills": list(analysis.get("transferable_skills", [])),
                "seniority_alignment": str(analysis.get("seniority_alignment", "aligned")),
                "recommendations": list(analysis.get("recommendations", [])),
                "model_used": self.llm.model_name,
            },
        )
        self.repo.update_application(application_id, match_score=saved["match_score"])
        return saved

    # ------------------------------------------------------------------
    # 2. Tailored Documents
    # ------------------------------------------------------------------
    def generate_documents(
        self,
        application_id: str,
        doc_types: Sequence[str] = ("tailored_cv", "cover_letter"),
        tone: str = "concise",
    ) -> List[Dict[str, Any]]:
        app = self.get_application(application_id)
        candidate = self.get_candidate(app["candidate_id"])
        job = self.get_job(app["job_id"])

        gap = self.repo.get_latest_gap_analysis(application_id)
        if not gap:
            gap = self.run_gap_analysis(application_id)

        created: List[Dict[str, Any]] = []
        for doc_type in doc_types:
            generated = self.llm.generate_document(doc_type, candidate, job, gap, tone=tone)
            self._record_last_llm_usage(application_id)
            saved = self.repo.save_tailored_document(
                application_id,
                {
                    "doc_type": doc_type,
                    "content_markdown": str(generated["content_markdown"]),
                    "highlights": list(generated.get("highlights", [])),
                    "model_used": self.llm.model_name,
                },
            )
            created.append(saved)

        if app["status"] == "saved":
            self.repo.update_application(
                application_id,
                status="tailored",
                changed_by="ai-pipeline",
                history_note="Tailored documents generated automatically.",
            )
        return created

    def list_documents(self, application_id: str) -> List[Dict[str, Any]]:
        self.get_application(application_id)
        return self.repo.list_tailored_documents(application_id)

    def get_document(self, application_id: str, document_id: str) -> Dict[str, Any]:
        self.get_application(application_id)
        doc = self.repo.get_tailored_document(application_id, document_id)
        if not doc:
            raise NotFoundError(f"Document {document_id} not found for application {application_id}")
        return doc

    # ------------------------------------------------------------------
    # 3. Role-Specific Interview Prep Questions
    # ------------------------------------------------------------------
    def generate_interview_prep(
        self, application_id: str, question_count: int = 6
    ) -> List[Dict[str, Any]]:
        app = self.get_application(application_id)
        candidate = self.get_candidate(app["candidate_id"])
        job = self.get_job(app["job_id"])

        gap = self.repo.get_latest_gap_analysis(application_id)
        if not gap:
            gap = self.run_gap_analysis(application_id)

        questions = self.llm.generate_interview_questions(
            candidate, job, gap, question_count=question_count
        )
        self._record_last_llm_usage(application_id)
        normalized: List[Dict[str, Any]] = []
        valid_categories = {"technical", "behavioral", "gap_probing", "role_specific"}
        valid_difficulties = {"easy", "medium", "hard"}
        for item in questions:
            cat = str(item.get("category", "role_specific"))
            diff = str(item.get("difficulty", "medium"))
            normalized.append(
                {
                    "category": cat if cat in valid_categories else "role_specific",
                    "difficulty": diff if diff in valid_difficulties else "medium",
                    "question": str(item["question"]),
                    "rationale": str(item.get("rationale", "")),
                    "suggested_talking_points": list(item.get("suggested_talking_points", [])),
                }
            )
        return self.repo.replace_interview_questions(application_id, normalized)

    def list_interview_questions(self, application_id: str) -> List[Dict[str, Any]]:
        self.get_application(application_id)
        return self.repo.list_interview_questions(application_id)

    # ------------------------------------------------------------------
    # 4. End-to-End Pipeline & Follow-up Automation (for n8n)
    # ------------------------------------------------------------------
    def run_intake_pipeline(
        self,
        *,
        candidate_id: str,
        job_payload: Dict[str, Any],
        generate_documents: bool = True,
        generate_interview_prep: bool = True,
        question_count: int = 6,
        tone: str = "concise",
    ) -> Dict[str, Any]:
        self.get_candidate(candidate_id)
        job = self.create_job(job_payload)
        app = self.create_application(
            {
                "candidate_id": candidate_id,
                "job_id": job["id"],
                "status": "saved",
                "notes": "Ingested via automated pipeline",
                "next_followup_at": None,
            }
        )
        gap = self.run_gap_analysis(app["id"])
        documents: List[Dict[str, Any]] = []
        if generate_documents:
            documents = self.generate_documents(
                app["id"], doc_types=("tailored_cv", "cover_letter"), tone=tone
            )
        questions: List[Dict[str, Any]] = []
        if generate_interview_prep:
            questions = self.generate_interview_prep(app["id"], question_count=question_count)

        refreshed_app = self.get_application(app["id"])
        return {
            "job": job,
            "application": refreshed_app,
            "gap_analysis": gap,
            "documents": documents,
            "interview_questions": questions,
        }

    def list_pipeline(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        return self.repo.list_pipeline(status=status)

    def list_due_followups(self) -> List[Dict[str, Any]]:
        return self.repo.list_due_followups()

    def get_application_detail(self, application_id: str) -> Dict[str, Any]:
        app = self.get_application(application_id)
        candidate = self.get_candidate(app["candidate_id"])
        job = self.get_job(app["job_id"])
        return {
            "application": app,
            "candidate": candidate,
            "job": job,
            "gap_analysis": self.repo.get_latest_gap_analysis(application_id),
            "documents": self.repo.list_tailored_documents(application_id),
            "interview_questions": self.repo.list_interview_questions(application_id),
            "history": self.repo.list_status_history(application_id),
        }

    def get_llm_usage_summary(self) -> Dict[str, Any]:
        return self.repo.get_llm_usage_summary()

    def draft_followup_email(self, application_id: str) -> Dict[str, Any]:
        app = self.get_application(application_id)
        candidate = self.get_candidate(app["candidate_id"])
        job = self.get_job(app["job_id"])
        docs = self.generate_documents(
            application_id, doc_types=("followup_email",), tone="concise"
        )
        doc = docs[0]
        return {
            "application_id": application_id,
            "company": job["company"],
            "job_title": job["title"],
            "candidate_email": candidate["email"],
            "subject": f"Following up: {job['title']} application — {candidate['full_name']}",
            "body_markdown": doc["content_markdown"],
            "document": doc,
            "metadata": {"status": app["status"], "match_score": app["match_score"]},
        }
