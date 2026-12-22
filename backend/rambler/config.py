from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    gemini_api_key: str = ""
    live_model: str = "gemini-3.5-transcribe-live"
    cleanup_model: str = ""
    asr_backend: str = "gemini_live"
    whisper_url: str = "ws://127.0.0.1:8765"

    short_silence_ms: int = 300
    long_silence_ms: int = 1000
    min_speech_ms: int = 250
    llm_timeout_s: float = 2.5
    fuzzy_threshold: int = 85
    similarity_threshold: float = 0.6

    # cost tracking: per-model price table lives in usage.DEFAULT_PRICES; extend via JSON here
    prices_json: str = ""
    usage_log: str = "usage.jsonl"
    usd_inr: float | None = None          # rupees per dollar; unset = no INR figures

    # shared sessions
    db_path: str = "data/rambler.db"
    public_url: str = ""                  # address other devices use, e.g. https://192.168.1.20:8443


@lru_cache
def get_settings() -> Settings:
    return Settings()
