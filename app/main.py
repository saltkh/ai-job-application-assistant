from __future__ import annotations

import re
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Literal, Optional

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, Response

from app.config import load_settings
from app.db import InMemoryRepository, PostgresRepository, Repository
from app.exporters import markdown_to_pdf_bytes
from app.llm_client import LLMClient, extract_skills_from_text
from app.parsers import ParsingError, extract_text_from_upload, fetch_job_from_url
from app.schemas import (
    ApplicationCreate,
    ApplicationDetailOut,
    ApplicationOut,
    ApplicationStatusUpdate,
    CandidateCreate,
    CandidateOut,
    CvUploadPreviewOut,
    FollowupDraftOut,
    GapAnalysisOut,
    InterviewPrepRequest,
    InterviewQuestionOut,
    JobCreate,
    JobOut,
    JobUrlFetchOut,
    JobUrlFetchRequest,
    LlmUsageSummaryOut,
    PipelineIntakeRequest,
    PipelineIntakeResponse,
    PipelineSummaryRow,
    StatusHistoryOut,
    TailoredDocumentOut,
    TailoredDocumentRequest,
)
from app.services import JobAssistantService, NotFoundError

settings = load_settings()
STATIC_DIR = Path(__file__).resolve().parent / "static"


def _build_repository() -> Repository:
    if settings.database_url:
        return PostgresRepository(settings.database_url)
    return InMemoryRepository()


repo: Repository = _build_repository()
llm_client = LLMClient(settings)
service = JobAssistantService(repo=repo, llm=llm_client)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    yield
    repo.close()


app = FastAPI(
    title="AI Job Application Assistant API",
    description=(
        "Automates CV-to-job gap analysis, tailored application documents, "
        "role-specific interview prep, and PostgreSQL application tracking "
        "with n8n workflow orchestration and a built-in Web UI."
    ),
    version="1.1.0",
    lifespan=lifespan,
)


def _handle_not_found(exc: NotFoundError) -> HTTPException:
    return HTTPException(status_code=404, detail=str(exc))


def _safe_filename(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", value).strip("-").lower()
    return slug[:64] or "document"


@app.get("/", include_in_schema=False)
def serve_web_ui():
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Web UI not found")
    return FileResponse(index_path)


@app.get("/health", tags=["System"])
def health_check():
    db_ok = repo.ping()
    return {
        "status": "ok" if db_ok else "degraded",
        "database": "postgresql" if isinstance(repo, PostgresRepository) else "in-memory",
        "llm_model": llm_client.model_name,
    }


# ---------------- Candidates ----------------
@app.post("/api/candidates", response_model=CandidateOut, status_code=201, tags=["Candidates"])
def create_candidate(payload: CandidateCreate):
    return service.create_candidate(payload.model_dump())


@app.post("/api/candidates/upload-cv", response_model=CvUploadPreviewOut, tags=["Candidates"])
async def upload_cv_file(file: UploadFile = File(...)):
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File exceeds 5 MB limit.")
    try:
        cv_text = extract_text_from_upload(file.filename or "cv.txt", content)
    except ParsingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "filename": file.filename or "cv.txt",
        "cv_text": cv_text,
        "extracted_skills": extract_skills_from_text(cv_text),
        "character_count": len(cv_text),
    }


@app.get("/api/candidates", response_model=List[CandidateOut], tags=["Candidates"])
def list_candidates():
    return service.list_candidates()


@app.get("/api/candidates/{candidate_id}", response_model=CandidateOut, tags=["Candidates"])
def get_candidate(candidate_id: str):
    try:
        return service.get_candidate(candidate_id)
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


# ---------------- Jobs ----------------
@app.post("/api/jobs", response_model=JobOut, status_code=201, tags=["Jobs"])
def create_job(payload: JobCreate):
    return service.create_job(payload.model_dump())


@app.post("/api/jobs/fetch-url", response_model=JobUrlFetchOut, tags=["Jobs"])
def fetch_job_url(payload: JobUrlFetchRequest):
    try:
        fetched = fetch_job_from_url(payload.url)
    except ParsingError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        **fetched,
        "extracted_skills": extract_skills_from_text(fetched["description_text"]),
    }


@app.get("/api/jobs", response_model=List[JobOut], tags=["Jobs"])
def list_jobs():
    return service.list_jobs()


@app.get("/api/jobs/{job_id}", response_model=JobOut, tags=["Jobs"])
def get_job(job_id: str):
    try:
        return service.get_job(job_id)
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


# ---------------- Applications & Pipeline ----------------
@app.post("/api/applications", response_model=ApplicationOut, status_code=201, tags=["Applications"])
def create_application(payload: ApplicationCreate):
    try:
        return service.create_application(payload.model_dump())
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


@app.get("/api/applications", response_model=List[PipelineSummaryRow], tags=["Applications"])
def list_applications(status: Optional[str] = Query(default=None)):
    return service.list_pipeline(status=status)


