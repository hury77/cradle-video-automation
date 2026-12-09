"""
New Video Compare - Configuration Settings
Loads environment variables and provides app configuration
"""

import os
from typing import List, Optional
from pydantic import Field
from pydantic_settings import BaseSettings  # ← Poprawiony import
from pathlib import Path

class Settings(BaseSettings):
    """Application settings loaded from environment variables"""
    
    # =============================================================================
    # APPLICATION SETTINGS
    # =============================================================================
    app_name: str = Field(default="New Video Compare", env="APP_NAME")
    app_version: str = Field(default="0.1.0", env="APP_VERSION")
    debug: bool = Field(default=False, env="DEBUG")
    environment: str = Field(default="development", env="ENVIRONMENT")
    
    # =============================================================================
    # SERVER SETTINGS
    # =============================================================================
    host: str = Field(default="0.0.0.0", env="HOST")
    port: int = Field(default=8001, env="PORT")
    reload: bool = Field(default=True, env="RELOAD")
    
    # =============================================================================
    # DATABASE CONFIGURATION
    # =============================================================================
    database_url: str = Field(
        default=f"sqlite:///{Path.home()}/.cradle_data/new_video_compare.db",
        env="CRADLE_DATABASE_URL"
    )
    db_host: str = Field(default="localhost", env="DB_HOST")
    db_port: int = Field(default=5432, env="DB_PORT")
    db_name: str = Field(default="new_video_compare", env="DB_NAME")
    db_user: str = Field(default="username", env="DB_USER")
    db_password: str = Field(default="password", env="DB_PASSWORD")
    
    # =============================================================================
    # REDIS CONFIGURATION
    # =============================================================================
    redis_url: str = Field(default="redis://localhost:6379/0", env="REDIS_URL")
    redis_host: str = Field(default="localhost", env="REDIS_HOST")
    redis_port: int = Field(default=6379, env="REDIS_PORT")
    redis_db: int = Field(default=0, env="REDIS_DB")
    redis_password: Optional[str] = Field(default=None, env="REDIS_PASSWORD")
    
    # =============================================================================
    # FILE STORAGE SETTINGS
    # =============================================================================
    upload_dir: Path = Field(default=Path("./uploads"), env="UPLOAD_DIR")
    max_file_size: int = Field(default=10737418240, env="MAX_FILE_SIZE")  # 10GB
    allowed_video_extensions: List[str] = Field(
        default=[".mp4", ".mov", ".avi", ".mkv", ".mxf", ".prores", ".gif"],
        env="ALLOWED_VIDEO_EXTENSIONS"
    )
    allowed_audio_extensions: List[str] = Field(
        default=[".wav", ".mp3", ".aac", ".flac"],
        env="ALLOWED_AUDIO_EXTENSIONS"
    )
    
    # =============================================================================
    # PROCESSING SETTINGS
    # =============================================================================
    target_lufs: float = Field(default=-23.0, env="TARGET_LUFS")
    enable_vad_filter: bool = Field(default=True, env="ENABLE_VAD_FILTER")
    ffmpeg_path: str = Field(default="ffmpeg", env="FFMPEG_PATH")
    ffprobe_path: str = Field(default="ffprobe", env="FFPROBE_PATH")
    max_concurrent_jobs: int = Field(default=1, env="MAX_CONCURRENT_JOBS")
    processing_timeout: int = Field(default=1800, env="PROCESSING_TIMEOUT")  # 30 min
    whisper_model_size: str = Field(default="base", env="WHISPER_MODEL_SIZE")
    
    # =============================================================================
    # SPEC QA ENGINE SETTINGS
    # =============================================================================
    spec_qa_enabled: bool = Field(default=True, env="SPEC_QA_ENABLED")
    spec_profiles_dir: Path = Field(
        default=Path("/Users/hubert.rycaj/Documents/spec-qa-engine/profiles"),
        env="SPEC_PROFILES_DIR",
    )

    # =============================================================================
    # INTEGRATION SETTINGS
    # =============================================================================
    desktop_app_ws_url: str = Field(default="ws://localhost:8765", env="DESKTOP_APP_WS_URL")
    ai_agent_url: str = Field(default="http://localhost:8002", env="AI_AGENT_URL")
    ai_agent_api_key: Optional[str] = Field(default=None, env="AI_AGENT_API_KEY")
    webhook_url: Optional[str] = Field(default=None, env="WEBHOOK_URL")
    webhook_secret: Optional[str] = Field(default=None, env="WEBHOOK_SECRET")
    
    # =============================================================================
    # SECURITY SETTINGS
    # =============================================================================
    secret_key: str = Field(
        default="your-super-secret-key-here-change-in-production",
        env="SECRET_KEY"
    )
    access_token_expire_minutes: int = Field(default=30, env="ACCESS_TOKEN_EXPIRE_MINUTES")
    algorithm: str = Field(default="HS256", env="ALGORITHM")
    
    # =============================================================================
    # LOGGING SETTINGS
    # =============================================================================
    log_level: str = Field(default="INFO", env="LOG_LEVEL")
    log_file: str = Field(default="logs/app.log", env="LOG_FILE")
    log_max_size: int = Field(default=10485760, env="LOG_MAX_SIZE")  # 10MB
    log_backup_count: int = Field(default=5, env="LOG_BACKUP_COUNT")
    
    # =============================================================================
    # FRONTEND SETTINGS
    # =============================================================================
    frontend_url: str = Field(default="http://localhost:3000", env="FRONTEND_URL")
    cors_origins: List[str] = Field(
        default=["http://localhost:3000", "http://localhost:5173"],
        env="CORS_ORIGINS"
    )
    
    # =============================================================================
    # COMPARISON SENSITIVITY THRESHOLDS
    # =============================================================================
    # Thresholds for each sensitivity level (LOW/MEDIUM/HIGH)
    # ssim_min: Minimum SSIM score for "match" status
    # pixel_diff_tolerance: Percentage of different pixels allowed
    # enable_ocr: Whether to run OCR text detection
    # ocr_region: Which part of frame to OCR ('none', 'bottom_fifth', 'full_frame')
    # normalize_quality: Pre-normalize quality before comparison (slower but more accurate)
    
    # =============================================================================
    # CELERY SETTINGS
    # =============================================================================
    celery_broker_url: str = Field(default="redis://localhost:6379/1", env="CELERY_BROKER_URL")
    celery_result_backend: str = Field(default="redis://localhost:6379/2", env="CELERY_RESULT_BACKEND")
    
    # =============================================================================
    # DETERMINISTIC DECISION ENGINE & ADVISOR SEAM
    # =============================================================================
    # Deprecated & ignored (kept so existing .env files do not trigger validation errors)
    deterministic_shadow_mode: bool = Field(default=False, env="DETERMINISTIC_SHADOW_MODE")
    decision_engine: str = Field(default="deterministic_rules_v1", env="DECISION_ENGINE")
    advisor_provider: str = Field(default="none", env="ADVISOR_PROVIDER")
    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
        "case_sensitive": False,
        "extra": "ignore"
    }
    
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        
        import logging
        _cfg_logger = logging.getLogger(__name__)
        if self.decision_engine != "deterministic_rules_v1":
            _cfg_logger.warning(
                f"DECISION_ENGINE={self.decision_engine!r} is deprecated (agent removed); "
                "using 'deterministic_rules_v1'."
            )
            self.decision_engine = "deterministic_rules_v1"

        if self.advisor_provider != "none":
            _cfg_logger.warning(
                f"Invalid ADVISOR_PROVIDER={self.advisor_provider!r}; falling back to 'none'. "
                "Allowed values: ['none']"
            )
            self.advisor_provider = "none"

        # Override upload_dir based on environment
        if self.is_development:
            self.upload_dir = Path("./uploads_dev")
        else:
            self.upload_dir = Path("./uploads")
            
        # Create upload directory if it doesn't exist
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        
        # Create logs directory if it doesn't exist
        log_dir = Path(self.log_file).parent
        log_dir.mkdir(parents=True, exist_ok=True)
    
    @property
    def is_production(self) -> bool:
        """Check if running in production environment (Port 8001 enforces LIVE)"""
        import sys
        if "--port" in sys.argv:
            try:
                idx = sys.argv.index("--port")
                if sys.argv[idx + 1] == "8001":
                    return True
            except (ValueError, IndexError):
                pass
        return self.environment.lower() == "production"
    
    @property
    def is_development(self) -> bool:
        """Check if running in development environment (Port 8001 enforces LIVE)"""
        import sys
        if "--port" in sys.argv:
            try:
                idx = sys.argv.index("--port")
                if sys.argv[idx + 1] == "8001":
                    return False
            except (ValueError, IndexError):
                pass
        return self.environment.lower() == "development"

