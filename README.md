# AI Job Application Assistant

An end-to-end AI automation system that combines **Python (FastAPI)**, **PostgreSQL**, **n8n**, and **LLMs** to automate **CV-to-job gap analysis**, **tailored application documents**, **role-specific interview preparation**, and **application lifecycle tracking**.

---

## Web UI Preview

| 1. Analyze Job & Generate Pack | 2. CV Profile (PDF / DOCX Upload) |
|---|---|
| ![Analyze Job & Generate Pack](docs/screenshots/01-analyze-job.png) | ![CV Profile Upload](docs/screenshots/02-cv-profile.png) |

| 3. Application Pipeline Tracker | 4. LLM Usage, Tokens & Cost Telemetry |
|---|---|
| ![Application Tracker](docs/screenshots/03-application-tracker.png) | ![LLM Usage & Cost](docs/screenshots/04-llm-analytics.png) |

> **Try it locally in 1 command (no Docker needed):** `python3 run_local.py` → open **http://127.0.0.1:8000**

---

## Why This Project Exists
Applying strategically to technical roles requires repeating four high-friction steps for every posting:
1. Checking which required skills match your CV and where the real gaps are.
2. Reframing CV highlights and writing a grounded cover letter without inventing experience.
3. Preparing interview questions tailored to both the job description and your specific gaps.
4. Tracking application statuses and remembering to follow up on time.

This project automates that entire workflow behind a structured **FastAPI + PostgreSQL** backend orchestrated by **n8n**.

---

## Architecture

```mermaid
flowchart LR
    A[Job Intake Webhook / Form] --> B[n8n: Intake & Tailoring Pipeline]
    B -->|POST /api/pipeline/intake| C[Python FastAPI Service]
    C <-->|Structured JSON Prompts| D[LLM API / OpenAI-Compatible]
    C <-->|SQL + JSONB + Views| E[(PostgreSQL 16)]
    B -->|Score >= 70%: Priority Pack| F[Email / Notification]
    G[n8n: Weekday 09:00 Cron] -->|GET /api/followups/due| C
    G -->|POST /followup-draft| C
    G --> H[Daily Follow-up Digest Email]
```

---

## Core Features

- **Built-in Web UI Dashboard (`/`):** Interactive browser interface to upload your CV, fetch/paste jobs, inspect match scores & skill gaps, copy or export tailored documents, practice interview Q&As, update application statuses, and view LLM usage analytics.
- **PDF / DOCX / Markdown CV Upload & Job URL Fetcher:** Upload real CVs (`.pdf`, `.docx`, `.md`, `.txt`) for automatic text & skill extraction, and paste public job URLs (with SSRF protection) to auto-extract job descriptions.
- **CV-to-Job Gap Analysis:** Scores role fit (`0–100`), identifies `matched_skills`, `missing_skills`, `transferable_skills`, `seniority_alignment`, and concrete preparation recommendations.
- **Grounded Tailored Documents + PDF/Markdown Export:** Generates versioned `tailored_cv` positioning summaries/bullets, `cover_letter` drafts, and `followup_email` messages strictly grounded in the candidate's real CV — with one-click **`.pdf`** and **`.md`** downloads.
- **Role-Specific Interview Prep:** Generates categorized interview questions (`technical`, `behavioral`, `gap_probing`, `role_specific`) with rationale and suggested talking points.
- **PostgreSQL Application Tracker & LLM Telemetry:** Tracks candidates, jobs, applications, versioned documents, `application_status_history`, and per-call token/latency/cost logs (`llm_usage_logs` + `v_llm_usage_summary`), plus `v_application_pipeline` and `v_followup_queue` views.
- **n8n Workflow Orchestration:**
  - [`n8n/job_application_pipeline.json`](n8n/job_application_pipeline.json): Webhook intake → AI gap analysis & tailored pack → score-based routing (`>= 70%`) → notification & JSON response.
  - [`n8n/followup_reminder_agent.json`](n8n/followup_reminder_agent.json): Weekday cron → queries PostgreSQL follow-up queue → generates personalized follow-up email drafts → sends one daily digest.
- **Zero-Key Local Demo Mode:** Works out of the box with `LLM_MODE=auto` (falls back to a deterministic skill-extraction engine when `OPENAI_API_KEY` is unset, and automatically switches to OpenAI / any OpenAI-compatible LLM API when configured).

---

## PostgreSQL Schema Overview

Defined in [`db/init.sql`](db/init.sql) with seed data in [`db/seed.sql`](db/seed.sql):

| Table / View | Purpose |
|---|---|
| `candidates` | Candidate profile, raw CV text, extracted `skills TEXT[]`, years of experience |
| `jobs` | Ingested job postings, required & nice-to-have skills, source URL |
| `applications` | Core tracker (`status`, `match_score`, `applied_at`, `next_followup_at`) |
| `gap_analyses` | Structured LLM gap analysis outputs (`JSONB` skill arrays & recommendations) |
| `tailored_documents` | Versioned markdown outputs (`tailored_cv`, `cover_letter`, `followup_email`) |
| `interview_questions` | Categorized interview prep questions & talking points |
| `application_status_history` | Immutable audit log of every status transition |
| `llm_usage_logs` | Per-call LLM token usage, latency (`ms`), and estimated cost (`USD`) |
| `v_application_pipeline` | Joined summary view for dashboards & reporting |
| `v_followup_queue` | Applications due for follow-up (consumed by n8n) |
| `v_llm_usage_summary` | Aggregated LLM usage & cost telemetry by operation |

