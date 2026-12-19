import logging

import uvicorn

from . import store, writer
from .config import get_mcp_settings
from .reader import check_read_only
from .server import build_app

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    check_read_only()
    store.check_login()
    writer.check_login()
    # No access log from uvicorn: it would write down sign-in codes. gate.py keeps one without them.
    uvicorn.run(build_app(), host=get_mcp_settings().host, port=get_mcp_settings().port, access_log=False,
                proxy_headers=False, server_header=False)
