"""
New Video Compare - Files API Endpoints
File upload, management, and metadata handling
"""

from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, Form, BackgroundTasks, Request, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from typing import List, Optional
import os
import shutil
from pathlib import Path
import logging
import time
import uuid

# Import dependencies
import sys
sys.path.append(str(Path(__file__).parent.parent.parent))
from models.database import get_db
from models.models import File as FileModel, FileType, FileFormat
from models.schemas import (
    FileResponse, FileCreate, FileUpdate, FileUploadResponse, 
    BulkUploadResponse, FileTypeEnum, FileFormatEnum
)
from config import settings

logger = logging.getLogger(__name__)

# Create router
router = APIRouter(prefix="/files", tags=["Files"])

# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================

def mirror_to_other_env(file_path: Path):
    """Creates a hardlink to the other environment's upload directory for cross-visibility."""
    try:
        from config import settings
        
        is_proxy = file_path.parent.name == "proxies"
        base_dir = file_path.parent.parent if is_proxy else file_path.parent
        
        if base_dir.name == "uploads_dev":
            other_base = base_dir.with_name("uploads")
        else:
            other_base = base_dir.with_name("uploads_dev")
            
        other_path = other_base / ("proxies" / file_path.name if is_proxy else file_path.name)
        other_path.parent.mkdir(parents=True, exist_ok=True)
        
        if not other_path.exists():
            os.link(file_path, other_path)
            logger.info(f"🔗 Mirrored file to {other_path}")
    except Exception as e:
        logger.warning(f"⚠️ Failed to mirror file {file_path}: {e}")

def get_file_format_from_extension(filename: str) -> FileFormatEnum:
    """Determine file format from extension"""
    ext = Path(filename).suffix.lower().lstrip('.')
    format_mapping = {
        'mp4': FileFormatEnum.MP4,
        'mov': FileFormatEnum.MOV,
        'avi': FileFormatEnum.AVI,
        'mkv': FileFormatEnum.MKV,
        'mxf': FileFormatEnum.MXF,
        'prores': FileFormatEnum.PRORES,
        'gif': FileFormatEnum.GIF,
        'wav': FileFormatEnum.WAV,
        'mp3': FileFormatEnum.MP3,
        'aac': FileFormatEnum.AAC,
        'flac': FileFormatEnum.FLAC,
    }
    return format_mapping.get(ext, FileFormatEnum.MP4)

def detect_file_type_from_name(filename: str, cradle_id: Optional[str] = None) -> FileTypeEnum:
    """Intelligently detect file type from filename"""
    filename_lower = filename.lower()
    
    # Acceptance patterns
    acceptance_patterns = [
        'accept', 'approval', 'qa', 'proof', 'wcy'
    ]
    
    # Emission patterns  
    emission_patterns = [
        'emission', 'broadcast', 'final', 'master', '_1.', '_final'
    ]
    
    # Check acceptance patterns
    if any(pattern in filename_lower for pattern in acceptance_patterns):
        return FileTypeEnum.ACCEPTANCE
        
    # Check emission patterns
    if any(pattern in filename_lower for pattern in emission_patterns):
        return FileTypeEnum.EMISSION
    
    # Check by file extension (MP4 usually acceptance, MOV/MXF usually emission)
    ext = Path(filename).suffix.lower()
    if ext == '.mp4':
        return FileTypeEnum.ACCEPTANCE
    elif ext in ['.mov', '.mxf', '.prores']:
        return FileTypeEnum.EMISSION
    
    return FileTypeEnum.UNKNOWN

def is_allowed_file(filename: str) -> bool:
    """Check if file extension is allowed"""
    allowed_extensions = (
        settings.allowed_video_extensions + 
        settings.allowed_audio_extensions
    )
    ext = Path(filename).suffix.lower()
    return ext in allowed_extensions

import subprocess
import json
import asyncio

