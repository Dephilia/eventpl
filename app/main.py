from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from jinja2 import pass_context
from starlette.middleware.sessions import SessionMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.templating import Jinja2Templates

from app.config import get_settings
from app.db import Base, engine, ensure_sqlite_schema_compatibility
from app.i18n import context_processor, register_filters, translate
from app.routers import admin, player, public

settings = get_settings()
Base.metadata.create_all(bind=engine)
ensure_sqlite_schema_compatibility()
app = FastAPI(title="Eventpl")
if settings.environment.lower() in {"production", "prod"} and settings.public_base_url:
    public_host = settings.public_base_url.split("://", 1)[1].split("/", 1)[0]
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[public_host])
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, https_only=settings.session_https_only, same_site="lax", max_age=3600)
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")
app.state.templates = Jinja2Templates(
    directory=Path(__file__).parent / "templates",
    context_processors=[context_processor],
)
register_filters(app.state.templates)


@pass_context
def _translate(context, key: str, **values):
    return translate(context.get("locale", "en-US"), key, **values)


app.state.templates.env.globals["t"] = _translate
app.state.templates.env.globals["supported_locales"] = ("en-US", "zh-TW", "ja-JP")
app.include_router(public.router)
app.include_router(admin.router)
app.include_router(player.router)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self' 'unsafe-inline' https://www.youtube.com; frame-src https://www.youtube.com https://www.youtube-nocookie.com; style-src 'self' 'unsafe-inline'; img-src 'self' data: https://i.ytimg.com https://img.youtube.com; connect-src 'self'; form-action 'self'; frame-ancestors 'none'"
    return response


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/admin/login")
