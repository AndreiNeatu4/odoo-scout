"""Settings, taken from environment variables / .env"""
from __future__ import annotations

import os
from dataclasses import dataclass, field

try:  # optional dependency
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

# used when LLM_MODEL is empty
DEFAULT_MODELS = {
    "ollama": "qwen2.5:7b",
    "openai": "gpt-4.1-mini",
    "anthropic": "claude-haiku-4-5",
    "gemini": "gemini-2.5-flash",
}

# ollama and gemini both have an openai compatible endpoint
DEFAULT_BASE_URLS = {
    "ollama": "http://localhost:11434/v1",
    "openai": None,
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
}


@dataclass
class OdooSettings:
    url: str = field(default_factory=lambda: os.getenv("ODOO_URL", "http://localhost:8069"))
    db: str = field(default_factory=lambda: os.getenv("ODOO_DB", "tehnomed"))
    login: str = field(default_factory=lambda: os.getenv("ODOO_API_LOGIN", "llm_api_reader"))
    # API key or password of the API user
    secret: str = field(default_factory=lambda: os.getenv("ODOO_API_KEY", ""))


@dataclass
class LLMSettings:
    provider: str = field(default_factory=lambda: os.getenv("LLM_PROVIDER", "ollama").lower())
    model: str = field(default_factory=lambda: os.getenv("LLM_MODEL", ""))
    base_url: str | None = field(default_factory=lambda: os.getenv("LLM_BASE_URL") or None)
    temperature: float = field(default_factory=lambda: float(os.getenv("LLM_TEMPERATURE", "0")))
    max_tool_rounds: int = field(default_factory=lambda: int(os.getenv("LLM_MAX_TOOL_ROUNDS", "5")))

    def resolved_model(self) -> str:
        return self.model or DEFAULT_MODELS.get(self.provider, "")

    def resolved_base_url(self) -> str | None:
        return self.base_url or DEFAULT_BASE_URLS.get(self.provider)


AUDIT_LOG = os.getenv("AUDIT_LOG", "logs/audit.jsonl")
MAX_ROWS = int(os.getenv("MAX_ROWS", "50"))  # max rows sent to the model
AGG_MAX_ROWS = int(os.getenv("AGG_MAX_ROWS", "20000"))  # max rows read when computing totals