async def process_file_metadata(file_path: Path) -> dict:
    """Extract file metadata using FFprobe for immediate validation"""
    try:
        stat = file_path.stat()
        metadata = {
            "file_size": stat.st_size,
            "duration": None,
            "width": None,
            "height": None,
            "fps": None,
            "bitrate": None,
            "codec": None,
            "audio_channels": None,
            "audio_sample_rate": None,
            "audio_bitrate": None,
            "audio_codec": None,
        }
        
        # Run FFprobe to get detailed metadata asynchronously
        cmd = [
            "ffprobe",
            "-v", "quiet",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(file_path)
        ]
        
        process = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE
        )
        
        try:
            stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=45.0)
        except asyncio.TimeoutError:
            process.kill()
            await process.communicate()
            logger.warning(f"FFprobe timeout for {file_path}")
            return metadata
        
        if process.returncode != 0:
            logger.warning(f"FFprobe failed for {file_path}: {stderr.decode('utf-8', errors='ignore')}")
            return metadata
        
        probe_data = json.loads(stdout.decode('utf-8'))
        
        # Extract format-level metadata
        if "format" in probe_data:
            fmt = probe_data["format"]
            if "duration" in fmt:
                metadata["duration"] = float(fmt["duration"])
            if "bit_rate" in fmt:
                metadata["bitrate"] = int(fmt["bit_rate"])
        
        # Extract stream-level metadata
        for stream in probe_data.get("streams", []):
            codec_type = stream.get("codec_type")
            
            if codec_type == "video":
                # Video stream info
                metadata["width"] = stream.get("width")
                metadata["height"] = stream.get("height")
                metadata["codec"] = stream.get("codec_name")
                
                # Calculate FPS from frame rate
                if "r_frame_rate" in stream:
                    try:
                        num, den = map(int, stream["r_frame_rate"].split("/"))
                        if den > 0:
                            metadata["fps"] = round(num / den, 2)
                    except (ValueError, ZeroDivisionError):
                        pass
                        
            elif codec_type == "audio":
                # Audio stream info
                metadata["audio_codec"] = stream.get("codec_name")
                metadata["audio_channels"] = stream.get("channels")
                metadata["audio_sample_rate"] = int(stream.get("sample_rate", 0)) or None
                if "bit_rate" in stream:
                    metadata["audio_bitrate"] = int(stream["bit_rate"])
        
        logger.info(f"📊 Extracted metadata: duration={metadata['duration']:.2f}s, " +
                   f"resolution={metadata['width']}x{metadata['height']}, " +
                   f"fps={metadata['fps']}, codec={metadata['codec']}")
        
        return metadata
        
    except subprocess.TimeoutExpired:
        logger.error(f"FFprobe timeout for {file_path}")
        return {"file_size": file_path.stat().st_size}
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse FFprobe output for {file_path}: {e}")
        return {"file_size": file_path.stat().st_size}
    except Exception as e:
        logger.error(f"Error extracting metadata from {file_path}: {e}")
        return {"file_size": 0}

async def process_file_background(file_id: int):
    """Background task to finalize file processing"""
    from models.database import SessionLocal
    from models.models import File as FileModel
    import time
    
    # Wait a moment for the DB commit from the main request to finish
    time.sleep(1)
    
    with SessionLocal() as db:
        file_record = db.query(FileModel).filter(FileModel.id == file_id).first()
        if not file_record:
            logger.error(f"Background process: File {file_id} not found")
            return
            
        try:
            logger.info(f"⚙️ Background processing for file {file_id} started")
            # For now, we already have basic metadata, so we just mark it as processed.
            # In the future, this could trigger deep analysis or scene detection.
            file_record.is_processed = True
            db.commit()
            logger.info(f"✅ File {file_id} marked as processed")
        except Exception as e:
            logger.error(f"❌ Background process failed for {file_id}: {e}")
            file_record.processing_error = str(e)
            db.commit()

# =============================================================================
# API ENDPOINTS
# =============================================================================

