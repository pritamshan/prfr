"""Application settings, read from environment variables or a `.env` file.

TODO: some tunables are still hardcoded in other modules (model name and
max_tokens in app/agent/model_manager.py, _OPERATION_ROUND_CAP in
app/agent/agent.py, Redis TTL/limits in app/memory/redis_store.py). They
should become Settings fields so they can change without a code edit.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class AppConfig(BaseSettings):
    """URLs and credentials for the services prfr talks to.

    Lookup order: real environment variables, then `.env`, then the defaults
    below (which assume the local docker-compose service names).
    """

    model_config = SettingsConfigDict(env_file=".env")

    database_url: str = "postgresql://prfr:prfr@postgres/prfr"
    redis_url: str = "redis://redis:6379"
    keycloak_url: str = "http://keycloak:8080"
    keycloak_realm: str = "prfr"
    keycloak_client_id: str = "prfr-assistant"
    keycloak_client_secret: str = "prfr-secret"
    # gemini_api_key: str = ""
    groq_api_key: str = ""
    otel_exporter_otlp_endpoint: str = ""
    otel_service_name: str = "prfr-assistant"


config_values = AppConfig()