@app.get("/api/applications/{application_id}", response_model=ApplicationOut, tags=["Applications"])
def get_application(application_id: str):
    try:
        return service.get_application(application_id)
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


@app.get(
    "/api/applications/{application_id}/detail",
    response_model=ApplicationDetailOut,
    tags=["Applications"],
)
def get_application_detail(application_id: str):
    try:
        return service.get_application_detail(application_id)
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


@app.patch(
    "/api/applications/{application_id}/status",
    response_model=ApplicationOut,
    tags=["Applications"],
)
def update_application_status(application_id: str, payload: ApplicationStatusUpdate):
    try:
        return service.update_application_status(
            application_id,
            status=payload.status,
            note=payload.note,
            next_followup_at=payload.next_followup_at,
            changed_by=payload.changed_by,
        )
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


@app.get(
    "/api/applications/{application_id}/history",
    response_model=List[StatusHistoryOut],
    tags=["Applications"],
)
def get_application_history(application_id: str):
    try:
        return service.list_status_history(application_id)
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


# ---------------- AI Analysis, Documents & Interview Prep ----------------
@app.post(
    "/api/applications/{application_id}/gap-analysis",
    response_model=GapAnalysisOut,
    tags=["AI Assistant"],
)
def run_gap_analysis(application_id: str):
    try:
        return service.run_gap_analysis(application_id)
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


@app.post(
    "/api/applications/{application_id}/documents",
    response_model=List[TailoredDocumentOut],
    tags=["AI Assistant"],
)
def generate_tailored_documents(application_id: str, payload: TailoredDocumentRequest):
    try:
        return service.generate_documents(
            application_id, doc_types=payload.doc_types, tone=payload.tone
        )
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


@app.get(
    "/api/applications/{application_id}/documents",
    response_model=List[TailoredDocumentOut],
    tags=["AI Assistant"],
)
def list_tailored_documents(application_id: str):
    try:
        return service.list_documents(application_id)
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


@app.get(
    "/api/applications/{application_id}/documents/{document_id}/export",
    tags=["AI Assistant"],
)
def export_tailored_document(
    application_id: str,
    document_id: str,
    format: Literal["pdf", "md"] = Query(default="pdf"),
):
    try:
        detail = service.get_application_detail(application_id)
        doc = service.get_document(application_id, document_id)
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc

    job = detail["job"]
    candidate = detail["candidate"]
    base_name = _safe_filename(f"{candidate['full_name']}-{job['company']}-{doc['doc_type']}-v{doc['version']}")

    if format == "md":
        return Response(
            content=doc["content_markdown"].encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{base_name}.md"'},
        )

    pdf_title = f"{doc['doc_type'].replace('_', ' ').title()} — {job['title']} @ {job['company']}"
    pdf_bytes = markdown_to_pdf_bytes(pdf_title, doc["content_markdown"])
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{base_name}.pdf"'},
    )


@app.post(
    "/api/applications/{application_id}/interview-questions",
    response_model=List[InterviewQuestionOut],
    tags=["AI Assistant"],
)
def generate_interview_questions(application_id: str, payload: InterviewPrepRequest):
    try:
        return service.generate_interview_prep(
            application_id, question_count=payload.question_count
        )
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


@app.get(
    "/api/applications/{application_id}/interview-questions",
    response_model=List[InterviewQuestionOut],
    tags=["AI Assistant"],
)
def list_interview_questions(application_id: str):
    try:
        return service.list_interview_questions(application_id)
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


# ---------------- n8n Orchestration & Telemetry ----------------
@app.post(
    "/api/pipeline/intake",
    response_model=PipelineIntakeResponse,
    status_code=201,
    tags=["n8n Orchestration"],
)
def pipeline_intake(payload: PipelineIntakeRequest):
    try:
        return service.run_intake_pipeline(
            candidate_id=payload.candidate_id,
            job_payload=payload.job.model_dump(),
            generate_documents=payload.generate_documents,
            generate_interview_prep=payload.generate_interview_prep,
            question_count=payload.question_count,
            tone=payload.tone,
        )
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


@app.get(
    "/api/followups/due",
    response_model=List[PipelineSummaryRow],
    tags=["n8n Orchestration"],
)
def list_due_followups():
    return service.list_due_followups()


@app.post(
    "/api/applications/{application_id}/followup-draft",
    response_model=FollowupDraftOut,
    tags=["n8n Orchestration"],
)
def draft_followup_email(application_id: str):
    try:
        return service.draft_followup_email(application_id)
    except NotFoundError as exc:
        raise _handle_not_found(exc) from exc


@app.get("/api/analytics/llm-usage", response_model=LlmUsageSummaryOut, tags=["Analytics"])
def get_llm_usage():
    return service.get_llm_usage_summary()
