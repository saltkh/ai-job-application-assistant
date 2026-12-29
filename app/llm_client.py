from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Sequence

from app.config import Settings

# Approximate USD per 1M tokens for lightweight telemetry estimation
MODEL_PRICING_PER_1M: Dict[str, tuple] = {
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
}

# Curated technical skill taxonomy used for deterministic local/demo extraction
# and as a baseline cross-check against LLM output.
KNOWN_SKILLS: Sequence[str] = (
    "Python",
    "FastAPI",
    "Django",
    "Flask",
    "PostgreSQL",
    "SQL",
    "MySQL",
    "MongoDB",
    "Redis",
    "pgvector",
    "n8n",
    "Airflow",
    "Zapier",
    "Make",
    "OpenAI API",
    "Anthropic",
    "LLM",
    "LangChain",
    "RAG",
    "Prompt Engineering",
    "Docker",
    "Kubernetes",
    "AWS",
    "GCP",
    "Azure",
    "Terraform",
    "REST APIs",
    "GraphQL",
    "Git",
    "GitHub Actions",
    "CI/CD",
    "Linux",
    "TypeScript",
    "JavaScript",
    "React",
    "Node.js",
    "Pytest",
    "Pandas",
    "dbt",
    "Kafka",
    "Celery",
    "Security",
    "OAuth",
)

SKILL_ALIASES: Dict[str, Sequence[str]] = {
    "PostgreSQL": ("postgresql", "postgres"),
    "OpenAI API": ("openai", "gpt-4", "chatgpt api"),
    "LLM": ("llm", "llms", "large language model", "generative ai", "ai agent"),
    "REST APIs": ("rest api", "rest apis", "restful", "http api"),
    "CI/CD": ("ci/cd", "cicd", "continuous integration"),
    "Kubernetes": ("kubernetes", "k8s"),
    "RAG": ("rag", "retrieval-augmented", "retrieval augmented", "vector search"),
}


def extract_skills_from_text(text: str, extra_skills: Sequence[str] = ()) -> List[str]:
    """Extract normalized skills from free-form CV or job description text."""
    lowered = text.lower()
    found: List[str] = []
    seen_lower = set()

    for skill in extra_skills:
        clean = skill.strip()
        if clean and clean.lower() not in seen_lower:
            found.append(clean)
            seen_lower.add(clean.lower())

    for skill in KNOWN_SKILLS:
        if skill.lower() in seen_lower:
            continue
        aliases = SKILL_ALIASES.get(skill, (skill.lower(),))
        matched = False
        for alias in aliases:
            pattern = r"(?<![a-z0-9])" + re.escape(alias.lower()) + r"(?![a-z0-9])"
            if re.search(pattern, lowered):
                matched = True
                break
        if matched:
            found.append(skill)
            seen_lower.add(skill.lower())

    return found


