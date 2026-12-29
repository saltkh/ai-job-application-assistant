-- Sample seed data for immediate local exploration and n8n workflow testing.

INSERT INTO candidates (id, full_name, email, headline, cv_text, skills, years_experience)
VALUES (
    '11111111-1111-1111-1111-111111111111',
    'Alex Rivera',
    'alex.rivera@example.com',
    'AI Automation & Python Backend Engineer',
    E'Alex Rivera — AI Automation & Python Backend Engineer\n\nSummary:\nBackend and automation engineer with 4+ years building Python APIs, PostgreSQL data pipelines, and LLM-powered n8n workflows.\n\nExperience:\n- Automation Engineer at CloudScale (2023–Present): Built FastAPI services backed by PostgreSQL, orchestrated 15+ n8n workflows integrating OpenAI APIs, Slack, and HubSpot, reducing manual ops work by 65%.\n- Data & Python Developer at FinBridge (2021–2023): Designed ETL pipelines in Python and SQL, built REST APIs, and containerised services with Docker.\n\nSkills:\nPython, FastAPI, PostgreSQL, SQL, n8n, OpenAI API, Prompt Engineering, Docker, REST APIs, Git, Linux, GitHub Actions.',
    ARRAY['Python', 'FastAPI', 'PostgreSQL', 'SQL', 'n8n', 'OpenAI API', 'Docker', 'REST APIs', 'Git'],
    4.5
)
ON CONFLICT (email) DO NOTHING;

INSERT INTO jobs (id, external_id, company, title, location, work_mode, salary_range, source_url, description_text, required_skills, nice_to_have_skills)
VALUES (
    '22222222-2222-2222-2222-222222222222',
    'demo-nordicai-001',
    'NordicAI Labs',
    'AI Workflow & Backend Engineer',
    'Berlin / Remote (EU)',
    'remote',
    '€75,000 – €90,000',
    'https://jobs.example.com/nordicai/ai-workflow-engineer',
    E'We are hiring an AI Workflow & Backend Engineer to build production LLM automations and internal AI assistants.\n\nResponsibilities:\n- Design and maintain Python (FastAPI) backend services and PostgreSQL schemas.\n- Orchestrate multi-step AI agent workflows using n8n and LLM APIs.\n- Implement structured outputs, retrieval pipelines (RAG / pgvector), and evaluation suites.\n- Deploy containerised services on Kubernetes and monitor reliability.\n\nRequirements:\n- Strong Python, FastAPI, PostgreSQL, and Docker experience.\n- Hands-on experience with n8n or workflow orchestration and LLM APIs (OpenAI/Anthropic).\n- Familiarity with vector search (pgvector), Redis, and Kubernetes is a strong plus.',
    ARRAY['Python', 'FastAPI', 'PostgreSQL', 'Docker', 'n8n', 'LLM APIs'],
    ARRAY['pgvector', 'RAG', 'Redis', 'Kubernetes']
)
ON CONFLICT (external_id) DO NOTHING;

INSERT INTO applications (id, candidate_id, job_id, status, match_score, applied_at, next_followup_at, notes)
VALUES (
    '33333333-3333-3333-3333-333333333333',
    '11111111-1111-1111-1111-111111111111',
    '22222222-2222-2222-2222-222222222222',
    'applied',
    82,
    NOW() - INTERVAL '8 days',
    NOW() - INTERVAL '1 day',
    'Submitted tailored CV and cover letter via careers portal.'
)
ON CONFLICT (candidate_id, job_id) DO NOTHING;

INSERT INTO application_status_history (application_id, from_status, to_status, note, changed_by)
SELECT
    '33333333-3333-3333-3333-333333333333',
    'tailored',
    'applied',
    'Initial seeded application submitted 8 days ago.',
    'seed'
WHERE NOT EXISTS (
    SELECT 1 FROM application_status_history
    WHERE application_id = '33333333-3333-3333-3333-333333333333'
);
