"""FastAPI entrypoint: routers, CORS, security headers, global rate limit and ProblemDetails-style errors."""

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.adapters import sources
from app.ai import gateway
from app.ai.text_extraction import tesseract_available
from app.api import auth, bids, misc, tenders
from app.config import settings
from app.db import Base, engine
from app.security.ratelimit import limiter

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


@asynccontextmanager
async def lifespan(_: FastAPI):
    if not settings.is_postgres:
        Base.metadata.create_all(engine)  # PostgreSQL schema (with RLS and pgvector) comes from Alembic
    if settings.seed_demo and settings.env != "production":
        from app.seed import seed
        seed()
    yield


app = FastAPI(title="BidGuard AI", lifespan=lifespan, version="2.0.0",
              description="Evidence-checked bid eligibility. AI drafts and explains; deterministic rules decide; "
                          "the officer makes the final call.",
              dependencies=[Depends(limiter("default"))])

app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=False,
                   allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.exception_handler(StarletteHTTPException)
async def http_error(_: Request, exc: StarletteHTTPException):
    return JSONResponse({"title": "Request failed", "status": exc.status_code, "detail": exc.detail},
                        status_code=exc.status_code, headers=getattr(exc, "headers", None))


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError):
    errors: dict[str, list[str]] = {}
    for e in exc.errors():
        field = ".".join(str(p) for p in e.get("loc", [])[1:]) or "body"
        errors.setdefault(field, []).append(e.get("msg", "Invalid value"))
    return JSONResponse({"title": "Validation failed", "status": 422, "errors": errors}, status_code=422)


@app.exception_handler(Exception)
async def unhandled(_: Request, exc: Exception):
    logging.getLogger("bidguard").exception("Unhandled error", exc_info=exc)
    return JSONResponse({"title": "Internal error", "status": 500,
                         "detail": "Something went wrong. The error was logged."}, status_code=500)


for router in (auth.router, auth.users_router, auth.oidc_router, tenders.router, bids.router, misc.router):
    app.include_router(router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "llm": gateway.enabled(), "llmModel": settings.llm_model or None,
            "ocr": tesseract_available(), "queue": settings.queue_enabled,
            "database": "postgresql" if settings.is_postgres else "sqlite", "sources": sources.source_modes()}


# Single-service deployments (e.g. Render): serve the built React app from the API, with client-side routing.
# Registered last, so every API, docs and OIDC route above takes precedence.
if settings.web_dir and (settings.web_dir / "index.html").exists():
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    _web = settings.web_dir.resolve()
    app.mount("/assets", StaticFiles(directory=_web / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith(("api/", ".well-known/")):
            raise HTTPException(404, "Not Found")
        candidate = (_web / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(_web):
            return FileResponse(candidate)
        return FileResponse(_web / "index.html", headers={"Cache-Control": "no-cache"})
