import sys
import os
from pathlib import Path

# OPTIMIZATION: Limit CPU threads to prevent system freeze during AI processing
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
os.environ["NUMEXPR_NUM_THREADS"] = "1"

# Dodaj katalog backend do Python path przed lokalnymi importami
backend_dir = Path(__file__).parent
sys.path.insert(0, str(backend_dir))

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import logging

# Konfiguracja logowania
# Konfiguracja logowania
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.FileHandler("backend.log"),
        logging.StreamHandler(sys.stdout)
    ],
    force=True
)
logger = logging.getLogger(__name__)

import asyncio
import time
import subprocess

async def dev_cleanup_loop():
    from config import settings
    # Run only in development environment
    if not settings.is_development:
        logger.info("🧹 [CLEANER] LIVE mode detected. Periodic cleaner disabled.")
        return
        
    logger.info("🧹 [CLEANER] DEV mode detected. Starting periodic cleaner task (10 min retention)...")
    uploads_dir = settings.upload_dir
    
    while True:
        try:
            await asyncio.sleep(60) # Scan every 60 seconds
            now = time.time()
            retention_seconds = 600 # 10 minutes retention
            
            if uploads_dir.exists():
                # 1. Clean old source video files in uploads
                for item in uploads_dir.iterdir():
                    if item.is_file() and item.suffix.lower() in [".mp4", ".mov", ".mxf", ".zip", ".gif"]:
                        mtime = item.stat().st_mtime
                        age = now - mtime
                        if age > retention_seconds:
                            try:
                                item.unlink()
                                logger.info(f"🧹 [CLEANER] Deleted old DEV video file (>10 min): {item.name}")
                            except Exception as e:
                                logger.error(f"🧹 [CLEANER] Failed to delete DEV video {item.name}: {e}")
                                
                # 1.5 Clean old proxy video files in uploads/proxies
                proxies_dir = uploads_dir / "proxies"
                if proxies_dir.exists():
                    for item in proxies_dir.iterdir():
                        if item.is_file() and item.suffix.lower() in [".mp4", ".gif"]:
                            mtime = item.stat().st_mtime
                            age = now - mtime
                            if age > retention_seconds:
                                try:
                                    item.unlink()
                                    logger.info(f"🧹 [CLEANER] Deleted old DEV proxy file (>10 min): {item.name}")
                                except Exception as e:
                                    logger.error(f"🧹 [CLEANER] Failed to delete DEV proxy {item.name}: {e}")
                                
                # 2. Clean old temp frame folders in uploads/temp
                temp_dir = uploads_dir / "temp"
                if temp_dir.exists():
                    for job_folder in temp_dir.iterdir():
                        if job_folder.is_dir() and job_folder.name.startswith("job_"):
                            mtime = job_folder.stat().st_mtime
                            age = now - mtime
                            if age > retention_seconds:
                                try:
                                    acc_frames = job_folder / "acceptance_frames"
                                    em_frames = job_folder / "emission_frames"
                                    cleaned_subfolders = []
                                    # SOUL.md Rule: Protect .png and .jpg files needed for difference masks
                                    for subfolder in [acc_frames, em_frames]:
                                        if subfolder.exists():
                                            for item in subfolder.iterdir():
                                                if item.is_file() and item.suffix.lower() not in [".png", ".jpg", ".jpeg"]:
                                                    item.unlink()
                                                    cleaned_subfolders.append(item.name)
                                    
                                    if cleaned_subfolders:
                                        logger.info(f"🧹 [CLEANER] Deleted heavy temp files (but protected PNG/JPG masks) in DEV folder (>10 min): {job_folder.name}")
                                    else:
                                        logger.debug(f"🧹 [CLEANER] No non-image temp files to clean in DEV temp folder: {job_folder.name}")
                                except Exception as e:
                                    logger.error(f"🧹 [CLEANER] Failed to delete DEV temp folder {job_folder.name}: {e}")
        except asyncio.CancelledError:
            logger.info("🧹 [CLEANER] Periodic cleaner task cancelled.")
            break
        except Exception as err:
            logger.error(f"🧹 [CLEANER] Error in DEV periodic cleaner: {err}")


