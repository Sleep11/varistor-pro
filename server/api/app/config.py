"""环境变量配置加载。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from urllib.parse import quote_plus


@dataclass(frozen=True)
class Settings:
    db_host: str = os.getenv("DB_HOST", "hv-mysql")
    db_port: int = int(os.getenv("DB_PORT", "3306"))
    db_name: str = os.getenv("DB_NAME", "hv_vi_tector")
    db_user: str = os.getenv("DB_USER", "hv_app")
    db_password: str = os.getenv("DB_PASSWORD", "")

    redis_host: str = os.getenv("REDIS_HOST", "hv-redis")
    redis_port: int = int(os.getenv("REDIS_PORT", "6379"))
    redis_db: int = int(os.getenv("REDIS_DB", "0"))
    redis_password: str = os.getenv("REDIS_PASSWORD", "")

    app_secret_key: str = os.getenv("APP_SECRET_KEY", "")
    desktop_api_key: str = os.getenv("DESKTOP_API_KEY", "")
    admin_init_password: str = os.getenv("ADMIN_INIT_PASSWORD", "")
    engineer_init_password: str = os.getenv("ENGINEER_INIT_PASSWORD", "")
    token_ttl_seconds: int = int(os.getenv("TOKEN_TTL_SECONDS", "86400"))

    @property
    def database_url(self) -> str:
        user = quote_plus(self.db_user)
        pwd = quote_plus(self.db_password)
        return (
            f"mysql+pymysql://{user}:{pwd}@{self.db_host}:{self.db_port}/"
            f"{self.db_name}?charset=utf8mb4"
        )


settings = Settings()