@router.post("/upload/stream", response_model=FileUploadResponse)
async def upload_file_stream(
    request: Request,
    background_tasks: BackgroundTasks,
    filename: str = Query(...),
    file_type: Optional[FileTypeEnum] = Query(None),
    cradle_id: Optional[str] = Query(None),
    external_id: Optional[str] = Query(None),
    db: Session = Depends(get_db)
):
    """
    Stream upload a large file directly (bypassing multipart parsers)
    Suitable for multi-gigabyte files to avoid freezing the event loop.
    """
    try:
        # Validate file
        if not filename:
            raise HTTPException(status_code=400, detail="No filename provided")
        
        if not is_allowed_file(filename):
            raise HTTPException(
                status_code=400, 
                detail=f"File type not allowed. Allowed extensions: {settings.allowed_video_extensions + settings.allowed_audio_extensions}"
            )
        
        content_length = request.headers.get('content-length')
        if content_length and int(content_length) > settings.max_file_size:
            raise HTTPException(
                status_code=400, 
                detail=f"File too large. Maximum size: {settings.max_file_size / 1024 / 1024:.1f} MB"
            )
        
        # Generate unique filename to avoid conflicts
        unique_id = str(uuid.uuid4())[:8]
        file_extension = Path(filename).suffix
        safe_filename = f"{Path(filename).stem}_{unique_id}{file_extension}"
        upload_path = settings.upload_dir / safe_filename
        
        logger.info(f"📤 Stream uploading file: {filename} -> {safe_filename}")
        
        # Stream file safely without blocking main event loop
        loop = asyncio.get_running_loop()
        with open(upload_path, "wb") as f:
            async for chunk in request.stream():
                # For very small chunks (<64k) we could technically write synchronously, 
                # but run_in_executor ensures zero blocking for slow disks.
                def write_chunk(data):
                    f.write(data)
                await loop.run_in_executor(None, write_chunk, chunk)
                
        logger.info(f"✅ Stream upload saved: {upload_path}")
        
        # Mirror file to the other environment for cross-visibility
        mirror_to_other_env(upload_path)
        
        # Extract metadata
        metadata = await process_file_metadata(upload_path)
        
        detected_file_type = file_type or detect_file_type_from_name(filename, cradle_id)
        
        # Create database record
        file_record = FileModel(
            filename=safe_filename,
            original_name=filename,
            file_path=str(upload_path),
            file_type=FileType(detected_file_type.value),
            file_format=FileFormat(get_file_format_from_extension(filename).value),
            file_size=metadata["file_size"],
            duration=metadata.get("duration"),
            width=metadata.get("width"),
            height=metadata.get("height"),
            fps=metadata.get("fps"),
            bitrate=metadata.get("bitrate"),
            codec=metadata.get("codec"),
            audio_channels=metadata.get("audio_channels"),
            audio_sample_rate=metadata.get("audio_sample_rate"),
            audio_bitrate=metadata.get("audio_bitrate"),
            audio_codec=metadata.get("audio_codec"),
            cradle_id=cradle_id,
            external_id=external_id,
            is_processed=False
        )
        
        db.add(file_record)
        db.commit()
        db.refresh(file_record)
        
        # Schedule background processing
        background_tasks.add_task(process_file_background, file_record.id)
        
        return FileUploadResponse(
            success=True,
            message="File uploaded successfully",
            file_id=file_record.id,
            filename=safe_filename,
            file_size=metadata["file_size"],
            file_type=detected_file_type,
            processing_started=True
        )
        
    except HTTPException:
        if 'upload_path' in locals() and upload_path and upload_path.exists():
            upload_path.unlink()
        raise
    except Exception as e:
        if 'upload_path' in locals() and upload_path and upload_path.exists():
            upload_path.unlink()
        logger.error(f"❌ File streaming upload failed: {str(e)}")
        raise HTTPException(status_code=500, detail=f"File streaming upload failed: {str(e)}")

