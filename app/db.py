from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Protocol


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _stringify_uuids(row: Dict[str, Any]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, uuid.UUID):
            out[key] = str(value)
        else:
            out[key] = value
    return out


class Repository(Protocol):
    def close(self) -> None: ...
    def ping(self) -> bool: ...

    def create_candidate(self, data: Dict[str, Any]) -> Dict[str, Any]: ...
    def get_candidate(self, candidate_id: str) -> Optional[Dict[str, Any]]: ...
    def list_candidates(self) -> List[Dict[str, Any]]: ...

    def create_job(self, data: Dict[str, Any]) -> Dict[str, Any]: ...
    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]: ...
    def list_jobs(self) -> List[Dict[str, Any]]: ...

    def create_or_get_application(self, data: Dict[str, Any]) -> Dict[str, Any]: ...
    def get_application(self, application_id: str) -> Optional[Dict[str, Any]]: ...
    def update_application(
        self,
        application_id: str,
        *,
        status: Optional[str] = None,
        match_score: Optional[int] = None,
        applied_at: Optional[datetime] = None,
        next_followup_at: Optional[datetime] = None,
        notes: Optional[str] = None,
        changed_by: str = "system",
        history_note: str = "",
    ) -> Optional[Dict[str, Any]]: ...
    def list_status_history(self, application_id: str) -> List[Dict[str, Any]]: ...

    def save_gap_analysis(self, application_id: str, data: Dict[str, Any]) -> Dict[str, Any]: ...
    def get_latest_gap_analysis(self, application_id: str) -> Optional[Dict[str, Any]]: ...

    def save_tailored_document(self, application_id: str, data: Dict[str, Any]) -> Dict[str, Any]: ...
    def list_tailored_documents(self, application_id: str) -> List[Dict[str, Any]]: ...
    def get_tailored_document(
        self, application_id: str, document_id: str
    ) -> Optional[Dict[str, Any]]: ...

    def replace_interview_questions(
        self, application_id: str, questions: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]: ...
    def list_interview_questions(self, application_id: str) -> List[Dict[str, Any]]: ...

    def list_pipeline(self, status: Optional[str] = None) -> List[Dict[str, Any]]: ...
    def list_due_followups(self) -> List[Dict[str, Any]]: ...

    def log_llm_usage(
        self, application_id: Optional[str], data: Dict[str, Any]
    ) -> Dict[str, Any]: ...
    def get_llm_usage_summary(self) -> Dict[str, Any]: ...


