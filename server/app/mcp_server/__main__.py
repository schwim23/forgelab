import uvicorn

from .config import get_mcp_settings
from .reader import check_read_only
from .server import build_app

if __name__ == "__main__":
    check_read_only()
    uvicorn.run(build_app(), host=get_mcp_settings().host, port=get_mcp_settings().port)
