"""Forge Lab API. Every route needs a device token except GET /health."""

from fastapi import Depends, FastAPI

from . import __version__
from .auth import require_token
from .routes import health, history, outside, plans, sessions, settings


def create_app() -> FastAPI:
    app = FastAPI(
        title="Forge Lab",
        version=__version__,
        description="Home gym coach: session planner and workout log. Reached over the tailnet only.",
        docs_url=None, redoc_url=None, openapi_url=None,
    )
    app.include_router(health.router)
    protected = [Depends(require_token)]
    for module in (settings, plans, sessions, outside, history):
        app.include_router(module.router, dependencies=protected)
    return app


app = create_app()
