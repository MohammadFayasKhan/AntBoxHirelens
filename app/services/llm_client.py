"""Single swappable LLM interface for resume extraction (Mock default + Gemini optional).

Design goals:
- Privacy minimization: the prompt builder strips header/contact lines, removes flagged
  prompt-injection lines, and redacts stray emails, phone numbers, and URLs before
  passing anything to a provider.
- Untrusted output: every provider returns an ``LLMExtractionPayload`` validated by
  Pydantic, and the caller independently verifies every quote against the unmodified
  source resume before accepting it into a ``ResumeProfile``.
- Reproducibility: the offline mock provider is deterministic and requires zero keys.
"""

from __future__ import annotations

import json
import re
from abc import ABC, abstractmethod
from pathlib import Path

import httpx
from pydantic import BaseModel, ConfigDict, ValidationError

from app.config import Settings
from app.extraction.spans import SectionParseResult
from app.ingestion.parsers import sha256_bytes
from app.ingestion.validators import EMAIL_RE, LINK_TOKEN_RE
from app.models.profiles import (
    LLMExtractionPayload,
    LLMInternshipClaim,
    LLMProjectClaim,
    LLMSkillClaim,
)

DEFAULT_PROMPT_FILENAME = "resume_extraction_v1.txt"
PROMPT_VERSION_RE = re.compile(r"^PROMPT_VERSION:\s*(\S+)", re.MULTILINE)
PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s\-()]{8,14}\d)(?!\w)")
DURATION_PARENS_RE = re.compile(r"\(([^()]+)\)")

# Confidence constants for deterministic mock extraction (heuristic, uncalibrated).
MOCK_LISTED_SKILL_CONFIDENCE = 0.85
MOCK_DEMONSTRATED_SKILL_CONFIDENCE = 0.92
MOCK_PROJECT_CONFIDENCE = 0.90
MOCK_INTERNSHIP_CONFIDENCE = 0.90

# Curated technical skill lexicon and canonical alias map used by the offline mock provider.
# Keeping this explicit and local avoids inventing skills that are not written verbatim.
CANONICAL_SKILL_ALIASES: dict[str, str] = {
    "python": "Python",
    "py": "Python",
    "sql": "SQL",
    "postgresql": "PostgreSQL",
    "postgres": "PostgreSQL",
    "mysql": "MySQL",
    "sqlite": "SQLite",
    "mongodb": "MongoDB",
    "mongo": "MongoDB",
    "redis": "Redis",
    "duckdb": "DuckDB",
    "javascript": "JavaScript",
    "js": "JavaScript",
    "typescript": "TypeScript",
    "ts": "TypeScript",
    "java": "Java",
    "c++": "C++",
    "cpp": "C++",
    "c": "C",
    "go": "Go",
    "golang": "Go",
    "rust": "Rust",
    "react": "React",
    "react.js": "React",
    "reactjs": "React",
    "next.js": "Next.js",
    "nextjs": "Next.js",
    "node.js": "Node.js",
    "nodejs": "Node.js",
    "node": "Node.js",
    "express": "Express",
    "express.js": "Express",
    "fastapi": "FastAPI",
    "flask": "Flask",
    "django": "Django",
    "html": "HTML",
    "css": "CSS",
    "tailwind": "Tailwind CSS",
    "tailwind css": "Tailwind CSS",
    "docker": "Docker",
    "kubernetes": "Kubernetes",
    "k8s": "Kubernetes",
    "git": "Git",
    "github actions": "GitHub Actions",
    "ci/cd": "CI/CD",
    "linux": "Linux",
    "aws": "AWS",
    "gcp": "GCP",
    "azure": "Azure",
    "terraform": "Terraform",
    "rest": "REST APIs",
    "rest api": "REST APIs",
    "rest apis": "REST APIs",
    "graphql": "GraphQL",
    "grpc": "gRPC",
    "kafka": "Kafka",
    "airflow": "Airflow",
    "dbt": "dbt",
    "spark": "Spark",
    "pyspark": "PySpark",
    "pandas": "Pandas",
    "numpy": "NumPy",
    "scikit-learn": "scikit-learn",
    "sklearn": "scikit-learn",
    "pytorch": "PyTorch",
    "tensorflow": "TensorFlow",
    "keras": "Keras",
    "xgboost": "XGBoost",
    "lightgbm": "LightGBM",
    "transformers": "Transformers",
    "hugging face": "Hugging Face",
    "huggingface": "Hugging Face",
    "langchain": "LangChain",
    "rag": "RAG",
    "llm": "LLM",
    "llms": "LLM",
    "nlp": "NLP",
    "computer vision": "Computer Vision",
    "opencv": "OpenCV",
    "matplotlib": "Matplotlib",
    "seaborn": "Seaborn",
    "tableau": "Tableau",
    "power bi": "Power BI",
    "excel": "Excel",
    "pytest": "pytest",
    "jest": "Jest",
    "celery": "Celery",
    "rabbitmq": "RabbitMQ",
    "elasticsearch": "Elasticsearch",
    "faiss": "FAISS",
    "chromadb": "ChromaDB",
    "pinecone": "Pinecone",
    "mlflow": "MLflow",
    "wandb": "Weights & Biases",
    "openai": "OpenAI",
    "gemini": "Gemini",
    "prompt engineering": "Prompt Engineering",
    "statistics": "Statistics",
    "a/b testing": "A/B Testing",
    "data visualization": "Data Visualization",
    "etl": "ETL",
    "redux": "Redux",
    "firebase": "Firebase",
    "supabase": "Supabase",
    "nginx": "Nginx",
    "graphql api": "GraphQL",
}

