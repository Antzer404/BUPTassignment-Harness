"""Runtime configuration loaded from environment / ``.env``."""

from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from dotenv import load_dotenv


def find_repo_root() -> Path:
    """Repository root = the directory containing ``src/`` and ``.env``."""
    return Path(__file__).resolve().parents[2]


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None:
        return default
    value = value.strip()
    return value if value != "" else default


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = _env(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on", "y")


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings; use :meth:`load` to build from env."""

    repo_root: Path
    llm_api_key: str
    llm_base_url: str
    llm_model: str
    llm_temperature: float
    llm_timeout_seconds: float
    llm_max_retries: int
    llm_max_tokens: int
    host: str
    port: int
    runs_dir: Path
    skills_dir: Path
    samples_dir: Path
    web_dir: Path
    data_dir: Path
    confirm_timeout_seconds: float
    max_repair_rounds: int
    max_replans: int
    max_step_retries: int
    step_retry_delay_seconds: float
    enable_review: bool
    auto_open_browser: bool

    # -- derived -------------------------------------------------------------
    @property
    def llm_configured(self) -> bool:
        return bool(self.llm_api_key and self.llm_model and self.llm_base_url)

    @classmethod
    def load(
        cls,
        env_file: str | Path | None = None,
        *,
        overrides: dict[str, Any] | None = None,
        load_env: bool = True,
    ) -> Settings:
        """Load settings from ``.env`` + process env, then apply overrides.

        ``load_env=False`` skips the ``.env`` file (useful in tests so the
        developer's real key never leaks into a fake-LLM test run).
        """
        root = find_repo_root()
        if load_env:
            env_path = Path(env_file) if env_file else root / ".env"
            if env_path.is_file():
                load_dotenv(env_path, override=False)

        def _path(name: str, default: str) -> Path:
            raw = _env(name, default) or default
            p = Path(raw)
            return p if p.is_absolute() else (root / p)

        settings = cls(
            repo_root=root,
            llm_api_key=_env("LLM_API_KEY", "") or "",
            llm_base_url=_env("LLM_BASE_URL", "https://api.deepseek.com") or "https://api.deepseek.com",
            llm_model=_env("LLM_MODEL", "deepseek-flash") or "deepseek-flash",
            llm_temperature=_env_float("LLM_TEMPERATURE", 0.4),
            llm_timeout_seconds=_env_float("LLM_TIMEOUT_SECONDS", 90.0),
            llm_max_retries=_env_int("LLM_MAX_RETRIES", 3),
            llm_max_tokens=_env_int("LLM_MAX_TOKENS", 16384),
            host=_env("HOST", "127.0.0.1") or "127.0.0.1",
            port=_env_int("PORT", 8000),
            runs_dir=_path("RUNS_DIR", "runs"),
            skills_dir=_path("SKILLS_DIR", "skills"),
            samples_dir=_path("SAMPLES_DIR", "data/samples"),
            web_dir=_path("WEB_DIR", "web"),
            data_dir=_path("DATA_DIR", "data"),
            confirm_timeout_seconds=_env_float("CONFIRM_TIMEOUT_SECONDS", 300.0),
            max_repair_rounds=_env_int("MAX_REPAIR_ROUNDS", 2),
            max_replans=_env_int("MAX_REPLANS", 2),
            max_step_retries=_env_int("MAX_STEP_RETRIES", 2),
            step_retry_delay_seconds=_env_float("STEP_RETRY_DELAY_SECONDS", 1.0),
            enable_review=_env_bool("ENABLE_REVIEW", True),
            auto_open_browser=_env_bool("AUTO_OPEN_BROWSER", True),
        )
        if overrides:
            settings = replace(settings, **overrides)
        return settings