async def live_retention_loop():
    """Run 30-day retention cleanup periodically in LIVE mode."""
    from config import settings
    from services.retention_service import run_retention

    if settings.is_development:
        logger.info("🧹 [RETENTION] DEV mode detected. LIVE retention loop disabled.")
        return

    logger.info("🧹 [RETENTION] LIVE mode detected. Starting 30-day retention loop (initial delay 60s, interval 24h)...")
    try:
        await asyncio.sleep(60)
        while True:
            try:
                res = await asyncio.to_thread(run_retention, execute=True)
                freed_mb = res.freed_physical_bytes / (1024 ** 2)
                logger.info(
                    f"🧹 [RETENTION] Completed: deleted={res.deleted_count} files, "
                    f"freed={freed_mb:.1f} MB ({res.freed_physical_gb:.3f} GB), "
                    f"skipped={res.skipped_count}"
                )
            except Exception as err:
                logger.error(f"🧹 [RETENTION] Error during LIVE retention run: {err}")
            await asyncio.sleep(24 * 3600)
    except asyncio.CancelledError:
        logger.info("🧹 [RETENTION] LIVE retention loop cancelled.")

def verify_git_hooks():
    try:
        repo_root = Path(__file__).parent.parent.parent
        if not (repo_root / ".git").is_dir():
            # Nie jesteśmy w repozytorium gita (np. produkcja po zwykłym skopiowaniu plików)
            return

        result = subprocess.run(["git", "config", "core.hooksPath"], cwd=repo_root, capture_output=True, text=True)
        if ".githooks" not in result.stdout:
            logger.warning("🛡️ Git hooks (core.hooksPath) nie są zainstalowane! Instaluję...")
            subprocess.run(["./scripts/install_hooks.sh"], cwd=repo_root, check=True)
            logger.info("✅ Git hooks zostały zainstalowane pomyślnie podczas startu serwera.")
    except Exception as e:
        logger.error(f"❌ Błąd weryfikacji Git Hooks podczas startu: {e}")

def recover_interrupted_jobs(db_session_factory=None) -> int:
    """
    Mark any jobs left in PROCESSING or PENDING as FAILED on backend startup.
    Because jobs execute solely in-process (BackgroundTasks + ThreadPoolExecutor),
    no previous worker thread can survive a backend restart.
    """
    from datetime import datetime, timezone
    from models.database import SessionLocal
    from models.models import ComparisonJob, JobStatus

    factory = db_session_factory or SessionLocal
    db = factory()
    try:
        stale_jobs = (
            db.query(ComparisonJob)
            .filter(ComparisonJob.status.in_([JobStatus.PROCESSING, JobStatus.PENDING]))
            .all()
        )
        if not stale_jobs:
            logger.info("🔄 Startup recovery: 0 interrupted jobs found.")
            return 0

        now = datetime.now(timezone.utc)
        for job in stale_jobs:
            job.status = JobStatus.FAILED
            job.error_message = "Interrupted by backend restart"
            job.completed_at = now
        db.commit()
        count = len(stale_jobs)
        logger.warning(
            f"🔄 Startup recovery: marked {count} interrupted job(s) "
            f"(PROCESSING/PENDING) as FAILED ('Interrupted by backend restart')."
        )
        return count
    except Exception as exc:
        db.rollback()
        logger.error(f"❌ Startup recovery failed: {exc}")
        raise
    finally:
        db.close()


