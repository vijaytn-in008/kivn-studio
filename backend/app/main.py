"""CreatorOS FastAPI entrypoint."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.analytics_routes import router as analytics_router
from app.api.brain_routes import router as brain_router
from app.api.browser_routes import router as browser_router
from app.api.calendar_routes import router as calendar_router
from app.api.editing_routes import router as editing_router
from app.api.flow_routes import router as flow_router
from app.api.image_gen_routes import router as image_gen_router
from app.api.intelligence_routes import router as intelligence_router
from app.api.packet_routes import router as packet_router
from app.api.publishing_routes import router as publishing_router
from app.api.routes import router as core_router
from app.api.viral_research_routes import router as viral_research_router
from app.api.visual_routes import router as visual_router
from app.browser.runtime import browser_runtime
from app.config import ROOT_DIR, settings
from app.coordinator import coordinator
from app.db import SessionLocal, init_db
from app.seed import (
    ensure_browser_sessions,
    ensure_default_browser_account,
    ensure_default_settings,
    seed_sample_data,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings.ensure_directories()
    init_db()
    db = SessionLocal()
    try:
        if settings.seed_sample_data:
            seed_sample_data(db)
        else:
            ensure_browser_sessions(db)
            ensure_default_settings(db)
        ensure_default_browser_account(db)
    finally:
        db.close()

    coordinator.start()
    yield
    coordinator.stop()
    # Close Chromium cleanly on exit so the persistent profile flushes safely to disk
    try:
        if browser_runtime.get_status().get("running"):
            browser_runtime.stop()
    except Exception:  # noqa: BLE001
        pass


app = FastAPI(
    title="Kivn Studio",
    version="0.2.0",
    description="Browser-first, multi-account, zero-mandatory-API-key AI content production studio.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:8000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(core_router)
app.include_router(brain_router)
app.include_router(viral_research_router)
app.include_router(browser_router)
app.include_router(calendar_router)
app.include_router(intelligence_router)
app.include_router(packet_router)
app.include_router(visual_router)
app.include_router(flow_router)
app.include_router(image_gen_router)
app.include_router(editing_router)
app.include_router(publishing_router)
app.include_router(analytics_router)

# Serve built lightweight React SPA when present (saves ~400-600 MB vs running Vite dev server)
DIST_DIR = ROOT_DIR / "frontend" / "dist"
if (DIST_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(DIST_DIR / "assets")), name="assets")


@app.get("/", include_in_schema=False)
@app.get("/{full_path:path}", include_in_schema=False)
def serve_spa(full_path: str = ""):
    if full_path.startswith("api/"):
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="API endpoint not found.")
    index_file = DIST_DIR / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return {
        "name": "Kivn Studio",
        "status": "backend_running",
        "note": "Build frontend/dist to view the dashboard at /, or visit /docs for the API.",
    }