# Short/ambiguous tokens require exact-case matching inside prose so everyday words
# like "go", "c", or "rest" do not trigger false skill detections.
CASE_SENSITIVE_PROSE_TOKENS = frozenset({"C", "Go", "REST", "Excel", "Git"})


def canonicalize_skill(raw_skill: str) -> str:
    """Map a skill token to a consistent display name without losing unknown skills."""
    cleaned = raw_skill.strip()
    return CANONICAL_SKILL_ALIASES.get(cleaned.lower(), cleaned)


class ExcerptLine(BaseModel):
    """Single PII-minimized, line-ID-anchored line safe to pass to an LLM provider."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    line_id: str
    section: str
    text: str


class MinimizedResumeExcerpt(BaseModel):
    """Redacted body-only resume excerpt with header, contact, and injection lines removed."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    lines: list[ExcerptLine]
    pii_redacted: bool = True
    excluded_line_count: int = 0

    def render_for_prompt(self) -> str:
        """Render lines as ``L004 [skills]: ...`` so the model returns stable line IDs."""
        return "\n".join(f"{ln.line_id} [{ln.section}]: {ln.text}" for ln in self.lines)


def _redact_inline_pii(text: str) -> tuple[str, bool]:
    """Redact stray emails, phone numbers, and URLs inside body lines."""
    redacted = EMAIL_RE.sub("[EMAIL]", text)
    redacted = LINK_TOKEN_RE.sub("[URL]", redacted)
    redacted = PHONE_RE.sub("[PHONE]", redacted)
    return redacted, (redacted != text)


def prepare_pii_minimized_excerpt(parse_result: SectionParseResult) -> MinimizedResumeExcerpt:
    """Build a minimal excerpt containing only non-header, non-injection body lines.

    Excluding the header removes candidate names, emails, phones, and profile URLs
    before any prompt leaves the machine. Dropping injection-flagged lines also stops
    embedded adversarial instructions from reaching an external LLM.
    """
    kept: list[ExcerptLine] = []
    excluded = 0
    for line in parse_result.lines:
        stripped = line.raw_text.strip()
        if not stripped:
            continue
        if line.is_header_line:
            continue
        if line.section == "header" or line.is_injection_line:
            excluded += 1
            continue
        # Only keep body sections useful for skill/project/internship extraction.
        if line.section not in {"skills", "projects", "experience"}:
            excluded += 1
            continue
        safe_text, _ = _redact_inline_pii(line.raw_text)
        kept.append(ExcerptLine(line_id=line.line_id, section=line.section, text=safe_text))
    return MinimizedResumeExcerpt(lines=kept, pii_redacted=True, excluded_line_count=excluded)


