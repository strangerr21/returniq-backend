from contextlib import asynccontextmanager

from dotenv import load_dotenv

load_dotenv()

import logging
import os

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.models.database import init_db, verify_db_connection, verify_tables, log_db_diagnostics
from app.services.ai_analyzer import HF_BASE_URL, HF_MODEL

logger = logging.getLogger(__name__)

logging.basicConfig(level=logging.INFO)


@asynccontextmanager
async def lifespan(app: FastAPI):
    api_key = os.getenv("HF_TOKEN", "")
    logger.info("===== AI CONFIGURATION =====")
    logger.info(f"BASE URL: {HF_BASE_URL}")
    logger.info(f"MODEL: {HF_MODEL}")
    logger.info(f"HF TOKEN LOADED: {bool(api_key)}")
    logger.info(f"HF TOKEN PREFIX: {api_key[:10] if api_key else 'MISSING'}")
    logger.info("================================")

    # ── Database startup diagnostics ────────────────────────────────────────
    await log_db_diagnostics()
    connected = await verify_db_connection()
    if connected:
        await init_db()
        await verify_tables()
    else:
        logger.error(
            "STARTUP ABORTED DB INIT: cannot reach database. "
            "Persistence will be unavailable this session."
        )
    # ────────────────────────────────────────────────────────────────────────

    yield


app = FastAPI(
    title="ReturnIQ API",
    description="AI-powered eCommerce Operational Intelligence",
    version="1.0.0",
    lifespan=lifespan,
)

# Build CORS origins: always allow local dev; add FRONTEND_URL when running in production
_cors_origins = ["http://localhost:3000"]
_frontend_url = os.getenv("FRONTEND_URL", "").strip()
if _frontend_url and _frontend_url not in _cors_origins:
    _cors_origins.append(_frontend_url)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(router, prefix="/api")


@app.get("/health")
async def health():
    return {"status": "ok"}
