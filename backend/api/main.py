"""
The one API of the backend.

Start it from anywhere after `pip install -e backend`:
    uvicorn api.main:app --port 8000
or from the backend folder without installing:
    cd backend && uvicorn api.main:app --port 8000 --reload

This module builds the app: CORS, the error handlers and the routers. The routes themselves are in
api/diagnose_routes.py (the free diagnosis) and api/agent_routes.py (technical package, answer capsules) and api/fact_routes.py (fact library)
and api/task_routes.py (the approval page).
"""

import logging

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from starlette.exceptions import HTTPException as StarletteHTTPException

from api import agent_routes, auth_routes, customer_routes, diagnose_routes, fact_routes, prospect_routes, question_set_routes, task_routes, tracking_routes
from api.admin_text import localize_error, zh
from api.auth import require_admin
from shared.config import settings
from shared.db import DatabaseUnavailable
from shared.input_checks import register_validation_handler

logger = logging.getLogger(__name__)

app = FastAPI(title="Geora API")

# Allow local frontend dev servers to call this API during development: the pages on 5173. In a real deployment set ALLOWED_ORIGINS (see shared/config.py).
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins((
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    )),
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(DatabaseUnavailable)
async def _database_unavailable(request: Request, error: DatabaseUnavailable) -> JSONResponse:
    """The database cannot be reached: a plain 503 with one sentence, never a crash and never the connection details."""
    logger.error("Request %s %s answered 503: %s", request.method, request.url.path, error.reason)
    detail = zh(DatabaseUnavailable.PUBLIC_MESSAGE) if request.url.path.startswith("/api/admin") else DatabaseUnavailable.PUBLIC_MESSAGE
    return JSONResponse(status_code=503, content={"detail": detail}, headers={"Retry-After": "60"})


# Under /api/admin the text of an error is Chinese (api/admin_text.py). Everywhere else nothing changes.
app.add_exception_handler(StarletteHTTPException, localize_error)


# Bad input answers 422 with one plain sentence the front end can show.
register_validation_handler(app)


@app.get("/api/health")
async def health() -> dict:
    """Liveness check: the process is up."""
    return {"status": "ok"}


app.include_router(auth_routes.router)
app.include_router(diagnose_routes.router)
app.include_router(agent_routes.router)
# Every route under /api/admin is for owners. A member gets 403 before anything else is checked.
OWNER_ONLY = [Depends(require_admin)]
app.include_router(fact_routes.router, dependencies=OWNER_ONLY)
app.include_router(task_routes.router, dependencies=OWNER_ONLY)
app.include_router(customer_routes.router)
app.include_router(question_set_routes.router, dependencies=OWNER_ONLY)
app.include_router(tracking_routes.router, dependencies=OWNER_ONLY)
app.include_router(prospect_routes.admin_router, dependencies=OWNER_ONLY)
app.include_router(prospect_routes.public_router)
