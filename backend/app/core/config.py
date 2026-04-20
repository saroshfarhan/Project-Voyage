from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )

    # App
    app_name: str = "Project Voyage API"
    app_version: str = "0.1.0"
    debug: bool = False
    api_key: str = "changeme"

    # Database
    database_url: str = "postgresql+asyncpg://voyage:voyage@localhost:5432/voyage"
    database_url_sync: str = "postgresql://voyage:voyage@localhost:5432/voyage"

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # Redpanda / Kafka
    kafka_bootstrap_servers: str = "localhost:9092"
    kafka_topic_vessel_positions: str = "vessel_positions"
    kafka_topic_flight_positions: str = "flight_positions"
    kafka_topic_weather_events: str = "weather_events"
    kafka_topic_osint_events: str = "osint_events"
    kafka_topic_route_alerts: str = "route_alerts"

    # External API keys
    aisstream_api_key: str = ""   # https://aisstream.io — free, no hardware required
    newsapi_key: str = ""

    # HAPI (UN OCHA Humanitarian API) — no API key required, but the
    # app_identifier query param must be base64("app_name:email").
    # Set both fields in .env so the worker can encode them at runtime.
    hapi_app_name: str = "project-voyage"
    hapi_email: str = ""   # set to your email in .env

    # ML service
    ml_service_url: str = "http://localhost:8001"

    # CORS
    cors_origins: list[str] = ["http://localhost:3000"]


@lru_cache
def get_settings() -> Settings:
    return Settings()