@router.post("/upload", response_model=FileUploadResponse)
async def upload_file(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    file_type: Optional[FileTypeEnum] = Form(None),
    cradle_id: Optional[str] = Form(None),
    external_id: Optional[str] = Form(None),
    db: Session = Depends(get_db)
):
    """
    Upload a single video/audio file
    
    - **file**: Video or audio file to upload
    - **file_type**: Optional file type (acceptance/emission), auto-detected if not provided
    - **cradle_id**: Optional Cradle ID for integration
    - **external_id**: Optional external system ID
    """
    try:
        # Validate file
        if not file.filename:
            raise HTTPException(status_code=400, detail="No filename provided")
        
        if not is_allowed_file(file.filename):
            raise HTTPException(
                status_code=400, 
                detail=f"File type not allowed. Allowed extensions: {settings.allowed_video_extensions + settings.allowed_audio_extensions}"
            )
        
        if file.size and file.size > settings.max_file_size:
            raise HTTPException(
                status_code=400, 
                detail=f"File too large. Maximum size: {settings.max_file_size / 1024 / 1024:.1f} MB"
            )
        
        # Generate unique filename to avoid conflicts
        unique_id = str(uuid.uuid4())[:8]
        file_extension = Path(file.filename).suffix
        safe_filename = f"{Path(file.filename).stem}_{unique_id}{file_extension}"
        
        # Create upload path
        upload_path = settings.upload_dir / safe_filename
        
        logger.info(f"📤 Uploading file: {file.filename} -> {safe_filename}")
        logger.info(f"💾 Upload path: {upload_path}")
        
        # Save file without blocking the main event loop
        loop = asyncio.get_running_loop()
        def save():
            with open(upload_path, "wb") as buffer:
                shutil.copyfileobj(file.file, buffer)
        await loop.run_in_executor(None, save)
        
        logger.info(f"✅ File saved: {upload_path}")
        
        # Mirror file to the other environment for cross-visibility
        mirror_to_other_env(upload_path)
        
        # Extract basic metadata
        metadata = await process_file_metadata(upload_path)
        
        # Detect file type if not provided
        detected_file_type = file_type or detect_file_type_from_name(file.filename, cradle_id)
        
        # Create database record
        file_record = FileModel(
            filename=safe_filename,
            original_name=file.filename,
            file_path=str(upload_path),
            file_type=FileType(detected_file_type.value),
            file_format=FileFormat(get_file_format_from_extension(file.filename).value),
            file_size=metadata["file_size"],
            duration=metadata.get("duration"),
            width=metadata.get("width"),
            height=metadata.get("height"),
            fps=metadata.get("fps"),
            bitrate=metadata.get("bitrate"),
            codec=metadata.get("codec"),
            audio_channels=metadata.get("audio_channels"),
            audio_sample_rate=metadata.get("audio_sample_rate"),
            audio_bitrate=metadata.get("audio_bitrate"),
            audio_codec=metadata.get("audio_codec"),
            cradle_id=cradle_id,
            external_id=external_id,
            is_processed=False
        )
        
        db.add(file_record)
        db.commit()
        db.refresh(file_record)
        
        logger.info(f"✅ File record created: ID={file_record.id}")
        
        # Schedule background processing
        background_tasks.add_task(process_file_background, file_record.id)
        
        return FileUploadResponse(
            success=True,
            message="File uploaded successfully",
            file_id=file_record.id,
            filename=safe_filename,
            file_size=metadata["file_size"],
            file_type=detected_file_type,
            processing_started=True
        )
        
    except HTTPException:
        # Remove uploaded file if database operation failed
        if 'upload_path' in locals() and upload_path and upload_path.exists():
            upload_path.unlink()
        raise
    except Exception as e:
        # Remove uploaded file if error occurred
        if 'upload_path' in locals() and upload_path.exists():
            upload_path.unlink()
        logger.error(f"❌ File upload failed: {str(e)}")
        raise HTTPException(status_code=500, detail=f"File upload failed: {str(e)}")

