"""FastAPI factory. Serves API + both copied frontends same-origin."""
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from .api.v1 import auth, organizer, team
from .core.config import settings
from .core.db import SessionLocal
from .models import Event
from .websocket.manager import router as ws_router

BASE = Path(__file__).resolve().parents[2]
APPS = BASE / "apps"

def create_app() -> FastAPI:
    app = FastAPI(title="Perceptron'27 Treasure Hunt Platform",
                  docs_url="/api/docs", openapi_url="/api/openapi.json")

    origins = [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-CSRF-Token", "Idempotency-Key"],
        max_age=600,
    )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={"code": "validation",
                                                      "message": "invalid request",
                                                      "detail": [
                                                          {"loc": err["loc"], "type": err["type"]}
                                                          for err in exc.errors()
                                                      ]})

    @app.exception_handler(Exception)
    async def unhandled_handler(request: Request, exc: Exception):
        from fastapi import HTTPException
        from starlette.exceptions import HTTPException as StarletteHTTPException
        if isinstance(exc, (HTTPException, StarletteHTTPException)):
            raise exc  # preserve status codes / structured details
        # Never leak stack traces or secrets to clients.
        return JSONResponse(status_code=500, content={"code": "server",
                                                      "message": "internal error"})

    @app.get("/api/health")
    def health():
        try:
            with SessionLocal() as db:
                db.execute(select(Event.id).limit(1))
        except SQLAlchemyError:
            return JSONResponse(status_code=503, content={"ok": False, "database": "unavailable"})
        return {"ok": True}

    app.include_router(auth.router, prefix="/api/v1", tags=["auth"])
    app.include_router(team.router, prefix="/api/v1", tags=["team"])
    app.include_router(organizer.router, prefix="/api/v1", tags=["organizer"])
    app.include_router(ws_router, prefix="/api/v1", tags=["realtime"])

    # Serve the integrated frontend copies (same-origin ⇒ cookie auth works).
    team_html = APPS / "team-frontend" / "code.html"
    org_html = APPS / "organizer-frontend" / "code.html"
    if team_html.exists():
        app.mount("/team-static", StaticFiles(directory=str(team_html.parent)), name="team")
    if org_html.exists():
        app.mount("/organizer-static", StaticFiles(directory=str(org_html.parent)), name="organizer")

    @app.get("/team", include_in_schema=False)
    async def team_app():
        return FileResponse(str(team_html), headers={"Cache-Control": "no-store"}) if team_html.exists() else JSONResponse(
            {"code": "not_found", "message": "team frontend not deployed"}, 404)

    @app.get("/organizer", include_in_schema=False)
    async def organizer_app():
        return FileResponse(str(org_html), headers={"Cache-Control": "no-store"}) if org_html.exists() else JSONResponse(
            {"code": "not_found", "message": "organizer frontend not deployed"}, 404)

    # Shared integration scripts (no build pipeline; plain static files).
    @app.get("/api-client.js", include_in_schema=False)
    async def api_client_js():
        p = APPS / "api-client.js"
        return FileResponse(str(p), media_type="application/javascript",
                            headers={"Cache-Control": "no-store"})

    @app.get("/p27-team.js", include_in_schema=False)
    async def p27_team_js():
        p = APPS / "team-frontend" / "p27-team.js"
        return FileResponse(str(p), media_type="application/javascript",
                            headers={"Cache-Control": "no-store"})

    @app.get("/p27-organizer.js", include_in_schema=False)
    async def p27_organizer_js():
        p = APPS / "organizer-frontend" / "p27-organizer.js"
        return FileResponse(str(p), media_type="application/javascript",
                            headers={"Cache-Control": "no-store"})

    @app.get("/rkmveri-map.png", include_in_schema=False)
    async def rkmveri_map_png():
        p = APPS / "organizer-frontend" / "rkmveri-map.png"
        return FileResponse(str(p), media_type="image/png")

    @app.get("/Perceptron_logo_27.png", include_in_schema=False)
    async def perceptron_logo_png():
        p = APPS / "organizer-frontend" / "Perceptron_logo_27.png"
        if not p.exists():
            p = APPS / "team-frontend" / "Perceptron_logo_27.png"
        if not p.exists():
            p = BASE / "Perceptron_logo_27.png"
        return FileResponse(str(p), media_type="image/png")

    @app.get("/P_logo-removebg-preview (1).png", include_in_schema=False)
    @app.get("/P_logo-removebg-preview%20(1).png", include_in_schema=False)
    @app.get("/P_logo.png", include_in_schema=False)
    async def p_logo_png():
        p = APPS / "team-frontend" / "P_logo-removebg-preview (1).png"
        if not p.exists():
            p = APPS / "team-frontend" / "P_logo.png"
        return FileResponse(str(p), media_type="image/png")

    return app


app = create_app()