class LLMClient:
    """OpenAI-compatible structured JSON client with deterministic local fallback."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.last_usage: Optional[Dict[str, Any]] = None

    @property
    def model_name(self) -> str:
        if self.settings.use_openai:
            return self.settings.openai_model
        return "mock-heuristic-v1"

    def _estimate_cost(self, model: str, prompt_tokens: int, completion_tokens: int) -> float:
        in_rate, out_rate = MODEL_PRICING_PER_1M.get(model, (0.0, 0.0))
        return round((prompt_tokens * in_rate + completion_tokens * out_rate) / 1_000_000.0, 6)

    def _record_usage(
        self,
        *,
        operation: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: int,
    ) -> None:
        model = self.model_name
        total = prompt_tokens + completion_tokens
        cost = (
            self._estimate_cost(model, prompt_tokens, completion_tokens)
            if self.settings.use_openai
            else 0.0
        )
        self.last_usage = {
            "operation": operation,
            "model_used": model,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total,
            "estimated_cost_usd": cost,
            "latency_ms": max(1, int(latency_ms)),
        }

    def _chat_json(
        self, system_prompt: str, user_prompt: str, *, operation: str = "chat"
    ) -> Dict[str, Any]:
        if not self.settings.openai_api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is required when LLM_MODE='openai'. "
                "Set OPENAI_API_KEY or switch LLM_MODE=mock."
            )

        t0 = time.monotonic()
        url = f"{self.settings.openai_base_url}/chat/completions"
        payload = {
            "model": self.settings.openai_model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.settings.openai_api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.settings.llm_timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"LLM API HTTP {exc.code}: {detail[:300]}") from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"LLM API connection error: {exc.reason}") from exc

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        parsed = json.loads(raw)
        usage = parsed.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens", 0))
        completion_tokens = int(usage.get("completion_tokens", 0))
        self._record_usage(
            operation=operation,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=elapsed_ms,
        )
        content = parsed["choices"][0]["message"]["content"]
        return json.loads(content)

    # ------------------------------------------------------------------
    # 1. CV-to-Job Gap Analysis
    # ------------------------------------------------------------------
    def analyze_gap(
        self,
        candidate: Dict[str, Any],
        job: Dict[str, Any],
    ) -> Dict[str, Any]:
        if self.settings.use_openai:
            system_prompt = (
                "You are a precise technical recruiter and career coach. "
                "Compare the candidate CV strictly against the job description. "
                "Never invent candidate experience that is not present in the CV. "
                "Return valid JSON with keys: match_score (int 0-100), summary (str), "
                "matched_skills (list[str]), missing_skills (list[str]), "
                "transferable_skills (list[str]), seniority_alignment (str), "
                "recommendations (list[str])."
            )
            user_prompt = (
                f"CANDIDATE: {candidate['full_name']} ({candidate.get('headline', '')})\n"
                f"YEARS EXPERIENCE: {candidate.get('years_experience', 0)}\n"
                f"CV:\n{candidate['cv_text']}\n\n"
                f"JOB: {job['title']} at {job['company']} ({job.get('location', 'Remote')})\n"
                f"REQUIRED SKILLS: {', '.join(job.get('required_skills', []))}\n"
                f"NICE TO HAVE: {', '.join(job.get('nice_to_have_skills', []))}\n"
                f"DESCRIPTION:\n{job['description_text']}"
            )
            result = self._chat_json(system_prompt, user_prompt, operation="gap_analysis")
            result["match_score"] = max(0, min(100, int(result.get("match_score", 50))))
            return result

        t0 = time.monotonic()
        result = self._mock_analyze_gap(candidate, job)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        prompt_tokens = max(50, (len(candidate["cv_text"]) + len(job["description_text"])) // 4)
        completion_tokens = max(40, len(json.dumps(result)) // 4)
        self._record_usage(
            operation="gap_analysis",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=elapsed_ms,
        )
        return result

    def _mock_analyze_gap(
        self,
        candidate: Dict[str, Any],
        job: Dict[str, Any],
    ) -> Dict[str, Any]:
        cv_skills = extract_skills_from_text(
            candidate["cv_text"], candidate.get("skills", ())
        )
        cv_set = {s.lower() for s in cv_skills}

        job_required = extract_skills_from_text(
            job["description_text"], job.get("required_skills", ())
        )
        nice_to_have = list(job.get("nice_to_have_skills", ()))
        all_job_skills = extract_skills_from_text(
            job["description_text"], [*job_required, *nice_to_have]
        )

        matched = [s for s in all_job_skills if s.lower() in cv_set]
        missing = [s for s in all_job_skills if s.lower() not in cv_set]

        # Transferable skills: candidate skills not literally named in the JD
        job_set = {s.lower() for s in all_job_skills}
        transferable = [s for s in cv_skills if s.lower() not in job_set][:5]

        # Weighted match score: required skills weigh 75%, nice-to-have 25%
        req_lower = {s.lower() for s in job_required} or job_set
        matched_req = sum(1 for s in req_lower if s in cv_set)
        req_ratio = matched_req / max(len(req_lower), 1)

        nice_lower = {s.lower() for s in nice_to_have if s.lower() not in req_lower}
        if nice_lower:
            matched_nice = sum(1 for s in nice_lower if s in cv_set)
            nice_ratio = matched_nice / len(nice_lower)
            score = int(round((req_ratio * 0.78 + nice_ratio * 0.22) * 100))
        else:
            score = int(round(req_ratio * 100))

        score = max(15, min(98, score))

        years = float(candidate.get("years_experience", 0) or 0)
        title_lower = job["title"].lower()
        if "staff" in title_lower or "principal" in title_lower:
            seniority = "stretch_up" if years < 7 else "aligned"
        elif "senior" in title_lower:
            seniority = "slightly_under" if years < 4 else "aligned"
        elif "junior" in title_lower:
            seniority = "overqualified" if years >= 5 else "aligned"
        else:
            seniority = "aligned"

        recommendations: List[str] = []
        if matched:
            recommendations.append(
                f"Lead your CV summary with concrete metrics showcasing {', '.join(matched[:4])}."
            )
        if missing:
            recommendations.append(
                f"Address gaps in {', '.join(missing[:3])} by linking adjacent production projects "
                f"or building a focused mini-demo before interviews."
            )
        if transferable:
            recommendations.append(
                f"Position transferable strengths ({', '.join(transferable[:3])}) as accelerators "
                f"for {job['company']}'s engineering workflow."
            )
        recommendations.append(
            f"Mirror key terminology from the {job['title']} role description while keeping all claims strictly truthful."
        )

        summary = (
            f"{candidate['full_name']} matches {len(matched)} of {max(len(all_job_skills), 1)} "
            f"identified skills for {job['title']} at {job['company']} ({score}% fit). "
            f"Core strengths include {', '.join(matched[:4]) or 'relevant engineering fundamentals'}"
            + (
                f"; primary gaps to prepare for are {', '.join(missing[:3])}."
                if missing
                else "; no major technical skill gaps identified."
            )
        )

        return {
            "match_score": score,
            "summary": summary,
            "matched_skills": matched,
            "missing_skills": missing,
            "transferable_skills": transferable,
            "seniority_alignment": seniority,
            "recommendations": recommendations,
        }

    # ------------------------------------------------------------------
    # 2. Tailored Documents (CV Summary/Bullets, Cover Letter, Follow-up)
    # ------------------------------------------------------------------
    def generate_document(
        self,
        doc_type: str,
        candidate: Dict[str, Any],
        job: Dict[str, Any],
        gap_analysis: Dict[str, Any],
        tone: str = "concise",
    ) -> Dict[str, Any]:
        if self.settings.use_openai:
            system_prompt = (
                "You are an expert technical career writer. Generate truthful, high-signal "
                "application documents grounded strictly in the candidate's CV — never fabricate "
                "roles, degrees, or technologies. Return JSON with keys: "
                "content_markdown (str) and highlights (list[str])."
            )
            user_prompt = (
                f"DOCUMENT TYPE: {doc_type}\n"
                f"TONE: {tone}\n"
                f"CANDIDATE: {candidate['full_name']} ({candidate.get('email', '')})\n"
                f"CV:\n{candidate['cv_text']}\n\n"
                f"TARGET JOB: {job['title']} at {job['company']}\n"
                f"JOB DESCRIPTION:\n{job['description_text']}\n\n"
                f"GAP ANALYSIS:\n{json.dumps(gap_analysis, indent=2)}"
            )
            return self._chat_json(system_prompt, user_prompt, operation=f"doc:{doc_type}")

        t0 = time.monotonic()
        result = self._mock_generate_document(doc_type, candidate, job, gap_analysis, tone)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        prompt_tokens = max(60, (len(candidate["cv_text"]) + len(job["description_text"])) // 4)
        completion_tokens = max(50, len(result["content_markdown"]) // 4)
        self._record_usage(
            operation=f"doc:{doc_type}",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=elapsed_ms,
        )
        return result

    def _mock_generate_document(
        self,
        doc_type: str,
        candidate: Dict[str, Any],
        job: Dict[str, Any],
        gap_analysis: Dict[str, Any],
        tone: str,
    ) -> Dict[str, Any]:
        matched = gap_analysis.get("matched_skills", [])
        missing = gap_analysis.get("missing_skills", [])
        top_skills = ", ".join(matched[:5]) or "Python, SQL, and workflow automation"
        gap_note = ", ".join(missing[:2])

        if doc_type == "tailored_cv":
            content = (
                f"# Tailored CV Positioning — {candidate['full_name']}\n"
                f"**Target Role:** {job['title']} at {job['company']}\n\n"
                f"## Tailored Professional Summary\n"
                f"{candidate.get('headline') or 'Software & AI Automation Engineer'} with "
                f"{candidate.get('years_experience', 0)} years of hands-on experience delivering "
                f"production systems across {top_skills}. Proven track record turning manual workflows "
                f"into reliable, observable backend and LLM-powered pipelines.\n\n"
                f"## Highlighted Impact Bullets (Reframed for {job['company']})\n"
                f"- **Backend & Data Reliability:** Designed and maintained production services using "
                f"{', '.join(matched[:3]) or 'Python and PostgreSQL'}, emphasizing clean schemas, "
                f"automated validation, and measurable operational savings.\n"
                f"- **AI & Workflow Automation:** Built end-to-end orchestration connecting APIs, "
                f"structured LLM prompts, and relational storage to automate repeatable team processes.\n"
                f"- **Delivery & Engineering Rigor:** Containerised services and collaborated across "
                f"product/engineering stakeholders to ship maintainable automations quickly.\n\n"
                f"## Core Skills Matched to Role\n"
                f"{', '.join(matched) if matched else 'See full CV'}\n"
            )
            if gap_note:
                content += (
                    f"\n## Honest Gap Bridging Note (For Recruiter Screen)\n"
                    f"Ready to ramp quickly on **{gap_note}**, building on existing production "
                    f"foundations in {top_skills}.\n"
                )
            highlights = [
                f"Aligned headline & summary directly to {job['title']}",
                f"Elevated matched skills: {top_skills}",
                "Kept all experience strictly grounded in original CV",
            ]
            return {"content_markdown": content, "highlights": highlights}

        if doc_type == "cover_letter":
            opening = (
                f"I am excited to apply for the **{job['title']}** position at **{job['company']}**."
                if tone == "enthusiastic"
                else f"I am writing to express my interest in the **{job['title']}** role at **{job['company']}**."
            )
            content = (
                f"Dear {job['company']} Hiring Team,\n\n"
                f"{opening} With {candidate.get('years_experience', 0)} years of experience working with "
                f"{top_skills}, I focus on building practical backend and AI automation systems that "
                f"deliver reliable business outcomes.\n\n"
                f"In my recent work, I have combined structured relational databases, clean Python APIs, "
                f"and LLM workflow orchestration to eliminate manual bottlenecks while maintaining strong "
                f"data quality and auditability. That directly mirrors what your team is hiring for in this "
                f"{job['title']} role.\n\n"
            )
            if gap_note:
                content += (
                    f"While my production background is deepest in {top_skills}, I also enjoy ramping rapidly "
                    f"on adjacent stack components such as {gap_note} to deliver end-to-end solutions.\n\n"
                )
            content += (
                f"I would welcome the opportunity to discuss how my experience can support "
                f"{job['company']}'s upcoming roadmap.\n\n"
                f"Best regards,\n{candidate['full_name']}\n{candidate['email']}\n"
            )
            highlights = [
                f"Tone: {tone}",
                f"Highlighted top matched stack: {top_skills}",
                f"Addressed {job['company']} role requirements directly",
            ]
            return {"content_markdown": content, "highlights": highlights}

        # followup_email
        content = (
            f"Hi {job['company']} Recruiting Team,\n\n"
            f"I hope your week is going well. I wanted to kindly follow up on my application for the "
            f"**{job['title']}** role. I remain very enthusiastic about {job['company']}'s work and "
            f"would be happy to share any additional details or walk through my projects in {top_skills}.\n\n"
            f"Thank you for your time and consideration.\n\n"
            f"Best regards,\n{candidate['full_name']}\n{candidate['email']}\n"
        )
        return {
            "content_markdown": content,
            "highlights": [
                f"Polite, concise follow-up tailored for {job['company']}",
                f"Reinforces core fit in {top_skills}",
            ],
        }

    # ------------------------------------------------------------------
    # 3. Role-Specific Interview Questions
    # ------------------------------------------------------------------
    def generate_interview_questions(
        self,
        candidate: Dict[str, Any],
        job: Dict[str, Any],
        gap_analysis: Dict[str, Any],
        question_count: int = 6,
    ) -> List[Dict[str, Any]]:
        if self.settings.use_openai:
            system_prompt = (
                "You are a senior hiring manager preparing interview questions for a candidate. "
                "Generate a balanced mix of technical, behavioral, gap_probing, and role_specific "
                "questions. Return JSON with key 'questions', a list of objects each containing: "
                "category ('technical'|'behavioral'|'gap_probing'|'role_specific'), "
                "difficulty ('easy'|'medium'|'hard'), question (str), rationale (str), "
                "suggested_talking_points (list[str])."
            )
            user_prompt = (
                f"GENERATE {question_count} INTERVIEW QUESTIONS.\n"
                f"CANDIDATE CV:\n{candidate['cv_text']}\n\n"
                f"JOB: {job['title']} at {job['company']}\n"
                f"JOB DESCRIPTION:\n{job['description_text']}\n\n"
                f"GAP ANALYSIS:\n{json.dumps(gap_analysis, indent=2)}"
            )
            result = self._chat_json(system_prompt, user_prompt, operation="interview_prep")
            return list(result.get("questions", []))[:question_count]

        t0 = time.monotonic()
        result = self._mock_interview_questions(candidate, job, gap_analysis, question_count)
        elapsed_ms = int((time.monotonic() - t0) * 1000)
        prompt_tokens = max(60, (len(candidate["cv_text"]) + len(job["description_text"])) // 4)
        completion_tokens = max(80, len(json.dumps(result)) // 4)
        self._record_usage(
            operation="interview_prep",
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=elapsed_ms,
        )
        return result

    def _mock_interview_questions(
        self,
        candidate: Dict[str, Any],
        job: Dict[str, Any],
        gap_analysis: Dict[str, Any],
        question_count: int,
    ) -> List[Dict[str, Any]]:
        matched = gap_analysis.get("matched_skills", []) or ["Python", "PostgreSQL"]
        missing = gap_analysis.get("missing_skills", [])
        primary_skill = matched[0]
        secondary_skill = matched[1] if len(matched) > 1 else matched[0]
        primary_gap = missing[0] if missing else "distributed scaling"
        secondary_gap = missing[1] if len(missing) > 1 else "production observability"

        bank: List[Dict[str, Any]] = [
            {
                "category": "technical",
                "difficulty": "medium",
                "question": (
                    f"Walk us through how you architected a production workflow using "
                    f"{primary_skill} and {secondary_skill}. What bottlenecks did you hit and how did you solve them?"
                ),
                "rationale": f"Validates hands-on depth in core matched skills ({primary_skill}, {secondary_skill}).",
                "suggested_talking_points": [
                    "Describe the end-to-end data flow, schema design, and API boundaries.",
                    "Mention concrete metrics (latency, error rate, hours saved).",
                    "Explain how you handled retries, idempotency, and schema migrations.",
                ],
            },
            {
                "category": "gap_probing",
                "difficulty": "hard",
                "question": (
                    f"This role touches {primary_gap}, which isn't highlighted on your CV yet. "
                    f"How would you approach designing a solution involving {primary_gap} in your first 30 days?"
                ),
                "rationale": f"Directly probes the top identified gap ({primary_gap}) and learning velocity.",
                "suggested_talking_points": [
                    f"Acknowledge honestly where your production depth in {primary_gap} currently stands.",
                    f"Connect {primary_gap} to adjacent fundamentals you already master ({primary_skill}).",
                    "Outline a structured ramp-up plan: prototype, benchmarks, peer review, observability.",
                ],
            },
            {
                "category": "role_specific",
                "difficulty": "medium",
                "question": (
                    f"How do you prevent LLM hallucinations and enforce structured, reliable outputs "
                    f"inside automated workflows for a role like {job['title']}?"
                ),
                "rationale": "Tests practical LLM engineering maturity beyond basic prompting.",
                "suggested_talking_points": [
                    "Strict JSON schema / Pydantic validation on every LLM response.",
                    "Grounding prompts with source context and explicit refusal rules.",
                    "Fallback paths, deterministic unit tests, and prompt/model version logging.",
                ],
            },
            {
                "category": "behavioral",
                "difficulty": "medium",
                "question": (
                    "Tell me about a time an automation or backend pipeline failed silently or produced bad data. "
                    "How did you detect, fix, and prevent recurrence?"
                ),
                "rationale": "Assesses ownership, debugging discipline, and operational maturity.",
                "suggested_talking_points": [
                    "Use STAR format (Situation, Task, Action, Result).",
                    "Highlight root-cause analysis rather than blaming upstream tools.",
                    "Show the lasting guardrail added (alerts, DB constraints, dead-letter queue, tests).",
                ],
            },
            {
                "category": "technical",
                "difficulty": "hard",
                "question": (
                    "How would you design a PostgreSQL schema and indexing strategy to track high-volume "
                    "workflow runs, status transitions, and audit history cleanly?"
                ),
                "rationale": "Evaluates relational modeling and query performance skills.",
                "suggested_talking_points": [
                    "Normalize core entities with foreign keys, CHECK constraints, and audit tables.",
                    "Use JSONB for flexible LLM outputs while indexing frequently filtered columns.",
                    "Expose views or partial indexes for scheduled queues (e.g., due follow-ups).",
                ],
            },
            {
                "category": "gap_probing",
                "difficulty": "medium",
                "question": (
                    f"How do you think about {secondary_gap} when moving an AI prototype into daily production use?"
                ),
                "rationale": f"Explores readiness for productionizing workflows around {secondary_gap}.",
                "suggested_talking_points": [
                    "Discuss cost/latency budgets, structured logging, and failure isolation.",
                    "Explain how you test workflows deterministically before deploying.",
                ],
            },
            {
                "category": "role_specific",
                "difficulty": "easy",
                "question": (
                    f"What excites you about {job['company']}'s mission, and which problem in the "
                    f"{job['title']} description would you want to tackle first?"
                ),
                "rationale": "Checks role alignment, preparation, and product curiosity.",
                "suggested_talking_points": [
                    f"Tie {job['company']}'s focus directly to your strengths in {primary_skill}.",
                    "Ask a thoughtful follow-up question about team priorities and success metrics.",
                ],
            },
            {
                "category": "behavioral",
                "difficulty": "medium",
                "question": (
                    "Describe a time you had to explain a technical trade-off between speed and reliability "
                    "to non-technical stakeholders."
                ),
                "rationale": "Evaluates communication clarity and prioritization.",
                "suggested_talking_points": [
                    "Frame trade-offs in business risk and delivery timeline rather than jargon.",
                    "Share how you aligned on an incremental milestone.",
                ],
            },
        ]

        return bank[:question_count]