@router.get("/", response_model=List[FileResponse])
async def list_files(
    skip: int = 0,
    limit: int = 100,
    file_type: Optional[FileTypeEnum] = None,
    cradle_id: Optional[str] = None,
    db: Session = Depends(get_db)
):
    """
    List uploaded files with optional filtering
    
    - **skip**: Number of files to skip (pagination)
    - **limit**: Maximum number of files to return
    - **file_type**: Filter by file type (acceptance/emission)
    - **cradle_id**: Filter by Cradle ID
    """
    query = db.query(FileModel)
    
    if file_type:
        query = query.filter(FileModel.file_type == FileType(file_type.value))
    
    if cradle_id:
        query = query.filter(FileModel.cradle_id == cradle_id)
    
    files = query.offset(skip).limit(limit).all()
    return files

@router.get("/{file_id}", response_model=FileResponse)
async def get_file(file_id: int, db: Session = Depends(get_db)):
    """
    Get file by ID
    
    - **file_id**: File ID to retrieve
    """
    file_record = db.query(FileModel).filter(FileModel.id == file_id).first()
    if not file_record:
        raise HTTPException(status_code=404, detail="File not found")
    return file_record

@router.put("/{file_id}", response_model=FileResponse)
async def update_file(
    file_id: int, 
    file_update: FileUpdate, 
    db: Session = Depends(get_db)
):
    """
    Update file metadata
    
    - **file_id**: File ID to update
    - **file_update**: File update data
    """
    file_record = db.query(FileModel).filter(FileModel.id == file_id).first()
    if not file_record:
        raise HTTPException(status_code=404, detail="File not found")
    
    # Update fields
    for field, value in file_update.dict(exclude_unset=True).items():
        if field == "file_type" and value:
            setattr(file_record, field, FileType(value.value))
        else:
            setattr(file_record, field, value)
    
    db.commit()
    db.refresh(file_record)
    
    logger.info(f"✅ File updated: ID={file_id}")
    return file_record

@router.delete("/{file_id}")
async def delete_file(file_id: int, db: Session = Depends(get_db)):
    """
    Delete file and its database record
    
    - **file_id**: File ID to delete
    """
    file_record = db.query(FileModel).filter(FileModel.id == file_id).first()
    if not file_record:
        raise HTTPException(status_code=404, detail="File not found")
    
    # Delete physical file
    file_path = Path(file_record.file_path)
    if file_path.exists():
        file_path.unlink()
        logger.info(f"🗑️ Physical file deleted: {file_path}")
    
    # Delete database record
    db.delete(file_record) 
    db.commit()
    
    logger.info(f"✅ File record deleted: ID={file_id}")
    return {"message": "File deleted successfully"}

# =============================================================================
# BULK OPERATIONS
# =============================================================================

@router.get("/cradle/{cradle_id}", response_model=List[FileResponse])
async def get_files_by_cradle_id(cradle_id: str, db: Session = Depends(get_db)):
    """
    Get all files for a specific Cradle ID
    
    - **cradle_id**: Cradle ID to search for
    """
    files = db.query(FileModel).filter(FileModel.cradle_id == cradle_id).all()
    return files

@router.get("/stats/summary")
async def get_file_stats(db: Session = Depends(get_db)):
    """Get file statistics summary"""
    total_files = db.query(FileModel).count()
    acceptance_files = db.query(FileModel).filter(FileModel.file_type == FileType.ACCEPTANCE).count()
    emission_files = db.query(FileModel).filter(FileModel.file_type == FileType.EMISSION).count()
    processed_files = db.query(FileModel).filter(FileModel.is_processed == True).count()
    
    return {
        "total_files": total_files,
        "acceptance_files": acceptance_files,
        "emission_files": emission_files,
        "unknown_files": total_files - acceptance_files - emission_files,
        "processed_files": processed_files,
        "pending_files": total_files - processed_files,
        "upload_dir": str(settings.upload_dir),
        "upload_dir_size_mb": sum(f.stat().st_size for f in settings.upload_dir.glob("*") if f.is_file()) / 1024 / 1024
    }