# Create global settings instance
settings = Settings()

# =============================================================================
# SENSITIVITY THRESHOLDS CONFIGURATION
# =============================================================================
# Thresholds for each sensitivity level (LOW/MEDIUM/HIGH)
SENSITIVITY_THRESHOLDS = {
    "low": {
        "ssim_min": 0.93,           # Zwiększone z 0.85 (zbliżone do High 0.95)
        "pixel_diff_tolerance": 0.015,  # Zmniejszone z 0.10 (1.5% tolerancji)
        "normalize_quality": True,
        "enable_source_separation": True,
        "enable_whisper": True,
        "description": "Strict check, slight compression tolerance"
    },
    "medium": {
        "ssim_min": 0.93,           # Increased from 0.92 to catch text differences better
        "pixel_diff_tolerance": 0.04,  # Decreased from 0.05 (4% different pixels allowed)
        "normalize_quality": False,
        "description": "Recommended balance of speed and accuracy"
    },
    "high": {
        "ssim_min": 0.95,           # Balanced — 0.98 caused compression false-positives (matched with automation)
        "pixel_diff_tolerance": 0.005,  # 0.5% hard-pixel tolerance (catches smallest text shifts without compression noise) (matched with automation)
        "normalize_quality": True,     # Normalize quality before comparison
        "enable_source_separation": True,  # Demucs source separation + voiceover comparison
        "enable_whisper": True,        # Whisper transcription for VO comparison
        "description": "Critical QA, near-perfect match required"
    },
    "automation": {
        "ssim_min": 0.95,           # Balanced — 0.98 caused compression false-positives
        "pixel_diff_tolerance": 0.005,  # 0.5% hard-pixel tolerance (catches smallest text shifts without compression noise)
        "normalize_quality": True,     # Normalize quality before comparison
        "enable_source_separation": True,  # Demucs source separation
        "enable_whisper": True,        # Whisper transcription for VO comparison
        "description": "Autonomous agent mode: Hybrid SSIM+PixelDiff Video + Full Audio (Demucs+Whisper), sequential with memory cleanup"
    }
}

def get_sensitivity_config(level: str) -> dict:
    """Get threshold configuration for a sensitivity level"""
    return SENSITIVITY_THRESHOLDS.get(level.lower(), SENSITIVITY_THRESHOLDS["medium"])

# Export for easy import
__all__ = ["settings", "Settings", "SENSITIVITY_THRESHOLDS", "get_sensitivity_config"]
