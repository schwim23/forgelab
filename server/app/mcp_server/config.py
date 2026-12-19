from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class McpSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", env_prefix="MCP_")

    # The read-only login (role.py). Never the app's own: there's no fallback to DATABASE_URL.
    database_url: str = ""
    # Temporary keys for local testing: "<user id>:<sha-256 of the key>", comma-separated. See keys.py.
    keys: str = ""
    # Names this server may be called by, comma-separated; ":*" is any port. Anything else is refused.
    allowed_hosts: str = "127.0.0.1:*,localhost:*"
    host: str = "127.0.0.1"
    port: int = 8082


@lru_cache
def get_mcp_settings() -> McpSettings:
    return McpSettings()
