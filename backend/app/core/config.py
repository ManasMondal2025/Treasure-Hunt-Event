"""Central settings. Env-overridable; see backend/.env.example (never commit .env)."""
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_ORGANIZER_PASSWORD = "change-me-immediately"
DEFAULT_QR_PEPPER = "change-me-qr-pepper"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str = "sqlite:///./dev.db"
    JWT_SECRET: str = "change-me-to-32-plus-random-bytes-minimum"
    JWT_ALG: str = "HS256"
    TEAM_TOKEN_TTL_SECONDS: int = 43200
    ORGANIZER_TOKEN_TTL_SECONDS: int = 28800
    CORS_ORIGINS: str = ""
    RATE_LOGIN: int = 10
    RATE_VERIFY: int = 30
    RATE_CLUE: int = 30
    EVENT_DURATION_SECONDS: int = Field(default=7200, gt=0)
    SEED_ORGANIZER_ID: str = "commander"
    SEED_ORGANIZER_PASSWORD: str = DEFAULT_ORGANIZER_PASSWORD
    QR_PEPPER: str = DEFAULT_QR_PEPPER
    ENV: str = "dev"  # dev | prod

    @model_validator(mode="after")
    def validate_production(self):
        if self.ENV == "prod":
            if (len(self.QR_PEPPER.strip()) < 32 or self.QR_PEPPER == DEFAULT_QR_PEPPER
                    or self.QR_PEPPER.startswith("<")):
                raise ValueError("Production QR_PEPPER must be a generated secret of at least 32 characters")
            if (len(self.SEED_ORGANIZER_PASSWORD.strip()) < 12
                    or self.SEED_ORGANIZER_PASSWORD == DEFAULT_ORGANIZER_PASSWORD
                    or self.SEED_ORGANIZER_PASSWORD.startswith("<")):
                raise ValueError("Production SEED_ORGANIZER_PASSWORD must be a unique password of at least 12 characters")
        return self


settings = Settings()
