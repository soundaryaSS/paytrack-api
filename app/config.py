from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str
    redis_url: str
    jwt_secret: str
    webhook_secret: str = "dev-webhook-secret-change-in-prod"

    model_config = SettingsConfigDict(env_file=".env")


settings = Settings()