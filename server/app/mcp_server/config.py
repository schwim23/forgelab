from functools import lru_cache
from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class McpSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", env_prefix="MCP_")

    # Three logins of its own (role.py): one that can only read, for the tools; one for sign-in that can only
    # touch the sign-in tables; and one for saving, that can only add plans and equipment profiles. Never the app's: there's no fallback to DATABASE_URL.
    database_url: str = ""
    oauth_database_url: str = ""
    write_database_url: str = ""

    # Where the world finds this server, with no path: https://<machine>.<tailnet>.ts.net
    public_url: str = "http://127.0.0.1:8082"
    # Where a sign-in may send someone back to, comma-separated and exact. This one is Claude's.
    redirect_uris: str = "https://claude.ai/api/mcp/auth_callback"

    # Sign in with Apple on the web (README.md, "MCP server"). The key is the .p8 file in base64, on one line.
    apple_services_id: str = ""
    apple_team_id: str = ""
    apple_key_id: str = ""
    apple_key: str = ""

    host: str = "127.0.0.1"
    port: int = 8082

    @field_validator("public_url")
    @classmethod
    def _just_an_origin(cls, v: str) -> str:
        v = v.strip().rstrip("/")
        u = urlsplit(v)
        if u.path or u.query or u.fragment or not u.hostname or not (
                u.scheme == "https" or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost"))):
            raise ValueError("MCP_PUBLIC_URL must be https://<host>, with a port if it isn't 443, and no path")
        return v

    @property
    def resource(self) -> str:
        return f"{self.public_url}/mcp"

    @property
    def redirects(self) -> frozenset[str]:
        return frozenset(filter(None, (u.strip() for u in self.redirect_uris.split(","))))


@lru_cache
def get_mcp_settings() -> McpSettings:
    return McpSettings()
