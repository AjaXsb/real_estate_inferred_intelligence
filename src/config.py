from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str = "postgresql+psycopg://real_estate_inferred_intelligence:real_estate_inferred_intelligence@localhost:5433/real_estate_inferred_intelligence"
    REDIS_URL: str = "redis://localhost:6380/0"
    GEMINI_API_KEY: str
    STORAGE_DIR: str = "storage"

    AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT: str = ""
    AZURE_DOCUMENT_INTELLIGENCE_KEY: str = ""
    EXTRACTION_PROVIDER: Literal["azure", "gemini"] = "azure"

    @model_validator(mode="after")
    def _require_azure_creds_when_selected(self) -> "Settings":
        if self.EXTRACTION_PROVIDER == "azure" and not (
            self.AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT and self.AZURE_DOCUMENT_INTELLIGENCE_KEY
        ):
            raise ValueError(
                "EXTRACTION_PROVIDER=azure requires AZURE_DOCUMENT_INTELLIGENCE_ENDPOINT and "
                "AZURE_DOCUMENT_INTELLIGENCE_KEY to be set. Set them in .env, or switch "
                "EXTRACTION_PROVIDER=gemini."
            )
        return self


settings = Settings()
