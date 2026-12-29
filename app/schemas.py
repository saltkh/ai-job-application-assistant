from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field

ApplicationStatus = Literal[
    "saved",
    "tailored",
    "applied",
    "screening",
    "interview",
    "offer",
    "rejected",
    "withdrawn",
]

WorkMode = Literal["remote", "hybrid", "onsite"]
DocType = Literal["tailored_cv", "cover_letter", "followup_email"]
QuestionCategory = Literal["technical", "behavioral", "gap_probing", "role_specific"]
DifficultyLevel = Literal["easy", "medium", "hard"]


class CandidateCreate(BaseModel):
    full_name: str = Field(..., min_length=2)
    email: str = Field(..., min_length=5)
    headline: str = ""
    cv_text: str = Field(..., min_length=20)
    skills: List[str] = Field(default_factory=list)
    years_experience: float = Field(default=0.0, ge=0.0)


class CandidateOut(CandidateCreate):
    id: str
    created_at: datetime
    updated_at: datetime


class JobCreate(BaseModel):
    external_id: Optional[str] = None
    company: str = Field(..., min_length=1)
    title: str = Field(..., min_length=2)
    location: str = "Remote"
    work_mode: WorkMode = "remote"
    salary_range: str = ""
    source_url: str = ""
    description_text: str = Field(..., min_length=20)
    required_skills: List[str] = Field(default_factory=list)
    nice_to_have_skills: List[str] = Field(default_factory=list)


class JobOut(JobCreate):
    id: str
    created_at: datetime


class ApplicationCreate(BaseModel):
    candidate_id: str
    job_id: str
    status: ApplicationStatus = "saved"
    notes: str = ""
    next_followup_at: Optional[datetime] = None


class ApplicationStatusUpdate(BaseModel):
    status: ApplicationStatus
    note: str = ""
    next_followup_at: Optional[datetime] = None
    changed_by: str = "user"


class ApplicationOut(BaseModel):
    id: str
    candidate_id: str
    job_id: str
    status: ApplicationStatus
    match_score: Optional[int] = None
    applied_at: Optional[datetime] = None
    next_followup_at: Optional[datetime] = None
    notes: str = ""
    created_at: datetime
    updated_at: datetime


class GapAnalysisOut(BaseModel):
    id: str
    application_id: str
    match_score: int = Field(..., ge=0, le=100)
    summary: str
    matched_skills: List[str]
    missing_skills: List[str]
    transferable_skills: List[str]
    seniority_alignment: str
    recommendations: List[str]
    model_used: str
    created_at: datetime


class TailoredDocumentRequest(BaseModel):
    doc_types: List[DocType] = Field(default_factory=lambda: ["tailored_cv", "cover_letter"])
    tone: Literal["concise", "executive", "enthusiastic"] = "concise"


class TailoredDocumentOut(BaseModel):
    id: str
    application_id: str
    doc_type: DocType
    content_markdown: str
    highlights: List[str]
    version: int
    model_used: str
    created_at: datetime


class InterviewPrepRequest(BaseModel):
    question_count: int = Field(default=6, ge=3, le=12)


class InterviewQuestionOut(BaseModel):
    id: str
    application_id: str
    category: QuestionCategory
    difficulty: DifficultyLevel
    question: str
    rationale: str
    suggested_talking_points: List[str]
    created_at: datetime


class PipelineIntakeRequest(BaseModel):
    """Single-call payload designed for n8n workflow orchestration."""

    candidate_id: str
    job: JobCreate
    generate_documents: bool = True
    generate_interview_prep: bool = True
    question_count: int = Field(default=6, ge=3, le=12)
    tone: Literal["concise", "executive", "enthusiastic"] = "concise"


class PipelineIntakeResponse(BaseModel):
    job: JobOut
    application: ApplicationOut
    gap_analysis: GapAnalysisOut
    documents: List[TailoredDocumentOut]
    interview_questions: List[InterviewQuestionOut]


class StatusHistoryOut(BaseModel):
    id: str
    application_id: str
    from_status: Optional[str] = None
    to_status: str
    note: str
    changed_by: str
    changed_at: datetime


class PipelineSummaryRow(BaseModel):
    application_id: str
    candidate_id: str
    candidate_name: str
    candidate_email: str
    job_id: str
    company: str
    job_title: str
    location: str
    work_mode: str
    source_url: str
    status: str
    match_score: Optional[int] = None
    applied_at: Optional[datetime] = None
    next_followup_at: Optional[datetime] = None
    updated_at: datetime
    days_since_update: int
    document_count: int
    interview_question_count: int


class FollowupDraftOut(BaseModel):
    application_id: str
    company: str
    job_title: str
    candidate_email: str
    subject: str
    body_markdown: str
    document: TailoredDocumentOut
    metadata: Dict[str, Any] = Field(default_factory=dict)


class JobUrlFetchRequest(BaseModel):
    url: str = Field(..., min_length=8)


class JobUrlFetchOut(BaseModel):
    source_url: str
    page_title: str
    description_text: str
    extracted_skills: List[str] = Field(default_factory=list)


class CvUploadPreviewOut(BaseModel):
    filename: str
    cv_text: str
    extracted_skills: List[str] = Field(default_factory=list)
    character_count: int


class ApplicationDetailOut(BaseModel):
    application: ApplicationOut
    candidate: CandidateOut
    job: JobOut
    gap_analysis: Optional[GapAnalysisOut] = None
    documents: List[TailoredDocumentOut] = Field(default_factory=list)
    interview_questions: List[InterviewQuestionOut] = Field(default_factory=list)
    history: List[StatusHistoryOut] = Field(default_factory=list)


class LlmUsageSummaryOut(BaseModel):
    totals: Dict[str, Any]
    by_operation: List[Dict[str, Any]]
    recent: List[Dict[str, Any]]