class PostgresRepository:
    """PostgreSQL implementation backed by psycopg3 ConnectionPool."""

    def __init__(self, database_url: str) -> None:
        from psycopg.rows import dict_row
        from psycopg_pool import ConnectionPool

        self._dict_row = dict_row
        self.pool = ConnectionPool(
            conninfo=database_url,
            min_size=1,
            max_size=10,
            kwargs={"row_factory": dict_row},
            open=True,
        )

    def close(self) -> None:
        self.pool.close()

    def ping(self) -> bool:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT 1 AS ok").fetchone()
            return bool(row and row["ok"] == 1)

    # ---------------- Candidates ----------------
    def create_candidate(self, data: Dict[str, Any]) -> Dict[str, Any]:
        sql = """
            INSERT INTO candidates (full_name, email, headline, cv_text, skills, years_experience)
            VALUES (%(full_name)s, %(email)s, %(headline)s, %(cv_text)s, %(skills)s, %(years_experience)s)
            ON CONFLICT (email) DO UPDATE SET
                full_name = EXCLUDED.full_name,
                headline = EXCLUDED.headline,
                cv_text = EXCLUDED.cv_text,
                skills = EXCLUDED.skills,
                years_experience = EXCLUDED.years_experience
            RETURNING *;
        """
        with self.pool.connection() as conn:
            row = conn.execute(sql, data).fetchone()
            conn.commit()
            return _stringify_uuids(row)

    def get_candidate(self, candidate_id: str) -> Optional[Dict[str, Any]]:
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT * FROM candidates WHERE id = %s", (candidate_id,)
            ).fetchone()
            return _stringify_uuids(row) if row else None

    def list_candidates(self) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT * FROM candidates ORDER BY created_at DESC").fetchall()
            return [_stringify_uuids(r) for r in rows]

    # ---------------- Jobs ----------------
    def create_job(self, data: Dict[str, Any]) -> Dict[str, Any]:
        if data.get("external_id"):
            sql = """
                INSERT INTO jobs (
                    external_id, company, title, location, work_mode, salary_range,
                    source_url, description_text, required_skills, nice_to_have_skills
                )
                VALUES (
                    %(external_id)s, %(company)s, %(title)s, %(location)s, %(work_mode)s,
                    %(salary_range)s, %(source_url)s, %(description_text)s,
                    %(required_skills)s, %(nice_to_have_skills)s
                )
                ON CONFLICT (external_id) DO UPDATE SET
                    company = EXCLUDED.company,
                    title = EXCLUDED.title,
                    location = EXCLUDED.location,
                    work_mode = EXCLUDED.work_mode,
                    salary_range = EXCLUDED.salary_range,
                    source_url = EXCLUDED.source_url,
                    description_text = EXCLUDED.description_text,
                    required_skills = EXCLUDED.required_skills,
                    nice_to_have_skills = EXCLUDED.nice_to_have_skills
                RETURNING *;
            """
        else:
            sql = """
                INSERT INTO jobs (
                    external_id, company, title, location, work_mode, salary_range,
                    source_url, description_text, required_skills, nice_to_have_skills
                )
                VALUES (
                    %(external_id)s, %(company)s, %(title)s, %(location)s, %(work_mode)s,
                    %(salary_range)s, %(source_url)s, %(description_text)s,
                    %(required_skills)s, %(nice_to_have_skills)s
                )
                RETURNING *;
            """
        with self.pool.connection() as conn:
            row = conn.execute(sql, data).fetchone()
            conn.commit()
            return _stringify_uuids(row)

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self.pool.connection() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id = %s", (job_id,)).fetchone()
            return _stringify_uuids(row) if row else None

    def list_jobs(self) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC").fetchall()
            return [_stringify_uuids(r) for r in rows]

    # ---------------- Applications ----------------
    def create_or_get_application(self, data: Dict[str, Any]) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            existing = conn.execute(
                "SELECT * FROM applications WHERE candidate_id = %s AND job_id = %s",
                (data["candidate_id"], data["job_id"]),
            ).fetchone()
            if existing:
                return _stringify_uuids(existing)

            row = conn.execute(
                """
                INSERT INTO applications (candidate_id, job_id, status, notes, next_followup_at)
                VALUES (%(candidate_id)s, %(job_id)s, %(status)s, %(notes)s, %(next_followup_at)s)
                RETURNING *;
                """,
                data,
            ).fetchone()
            conn.execute(
                """
                INSERT INTO application_status_history (application_id, from_status, to_status, note, changed_by)
                VALUES (%s, NULL, %s, %s, %s)
                """,
                (row["id"], row["status"], "Application created", "system"),
            )
            conn.commit()
            return _stringify_uuids(row)

    def get_application(self, application_id: str) -> Optional[Dict[str, Any]]:
        with self.pool.connection() as conn:
            row = conn.execute(
                "SELECT * FROM applications WHERE id = %s", (application_id,)
            ).fetchone()
            return _stringify_uuids(row) if row else None

    def update_application(
        self,
        application_id: str,
        *,
        status: Optional[str] = None,
        match_score: Optional[int] = None,
        applied_at: Optional[datetime] = None,
        next_followup_at: Optional[datetime] = None,
        notes: Optional[str] = None,
        changed_by: str = "system",
        history_note: str = "",
    ) -> Optional[Dict[str, Any]]:
        with self.pool.connection() as conn:
            current = conn.execute(
                "SELECT * FROM applications WHERE id = %s", (application_id,)
            ).fetchone()
            if not current:
                return None

            new_status = status if status is not None else current["status"]
            new_score = match_score if match_score is not None else current["match_score"]
            new_applied_at = applied_at if applied_at is not None else current["applied_at"]
            new_followup = (
                next_followup_at if next_followup_at is not None else current["next_followup_at"]
            )
            new_notes = notes if notes is not None else current["notes"]

            row = conn.execute(
                """
                UPDATE applications
                SET status = %s,
                    match_score = %s,
                    applied_at = %s,
                    next_followup_at = %s,
                    notes = %s
                WHERE id = %s
                RETURNING *;
                """,
                (new_status, new_score, new_applied_at, new_followup, new_notes, application_id),
            ).fetchone()

            if status is not None and status != current["status"]:
                conn.execute(
                    """
                    INSERT INTO application_status_history
                        (application_id, from_status, to_status, note, changed_by)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (application_id, current["status"], status, history_note, changed_by),
                )

            conn.commit()
            return _stringify_uuids(row)

    def list_status_history(self, application_id: str) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM application_status_history
                WHERE application_id = %s
                ORDER BY changed_at DESC
                """,
                (application_id,),
            ).fetchall()
            return [_stringify_uuids(r) for r in rows]

    # ---------------- Gap Analyses ----------------
    def save_gap_analysis(self, application_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        from psycopg.types.json import Jsonb

        with self.pool.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO gap_analyses (
                    application_id, match_score, summary, matched_skills, missing_skills,
                    transferable_skills, seniority_alignment, recommendations, model_used
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *;
                """,
                (
                    application_id,
                    data["match_score"],
                    data["summary"],
                    Jsonb(data["matched_skills"]),
                    Jsonb(data["missing_skills"]),
                    Jsonb(data["transferable_skills"]),
                    data["seniority_alignment"],
                    Jsonb(data["recommendations"]),
                    data["model_used"],
                ),
            ).fetchone()
            conn.commit()
            return _stringify_uuids(row)

    def get_latest_gap_analysis(self, application_id: str) -> Optional[Dict[str, Any]]:
        with self.pool.connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM gap_analyses
                WHERE application_id = %s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (application_id,),
            ).fetchone()
            return _stringify_uuids(row) if row else None

    # ---------------- Tailored Documents ----------------
    def save_tailored_document(self, application_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        from psycopg.types.json import Jsonb

        with self.pool.connection() as conn:
            ver_row = conn.execute(
                """
                SELECT COALESCE(MAX(version), 0) + 1 AS next_version
                FROM tailored_documents
                WHERE application_id = %s AND doc_type = %s
                """,
                (application_id, data["doc_type"]),
            ).fetchone()
            next_version = int(ver_row["next_version"])
            row = conn.execute(
                """
                INSERT INTO tailored_documents (
                    application_id, doc_type, content_markdown, highlights, version, model_used
                )
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING *;
                """,
                (
                    application_id,
                    data["doc_type"],
                    data["content_markdown"],
                    Jsonb(data["highlights"]),
                    next_version,
                    data["model_used"],
                ),
            ).fetchone()
            conn.commit()
            return _stringify_uuids(row)

    def list_tailored_documents(self, application_id: str) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM tailored_documents
                WHERE application_id = %s
                ORDER BY doc_type, version DESC
                """,
                (application_id,),
            ).fetchall()
            return [_stringify_uuids(r) for r in rows]

    def get_tailored_document(
        self, application_id: str, document_id: str
    ) -> Optional[Dict[str, Any]]:
        with self.pool.connection() as conn:
            row = conn.execute(
                """
                SELECT * FROM tailored_documents
                WHERE application_id = %s AND id = %s
                """,
                (application_id, document_id),
            ).fetchone()
            return _stringify_uuids(row) if row else None

    # ---------------- Interview Questions ----------------
    def replace_interview_questions(
        self, application_id: str, questions: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        from psycopg.types.json import Jsonb

        inserted: List[Dict[str, Any]] = []
        with self.pool.connection() as conn:
            conn.execute(
                "DELETE FROM interview_questions WHERE application_id = %s",
                (application_id,),
            )
            for item in questions:
                row = conn.execute(
                    """
                    INSERT INTO interview_questions (
                        application_id, category, difficulty, question,
                        rationale, suggested_talking_points
                    )
                    VALUES (%s, %s, %s, %s, %s, %s)
                    RETURNING *;
                    """,
                    (
                        application_id,
                        item["category"],
                        item["difficulty"],
                        item["question"],
                        item["rationale"],
                        Jsonb(item["suggested_talking_points"]),
                    ),
                ).fetchone()
                inserted.append(_stringify_uuids(row))
            conn.commit()
        return inserted

    def list_interview_questions(self, application_id: str) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT * FROM interview_questions
                WHERE application_id = %s
                ORDER BY created_at ASC
                """,
                (application_id,),
            ).fetchall()
            return [_stringify_uuids(r) for r in rows]

    # ---------------- Views ----------------
    def list_pipeline(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            if status:
                rows = conn.execute(
                    """
                    SELECT * FROM v_application_pipeline
                    WHERE status = %s
                    ORDER BY updated_at DESC
                    """,
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM v_application_pipeline ORDER BY updated_at DESC"
                ).fetchall()
            return [_stringify_uuids(r) for r in rows]

    def list_due_followups(self) -> List[Dict[str, Any]]:
        with self.pool.connection() as conn:
            rows = conn.execute("SELECT * FROM v_followup_queue").fetchall()
            return [_stringify_uuids(r) for r in rows]

    # ---------------- LLM Telemetry ----------------
    def log_llm_usage(
        self, application_id: Optional[str], data: Dict[str, Any]
    ) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            row = conn.execute(
                """
                INSERT INTO llm_usage_logs (
                    application_id, operation, model_used, prompt_tokens,
                    completion_tokens, total_tokens, estimated_cost_usd, latency_ms
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *;
                """,
                (
                    application_id,
                    data["operation"],
                    data["model_used"],
                    int(data.get("prompt_tokens", 0)),
                    int(data.get("completion_tokens", 0)),
                    int(data.get("total_tokens", 0)),
                    float(data.get("estimated_cost_usd", 0.0)),
                    int(data.get("latency_ms", 0)),
                ),
            ).fetchone()
            conn.commit()
            return _stringify_uuids(row)

    def get_llm_usage_summary(self) -> Dict[str, Any]:
        with self.pool.connection() as conn:
            by_op = conn.execute("SELECT * FROM v_llm_usage_summary").fetchall()
            totals = conn.execute(
                """
                SELECT
                    COUNT(*)::INT AS total_runs,
                    COALESCE(SUM(total_tokens), 0)::INT AS total_tokens,
                    COALESCE(SUM(estimated_cost_usd), 0)::FLOAT AS total_cost_usd,
                    COALESCE(ROUND(AVG(latency_ms)), 0)::INT AS avg_latency_ms
                FROM llm_usage_logs
                """
            ).fetchone()
            recent = conn.execute(
                """
                SELECT * FROM llm_usage_logs
                ORDER BY created_at DESC
                LIMIT 20
                """
            ).fetchall()
            return {
                "totals": dict(totals) if totals else {
                    "total_runs": 0,
                    "total_tokens": 0,
                    "total_cost_usd": 0.0,
                    "avg_latency_ms": 0,
                },
                "by_operation": [
                    {**dict(r), "total_cost_usd": float(r["total_cost_usd"])} for r in by_op
                ],
                "recent": [
                    {**_stringify_uuids(r), "estimated_cost_usd": float(r["estimated_cost_usd"])}
                    for r in recent
                ],
            }


class InMemoryRepository:
    """In-memory repository used for unit tests and zero-DB local previews."""

    def __init__(self) -> None:
        self.candidates: Dict[str, Dict[str, Any]] = {}
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.applications: Dict[str, Dict[str, Any]] = {}
        self.gap_analyses: Dict[str, List[Dict[str, Any]]] = {}
        self.tailored_documents: Dict[str, List[Dict[str, Any]]] = {}
        self.interview_questions: Dict[str, List[Dict[str, Any]]] = {}
        self.status_history: Dict[str, List[Dict[str, Any]]] = {}
        self.llm_usage_logs: List[Dict[str, Any]] = []

    def close(self) -> None:
        return None

    def ping(self) -> bool:
        return True

    def create_candidate(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = _utcnow()
        for existing in self.candidates.values():
            if existing["email"] == data["email"]:
                existing.update(data)
                existing["updated_at"] = now
                return dict(existing)

        cid = str(uuid.uuid4())
        row = {**data, "id": cid, "created_at": now, "updated_at": now}
        self.candidates[cid] = row
        return dict(row)

    def get_candidate(self, candidate_id: str) -> Optional[Dict[str, Any]]:
        row = self.candidates.get(candidate_id)
        return dict(row) if row else None

    def list_candidates(self) -> List[Dict[str, Any]]:
        return sorted(
            (dict(r) for r in self.candidates.values()),
            key=lambda x: x["created_at"],
            reverse=True,
        )

    def create_job(self, data: Dict[str, Any]) -> Dict[str, Any]:
        now = _utcnow()
        ext_id = data.get("external_id")
        if ext_id:
            for existing in self.jobs.values():
                if existing.get("external_id") == ext_id:
                    existing.update(data)
                    return dict(existing)
        jid = str(uuid.uuid4())
        row = {**data, "id": jid, "created_at": now}
        self.jobs[jid] = row
        return dict(row)

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        row = self.jobs.get(job_id)
        return dict(row) if row else None

    def list_jobs(self) -> List[Dict[str, Any]]:
        return sorted(
            (dict(r) for r in self.jobs.values()),
            key=lambda x: x["created_at"],
            reverse=True,
        )

    def create_or_get_application(self, data: Dict[str, Any]) -> Dict[str, Any]:
        for existing in self.applications.values():
            if (
                existing["candidate_id"] == data["candidate_id"]
                and existing["job_id"] == data["job_id"]
            ):
                return dict(existing)

        now = _utcnow()
        aid = str(uuid.uuid4())
        row = {
            "id": aid,
            "candidate_id": data["candidate_id"],
            "job_id": data["job_id"],
            "status": data.get("status", "saved"),
            "match_score": None,
            "applied_at": None,
            "next_followup_at": data.get("next_followup_at"),
            "notes": data.get("notes", ""),
            "created_at": now,
            "updated_at": now,
        }
        self.applications[aid] = row
        self.status_history[aid] = [
            {
                "id": str(uuid.uuid4()),
                "application_id": aid,
                "from_status": None,
                "to_status": row["status"],
                "note": "Application created",
                "changed_by": "system",
                "changed_at": now,
            }
        ]
        return dict(row)

    def get_application(self, application_id: str) -> Optional[Dict[str, Any]]:
        row = self.applications.get(application_id)
        return dict(row) if row else None

    def update_application(
        self,
        application_id: str,
        *,
        status: Optional[str] = None,
        match_score: Optional[int] = None,
        applied_at: Optional[datetime] = None,
        next_followup_at: Optional[datetime] = None,
        notes: Optional[str] = None,
        changed_by: str = "system",
        history_note: str = "",
    ) -> Optional[Dict[str, Any]]:
        row = self.applications.get(application_id)
        if not row:
            return None

        prev_status = row["status"]
        if status is not None:
            row["status"] = status
        if match_score is not None:
            row["match_score"] = match_score
        if applied_at is not None:
            row["applied_at"] = applied_at
        if next_followup_at is not None:
            row["next_followup_at"] = next_followup_at
        if notes is not None:
            row["notes"] = notes
        row["updated_at"] = _utcnow()

        if status is not None and status != prev_status:
            self.status_history.setdefault(application_id, []).insert(
                0,
                {
                    "id": str(uuid.uuid4()),
                    "application_id": application_id,
                    "from_status": prev_status,
                    "to_status": status,
                    "note": history_note,
                    "changed_by": changed_by,
                    "changed_at": row["updated_at"],
                },
            )
        return dict(row)

    def list_status_history(self, application_id: str) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.status_history.get(application_id, [])]

    def save_gap_analysis(self, application_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        row = {
            **data,
            "id": str(uuid.uuid4()),
            "application_id": application_id,
            "created_at": _utcnow(),
        }
        self.gap_analyses.setdefault(application_id, []).insert(0, row)
        return dict(row)

    def get_latest_gap_analysis(self, application_id: str) -> Optional[Dict[str, Any]]:
        items = self.gap_analyses.get(application_id, [])
        return dict(items[0]) if items else None

    def save_tailored_document(self, application_id: str, data: Dict[str, Any]) -> Dict[str, Any]:
        docs = self.tailored_documents.setdefault(application_id, [])
        same_type = [d for d in docs if d["doc_type"] == data["doc_type"]]
        next_version = max((d["version"] for d in same_type), default=0) + 1
        row = {
            **data,
            "id": str(uuid.uuid4()),
            "application_id": application_id,
            "version": next_version,
            "created_at": _utcnow(),
        }
        docs.insert(0, row)
        return dict(row)

    def list_tailored_documents(self, application_id: str) -> List[Dict[str, Any]]:
        return [dict(d) for d in self.tailored_documents.get(application_id, [])]

    def get_tailored_document(
        self, application_id: str, document_id: str
    ) -> Optional[Dict[str, Any]]:
        for doc in self.tailored_documents.get(application_id, []):
            if doc["id"] == document_id:
                return dict(doc)
        return None

    def replace_interview_questions(
        self, application_id: str, questions: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        now = _utcnow()
        rows = [
            {
                **q,
                "id": str(uuid.uuid4()),
                "application_id": application_id,
                "created_at": now,
            }
            for q in questions
        ]
        self.interview_questions[application_id] = rows
        return [dict(r) for r in rows]

    def list_interview_questions(self, application_id: str) -> List[Dict[str, Any]]:
        return [dict(q) for q in self.interview_questions.get(application_id, [])]

    def list_pipeline(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        now = _utcnow()
        results: List[Dict[str, Any]] = []
        for app in self.applications.values():
            if status and app["status"] != status:
                continue
            cand = self.candidates[app["candidate_id"]]
            job = self.jobs[app["job_id"]]
            days_since = max(0, int((now - app["updated_at"]).total_seconds() // 86400))
            results.append(
                {
                    "application_id": app["id"],
                    "candidate_id": cand["id"],
                    "candidate_name": cand["full_name"],
                    "candidate_email": cand["email"],
                    "job_id": job["id"],
                    "company": job["company"],
                    "job_title": job["title"],
                    "location": job["location"],
                    "work_mode": job["work_mode"],
                    "source_url": job["source_url"],
                    "status": app["status"],
                    "match_score": app["match_score"],
                    "applied_at": app["applied_at"],
                    "next_followup_at": app["next_followup_at"],
                    "updated_at": app["updated_at"],
                    "days_since_update": days_since,
                    "document_count": len(self.tailored_documents.get(app["id"], [])),
                    "interview_question_count": len(self.interview_questions.get(app["id"], [])),
                }
            )
        return sorted(results, key=lambda r: r["updated_at"], reverse=True)

    def list_due_followups(self) -> List[Dict[str, Any]]:
        now = _utcnow()
        cutoff = now - timedelta(days=7)
        due: List[Dict[str, Any]] = []
        for row in self.list_pipeline():
            if row["status"] not in ("applied", "screening", "interview"):
                continue
            next_f = row["next_followup_at"]
            if (next_f is not None and next_f <= now) or (
                next_f is None and row["updated_at"] <= cutoff
            ):
                due.append(row)
        return due

    def log_llm_usage(
        self, application_id: Optional[str], data: Dict[str, Any]
    ) -> Dict[str, Any]:
        row = {
            "id": str(uuid.uuid4()),
            "application_id": application_id,
            "operation": data["operation"],
            "model_used": data["model_used"],
            "prompt_tokens": int(data.get("prompt_tokens", 0)),
            "completion_tokens": int(data.get("completion_tokens", 0)),
            "total_tokens": int(data.get("total_tokens", 0)),
            "estimated_cost_usd": float(data.get("estimated_cost_usd", 0.0)),
            "latency_ms": int(data.get("latency_ms", 0)),
            "created_at": _utcnow(),
        }
        self.llm_usage_logs.insert(0, row)
        return dict(row)

    def get_llm_usage_summary(self) -> Dict[str, Any]:
        logs = self.llm_usage_logs
        total_runs = len(logs)
        total_tokens = sum(r["total_tokens"] for r in logs)
        total_cost = round(sum(r["estimated_cost_usd"] for r in logs), 6)
        avg_latency = int(round(sum(r["latency_ms"] for r in logs) / total_runs)) if total_runs else 0

        grouped: Dict[tuple, List[Dict[str, Any]]] = {}
        for row in logs:
            grouped.setdefault((row["operation"], row["model_used"]), []).append(row)

        by_operation = [
            {
                "operation": op,
                "model_used": model,
                "run_count": len(items),
                "total_tokens": sum(i["total_tokens"] for i in items),
                "total_cost_usd": round(sum(i["estimated_cost_usd"] for i in items), 6),
                "avg_latency_ms": int(round(sum(i["latency_ms"] for i in items) / len(items))),
            }
            for (op, model), items in grouped.items()
        ]
        by_operation.sort(key=lambda r: r["run_count"], reverse=True)

        return {
            "totals": {
                "total_runs": total_runs,
                "total_tokens": total_tokens,
                "total_cost_usd": total_cost,
                "avg_latency_ms": avg_latency,
            },
            "by_operation": by_operation,
            "recent": [dict(r) for r in logs[:20]],
        }
