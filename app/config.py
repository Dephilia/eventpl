from functools import lru_cache
from urllib.parse import urlparse

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "sqlite:///./eventpl.db"
    secret_key: str = "local-development-secret-change-me"
    admin_username: str = "admin"
    admin_password_hash: str = "pbkdf2_sha256$200000$00112233445566778899aabbccddeeff$efa7a5e4f1c73db032804eefcbe960f3c8f1936e97210218e92bc89a898ef4fc"
    environment: str = "development"
    public_base_url: str | None = None
    session_https_only: bool = False
    youtube_data_api_key: str | None = None
    youtube_search_api_key: str | None = None
    youtube_search_enabled: bool = False
    youtube_search_max_results: int = 5
    youtube_search_rate_limit_per_minute: int = 10
    # Niconico has no supported official external embed/playback mechanism in
    # this deployment. Keep the state explicit so a future feasibility result
    # cannot accidentally turn into pretend playback support.
    niconico_mode: str = "disabled"
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def effective_youtube_search_api_key(self) -> str | None:
        # A separate key is preferred so search quota can be managed
        # independently. The Phase 6 Data API key remains a safe fallback for
        # deployments that intentionally share one official API project.
        return self.youtube_search_api_key or self.youtube_data_api_key

    @property
    def youtube_search_configured(self) -> bool:
        return self.youtube_search_enabled and bool(self.effective_youtube_search_api_key)

    def validate_runtime(self) -> None:
        if self.niconico_mode not in {"disabled", "preview_only"}:
            raise RuntimeError("NICONICO_MODE must be disabled or preview_only")
        if self.youtube_search_max_results < 1 or self.youtube_search_max_results > 25:
            raise RuntimeError("YOUTUBE_SEARCH_MAX_RESULTS must be between 1 and 25")
        if self.youtube_search_rate_limit_per_minute < 1:
            raise RuntimeError("YOUTUBE_SEARCH_RATE_LIMIT_PER_MINUTE must be positive")
        if self.environment.lower() in {"production", "prod"}:
            missing = []
            if not self.admin_username or self.admin_username == "admin":
                missing.append("ADMIN_USERNAME")
            if not self.admin_password_hash or self.admin_password_hash.startswith("pbkdf2_sha256$200000$00112233445566778899aabbccddeeff$"):
                missing.append("ADMIN_PASSWORD_HASH")
            if not self.secret_key or len(self.secret_key) < 32 or self.secret_key == "local-development-secret-change-me":
                missing.append("SECRET_KEY")
            if not self.public_base_url:
                missing.append("PUBLIC_BASE_URL")
            else:
                parsed = urlparse(self.public_base_url)
                if parsed.scheme != "https" or not parsed.netloc:
                    raise RuntimeError("PUBLIC_BASE_URL must be an HTTPS URL in production")
            if not self.session_https_only:
                missing.append("SESSION_HTTPS_ONLY")
            if missing:
                raise RuntimeError("Missing secure production settings: " + ", ".join(missing))


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.validate_runtime()
    return settings
