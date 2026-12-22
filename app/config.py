"""Application configuration with relative, environment-overridable paths."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Default heuristic confidence cutoffs used to route uncertain profiles to human review.
# These values are starting heuristics chosen for conservative precision, not calibrated
# probabilities fitted against a labeled extraction benchmark.
DEFAULT_MIN_PROFILE_CONFIDENCE = 0.70
DEFAULT_MIN_FIELD_CONFIDENCE = 0.55
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"
DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GROQ_WHISPER_MODEL = "whisper-large-v3"
DEFAULT_GROQ_TTS_MODEL = "canopylabs/orpheus-v1-english"
DEFAULT_GROQ_TTS_VOICE = "autumn"
DEFAULT_LLM_TIMEOUT_SECONDS = 30.0
DEFAULT_LLM_MAX_RETRIES = 2
DEFAULT_LLM_MAX_OUTPUT_TOKENS = 2048
DEFAULT_DEV_AUTH_SECRET = "dev-local-ephemeral-secret-change-in-production"


def get_project_root() -> Path:
    """Return the project root directory (parent of the ``app`` package)."""
    return Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and an optional ``.env`` file.

    LLM settings intentionally support both the unified ``LLM_PROVIDER_MODE`` /
    ``GEMINI_*`` / ``GROQ_*`` variables and earlier Phase 2 aliases (``LLM_PROVIDER``,
    ``LLM_MODEL``, ``LLM_API_KEY``) so existing tests and scripts keep working seamlessly.
    """

    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="ANTBOX_",
        extra="ignore",
        populate_by_name=True,
    )

    data_dir: Path | None = None
    db_path: Path = Path("data/processed/antbox.duckdb")
    reports_dir: Path = Path("reports")
    prompts_dir: Path = Path("prompts")
    seed: int = 42

    # Legacy single-provider alias (preserved for backwards compatibility).
    llm_provider: Literal["mock", "gemini", "groq", "auto"] = Field(
        default="mock",
        validation_alias=AliasChoices("ANTBOX_LLM_PROVIDER", "LLM_PROVIDER"),
    )
    llm_model: str = Field(
        default=DEFAULT_GEMINI_MODEL,
        validation_alias=AliasChoices("ANTBOX_LLM_MODEL", "LLM_MODEL"),
    )
    llm_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("LLM_API_KEY", "ANTBOX_LLM_API_KEY"),
    )

    # Unified dual-provider router settings.
    llm_provider_mode: Literal["gemini", "groq", "auto", "mock"] = Field(
        default="mock",
        validation_alias=AliasChoices("LLM_PROVIDER_MODE", "ANTBOX_LLM_PROVIDER_MODE"),
    )
    llm_primary_provider: Literal["gemini", "groq"] = Field(
        default="gemini",
        validation_alias=AliasChoices("LLM_PRIMARY_PROVIDER", "ANTBOX_LLM_PRIMARY_PROVIDER"),
    )
    llm_secondary_provider: Literal["gemini", "groq", "none"] = Field(
        default="groq",
        validation_alias=AliasChoices("LLM_SECONDARY_PROVIDER", "ANTBOX_LLM_SECONDARY_PROVIDER"),
    )
    llm_offline_fallback: bool = Field(
        default=True,
        validation_alias=AliasChoices("LLM_OFFLINE_FALLBACK", "ANTBOX_LLM_OFFLINE_FALLBACK"),
    )
    gemini_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GEMINI_API_KEY", "ANTBOX_GEMINI_API_KEY"),
    )
    gemini_model: str = Field(
        default=DEFAULT_GEMINI_MODEL,
        validation_alias=AliasChoices("GEMINI_MODEL", "ANTBOX_GEMINI_MODEL"),
    )
    groq_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GROQ_API_KEY", "ANTBOX_GROQ_API_KEY"),
    )
    groq_model: str = Field(
        default=DEFAULT_GROQ_MODEL,
        validation_alias=AliasChoices("GROQ_MODEL", "ANTBOX_GROQ_MODEL"),
    )

    # Dedicated Groq Voice pipeline settings (strict credential isolation from main LLM).
    groq_voice_api_key: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GROQ_VOICE_API_KEY", "ANTBOX_GROQ_VOICE_API_KEY"),
    )
    groq_voice_api_1: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GROQ_VOICE_API_1", "ANTBOX_GROQ_VOICE_API_1"),
    )
    groq_voice_api_2: str | None = Field(
        default=None,
        validation_alias=AliasChoices("GROQ_VOICE_API_2", "ANTBOX_GROQ_VOICE_API_2"),
    )
    groq_whisper_model: str = Field(
        default=DEFAULT_GROQ_WHISPER_MODEL,
        validation_alias=AliasChoices("GROQ_WHISPER_MODEL", "GROQ_STT_MODEL", "ANTBOX_GROQ_WHISPER_MODEL"),
    )
    groq_tts_model: str = Field(
        default=DEFAULT_GROQ_TTS_MODEL,
        validation_alias=AliasChoices("GROQ_TTS_MODEL", "ANTBOX_GROQ_TTS_MODEL"),
    )
    groq_tts_voice: str = Field(
        default=DEFAULT_GROQ_TTS_VOICE,
        validation_alias=AliasChoices("GROQ_TTS_VOICE", "ANTBOX_GROQ_TTS_VOICE"),
    )
    llm_timeout_seconds: float = Field(
        default=DEFAULT_LLM_TIMEOUT_SECONDS,
        gt=0.0,
        validation_alias=AliasChoices("ANTBOX_LLM_TIMEOUT_SECONDS", "LLM_TIMEOUT_SECONDS"),
    )
    llm_max_retries: int = Field(
        default=DEFAULT_LLM_MAX_RETRIES,
        ge=0,
        le=5,
        validation_alias=AliasChoices("LLM_MAX_RETRIES", "ANTBOX_LLM_MAX_RETRIES"),
    )
    llm_max_output_tokens: int = Field(
        default=DEFAULT_LLM_MAX_OUTPUT_TOKENS,
        ge=64,
        le=8192,
        validation_alias=AliasChoices("LLM_MAX_OUTPUT_TOKENS", "ANTBOX_LLM_MAX_OUTPUT_TOKENS"),
    )

    # Confidence thresholds
    min_profile_confidence: float = Field(
        default=DEFAULT_MIN_PROFILE_CONFIDENCE,
        ge=0.0,
        le=1.0,
    )
    min_field_confidence: float = Field(
        default=DEFAULT_MIN_FIELD_CONFIDENCE,
        ge=0.0,
        le=1.0,
    )

    # Platform security, auth, CORS, and demo flags
    auth_mode: Literal["dev_local", "production"] = Field(
        default="dev_local",
        validation_alias=AliasChoices("ANTBOX_AUTH_MODE", "AUTH_MODE"),
    )
    auth_secret: str = Field(
        default=DEFAULT_DEV_AUTH_SECRET,
        validation_alias=AliasChoices("ANTBOX_AUTH_SECRET", "AUTH_SECRET"),
    )
    cors_origins: str = Field(
        default="http://localhost:5173,http://127.0.0.1:5173,http://127.0.0.1:8000",
        validation_alias=AliasChoices("ANTBOX_CORS_ORIGINS", "CORS_ORIGINS"),
    )
    rate_limit_per_minute: int = Field(
        default=180,
        ge=10,
        le=10000,
        validation_alias=AliasChoices("ANTBOX_RATE_LIMIT_PER_MINUTE", "RATE_LIMIT_PER_MINUTE"),
    )
    synthetic_demo: bool = Field(
        default=False,
        validation_alias=AliasChoices("ANTBOX_SYNTHETIC_DEMO", "SYNTHETIC_DEMO"),
    )
    retention_days: int = Field(
        default=90,
        ge=1,
        le=3650,
        validation_alias=AliasChoices("ANTBOX_RETENTION_DAYS", "RETENTION_DAYS"),
    )

    def __init__(self, **values: Any) -> None:
        init_keys = set(values)
        super().__init__(**values)
        # Keep legacy llm_api_key and gemini_api_key synchronized unless explicitly cleared in kwargs.
        if "llm_api_key" not in init_keys and not self.llm_api_key and self.gemini_api_key:
            self.llm_api_key = self.gemini_api_key
        if "gemini_api_key" not in init_keys and not self.gemini_api_key and self.llm_api_key:
            self.gemini_api_key = self.llm_api_key

    def resolved_cors_origins(self) -> list[str]:
        """Parse comma-separated CORS origins cleanly."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    def get_voice_api_keys(self) -> list[str]:
        """Return deduplicated dedicated Groq voice API keys (strictly isolated from main LLM)."""
        keys: list[str] = []
        for raw in (self.groq_voice_api_key, self.groq_voice_api_1, self.groq_voice_api_2):
            if not raw or not raw.strip():
                continue
            for part in raw.split(","):
                k = part.strip()
                if k and k not in keys:
                    keys.append(k)
        return keys

    def resolved_db_path(self, base_dir: Path | None = None) -> Path:
        """Resolve the DuckDB file path relative to the project root when not absolute."""
        root = base_dir if base_dir is not None else get_project_root()
        return self.db_path if self.db_path.is_absolute() else (root / self.db_path)

    def resolved_reports_dir(self, base_dir: Path | None = None) -> Path:
        """Resolve the reports directory relative to the project root when not absolute."""
        root = base_dir if base_dir is not None else get_project_root()
        return self.reports_dir if self.reports_dir.is_absolute() else (root / self.reports_dir)

    def resolved_prompts_dir(self, base_dir: Path | None = None) -> Path:
        """Resolve the versioned prompts directory relative to the project root."""
        root = base_dir if base_dir is not None else get_project_root()
        return self.prompts_dir if self.prompts_dir.is_absolute() else (root / self.prompts_dir)


def resolve_data_dir(settings: Settings | None = None, base_dir: Path | None = None) -> Path:
    """Resolve the local data pack directory without hardcoded machine paths.

    Search order:
    1. Explicit ``settings.data_dir`` (or ``ANTBOX_DATA_DIR`` env var), falling back to default
       discovery if a stale relative path was moved to the external private reference folder.
    2. ``<base_dir>/data/raw/antbox_ai_pack``.
    3. ``<base_dir>/antbox_ai_pack``.
    4. ``<base_dir.parent>/AntBox_PRIVATE_REFERENCES/data-pack/antbox_ai_pack``.
    """
    cfg = settings if settings is not None else Settings()
    root = base_dir if base_dir is not None else get_project_root()

    if cfg.data_dir is not None:
        candidate = cfg.data_dir if cfg.data_dir.is_absolute() else (root / cfg.data_dir)
        if candidate.exists():
            return candidate
        # Only raise immediately when the caller explicitly passed a custom non-default path;
        # if it was the default relative "antbox_ai_pack" relocated to AntBox_PRIVATE_REFERENCES,
        # check standard sibling discovery paths first.
        if cfg.data_dir != Path("antbox_ai_pack"):
            raise FileNotFoundError(f"Configured ANTBOX_DATA_DIR does not exist: {candidate}")

    candidates = [
        root / "data" / "raw" / "antbox_ai_pack",
        root / "antbox_ai_pack",
        root.parent / "AntBox_PRIVATE_REFERENCES" / "data-pack" / "antbox_ai_pack",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate

    checked = ", ".join(str(p) for p in candidates)
    raise FileNotFoundError(f"AntBox data pack not found. Checked: {checked}")
