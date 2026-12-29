-- AI Job Application Assistant — PostgreSQL Schema
-- Initializes tables, constraints, indexes, triggers, and reporting views.

CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- ---------------------------------------------------------------------------
-- 1. Candidates (CV Profiles)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS candidates (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    full_name         TEXT NOT NULL,
    email             TEXT NOT NULL UNIQUE,
    headline          TEXT NOT NULL DEFAULT '',
    cv_text           TEXT NOT NULL,
    skills            TEXT[] NOT NULL DEFAULT '{}',
    years_experience  NUMERIC(4, 1) DEFAULT 0,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- ---------------------------------------------------------------------------
-- 2. Jobs (Ingested Job Descriptions)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS jobs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    external_id         TEXT UNIQUE,
    company             TEXT NOT NULL,
    title               TEXT NOT NULL,
    location            TEXT NOT NULL DEFAULT 'Remote',
    work_mode           TEXT NOT NULL DEFAULT 'remote'
                        CHECK (work_mode IN ('remote', 'hybrid', 'onsite')),
    salary_range        TEXT DEFAULT '',
    source_url          TEXT DEFAULT '',
    description_text    TEXT NOT NULL,
    required_skills     TEXT[] NOT NULL DEFAULT '{}',
    nice_to_have_skills TEXT[] NOT NULL DEFAULT '{}',
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_jobs_company_title ON jobs (company, title);

-- ---------------------------------------------------------------------------
-- 3. Applications (Core Tracking Table)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS applications (
    id               UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    candidate_id     UUID NOT NULL REFERENCES candidates(id) ON DELETE CASCADE,
    job_id           UUID NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    status           TEXT NOT NULL DEFAULT 'saved'
                     CHECK (status IN (
                         'saved',
                         'tailored',
                         'applied',
                         'screening',
                         'interview',
                         'offer',
                         'rejected',
                         'withdrawn'
                     )),
    match_score      INTEGER CHECK (match_score >= 0 AND match_score <= 100),
    applied_at       TIMESTAMPTZ,
    next_followup_at TIMESTAMPTZ,
    notes            TEXT NOT NULL DEFAULT '',
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (candidate_id, job_id)
);

CREATE INDEX IF NOT EXISTS idx_applications_status ON applications (status);
CREATE INDEX IF NOT EXISTS idx_applications_followup ON applications (next_followup_at)
    WHERE next_followup_at IS NOT NULL;

-- ---------------------------------------------------------------------------
-- 4. CV-to-Job Gap Analyses
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS gap_analyses (
    id                   UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id       UUID NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    match_score          INTEGER NOT NULL CHECK (match_score >= 0 AND match_score <= 100),
    summary              TEXT NOT NULL,
    matched_skills       JSONB NOT NULL DEFAULT '[]'::jsonb,
    missing_skills       JSONB NOT NULL DEFAULT '[]'::jsonb,
    transferable_skills  JSONB NOT NULL DEFAULT '[]'::jsonb,
    seniority_alignment  TEXT NOT NULL DEFAULT 'aligned',
    recommendations      JSONB NOT NULL DEFAULT '[]'::jsonb,
    model_used           TEXT NOT NULL DEFAULT 'mock-heuristic',
    created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_gap_analyses_app ON gap_analyses (application_id, created_at DESC);

-- ---------------------------------------------------------------------------
-- 5. Tailored Documents (CV Summary/Bullets, Cover Letters, Follow-up Emails)
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tailored_documents (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id    UUID NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    doc_type          TEXT NOT NULL
                      CHECK (doc_type IN ('tailored_cv', 'cover_letter', 'followup_email')),
    content_markdown  TEXT NOT NULL,
    highlights        JSONB NOT NULL DEFAULT '[]'::jsonb,
    version           INTEGER NOT NULL DEFAULT 1,
    model_used        TEXT NOT NULL DEFAULT 'mock-heuristic',
    created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_tailored_docs_app_type
    ON tailored_documents (application_id, doc_type, version DESC);

-- ---------------------------------------------------------------------------
-- 6. Interview Prep Questions
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS interview_questions (
    id                        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id            UUID NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    category                  TEXT NOT NULL
                              CHECK (category IN ('technical', 'behavioral', 'gap_probing', 'role_specific')),
    difficulty                TEXT NOT NULL DEFAULT 'medium'
                              CHECK (difficulty IN ('easy', 'medium', 'hard')),
    question                  TEXT NOT NULL,
    rationale                 TEXT NOT NULL DEFAULT '',
    suggested_talking_points  JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at                TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_interview_questions_app ON interview_questions (application_id);

-- ---------------------------------------------------------------------------
-- 7. Application Status Audit Trail
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS application_status_history (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id  UUID NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    from_status     TEXT,
    to_status       TEXT NOT NULL,
    note            TEXT NOT NULL DEFAULT '',
    changed_by      TEXT NOT NULL DEFAULT 'system',
    changed_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_status_history_app
    ON application_status_history (application_id, changed_at DESC);

-- ---------------------------------------------------------------------------
-- Automatic updated_at Trigger
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION set_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = NOW();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS trg_candidates_updated_at ON candidates;
CREATE TRIGGER trg_candidates_updated_at
    BEFORE UPDATE ON candidates
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

DROP TRIGGER IF EXISTS trg_applications_updated_at ON applications;
CREATE TRIGGER trg_applications_updated_at
    BEFORE UPDATE ON applications
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ---------------------------------------------------------------------------
-- Views for Dashboards & n8n Automations
-- ---------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_application_pipeline AS
SELECT
    a.id AS application_id,
    c.id AS candidate_id,
    c.full_name AS candidate_name,
    c.email AS candidate_email,
    j.id AS job_id,
    j.company,
    j.title AS job_title,
    j.location,
    j.work_mode,
    j.source_url,
    a.status,
    a.match_score,
    a.applied_at,
    a.next_followup_at,
    a.updated_at,
    EXTRACT(DAY FROM (NOW() - a.updated_at))::INT AS days_since_update,
    (SELECT COUNT(*) FROM tailored_documents td WHERE td.application_id = a.id) AS document_count,
    (SELECT COUNT(*) FROM interview_questions iq WHERE iq.application_id = a.id) AS interview_question_count
FROM applications a
JOIN candidates c ON c.id = a.candidate_id
JOIN jobs j ON j.id = a.job_id;

CREATE OR REPLACE VIEW v_followup_queue AS
SELECT *
FROM v_application_pipeline
WHERE status IN ('applied', 'screening', 'interview')
  AND (
      (next_followup_at IS NOT NULL AND next_followup_at <= NOW())
      OR (next_followup_at IS NULL AND updated_at <= NOW() - INTERVAL '7 days')
  )
ORDER BY COALESCE(next_followup_at, updated_at) ASC;

-- ---------------------------------------------------------------------------
-- 8. LLM Usage, Latency & Cost Telemetry
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS llm_usage_logs (
    id                  UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    application_id      UUID REFERENCES applications(id) ON DELETE SET NULL,
    operation           TEXT NOT NULL,
    model_used          TEXT NOT NULL,
    prompt_tokens       INTEGER NOT NULL DEFAULT 0,
    completion_tokens   INTEGER NOT NULL DEFAULT 0,
    total_tokens        INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd  NUMERIC(10, 6) NOT NULL DEFAULT 0,
    latency_ms          INTEGER NOT NULL DEFAULT 0,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_llm_usage_created ON llm_usage_logs (created_at DESC);

CREATE OR REPLACE VIEW v_llm_usage_summary AS
SELECT
    operation,
    model_used,
    COUNT(*)::INT AS run_count,
    COALESCE(SUM(total_tokens), 0)::INT AS total_tokens,
    COALESCE(SUM(estimated_cost_usd), 0)::NUMERIC(10, 6) AS total_cost_usd,
    COALESCE(ROUND(AVG(latency_ms)), 0)::INT AS avg_latency_ms
FROM llm_usage_logs
GROUP BY operation, model_used
ORDER BY run_count DESC;