# =============================================================================
# VIDEO STREAMING ENDPOINT WITH AUTO-TRANSCODING
# =============================================================================

from fastapi import Request
from fastapi.responses import StreamingResponse
import subprocess

# Web-compatible codecs that browsers can play natively
WEB_COMPATIBLE_CODECS = {"h264", "h265", "hevc", "vp8", "vp9", "av1"}

def needs_transcoding(file_record) -> bool:
    """Check if file needs transcoding for web playback"""
    codec = (file_record.codec or "").lower()
    
    # Handle FileFormat enum - get string value
    file_format_obj = file_record.file_format
    if file_format_obj:
        file_format = file_format_obj.value.lower() if hasattr(file_format_obj, 'value') else str(file_format_obj).lower()
    else:
        file_format = ""
    
    # ProRes, DNxHD, and similar professional codecs need transcoding
    if codec in ["prores", "dnxhd", "dnxhr", "mpeg2video", "rawvideo"]:
        return True
    
    # MOV files with non-H264 codecs need transcoding
    if file_format == "mov" and codec not in WEB_COMPATIBLE_CODECS:
        return True
    
    # If codec is unknown but format is MOV, assume it needs transcoding
    if file_format == "mov" and not codec:
        return True
        
    # NEW: Force proxy for UI responsiveness if file is larger than 20MB
    if (file_record.file_size or 0) > 20 * 1024 * 1024:
        logger.info(f"⏩ Forcing proxy for large file: {file_record.filename} ({file_record.file_size / 1024 / 1024:.1f} MB)")
        return True
        
    return False

def get_proxy_path(original_path: Path) -> Path:
    """Get path for transcoded proxy file"""
    proxy_dir = settings.upload_dir / "proxies"
    proxy_dir.mkdir(exist_ok=True)
    return proxy_dir / f"{original_path.stem}_proxy.mp4"

from starlette.concurrency import run_in_threadpool

