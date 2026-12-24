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

    @property
    def private(self) -> bool:
        """Runs on this machine (Ollama): what is sent to it never leaves the office."""
        host = self.base_url.lower()
        return 'localhost' in host or '127.0.0.1' in host


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

    port: int = 8080
    cors_origins: str = 'http://localhost:3000'


    llm_primary_name: str = 'Gemini'
    llm_primary_base_url: str = 'https://generativelanguage.googleapis.com/v1beta/openai'
    llm_primary_model: str = 'gemini-flash-latest'
    llm_primary_api_key: str = ''

    llm_fallback_name: str = 'Groq'
    llm_fallback_base_url: str = 'https://api.groq.com/openai/v1'
    llm_fallback_model: str = 'openai/gpt-oss-120b'
    llm_fallback_api_key: str = ''

    # SQL Server (db/politex_schema_and_seed.sql). Windows login unless db_user is set.
    db_server: str = 'localhost'
    db_name: str = 'Politex'
    db_driver: str = 'ODBC Driver 18 for SQL Server'
    db_user: str = ''
    db_password: str = ''
    db_trust_server_certificate: bool = True

    # Sign-in. Set COOKIE_SECURE=true once the app is served over HTTPS.
    session_hours: int = 12
    session_idle_minutes: int = 120
    login_max_failures: int = 5
    login_lockout_minutes: int = 15
    cookie_secure: bool = False

    # Complaint attachments (photos, PDFs) are stored on disk, outside the database
    attachments_dir: str = 'storage/attachments'
    max_attachment_mb: int = 10

    # Hourly run of dbo.usp_run_alert_rules inside the API process (SQL Server Express has no SQL Agent)
    alert_job_enabled: bool = True
    alert_job_minutes: int = 60

    # Key for citizen mobile numbers and addresses (base64, 32 bytes). Empty: read or create pii_key_file.
    # Keep it apart from the database backups; without it the numbers cannot be read.
    pii_key: str = ''
    pii_key_file: str = 'secrets/pii.key'

    llm_timeout_seconds: float = 60
    llm_max_tokens: int = 2048
    # A model on this machine without a graphics card is slow, above all the first call that loads it
    llm_local_timeout_seconds: float = 180
    # Complaint text and citizen details go only to private (local) models unless this is true, e.g. once a
    # paid plan that does not train on the data is in use. Free cloud tiers may use what is sent for training.
    ai_cloud_for_citizen_data: bool = False

    # Document reader (PDF to data): uploads kept on disk, outside the database
    documents_dir: str = 'storage/documents'
    doc_max_mb: int = 60
    doc_max_pages: int = 400
    # Pictures (scanned pages) are read at this resolution; the second reading of "read twice" uses doc_check_dpi
    doc_dpi: int = 200
    doc_check_dpi: int = 150
    # Pages read at the same time: a cloud model takes several, a model on this computer one
    doc_cloud_parallel: int = 4
    # Thinking a cloud model may do per page (none, low, medium); low reads tables more carefully
    doc_reasoning_effort: str = 'low'
    # For the cost shown before reading and after: price of the cloud model per million tokens, and the rupee rate
    doc_price_in_usd_per_m: float = 1.50
    doc_price_out_usd_per_m: float = 7.50
    usd_to_inr: float = 90.0

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(',') if origin.strip()]

    @property
    def db_connection_string(self) -> str:
        auth = f'UID={self.db_user};PWD={self.db_password}' if self.db_user else 'Trusted_Connection=yes'
        trust = 'yes' if self.db_trust_server_certificate else 'no'
        return (
            f'DRIVER={{{self.db_driver}}};SERVER={self.db_server};DATABASE={self.db_name};'
            f'{auth};TrustServerCertificate={trust};Encrypt=yes'
        )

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
        return [p for p in candidates if p.base_url and p.model and (p.api_key or p.private)]

    def timeout_for(self, providers: list[LLMProvider]) -> float:
        """Seconds to wait for an answer: longer when a local model may have to answer."""
        if any(p.private for p in providers):
            return max(self.llm_timeout_seconds, self.llm_local_timeout_seconds)
        return self.llm_timeout_seconds

    @property
    def citizen_data_providers(self) -> list[LLMProvider]:
        """Providers that may see complaint text: local ones, or any once the office allows cloud use."""
        return self.providers if self.ai_cloud_for_citizen_data else [p for p in self.providers if p.private]


@lru_cache
def get_settings() -> Settings:
    return Settings()
