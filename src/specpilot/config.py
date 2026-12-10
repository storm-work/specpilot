"""Settings from environment variables or the git-ignored `.env` file."""

from functools import lru_cache

from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"

    # Neon `dev` branch locally, `production` on Render. Neon's postgresql:// URL is accepted as-is.
    database_url: SecretStr | None = None

    # Chat model: OpenAI-compatible Chat Completions, Groq first (as in IfcDelta ADR 0004).
    llm_base_url: str = "https://api.groq.com/openai/v1"
    # LLM_API_KEY, or GROQ_API_KEY as a convenience when Groq is the provider.
    llm_api_key: SecretStr | None = Field(
        default=None, validation_alias=AliasChoices("llm_api_key", "groq_api_key")
    )
    llm_models: list[str] = ["openai/gpt-oss-120b", "openai/gpt-oss-20b"]
    llm_reasoning_effort: str | None = "low"  # gpt-oss only; None to leave the provider default
    # List prices (USD per 1M tokens) for the cost estimate logged per request. The Groq free
    # tier is $0; this shows what the same traffic would cost on a paid plan. Check the
    # provider's pricing page before quoting the numbers.
    llm_price_in: float = 0.15
    llm_price_out: float = 0.60
    embed_price: float = 0.02
    # Agent caps per question; Groq's free tier allows ~8K tokens/minute per model, so one question
    # should stay near that (the fallback model has its own budget)
    agent_max_rounds: int = 4
    agent_max_tokens: int = 12_000  # prompt + completion summed over the rounds
    max_question_chars: int = 500
    # search the question as asked before the model's first turn (answer evals, ADR 0003)
    agent_seed_search: bool = True

    # Rate limits on POST /api/ask (0 disables a rule). Per client: a burst and a day; global:
    # the whole service per day, so visitors can't use up the free Groq/Voyage quotas.
    rate_client_per_minute: int = 3
    rate_client_per_day: int = 30
    rate_global_per_day: int = 200
    # Shared secret between the Streamlit UI and the API: with it, the UI may pass the
    # visitor's address (X-SpecPilot-Client) so each visitor gets their own limit.
    ui_api_token: SecretStr | None = None
    # Where the caller's address comes from behind the hosting proxy: a header name, or
    # xff-first / xff-last (X-Forwarded-For hops). Render sits behind Cloudflare, which sets
    # CF-Connecting-IP and refuses requests that send their own (checked 10 Dec 2026 with
    # GET /api/whoami, docs/DEPLOY.md). Without the header (locally): the socket peer.
    client_ip_source: str = "cf-connecting-ip"

    # Embeddings: Voyage AI (hosted free tier). See docs/adr/0001.
    voyage_api_key: SecretStr | None = None
    embedding_model: str = "voyage-4-lite"
    embedding_dimensions: int = 1024
    # Pace requests under these per-minute limits (accounts without a payment method: 3 / 10000)
    voyage_rpm: int | None = None
    voyage_tpm: int | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
