"""Settings from environment variables / .env (see .env.example)."""

from functools import lru_cache

from pydantic import BaseModel
from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMProvider(BaseModel):
    """One OpenAI-compatible chat completions endpoint."""

    name: str
    base_url: str
    model: str
    api_key: str = ''


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    port: int = 8080
    cors_origins: str = 'http://localhost:3000'

    constituency_name: str = '217 – Sangamner'
    constituency_district: str = 'Ahilyanagar'
    constituency_state: str = 'Maharashtra'
    constituency_lok_sabha: str = 'Shirdi'
    mla_name: str = ''

    llm_primary_name: str = 'Gemini'
    llm_primary_base_url: str = 'https://generativelanguage.googleapis.com/v1beta/openai'
    llm_primary_model: str = 'gemini-flash-latest'
    llm_primary_api_key: str = ''

    llm_fallback_name: str = 'Groq'
    llm_fallback_base_url: str = 'https://api.groq.com/openai/v1'
    llm_fallback_model: str = 'openai/gpt-oss-120b'
    llm_fallback_api_key: str = ''

    llm_timeout_seconds: float = 60
    llm_max_tokens: int = 2048

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(',') if origin.strip()]

    @property
    def providers(self) -> list[LLMProvider]:
        """Configured providers in fallback order. Local servers (Ollama) need no real key."""
        candidates = [
            LLMProvider(
                name=self.llm_primary_name,
                base_url=self.llm_primary_base_url,
                model=self.llm_primary_model,
                api_key=self.llm_primary_api_key,
            ),
            LLMProvider(
                name=self.llm_fallback_name,
                base_url=self.llm_fallback_base_url,
                model=self.llm_fallback_model,
                api_key=self.llm_fallback_api_key,
            ),
        ]
        return [
            p
            for p in candidates
            if p.base_url and p.model and (p.api_key or 'localhost' in p.base_url or '127.0.0.1' in p.base_url)
        ]


@lru_cache
def get_settings() -> Settings:
    return Settings()