def ensure_spec_qa_column(db_engine=None) -> None:
    """Idempotently add spec_qa_report column to comparison_jobs in SQLite if missing."""
    from sqlalchemy import inspect, text
    from models.database import engine as default_engine

    target_engine = db_engine or default_engine
    try:
        inspector = inspect(target_engine)
        if not inspector.has_table("comparison_jobs"):
            return
        columns = {col["name"] for col in inspector.get_columns("comparison_jobs")}
        if "spec_qa_report" not in columns:
            with target_engine.begin() as conn:
                conn.execute(text("ALTER TABLE comparison_jobs ADD COLUMN spec_qa_report JSON"))
            logger.info("✅ Added spec_qa_report column to comparison_jobs table.")
    except Exception as exc:
        logger.warning(f"⚠️ Could not verify/add spec_qa_report column: {exc}")


def ensure_audio_comparison_results_nullable(db_engine=None) -> None:
    """Idempotently migrate audio_comparison_results.similarity_score to nullable in SQLite."""
    from sqlalchemy import inspect, text
    from models.database import engine as default_engine

    target_engine = db_engine or default_engine
    if target_engine.dialect.name != "sqlite":
        return

    try:
        inspector = inspect(target_engine)
        if not inspector.has_table("audio_comparison_results"):
            return

        columns = {col["name"]: col for col in inspector.get_columns("audio_comparison_results")}
        sim_col = columns.get("similarity_score")
        if not sim_col or sim_col.get("nullable", True):
            return

        cols_csv = (
            "id, job_id, similarity_score, sync_offset_ms, sample_rate, channels, "
            "duration_seconds, rms_difference, peak_difference, spectral_similarity, "
            "mfcc_similarity, cross_correlation, lufs_difference, lra_difference, "
            "processing_time_seconds, algorithm_used, window_size_ms, "
            "audio_analysis_data, created_at"
        )
        with target_engine.begin() as conn:
            conn.execute(text("PRAGMA foreign_keys=OFF"))
            conn.execute(
                text(
                    """
                    CREATE TABLE audio_comparison_results_new (
                        id INTEGER NOT NULL,
                        job_id INTEGER NOT NULL,
                        similarity_score FLOAT,
                        sync_offset_ms FLOAT,
                        sample_rate INTEGER,
                        channels INTEGER,
                        duration_seconds FLOAT,
                        rms_difference FLOAT,
                        peak_difference FLOAT,
                        spectral_similarity FLOAT,
                        mfcc_similarity FLOAT,
                        cross_correlation FLOAT,
                        lufs_difference FLOAT,
                        lra_difference FLOAT,
                        processing_time_seconds FLOAT,
                        algorithm_used VARCHAR(100),
                        window_size_ms INTEGER,
                        audio_analysis_data JSON,
                        created_at DATETIME,
                        PRIMARY KEY (id),
                        FOREIGN KEY(job_id) REFERENCES comparison_jobs (id)
                    )
                    """
                )
            )
            conn.execute(
                text(
                    f"INSERT INTO audio_comparison_results_new ({cols_csv}) "
                    f"SELECT {cols_csv} FROM audio_comparison_results"
                )
            )
            conn.execute(text("DROP TABLE audio_comparison_results"))
            conn.execute(
                text("ALTER TABLE audio_comparison_results_new RENAME TO audio_comparison_results")
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_audio_comparison_results_id "
                    "ON audio_comparison_results (id)"
                )
            )
            conn.execute(
                text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS ix_audio_comparison_results_job_id "
                    "ON audio_comparison_results (job_id)"
                )
            )
            conn.execute(text("PRAGMA foreign_keys=ON"))
        logger.info("✅ Migrated audio_comparison_results.similarity_score to nullable.")
    except Exception as exc:
        logger.warning(f"⚠️ Could not migrate audio_comparison_results.similarity_score: {exc}")


