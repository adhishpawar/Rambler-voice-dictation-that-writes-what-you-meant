from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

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

    # cost / usage tracking (USD per 1M tokens; set from current Gemini pricing)
    price_in_per_m: float = 0.0
    price_out_per_m: float = 0.0
    usage_log: str = "usage.jsonl"


@lru_cache
def get_settings() -> Settings:
    return Settings()