def load_extraction_prompt(
    prompts_dir: Path,
    filename: str = DEFAULT_PROMPT_FILENAME,
) -> tuple[str, str, str]:
    """Load a versioned prompt file and return ``(version, text, sha256)``."""
    prompt_path = prompts_dir / filename
    if not prompt_path.exists():
        raise FileNotFoundError(f"Extraction prompt file not found: {prompt_path}")
    raw_bytes = prompt_path.read_bytes()
    prompt_text = raw_bytes.decode("utf-8")
    version_match = PROMPT_VERSION_RE.search(prompt_text)
    version = version_match.group(1) if version_match else "unversioned"
    return version, prompt_text, sha256_bytes(raw_bytes)


class BaseResumeLLMClient(ABC):
    """Single swappable interface for resume evidence extraction providers."""

    provider_name: str
    model_name: str

    @abstractmethod
    def extract(self, excerpt: MinimizedResumeExcerpt, prompt_text: str) -> LLMExtractionPayload:
        """Extract unverified structured claims from a PII-minimized resume excerpt."""


def _find_skill_mentions_in_line(text: str, candidate_terms: list[str]) -> list[str]:
    """Find verbatim skill substrings in prose using boundary-safe regex checks.

    Sorting longest terms first prevents partial matches (for example preferring
    ``React.js`` over ``React`` or ``PostgreSQL`` over ``SQL`` when both overlap).
    """
    seen_spans: list[tuple[int, int]] = []
    found: list[str] = []

    for term in sorted(set(candidate_terms), key=len, reverse=True):
        if not term:
            continue
        flags = 0 if term in CASE_SENSITIVE_PROSE_TOKENS else re.IGNORECASE
        # Use non-alphanumeric boundaries so tokens like "C++" or "Node.js" match cleanly.
        pattern = re.compile(r"(?<![A-Za-z0-9_])" + re.escape(term) + r"(?![A-Za-z0-9_])", flags)
        for match in pattern.finditer(text):
            span = (match.start(), match.end())
            if any(span[0] < existing[1] and span[1] > existing[0] for existing in seen_spans):
                continue
            verbatim = match.group(0)
            seen_spans.append(span)
            found.append(verbatim)

    return found


def _derive_project_title(bullet_body: str) -> str:
    """Create a concise title from a project bullet without inventing words."""
    head = bullet_body.split(".", 1)[0].split(":", 1)[0].strip()
    words = head.split()
    return " ".join(words[:6]) if words else head


def _parse_internship_header(header_line: str) -> tuple[str, str, str | None]:
    """Parse ``Role, Organization (Duration)`` conservatively from an experience line."""
    duration: str | None = None
    cleaned = header_line.strip()
    dur_match = DURATION_PARENS_RE.search(cleaned)
    if dur_match:
        duration = dur_match.group(1).strip()
        cleaned = (cleaned[: dur_match.start()] + cleaned[dur_match.end() :]).strip(" ,|-")

    if "," in cleaned:
        role_part, org_part = cleaned.split(",", 1)
        return role_part.strip() or cleaned, org_part.strip() or "Unspecified", duration
    if " - " in cleaned:
        role_part, org_part = cleaned.split(" - ", 1)
        return role_part.strip() or cleaned, org_part.strip() or "Unspecified", duration
    return cleaned, "Unspecified", duration


