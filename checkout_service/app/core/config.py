from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    DB_CONN_STRING: str = "mongodb://localhost:27017"
    DB_NAME: str = "orderbuddy"
    PAYMENT_GATEWAY_URL: str = "https://api.emergepay.example.com"
    PAYMENT_GATEWAY_TIMEOUT: float = 10.0
    PAYMENT_RETRY_ATTEMPTS: int = 3
    PAYMENT_RETRY_WAIT: float = 1.0

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


@lru_cache
def get_settings() -> Settings:
    return Settings()