def _probe_video_stream_attrs(input_path: Path) -> dict[str, str]:
    """Probe field_order and pix_fmt of the first video stream via ffprobe."""
    try:
        from services.spec_qa_service import _resolve_media_binary

        ffprobe_bin = _resolve_media_binary(getattr(settings, "ffprobe_path", None), "ffprobe")
        bin_str = str(ffprobe_bin) if ffprobe_bin else "ffprobe"
        res = subprocess.run(
            [
                bin_str,
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "stream=field_order,pix_fmt",
                "-of",
                "json",
                str(input_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if res.returncode == 0 and res.stdout.strip():
            streams = json.loads(res.stdout).get("streams") or []
            if streams:
                return {
                    "field_order": str(streams[0].get("field_order") or "").strip().lower(),
                    "pix_fmt": str(streams[0].get("pix_fmt") or "").strip().lower(),
                }
    except Exception as exc:
        logger.debug(f"Could not probe stream attrs for {input_path.name}: {exc}")
    return {"field_order": "", "pix_fmt": ""}


def transcode_to_mp4(input_path: Path, output_path: Path) -> bool:
    """Transcode video to web-compatible TV-range progressive H.264 yuv420p MP4."""
    if output_path.exists():
        logger.info(f"✅ Proxy already exists: {output_path}")
        return True

    logger.info(f"🔄 Transcoding {input_path.name} to web-compatible MP4...")

    attrs = _probe_video_stream_attrs(input_path)
    vf_parts = []
    if attrs.get("field_order") in {"tt", "bb", "tb", "bt"}:
        vf_parts.append("yadif=mode=0:parity=-1:deint=1")
    vf_parts.append("scale=in_range=auto:out_range=tv,format=yuv420p")
    vf_chain = ",".join(vf_parts)

    from services.spec_qa_service import _resolve_media_binary

    ffmpeg_bin = _resolve_media_binary(getattr(settings, "ffmpeg_path", None), "ffmpeg")
    ffmpeg_str = str(ffmpeg_bin) if ffmpeg_bin else "ffmpeg"

    def _run_ffmpeg(use_libx264: bool) -> subprocess.CompletedProcess:
        cmd = [ffmpeg_str]
        if not use_libx264:
            cmd.extend(["-hwaccel", "auto"])
        cmd.extend(["-nostdin", "-y", "-i", str(input_path)])
        cmd.extend(["-map", "0:v:0", "-map", "0:a:0?"])
        cmd.extend(["-vf", vf_chain])
        if use_libx264:
            cmd.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "22"])
        else:
            cmd.extend(["-c:v", "h264_videotoolbox", "-b:v", "2M"])
        cmd.extend(
            [
                "-pix_fmt",
                "yuv420p",
                "-color_range",
                "tv",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                str(output_path),
            ]
        )
        return subprocess.run(cmd, capture_output=True, text=True, timeout=600)

    try:
        result = _run_ffmpeg(use_libx264=False)
        need_libx264 = result.returncode != 0
        if not need_libx264 and output_path.exists():
            out_attrs = _probe_video_stream_attrs(output_path)
            if out_attrs.get("pix_fmt") == "yuvj420p":
                logger.info(
                    f"↪️ VideoToolbox produced full-range yuvj420p for {input_path.name}, retrying with libx264 TV-range yuv420p..."
                )
                need_libx264 = True

        if need_libx264:
            result = _run_ffmpeg(use_libx264=True)

        if result.returncode == 0:
            logger.info(f"✅ Transcoding complete: {output_path}")
            mirror_to_other_env(output_path)
            return True
        else:
            error_details = result.stderr or "Unknown FFmpeg error"
            logger.error(f"❌ Transcoding failed for {input_path.name}: {error_details}")
            if "moov atom not found" in error_details:
                logger.error(
                    f"⚠️ CORRUPTION DETECTED: {input_path.name} is missing moov atom (incomplete file)"
                )
            return False

    except subprocess.TimeoutExpired:
        logger.error(f"❌ Transcoding timeout (600s) reached for {input_path}")
        return False
    except Exception as e:
        logger.error(f"❌ Transcoding unexpected error: {e}")
        return False


@router.get("/stream/{file_id}")
@router.head("/stream/{file_id}")
async def stream_video(
    file_id: int,
    request: Request,
    # db: Session = Depends(get_db), # REMOVED: prevents connection holding
):
    """
    Stream a video file with Range request support for seeking.
    Automatically transcodes ProRes/MOV to H.264 MP4 for web playback.
    
    - **file_id**: ID of the file to stream
    """
    # Use short-lived session to get file path, then close immediately
    try:
        from models.database import SessionLocal
        with SessionLocal() as db:
            file_record = db.query(FileModel).filter(FileModel.id == file_id).first()
            if not file_record:
                raise HTTPException(status_code=404, detail="File not found")
            
            # Detach data from session
            file_path_str = file_record.file_path
            filename = file_record.filename
            
            # Helper to check if transcoding is needed (manual logic since record is detached)
            codec = (file_record.codec or "").lower()
            file_format_obj = file_record.file_format
            if file_format_obj:
                file_format = file_format_obj.value.lower() if hasattr(file_format_obj, 'value') else str(file_format_obj).lower()
            else:
                file_format = ""
                
            needs_transcoding_flag = needs_transcoding(file_record)
                
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        logger.error(f"Error retrieving file {file_id}: {e}\n{traceback.format_exc()}")
        raise HTTPException(status_code=500, detail="Database error")

    # DB Session is CLOSED here. We are safe to stream indefinitely.

    # Absolute path to backend/uploads — derived from this file's location, not CWD
    BACKEND_UPLOADS_DIR = Path(__file__).parent.parent.parent / "uploads"
    # LIVE backend uploads (for DEV fallback - DEV shares DB with LIVE so files are there)
    LIVE_UPLOADS_DIR = Path("/Users/hubert.rycaj/Documents/cradle-video-automation/new_video_compare/backend/uploads")

    # Get file path — resolve relative paths to absolute backend uploads dir
    file_path = Path(file_path_str)
    if not file_path.is_absolute():
        # Strip leading 'uploads/' prefix if present, then join with absolute uploads dir
        relative_name = Path(file_path_str).name
        file_path = BACKEND_UPLOADS_DIR / relative_name

    # Check if file exists at resolved path
    if not file_path.exists():
        # Fallback 1: Try settings.upload_dir (may be configured differently)
        fallback_path = settings.upload_dir / filename
        if fallback_path.exists():
            file_path = fallback_path
        # Fallback 2: Absolute backend uploads dir with original filename
        elif (BACKEND_UPLOADS_DIR / filename).exists():
            file_path = BACKEND_UPLOADS_DIR / filename
        # Fallback 3: LIVE uploads (DEV uses same DB as LIVE, files live in LIVE uploads)
        elif LIVE_UPLOADS_DIR.exists() and (LIVE_UPLOADS_DIR / filename).exists():
            file_path = LIVE_UPLOADS_DIR / filename
            logger.info(f"📂 [DEV] Using LIVE uploads fallback for file: {filename}")

    # Instead of raising 404 immediately, we handle checking in the proxy section
    
    # Check if transcoding is needed
    if needs_transcoding_flag:
        # Original file_path might not exist, but we still construct proxy path from it
        proxy_path = get_proxy_path(file_path)
        
        if not proxy_path.exists():
            if not file_path.exists():
                logger.error(f"❌ Original and proxy file not found on disk: {file_path_str}")
                raise HTTPException(status_code=404, detail="File not found on disk")
                
            # Transcode asynchronously in thread pool
            success = await run_in_threadpool(transcode_to_mp4, file_path, proxy_path)
            if not success:
                logger.error(f"❌ Streaming failed for {file_id}: Transcoding unsuccessful")
                raise HTTPException(
                    status_code=500, 
                    detail="Failed to transcode video for web playback. The file may be corrupted (e.g., moov atom not found)."
                )
        
        # Use proxy for streaming
        file_path = proxy_path
        content_type = "video/mp4"
    else:
        if not file_path.exists():
            logger.error(f"❌ File not found on disk: {file_path_str}")
            raise HTTPException(status_code=404, detail="File not found on disk")
            
        # Use original file
        content_type_map = {
            "mp4": "video/mp4",
            "mov": "video/quicktime",
            "avi": "video/x-msvideo",
            "mkv": "video/x-matroska",
            "webm": "video/webm",
        }
        ext = file_path.suffix.lower().lstrip(".")
        content_type = content_type_map.get(ext, "video/mp4")
    
    file_size = file_path.stat().st_size
    
    # Handle Range requests for seeking
    range_header = request.headers.get("range")
    
    if range_header:
        # Parse range header
        range_match = range_header.replace("bytes=", "").split("-")
        start = int(range_match[0])
        end = int(range_match[1]) if range_match[1] else file_size - 1
        
        # Limit chunk size
        chunk_size = min(end - start + 1, 1024 * 1024 * 10)  # 10MB max chunk
        end = start + chunk_size - 1
        
        def iterfile():
            with open(file_path, "rb") as f:
                f.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    chunk = f.read(min(8192, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk
        
        headers = {
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(end - start + 1),
            "Content-Type": content_type,
        }
        
        return StreamingResponse(
            iterfile(),
            status_code=206,
            headers=headers,
            media_type=content_type,
        )
    else:
        # Full file response
        def iterfile():
            with open(file_path, "rb") as f:
                while chunk := f.read(8192):
                    yield chunk
        
        headers = {
            "Content-Length": str(file_size),
            "Accept-Ranges": "bytes",
        }
        
        return StreamingResponse(
            iterfile(),
            headers=headers,
            media_type=content_type,
        )