class MockResumeLLMClient(BaseResumeLLMClient):
    """Deterministic offline extraction provider returning exact line-anchored claims.

    This provider lets the full pipeline, span verification, review routing, and tests
    run reproducibly with no API keys or network calls.
    """

    provider_name = "mock"
    model_name = "deterministic-rule-v1"

    def extract(self, excerpt: MinimizedResumeExcerpt, prompt_text: str) -> LLMExtractionPayload:
        del prompt_text  # Rule-based mock mirrors prompt contract without calling a model.

        skills_claims: list[LLMSkillClaim] = []
        project_claims: list[LLMProjectClaim] = []
        internship_claims: list[LLMInternshipClaim] = []

        # Collect listed skills first so project/experience lines can detect exact mentions
        # even if a skill is a niche tool not listed in CANONICAL_SKILL_ALIASES.
        listed_terms: list[str] = []
        for line in excerpt.lines:
            if line.section != "skills":
                continue
            for token in line.text.split(","):
                skill_text = token.strip()
                if not skill_text:
                    continue
                listed_terms.append(skill_text)
                skills_claims.append(
                    LLMSkillClaim(
                        skill_name=skill_text,
                        quote=skill_text,
                        line_id=line.line_id,
                        section="skills",
                        evidence_type="skill_listed",
                        confidence=MOCK_LISTED_SKILL_CONFIDENCE,
                    )
                )

        search_vocab = list(CANONICAL_SKILL_ALIASES.keys()) + listed_terms
        # Preserve exact-case entries for short ambiguous languages in prose.
        search_vocab = [
            term for term in search_vocab if term.upper() not in {"C", "GO"}
        ] + ["C", "Go"]

        # Parse project entries: pair a short non-bullet title line with its following bullet(s)
        # so multi-line projects are not double-counted as separate projects.
        proj_lines = [line for line in excerpt.lines if line.section == "projects"]
        p_idx = 0
        pending_title: str | None = None
        while p_idx < len(proj_lines):
            line = proj_lines[p_idx]
            stripped = line.text.strip()
            if not stripped:
                p_idx += 1
                continue

            if not stripped.startswith("- "):
                next_is_bullet = (
                    p_idx + 1 < len(proj_lines)
                    and proj_lines[p_idx + 1].text.strip().startswith("- ")
                )
                if next_is_bullet:
                    pending_title = stripped
                    p_idx += 1
                    continue
                bullet_body = stripped
                title = _derive_project_title(bullet_body)
            else:
                bullet_body = stripped[2:].strip()
                title = pending_title if pending_title else _derive_project_title(bullet_body)
                pending_title = None

            if not bullet_body:
                p_idx += 1
                continue

            mentions = _find_skill_mentions_in_line(bullet_body, search_vocab)
            for mention in mentions:
                skills_claims.append(
                    LLMSkillClaim(
                        skill_name=mention,
                        quote=mention,
                        line_id=line.line_id,
                        section="projects",
                        evidence_type="skill_demonstrated",
                        confidence=MOCK_DEMONSTRATED_SKILL_CONFIDENCE,
                    )
                )
            project_claims.append(
                LLMProjectClaim(
                    title=title,
                    summary=bullet_body,
                    skills_mentioned=mentions,
                    quote=bullet_body,
                    line_id=line.line_id,
                    confidence=MOCK_PROJECT_CONFIDENCE,
                )
            )
            p_idx += 1

        # Parse experience / internship entries (pairing header line with bullet summary).
        exp_lines = [line for line in excerpt.lines if line.section == "experience"]
        idx = 0
        while idx < len(exp_lines):
            current = exp_lines[idx]
            curr_text = current.text.strip()
            if not curr_text:
                idx += 1
                continue

            if not curr_text.startswith("- "):
                role, org, duration = _parse_internship_header(curr_text)
                summary_line = current
                summary_text = curr_text
                if idx + 1 < len(exp_lines) and exp_lines[idx + 1].text.strip().startswith("- "):
                    summary_line = exp_lines[idx + 1]
                    summary_text = summary_line.text.strip()[2:].strip()
                    idx += 1

                mentions = _find_skill_mentions_in_line(summary_text, search_vocab)
                for mention in mentions:
                    skills_claims.append(
                        LLMSkillClaim(
                            skill_name=mention,
                            quote=mention,
                            line_id=summary_line.line_id,
                            section="experience",
                            evidence_type="skill_demonstrated",
                            confidence=MOCK_DEMONSTRATED_SKILL_CONFIDENCE,
                        )
                    )
                internship_claims.append(
                    LLMInternshipClaim(
                        role=role,
                        organization=org,
                        duration=duration,
                        summary=summary_text,
                        skills_mentioned=mentions,
                        quote=summary_text,
                        line_id=summary_line.line_id,
                        confidence=MOCK_INTERNSHIP_CONFIDENCE,
                    )
                )
            else:
                # Standalone bullet with no preceding role header.
                bullet_body = curr_text[2:].strip()
                mentions = _find_skill_mentions_in_line(bullet_body, search_vocab)
                for mention in mentions:
                    skills_claims.append(
                        LLMSkillClaim(
                            skill_name=mention,
                            quote=mention,
                            line_id=current.line_id,
                            section="experience",
                            evidence_type="skill_demonstrated",
                            confidence=MOCK_DEMONSTRATED_SKILL_CONFIDENCE,
                        )
                    )
                internship_claims.append(
                    LLMInternshipClaim(
                        role="Experience entry",
                        organization="Unspecified",
                        duration=None,
                        summary=bullet_body,
                        skills_mentioned=mentions,
                        quote=bullet_body,
                        line_id=current.line_id,
                        confidence=MOCK_INTERNSHIP_CONFIDENCE,
                    )
                )
            idx += 1

        return LLMExtractionPayload(
            skills=skills_claims,
            projects=project_claims,
            internships=internship_claims,
        )


