from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    database_url: str
    redis_url: str
    storage_dir: str = "/storage"

    max_video_seconds: int = 300
    max_upload_mb: int = 500
    # Delete job files after this many days without activity (0 = off; Phase 7 turns it on on the server).
    cleanup_after_days: int = 0
    # Change 2: background music library (library.json + MP3s), mounted read-only.
    music_library_dir: str = "/music_library"

    # --- Change 1: API for the AI orchestrator ---
    # "name:key,name2:key2" — each caller has a name and its own key (sent as X-API-Key).
    api_keys: str = ""
    webhook_secret: str = ""  # signs webhook bodies (HMAC-SHA256)
    file_url_secret: str = ""  # signs time-limited download links
    public_base_url: str = "http://localhost:8000"  # used to build absolute download links
    download_url_ttl_hours: int = 24
    max_concurrent_jobs: int = 2
    max_queued_jobs: int = 50
    video_fetch_timeout_s: int = 120
    # Hosts allowed as webhook targets even though they resolve to private addresses (comma list).
    webhook_allowed_hosts: str = ""
    # Tests only: let the video downloader reach private addresses (never set in .env).
    allow_private_urls: bool = False

    def api_key_map(self) -> dict[str, str]:
        """key → caller name."""
        out: dict[str, str] = {}
        for item in self.api_keys.split(","):
            item = item.strip()
            if not item:
                continue
            name, sep, key = item.partition(":")
            out[(key if sep else name).strip()] = (name if sep else "default").strip()
        return out

    # Used from Phase 3 on. Always read from .env, never hard-coded.
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    qwen_model: str = ""
    qwen_reasoning: str = "low"  # off | low | medium | high
    tts_model: str = ""
    tts_voice: str = "Kore"


settings = Settings()
