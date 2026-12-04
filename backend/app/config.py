import os
from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

APP_VERSION = "0.1.0"


def get_env_file() -> str:
    """Find .env file starting from current dir and going up."""
    current = os.path.dirname(os.path.abspath(__file__))
    for _ in range(5):  # Go up max 5 levels
        env_path = os.path.join(current, ".env")
        if os.path.exists(env_path):
            return env_path
        parent = os.path.dirname(current)
        if parent == current:
            break
        current = parent
    return ".env"  # fallback


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=get_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database (required, no defaults)
    postgres_user: str = Field(..., validation_alias="POSTGRES_USER")
    postgres_password: str = Field(..., validation_alias="POSTGRES_PASSWORD")
    postgres_db: str = Field(..., validation_alias="POSTGRES_DB")
    postgres_host: str = Field("localhost", validation_alias="POSTGRES_HOST")
    postgres_port: int = Field(5433, validation_alias="POSTGRES_PORT")

    # Application
    secret_key: str = Field(..., validation_alias="SECRET_KEY")
    log_level: str = Field("INFO", validation_alias="LOG_LEVEL")
    max_upload_mb: int = Field(10, gt=0, validation_alias="MAX_UPLOAD_MB")

    # Empty mode leaves authentication disabled.
    supabase_auth_mode: str = Field("", validation_alias="SUPABASE_AUTH_MODE")
    supabase_url: str = Field("", validation_alias="SUPABASE_URL")
    supabase_jwt_audience: str = Field("authenticated", validation_alias="SUPABASE_JWT_AUDIENCE")
    supabase_jwt_secret: SecretStr | None = Field(None, validation_alias="SUPABASE_JWT_SECRET")

    storage_mode: str = Field("", validation_alias="STORAGE_MODE")
    storage_local_root: str = Field("", validation_alias="STORAGE_LOCAL_ROOT")
    supabase_storage_bucket: str = Field("", validation_alias="SUPABASE_STORAGE_BUCKET")
    supabase_storage_key: SecretStr | None = Field(None, validation_alias="SUPABASE_STORAGE_KEY")

    # Optional LLM provider credentials (required only for live gemini execution)
    gemini_api_key: SecretStr | None = Field(None, validation_alias="GEMINI_API_KEY")
    gemini_base_url: str = Field(
        "https://generativelanguage.googleapis.com/v1beta",
        validation_alias="GEMINI_BASE_URL",
    )

    @property
    def database_url_sync(self) -> str:
        """Synchronous database URL for SQLAlchemy (psycopg)."""
        return f"postgresql+psycopg://{self.postgres_user}:{self.postgres_password}@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"


@lru_cache
def get_settings() -> Settings:
    return Settings()