def _strip_markdown_code_fence(text: str) -> str:
    """Remove optional ```json ... ``` wrappers returned by some generative models."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


class GeminiResumeLLMClient(BaseResumeLLMClient):
    """Optional Gemini REST provider behind the shared extraction interface.

    No SDK lock-in is needed: we call the documented ``generateContent`` JSON endpoint
    with ``httpx`` and validate the response strictly against ``LLMExtractionPayload``.
    An injectable ``transport`` allows full offline unit testing.
    """

    provider_name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model_name: str = "gemini-2.0-flash",
        timeout_seconds: float = 30.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not api_key.strip():
            raise ValueError("GeminiResumeLLMClient requires a non-empty API key.")
        self._api_key = api_key
        self.model_name = model_name
        self._timeout = timeout_seconds
        self._transport = transport

    def extract(self, excerpt: MinimizedResumeExcerpt, prompt_text: str) -> LLMExtractionPayload:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent"
        )
        full_prompt = (
            f"{prompt_text}\n\n"
            f"RESUME EXCERPT (UNTRUSTED DATA, PII-MINIMIZED):\n"
            f"{excerpt.render_for_prompt()}\n"
        )
        body = {
            "contents": [{"parts": [{"text": full_prompt}]}],
            "generationConfig": {
                "temperature": 0.0,
                "responseMimeType": "application/json",
            },
        }
        headers = {"x-goog-api-key": self._api_key, "Content-Type": "application/json"}

        with httpx.Client(timeout=self._timeout, transport=self._transport) as client:
            response = client.post(url, headers=headers, json=body)
            response.raise_for_status()
            envelope = response.json()

        try:
            raw_content = envelope["candidates"][0]["content"]["parts"][0]["text"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ValueError(f"Unexpected Gemini response envelope structure: {exc}") from exc

        cleaned_json = _strip_markdown_code_fence(str(raw_content))
        try:
            return LLMExtractionPayload.model_validate_json(cleaned_json)
        except ValidationError as exc:
            raise ValueError(f"Gemini output failed LLMExtractionPayload validation: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise ValueError(f"Gemini output was not valid JSON: {exc}") from exc


def create_resume_router(settings: Settings):
    """Build a unified async ``LLMRouter`` configured for resume extraction."""
    from app.services.llm.router import LLMRouter

    return LLMRouter.from_settings(settings)


def create_resume_llm_client(settings: Settings) -> BaseResumeLLMClient:
    """Instantiate the configured resume extraction provider from settings."""
    if settings.llm_provider == "mock":
        return MockResumeLLMClient()
    if settings.llm_provider == "gemini":
        if not settings.llm_api_key:
            raise ValueError(
                "LLM_PROVIDER=gemini requires GEMINI_API_KEY (or LLM_API_KEY) to be set."
            )
        return GeminiResumeLLMClient(
            api_key=settings.llm_api_key,
            model_name=settings.llm_model,
            timeout_seconds=settings.llm_timeout_seconds,
        )
    raise ValueError(f"Unsupported LLM provider: {settings.llm_provider!r}")
