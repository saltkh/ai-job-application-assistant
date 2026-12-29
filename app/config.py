from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    app_env: str = "development"
    database_url: str = ""
    llm_mode: str = "auto"  # "auto" | "openai" | "mock"
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    llm_timeout_seconds: int = 45
    log_level: str = "INFO"

    @property
    def use_openai(self) -> bool:
        mode = self.llm_mode.strip().lower()
        if mode == "mock":
            return False
        if mode == "openai":
            return True
        return bool(self.openai_api_key.strip())


def load_settings() -> Settings:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        pass

    return Settings(
        app_env=os.getenv("APP_ENV", "development"),
        database_url=os.getenv("DATABASE_URL", ""),
        llm_mode=os.getenv("LLM_MODE", "auto"),
        openai_api_key=os.getenv("OPENAI_API_KEY", ""),
        openai_base_url=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
        openai_model=os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
        llm_timeout_seconds=int(os.getenv("LLM_TIMEOUT_SECONDS", "45")),
        log_level=os.getenv("LOG_LEVEL", "INFO"),
    )