---

## Quick Start

### Option A: Zero-Dependency Local Preview (No Docker Required)
Try the full interactive Web UI immediately using only built-in Python 3:
```bash
python3 run_local.py
```
Then open **http://127.0.0.1:8000** in your browser (pre-seeded with a sample CV and job analysis; set `OPENAI_API_KEY=...` in your environment to use live OpenAI models).

### Option B: Full Stack (Docker Compose — PostgreSQL + FastAPI + n8n)

1. **Configure environment variables:**
   ```bash
   cp .env.example .env
   # Optional: add OPENAI_API_KEY in .env (otherwise runs in deterministic local demo mode)
   ```

2. **Start PostgreSQL, FastAPI, and n8n:**
   ```bash
   docker compose up --build
   ```

3. **Access services:**
   - **Web UI Dashboard:** http://localhost:8000
   - **FastAPI Swagger UI:** http://localhost:8000/docs
   - **Health Check:** http://localhost:8000/health
   - **n8n Editor:** http://localhost:5678 (import workflows from `./n8n/`)

---

## Example API Usage

Trigger the full end-to-end intake pipeline using the seeded candidate (`11111111-1111-1111-1111-111111111111`):

```bash
curl -X POST http://localhost:8000/api/pipeline/intake \
  -H "Content-Type: application/json" \
  -d '{
    "candidate_id": "11111111-1111-1111-1111-111111111111",
    "job": {
      "company": "NordicAI Labs",
      "title": "AI Workflow & Backend Engineer",
      "location": "Remote (EU)",
      "work_mode": "remote",
      "description_text": "Build FastAPI services with PostgreSQL, n8n workflows, OpenAI API, Docker, pgvector, RAG, and Kubernetes.",
      "required_skills": ["Python", "FastAPI", "PostgreSQL", "n8n", "Docker"],
      "nice_to_have_skills": ["pgvector", "RAG", "Kubernetes"]
    },
    "generate_documents": true,
    "generate_interview_prep": true,
    "question_count": 6
  }'
```

See [`samples/sample_api_output.json`](samples/sample_api_output.json) for a full structured output example.

### Key Endpoints

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/` | Interactive Web UI dashboard |
| `POST` | `/api/candidates` | Create or update a candidate CV profile |
| `POST` | `/api/candidates/upload-cv` | Upload `.pdf` / `.docx` / `.md` / `.txt` CV & extract text + skills |
| `POST` | `/api/jobs/fetch-url` | Fetch & extract job description text from a public URL |
| `POST` | `/api/pipeline/intake` | One-call intake: save job + gap analysis + tailored docs + interview Qs |
| `GET` | `/api/applications/{id}/detail` | Fetch full application bundle (job, gap analysis, docs, Q&As, history) |
| `GET` | `/api/applications/{id}/documents/{doc_id}/export` | Download tailored CV or cover letter as `.pdf` or `.md` |
| `PATCH` | `/api/applications/{id}/status` | Update status & record audit trail |
| `GET` | `/api/followups/due` | List applications due for follow-up |
| `POST` | `/api/applications/{id}/followup-draft` | Draft a tailored follow-up email |
| `GET` | `/api/analytics/llm-usage` | Token usage, latency, and estimated LLM cost summary |

---

## Running Tests Locally

No database or API key is required to run the unit test suite (uses the in-memory repository and deterministic heuristic engine):

```bash
python3 -m unittest discover -s tests -v
```

---

## Repository Structure

```text
ai-job-application-assistant/
├── app/
│   ├── config.py           # Environment configuration (DB + LLM mode)
│   ├── db.py               # PostgreSQL (psycopg3) & in-memory repositories
│   ├── exporters.py        # Pure-Python multi-page PDF & Markdown exporter
│   ├── llm_client.py       # OpenAI-compatible structured JSON client + telemetry + fallback
│   ├── main.py             # FastAPI REST API + Web UI server
│   ├── parsers.py          # PDF/DOCX/MD/TXT CV parser + SSRF-safe job URL fetcher
│   ├── schemas.py          # Pydantic v2 request/response models
│   ├── services.py         # Gap analysis, document tailoring, interview prep & tracking
│   └── static/
│       └── index.html      # Built-in interactive Web UI dashboard
├── db/
│   ├── init.sql            # PostgreSQL tables, constraints, triggers, and views
│   └── seed.sql            # Sample candidate, job, and application data
├── docs/
│   └── screenshots/        # Web UI screenshots embedded in README
├── n8n/
│   ├── job_application_pipeline.json
│   └── followup_reminder_agent.json
├── samples/
│   ├── sample_cv.md
│   ├── sample_job_description.md
│   └── sample_api_output.json
├── tests/
│   └── test_services.py
├── run_local.py            # Zero-dependency local preview server (stdlib Python)
├── Dockerfile
├── docker-compose.yml
└── requirements.txt
```