def ensure_publisher_schema(db_engine=None, db_session_factory=None, profiles_dir=None):
    """Idempotently ensure publisher columns/table and backfill historical publishers."""
    from services.publisher_service import ensure_publisher_schema as _ensure_pub

    return _ensure_pub(
        db_engine=db_engine,
        db_session_factory=db_session_factory,
        profiles_dir=profiles_dir,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Uruchomienie aplikacji - system WebSocket zainicjalizowany")
    verify_git_hooks()
    ensure_spec_qa_column()
    ensure_audio_comparison_results_nullable()
    ensure_publisher_schema()
    try:
        recover_interrupted_jobs()
    except Exception as recovery_err:
        logger.error(
            f"⚠️ Best-effort startup recovery failed (continuing startup): {recovery_err}"
        )
    
    logger.info("⚙️ Tryb deterministyczny (deterministic_rules_v1) aktywny.")

    # Start periodic background cleanup & retention tasks
    cleanup_task = asyncio.create_task(dev_cleanup_loop())
    retention_task = asyncio.create_task(live_retention_loop())
    yield
    # Clean up background tasks on exit
    for task in (cleanup_task, retention_task):
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    logger.info("Zamknięcie aplikacji - czyszczenie połączeń WebSocket")


# Utworzenie aplikacji FastAPI
app = FastAPI(
    title="New Video Compare API",
    description="Zaawansowany system porównywania wideo i audio z aktualizacjami WebSocket w czasie rzeczywistym",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https?://.*",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Mount static files (Uploads)
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from config import settings

uploads_dir = settings.upload_dir
uploads_dir.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=str(uploads_dir)), name="uploads")

# Frontend build directory defined for later use
frontend_build_dir = Path(__file__).parent.parent / "frontend" / "build"

if frontend_build_dir.exists():
    # Mount static assets (js, css, media)
    app.mount("/static", StaticFiles(directory=str(frontend_build_dir / "static")), name="static")
else:
    logger.warning("Frontend build directory not found. Static serving will fail.")

# Importuj routery po skonfigurowaniu sys.path
from api.v1.compare import router as compare_router
from api.v1.websocket import router as websocket_router
from api.v1.files import router as files_router
from api.v1.dashboard import router as dashboard_router
from api.v1.settings import router as settings_router
from api.v1.system import router as system_router
from api.v1.spec_profiles import router as spec_profiles_router

# Dołącz routery
app.include_router(compare_router, prefix="/api/v1", tags=["comparison"])
app.include_router(websocket_router, prefix="/ws", tags=["websocket"])
app.include_router(files_router, prefix="/api/v1", tags=["files"])
app.include_router(dashboard_router, prefix="/api/v1/dashboard", tags=["dashboard"])
app.include_router(settings_router, prefix="/api/v1", tags=["settings"])
app.include_router(system_router, prefix="/api/v1", tags=["system"])
app.include_router(spec_profiles_router, prefix="/api/v1", tags=["spec-profiles"])

@app.get("/health")
async def health_check():
    return {"status": "healthy", "message": "API działa", "websocket_enabled": True}


# Catch-all route for SPA (Single Page Application) - MUST BE LAST


@app.get("/")
@app.get("/{full_path:path}")
async def serve_spa(full_path: str = ""):
    # Allow API calls to pass through if they weren't caught by routers above
    if full_path.startswith("api/") or full_path.startswith("ws/"):
        raise HTTPException(status_code=404, detail="Not Found")
    
    # Check if the file exists in the build directory (for root files like favicon.ico, manifest.json)
    if frontend_build_dir.exists() and full_path:
        file_path = frontend_build_dir / full_path
        if file_path.exists() and file_path.is_file():
            return FileResponse(file_path)
        
    # Serve index.html for client-side routing or root
    if frontend_build_dir.exists():
        index_path = frontend_build_dir / "index.html"
        if index_path.exists():
            return FileResponse(index_path, headers={"Cache-Control": "no-cache, no-store, must-revalidate"})
            
    return {"error": "Frontend build not found. Please run 'npm run build' in frontend directory."}


if __name__ == "__main__":
    import uvicorn
    from config import settings

    uvicorn.run("main:app", host=settings.host, port=settings.port, reload=settings.reload)
