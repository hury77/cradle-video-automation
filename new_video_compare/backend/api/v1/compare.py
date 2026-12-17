"""
New Video Compare - Comparison API Endpoints
Create and manage video/audio comparison jobs
"""

from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks, Form
from sqlalchemy.orm import Session, joinedload
from typing import Any, Dict, List, Optional
import logging
import re
from datetime import datetime, timezone

# Import dependencies
import sys
from pathlib import Path

sys.path.append(str(Path(__file__).parent.parent.parent))
from models.database import get_db
from models.models import (
    ComparisonJob as ComparisonJobModel,
    File as FileModel,
    JobStatus,
    ComparisonType,
    FileType,
    SensitivityLevel,
    QADecision,
    DecisionVerdict,
    ComparisonResult,
    VideoComparisonResult,
    AudioComparisonResult,
)
from models.schemas import (
    ComparisonJobCreate,
    ComparisonJobResponse,
    ComparisonJobUpdate,
    JobStatusEnum,
    ComparisonTypeEnum,
    QADecisionCreate,
    QADecisionResponse,
)
from config import settings
from services.comparison_service import process_comparison_job

logger = logging.getLogger(__name__)

# Create router
router = APIRouter(prefix="/compare", tags=["Comparison"])

# =============================================================================
# UTILITY FUNCTIONS
# =============================================================================


def get_job_mode(job: ComparisonJobModel) -> str:
    """Return 'single' for Single Video QA jobs, otherwise 'pair'."""
    if getattr(job, "comparison_type", None) == ComparisonType.SINGLE_QA:
        return "single"
    cfg = getattr(job, "processing_config", None)
    if isinstance(cfg, dict) and cfg.get("job_mode") == "single":
        return "single"
    return "pair"


def validate_single_file_for_qa(emission_file: Optional[FileModel]) -> None:
    """Validate that the single video file exists in DB and on disk."""
    if not emission_file:
        raise HTTPException(status_code=404, detail="Emission file not found")

    if not Path(emission_file.file_path).exists():
        raise HTTPException(
            status_code=400,
            detail=f"Emission file not found on disk: {emission_file.filename}",
        )


def _infer_cradle_id_from_filename(filename: Optional[str]) -> Optional[str]:
    """Extract leading numeric Cradle ID prefix (5-12 digits) from filename stem if present."""
    if not filename:
        return None
    stem = Path(filename).stem
    match = re.match(r"^(\d{5,12})(?:[\s_\-\.]|$)", stem)
    return match.group(1) if match else None


def _infer_client_from_filename(filename: Optional[str]) -> Optional[str]:
    """Extract client/brand token from Cradle/Stellantis naming (e.g. _PRCitroen_) if present."""
    if not filename:
        return None
    stem = Path(filename).stem
    match = re.search(r"(?:^|_)PR([A-Za-z0-9][A-Za-z0-9\-]{1,40})(?:_|\.|$)", stem)
    if not match:
        return None
    candidate = match.group(1).strip()
    if candidate.lower() in {"none", "null", "na", "n-a"}:
        return None
    return candidate


def validate_files_for_comparison(
    acceptance_file: FileModel, emission_file: FileModel
) -> None:
    """Validate that files are suitable for comparison"""

    # Check if files exist and are processed
    if not acceptance_file or not emission_file:
        raise HTTPException(status_code=404, detail="One or both files not found")

    # Check file types
    if acceptance_file.file_type != FileType.ACCEPTANCE:
        raise HTTPException(
            status_code=400,
            detail=f"File {acceptance_file.id} is not an acceptance file",
        )

    if emission_file.file_type != FileType.EMISSION:
        raise HTTPException(
            status_code=400, detail=f"File {emission_file.id} is not an emission file"
        )

    # Check if files exist on disk
    if not Path(acceptance_file.file_path).exists():
        raise HTTPException(
            status_code=400,
            detail=f"Acceptance file not found on disk: {acceptance_file.filename}",
        )

    if not Path(emission_file.file_path).exists():
        raise HTTPException(
            status_code=400,
            detail=f"Emission file not found on disk: {emission_file.filename}",
        )


async def start_comparison_processing(job_id: int):
    """Start background comparison processing"""
    logger.info(f"🔄 Starting comparison processing for job {job_id}")
    
    try:
        # Import here to avoid circular imports
        from services.comparison_service import process_comparison_job
        
        # Process the comparison (synchronous for prototype)
        result = await process_comparison_job(job_id)
        
        if result.get("success"):
            logger.info(f"✅ Comparison job {job_id} completed successfully")
        else:
            logger.error(f"❌ Comparison job {job_id} failed: {result.get('error')}")
            
    except Exception as e:
        logger.error(f"❌ Error processing job {job_id}: {str(e)}")
        
        # Update job status to failed
        db = next(get_db())
        try:
            job = db.query(ComparisonJobModel).filter(ComparisonJobModel.id == job_id).first()
            if job:
                job.status = JobStatus.FAILED
                job.error_message = str(e)
                job.completed_at = datetime.now(timezone.utc)
                db.commit()
        finally:
            db.close()


# =============================================================================
# API ENDPOINTS
# =============================================================================


def _enrich_cradle_meta_from_cache(
    db: Session,
    cradle_id: Optional[str],
    raw_meta: Optional[Dict[str, Any]],
    *,
    explicit_publisher: Optional[str] = None,
    explicit_format: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Sanitize placeholder publisher values ('n/a', '-', '--') in cradle_spec_metadata
    and fall back to cradle_metadata_cache (My Team Tasks) when publisher_title is missing.
    """
    from services.publisher_service import clean_publisher_value, get_cradle_metadata_cache

    meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    cleaned_title = clean_publisher_value(meta.get("publisher_title"))
    if cleaned_title:
        meta["publisher_title"] = cleaned_title
    else:
        meta.pop("publisher_title", None)

    cleaned_fmt = clean_publisher_value(meta.get("publisher_format_name"))
    if cleaned_fmt:
        meta["publisher_format_name"] = cleaned_fmt
    else:
        meta.pop("publisher_format_name", None)

    exp_pub = clean_publisher_value(explicit_publisher)
    if exp_pub and not meta.get("publisher_title"):
        meta["publisher_title"] = exp_pub
    exp_fmt = clean_publisher_value(explicit_format)
    if exp_fmt and not meta.get("publisher_format_name"):
        meta["publisher_format_name"] = exp_fmt

    if not meta.get("publisher_title") and cradle_id:
        cached = get_cradle_metadata_cache(db, cradle_id)
        if cached and cached.get("pub_name"):
            meta["publisher_title"] = cached["pub_name"]
            meta["publisher_source"] = "my_team_tasks"
            if not meta.get("dimensions") and cached.get("dimensions"):
                meta["dimensions"] = cached["dimensions"]
            if not meta.get("asset_type") and cached.get("asset_type"):
                meta["asset_type"] = cached["asset_type"]

    return meta or None


@router.post("/cradle-metadata-cache")
async def cache_cradle_metadata(
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
):
    """
    Cache Cradle My Team Tasks metadata ({cradle_id, pub_name, dimensions, asset_type, lang})
    for fallback when asset detail page returns 'n/a' for Publisher Title.
    """
    from services.publisher_service import upsert_cradle_metadata_cache

    raw_items = payload.get("items") if isinstance(payload.get("items"), list) else [payload]
    saved = upsert_cradle_metadata_cache(db, raw_items, commit=True)
    return {"status": "ok", "saved": saved}


@router.post("/", response_model=ComparisonJobResponse)
async def create_comparison_job(
    job_data: ComparisonJobCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """
    Create a new comparison job

    - **job_name**: Name for the comparison job
    - **acceptance_file_id**: ID of the acceptance file
    - **emission_file_id**: ID of the emission file
    - **comparison_type**: Type of comparison (video_only, audio_only, full)
    - **cradle_id**: Optional Cradle ID for integration
    """
    try:
        cfg_in = job_data.processing_config if isinstance(job_data.processing_config, dict) else {}
        is_single_mode = (
            job_data.job_mode == "single"
            or job_data.comparison_type == ComparisonTypeEnum.SINGLE_QA
            or cfg_in.get("job_mode") == "single"
        )

        emission_file = (
            db.query(FileModel)
            .filter(FileModel.id == job_data.emission_file_id)
            .first()
        )

        if is_single_mode:
            validate_single_file_for_qa(emission_file)
            acceptance_file = emission_file
            effective_acceptance_file_id = emission_file.id
            effective_comparison_type = ComparisonType.SINGLE_QA
        else:
            acceptance_file = (
                db.query(FileModel)
                .filter(FileModel.id == job_data.acceptance_file_id)
                .first()
            )
            validate_files_for_comparison(acceptance_file, emission_file)
            effective_acceptance_file_id = job_data.acceptance_file_id
            effective_comparison_type = ComparisonType(job_data.comparison_type.value)

        # Convert sensitivity level from value (e.g. "medium") to enum member
        sensitivity_value = job_data.sensitivity_level.value.upper()  # "medium" -> "MEDIUM"
        sensitivity_enum = SensitivityLevel[sensitivity_value]  # Get by name

        from services.publisher_service import (
            clean_publisher_value,
            extract_publisher_for_job,
            upsert_publisher_in_db,
        )

        # Prepare processing config with deterministic spec QA auto-detection
        proc_config = dict(job_data.processing_config or {})
        if is_single_mode:
            proc_config["job_mode"] = "single"

        effective_cradle_id = (job_data.cradle_id or "").strip() or None
        raw_orig_name = emission_file.original_name or emission_file.filename
        if not effective_cradle_id and is_single_mode:
            effective_cradle_id = (
                (emission_file.cradle_id or "").strip()
                or _infer_cradle_id_from_filename(raw_orig_name)
                or None
            )

        cradle_meta = proc_config.get("cradle_spec_metadata")
        if not isinstance(cradle_meta, dict):
            cradle_meta = None

        effective_infer_meta = _enrich_cradle_meta_from_cache(
            db,
            effective_cradle_id,
            cradle_meta,
            explicit_publisher=job_data.publisher,
            explicit_format=job_data.publisher_format,
        )
        if effective_infer_meta:
            proc_config["cradle_spec_metadata"] = dict(effective_infer_meta)
        elif "cradle_spec_metadata" in proc_config:
            proc_config.pop("cradle_spec_metadata", None)

        raw_profile = (job_data.spec_profile_id or "").strip()
        if raw_profile.lower() == "none":
            proc_config.pop("spec_profile_id", None)
            proc_config["spec_auto_detected"] = False
            proc_config["spec_qa_skip_reason"] = (
                "Walidacja specyfikacji została pominięta (wybrano profil: none)."
            )
        else:
            from services.spec_qa_service import explain_spec_skip_reason, infer_spec_params

            inferred_profile, inferred_duration = infer_spec_params(
                raw_orig_name,
                emission_file.width,
                emission_file.height,
                emission_file.file_format,
                emission_file.codec,
                cradle_meta=effective_infer_meta,
            )
            if isinstance(effective_infer_meta, dict) and effective_infer_meta.get("publisher_title"):
                proc_config["cradle_spec_metadata"] = dict(effective_infer_meta)
            if not raw_profile or raw_profile.lower() == "auto":
                if inferred_profile:
                    proc_config["spec_profile_id"] = inferred_profile
                    proc_config["spec_auto_detected"] = True
                    proc_config.pop("spec_qa_skip_reason", None)
                else:
                    proc_config.pop("spec_profile_id", None)
                    proc_config["spec_auto_detected"] = False
                    proc_config["spec_qa_skip_reason"] = explain_spec_skip_reason(
                        raw_orig_name,
                        emission_file.width,
                        emission_file.height,
                        emission_file.file_format,
                        emission_file.codec,
                        cradle_meta=effective_infer_meta,
                    )
            else:
                proc_config["spec_profile_id"] = raw_profile
                proc_config["spec_auto_detected"] = False
                proc_config.pop("spec_qa_skip_reason", None)

            if job_data.expected_duration_s is not None and job_data.expected_duration_s > 0:
                proc_config["expected_duration_s"] = float(job_data.expected_duration_s)
            elif inferred_duration is not None and proc_config.get("spec_profile_id"):
                proc_config["expected_duration_s"] = inferred_duration

        pub_val, pub_fmt_val, pub_source, matched_pid = extract_publisher_for_job(
            explicit_publisher=clean_publisher_value(job_data.publisher),
            explicit_publisher_format=clean_publisher_value(job_data.publisher_format),
            processing_config=proc_config,
        )

        effective_job_name = (job_data.job_name or "").strip() or Path(raw_orig_name).stem

        effective_client_name = (job_data.client_name or "").strip() or None
        if not effective_client_name and is_single_mode:
            meta_client = (cradle_meta or {}).get("client_name") if isinstance(cradle_meta, dict) else None
            effective_client_name = (
                (meta_client.strip() if isinstance(meta_client, str) and meta_client.strip() else None)
                or _infer_client_from_filename(raw_orig_name)
            )

        comparison_job = ComparisonJobModel(
            job_name=effective_job_name,
            job_description=job_data.job_description,
            acceptance_file_id=effective_acceptance_file_id,
            emission_file_id=emission_file.id,
            comparison_type=effective_comparison_type,
            sensitivity_level=sensitivity_enum,
            processing_config=proc_config,
            cradle_id=effective_cradle_id,
            client_name=effective_client_name,
            publisher=pub_val,
            publisher_format=pub_fmt_val,
            created_by=job_data.created_by,
            status=JobStatus.PENDING,
        )

        db.add(comparison_job)
        if pub_val:
            upsert_publisher_in_db(
                db,
                pub_val,
                source=pub_source,
                default_profile_id=matched_pid,
                increment_jobs=1,
                commit=False,
            )
        db.commit()
        db.refresh(comparison_job)

        logger.info(
            f"✅ Comparison job created: ID={comparison_job.id}, Name='{comparison_job.job_name}'"
        )

        # Start background processing
        background_tasks.add_task(start_comparison_processing, comparison_job.id)

        # Load related files for response
        comparison_job.acceptance_file = acceptance_file
        comparison_job.emission_file = emission_file

        return comparison_job

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"❌ Failed to create comparison job: {str(e)}")
        raise HTTPException(
            status_code=500, detail=f"Failed to create comparison job: {str(e)}"
        )


@router.get("/", response_model=List[ComparisonJobResponse])
async def list_comparison_jobs(
    skip: int = 0,
    limit: int = 100,
    status: Optional[JobStatusEnum] = None,
    cradle_id: Optional[str] = None,
    client_name: Optional[str] = None,
    comparison_type: Optional[ComparisonTypeEnum] = None,
    db: Session = Depends(get_db),
):
    """
    List comparison jobs with optional filtering

    - **skip**: Number of jobs to skip (pagination)
    - **limit**: Maximum number of jobs to return
    - **status**: Filter by job status
    - **cradle_id**: Filter by Cradle ID
    - **client_name**: Filter by client name
    - **comparison_type**: Filter by comparison type
    """
    query = db.query(ComparisonJobModel)\
             .options(joinedload(ComparisonJobModel.results))\
             .order_by(ComparisonJobModel.created_at.desc())

    if status:
        query = query.filter(ComparisonJobModel.status == JobStatus(status.value))

    if cradle_id:
        query = query.filter(ComparisonJobModel.cradle_id.ilike(f"%{cradle_id}%"))
        
    if client_name:
        query = query.filter(ComparisonJobModel.client_name.ilike(f"%{client_name}%"))

    if comparison_type:
        query = query.filter(
            ComparisonJobModel.comparison_type == ComparisonType(comparison_type.value)
        )

    jobs = query.offset(skip).limit(limit).all()
    
    # Populate metrics field for response
    for job in jobs:
        if job.status == JobStatus.COMPLETED and job.results:
            # Get the latest result
            latest_res = sorted(job.results, key=lambda x: x.created_at, reverse=True)[0]
            job.metrics = {
                "video_similarity": latest_res.video_similarity,
                "audio_similarity": latest_res.audio_similarity,
                "overall_similarity": latest_res.overall_similarity
            }
        else:
            job.metrics = None
            
    return jobs


@router.get("/{job_id}", response_model=ComparisonJobResponse)
async def get_comparison_job(job_id: int, db: Session = Depends(get_db)):
    """
    Get comparison job by ID with related files

    - **job_id**: Comparison job ID
    """
    job = db.query(ComparisonJobModel).filter(ComparisonJobModel.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Comparison job not found")

    return job


@router.put("/{job_id}", response_model=ComparisonJobResponse)
async def update_comparison_job(
    job_id: int, job_update: ComparisonJobUpdate, db: Session = Depends(get_db)
):
    """
    Update comparison job

    - **job_id**: Comparison job ID to update
    - **job_update**: Job update data
    """
    job = db.query(ComparisonJobModel).filter(ComparisonJobModel.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Comparison job not found")

    # Update fields - Fixed for Pydantic v2
    for field, value in job_update.model_dump(exclude_unset=True).items():
        if field == "status" and value:
            setattr(job, field, JobStatus(value.value))
        else:
            setattr(job, field, value)

    db.commit()
    db.refresh(job)

    logger.info(f"✅ Comparison job updated: ID={job_id}")
    return job


@router.delete("/{job_id}")
async def delete_comparison_job(job_id: int, db: Session = Depends(get_db)):
    """
    Delete comparison job and its results

    - **job_id**: Comparison job ID to delete
    """
    job = db.query(ComparisonJobModel).filter(ComparisonJobModel.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Comparison job not found")

    # Delete job (results will be cascade deleted due to relationship)
    db.delete(job)
    db.commit()

    logger.info(f"✅ Comparison job deleted: ID={job_id}")
    return {"message": "Comparison job deleted successfully"}


# =============================================================================
# JOB CONTROL ENDPOINTS
# =============================================================================


@router.post("/{job_id}/start")
async def start_comparison_job(
    job_id: int, background_tasks: BackgroundTasks, db: Session = Depends(get_db)
):
    """
    Start or restart comparison job processing

    - **job_id**: Comparison job ID to start
    """
    job = db.query(ComparisonJobModel).filter(ComparisonJobModel.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Comparison job not found")

    if job.status == JobStatus.PROCESSING:
        raise HTTPException(status_code=400, detail="Job is already processing")

    if job.status == JobStatus.COMPLETED:
        raise HTTPException(status_code=400, detail="Job is already completed")

    # Update job status - Fixed datetime
    job.status = JobStatus.PROCESSING
    job.started_at = datetime.now(timezone.utc)
    job.progress = 0.0
    job.error_message = None

    db.commit()
    db.refresh(job)

    # Start background processing
    background_tasks.add_task(start_comparison_processing, job_id)

    logger.info(f"🚀 Comparison job started: ID={job_id}")
    return {
        "message": "Comparison job started successfully",
        "job_id": job_id,
        "status": "processing",
    }


@router.post("/{job_id}/cancel")
async def cancel_comparison_job(job_id: int, db: Session = Depends(get_db)):
    """
    Cancel running comparison job

    - **job_id**: Comparison job ID to cancel
    """
    job = db.query(ComparisonJobModel).filter(ComparisonJobModel.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Comparison job not found")

    if job.status not in [JobStatus.PENDING, JobStatus.PROCESSING]:
        raise HTTPException(
            status_code=400, detail="Job cannot be cancelled in current status"
        )

    # Update job status - Fixed datetime
    job.status = JobStatus.CANCELLED
    job.completed_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(job)

    logger.info(f"⏹️ Comparison job cancelled: ID={job_id}")
    return {
        "message": "Comparison job cancelled successfully",
        "job_id": job_id,
        "status": "cancelled",
    }


# =============================================================================
# BATCH OPERATIONS
# =============================================================================


@router.get("/cradle/{cradle_id}", response_model=List[ComparisonJobResponse])
async def get_jobs_by_cradle_id(cradle_id: str, db: Session = Depends(get_db)):
    """
    Get all comparison jobs for a specific Cradle ID

    - **cradle_id**: Cradle ID to search for
    """
    jobs = (
        db.query(ComparisonJobModel)
        .options(
            joinedload(ComparisonJobModel.acceptance_file),
            joinedload(ComparisonJobModel.emission_file),
            joinedload(ComparisonJobModel.results)
        )
        .filter(ComparisonJobModel.cradle_id == cradle_id)
        .order_by(ComparisonJobModel.created_at.desc())
        .all()
    )
    
    # Populate metrics field for response
    for job in jobs:
        if job.status == JobStatus.COMPLETED and job.results:
            # Get the latest result
            latest_res = sorted(job.results, key=lambda x: x.created_at, reverse=True)[0]
            job.metrics = {
                "video_similarity": latest_res.video_similarity,
                "audio_similarity": latest_res.audio_similarity,
                "overall_similarity": latest_res.overall_similarity
            }
        else:
            job.metrics = None
            
    return jobs


@router.get("/stats/summary")
async def get_comparison_stats(db: Session = Depends(get_db)):
    """Get comparison jobs statistics summary"""
    total_jobs = db.query(ComparisonJobModel).count()
    pending_jobs = (
        db.query(ComparisonJobModel)
        .filter(ComparisonJobModel.status == JobStatus.PENDING)
        .count()
    )
    processing_jobs = (
        db.query(ComparisonJobModel)
        .filter(ComparisonJobModel.status == JobStatus.PROCESSING)
        .count()
    )
    completed_jobs = (
        db.query(ComparisonJobModel)
        .filter(ComparisonJobModel.status == JobStatus.COMPLETED)
        .count()
    )
    failed_jobs = (
        db.query(ComparisonJobModel)
        .filter(ComparisonJobModel.status == JobStatus.FAILED)
        .count()
    )
    cancelled_jobs = (
        db.query(ComparisonJobModel)
        .filter(ComparisonJobModel.status == JobStatus.CANCELLED)
        .count()
    )

    return {
        "total_jobs": total_jobs,
        "pending_jobs": pending_jobs,
        "processing_jobs": processing_jobs,
        "completed_jobs": completed_jobs,
        "failed_jobs": failed_jobs,
        "cancelled_jobs": cancelled_jobs,
        "active_jobs": pending_jobs + processing_jobs,
        "finished_jobs": completed_jobs + failed_jobs + cancelled_jobs,
    }


# =============================================================================
# SMART PAIRING ENDPOINT
# =============================================================================


@router.post("/auto-pair/{cradle_id}")
async def auto_pair_files_for_comparison(
    cradle_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    job_name: Optional[str] = Form(None),
    comparison_type: ComparisonTypeEnum = Form(ComparisonTypeEnum.FULL),
    spec_profile_id: Optional[str] = Form(None),
    expected_duration_s: Optional[float] = Form(None),
    cradle_spec_metadata: Optional[str] = Form(None),
    publisher: Optional[str] = Form(None),
    publisher_format: Optional[str] = Form(None),
):
    """
    Automatically pair acceptance and emission files for a Cradle ID and create comparison job

    - **cradle_id**: Cradle ID to find files for
    - **job_name**: Optional job name (auto-generated if not provided)
    - **comparison_type**: Type of comparison to perform
    """
    # Find files for this Cradle ID
    files = db.query(FileModel).filter(FileModel.cradle_id == cradle_id).all()

    if len(files) < 2:
        raise HTTPException(
            status_code=400,
            detail=f"Need at least 2 files for comparison, found {len(files)} for Cradle ID {cradle_id}",
        )

    # Find acceptance and emission files
    acceptance_files = [f for f in files if f.file_type == FileType.ACCEPTANCE]
    emission_files = [f for f in files if f.file_type == FileType.EMISSION]

    if not acceptance_files:
        raise HTTPException(
            status_code=400, detail="No acceptance files found for this Cradle ID"
        )

    if not emission_files:
        raise HTTPException(
            status_code=400, detail="No emission files found for this Cradle ID"
        )

    # Use first acceptance and emission files (can be enhanced with smart pairing later)
    acceptance_file = acceptance_files[0]
    emission_file = emission_files[0]

    # Generate job name if not provided
    if not job_name:
        job_name = f"Auto-comparison: {cradle_id}"

    proc_config = None
    if cradle_spec_metadata:
        import json as _json
        try:
            parsed_meta = _json.loads(cradle_spec_metadata)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON in cradle_spec_metadata: {exc}")
        if not isinstance(parsed_meta, dict):
            raise HTTPException(status_code=400, detail="cradle_spec_metadata must be a JSON object")
        proc_config = {"cradle_spec_metadata": parsed_meta}

    # Create comparison job
    job_data = ComparisonJobCreate(
        job_name=job_name,
        job_description=f"Auto-generated comparison for Cradle ID {cradle_id}",
        acceptance_file_id=acceptance_file.id,
        emission_file_id=emission_file.id,
        comparison_type=comparison_type,
        cradle_id=cradle_id,
        publisher=publisher,
        publisher_format=publisher_format,
        processing_config=proc_config,
        spec_profile_id=spec_profile_id,
        expected_duration_s=expected_duration_s,
        created_by="auto-pairing",
    )

    # Create and start job
    return await create_comparison_job(job_data, background_tasks, db)


# =============================================================================
# COMPARISON RESULTS ENDPOINT
# =============================================================================


@router.get("/{job_id}/results")
async def get_comparison_results(
    job_id: int,
    db: Session = Depends(get_db),
):
    """
    Get detailed comparison results for a job
    
    Returns video and audio analysis results from the ComparisonResult,
    VideoComparisonResult, and AudioComparisonResult tables.
    """
    from models.models import ComparisonResult, VideoComparisonResult, AudioComparisonResult, DifferenceTimestamp
    
    # Get job
    job = db.query(ComparisonJobModel).filter(ComparisonJobModel.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    
    if job.status != JobStatus.COMPLETED:
        raise HTTPException(
            status_code=400, 
            detail=f"Job not completed yet. Status: {job.status.value}"
        )
    
    # Get comparison result
    comparison_result = db.query(ComparisonResult).filter(
        ComparisonResult.job_id == job_id
    ).first()
    
    # Get video result
    video_result = db.query(VideoComparisonResult).filter(
        VideoComparisonResult.job_id == job_id
    ).first()
    
    # Get audio result
    audio_result = db.query(AudioComparisonResult).filter(
        AudioComparisonResult.job_id == job_id
    ).first()
    
    # Get difference timestamps
    differences = db.query(DifferenceTimestamp).filter(
        DifferenceTimestamp.job_id == job_id
    ).all()
    
    # Prefer persisted SQLite columns with safe fallback to processing_config.cradle_spec_metadata
    proc_cfg = job.processing_config if isinstance(job.processing_config, dict) else {}
    cradle_meta = proc_cfg.get("cradle_spec_metadata") if isinstance(proc_cfg.get("cradle_spec_metadata"), dict) else {}
    raw_pub = job.publisher if (isinstance(job.publisher, str) and job.publisher.strip()) else cradle_meta.get("publisher_title")
    raw_pub_fmt = job.publisher_format if (isinstance(job.publisher_format, str) and job.publisher_format.strip()) else cradle_meta.get("publisher_format_name")
    publisher_val = raw_pub.strip() if isinstance(raw_pub, str) and raw_pub.strip() else None
    publisher_fmt_val = raw_pub_fmt.strip() if isinstance(raw_pub_fmt, str) and raw_pub_fmt.strip() else None

    job_mode = get_job_mode(job)

    # Build response
    response = {
        "job_id": job_id,
        "job_name": job.job_name,
        "job_mode": job_mode,
        "comparison_type": job.comparison_type.value if job.comparison_type else None,
        "status": job.status.value,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        "cradle_id": job.cradle_id,
        "client_name": job.client_name,
        "publisher": publisher_val,
        "publisher_format": publisher_fmt_val,
        "acceptance_file": (
            {
                "id": job.acceptance_file.id,
                "filename": job.acceptance_file.filename,
                "duration": job.acceptance_file.duration,
                "width": job.acceptance_file.width,
                "height": job.acceptance_file.height,
                "fps": job.acceptance_file.fps,
            }
            if job.acceptance_file
            else None
        ),
        "emission_file": (
            {
                "id": job.emission_file.id,
                "filename": job.emission_file.filename,
                "duration": job.emission_file.duration,
                "width": job.emission_file.width,
                "height": job.emission_file.height,
                "fps": job.emission_file.fps,
            }
            if job.emission_file
            else None
        ),
        "overall_result": None,
        "video_result": None,
        "audio_result": None,
        "differences": [],
        "spec_qa_report": job.spec_qa_report
        or (
            comparison_result.report_data.get("spec_qa")
            if comparison_result and isinstance(comparison_result.report_data, dict)
            else None
        ),
        "spec_qa_skip_reason": (
            (job.processing_config or {}).get("spec_qa_skip_reason")
            if isinstance(job.processing_config, dict)
            else None
        ),
    }
    
    # Add overall result if exists
    if comparison_result:
        response["overall_result"] = {
            "overall_similarity": comparison_result.overall_similarity,
            "is_match": comparison_result.is_match,
            "video_similarity": comparison_result.video_similarity,
            "audio_similarity": comparison_result.audio_similarity,
            "video_differences_count": comparison_result.video_differences_count,
            "audio_differences_count": comparison_result.audio_differences_count,
            "report_data": comparison_result.report_data,  # Contains OCR results
        }
    
    # Add video result if exists
    if video_result:
        response["video_result"] = {
            "similarity_score": video_result.similarity_score,
            "total_frames": video_result.total_frames,
            "different_frames": video_result.different_frames,
            "ssim_score": video_result.ssim_score,
            "histogram_similarity": video_result.histogram_similarity,
            "algorithm_used": video_result.algorithm_used,
        }
    
    # Add audio result if exists
    if audio_result:
        audio_analysis = audio_result.audio_analysis_data if isinstance(audio_result.audio_analysis_data, dict) else {}
        response["audio_result"] = {
            "similarity_score": audio_result.similarity_score,
            "spectral_similarity": audio_result.spectral_similarity,
            "mfcc_similarity": audio_result.mfcc_similarity,
            "cross_correlation": audio_result.cross_correlation,
            "sync_offset_ms": audio_result.sync_offset_ms,
            "lufs_difference": audio_result.lufs_difference,
            "emission_lufs": audio_analysis.get("emission_lufs"),
            "emission_true_peak": audio_analysis.get("emission_true_peak"),
            "acceptance_lufs": audio_analysis.get("acceptance_lufs"),
        }
    
    # Add differences
    for diff in differences:
        response["differences"].append({
            "timestamp_seconds": diff.timestamp_seconds,
            "duration_seconds": diff.duration_seconds,
            "difference_type": diff.difference_type.value,
            "severity": diff.severity.value,
            "confidence": diff.confidence,
            "description": diff.description,
        })
    
    logger.info(f"📊 Returning results for job {job_id}")
    return response


@router.post("/{job_id}/reanalyze")
async def reanalyze_job(
    job_id: int,
    sensitivity_level: str = Form(...),
    comparison_type: str = Form(None),
    background_tasks: BackgroundTasks = BackgroundTasks(),
    db: Session = Depends(get_db),
):
    """
    Re-analyze an existing comparison with a different sensitivity level.
    Creates a new job with the same files but different settings.
    """
    from services.comparison_service import get_comparison_service
    
    # Get original job
    original_job = db.query(ComparisonJobModel).filter(
        ComparisonJobModel.id == job_id
    ).first()
    
    if not original_job:
        raise HTTPException(status_code=404, detail="Job not found")
    
    # Map sensitivity string to enum
    sensitivity_map = {
        "low": SensitivityLevel.LOW,
        "medium": SensitivityLevel.MEDIUM,
        "high": SensitivityLevel.HIGH,
        "automation": SensitivityLevel.AUTOMATION,
    }
    new_sensitivity = sensitivity_map.get(sensitivity_level.lower())
    if not new_sensitivity:
        raise HTTPException(status_code=400, detail=f"Invalid sensitivity level: {sensitivity_level}")
        
    # Determine comparison type & preserve single video QA mode
    orig_job_mode = get_job_mode(original_job)
    new_comparison_type = original_job.comparison_type
    if comparison_type:
        try:
            new_comparison_type = ComparisonType(comparison_type.lower())
        except ValueError:
             raise HTTPException(status_code=400, detail=f"Invalid comparison type: {comparison_type}")
    if orig_job_mode == "single" or new_comparison_type == ComparisonType.SINGLE_QA:
        new_comparison_type = ComparisonType.SINGLE_QA

    # Refresh spec_profile_id via infer_spec_params if not manually forced by user
    proc_config = dict(original_job.processing_config or {})
    if new_comparison_type == ComparisonType.SINGLE_QA:
        proc_config["job_mode"] = "single"
    if proc_config.get("spec_auto_detected") is not False:
        emission_file = (
            db.query(FileModel)
            .filter(FileModel.id == original_job.emission_file_id)
            .first()
        )
        if emission_file is not None:
            from services.spec_qa_service import explain_spec_skip_reason, infer_spec_params

            cradle_meta = _enrich_cradle_meta_from_cache(
                db,
                original_job.cradle_id,
                proc_config.get("cradle_spec_metadata"),
                explicit_publisher=original_job.publisher,
                explicit_format=original_job.publisher_format,
            )
            inferred_profile, inferred_duration = infer_spec_params(
                emission_file.original_name or emission_file.filename,
                emission_file.width,
                emission_file.height,
                emission_file.file_format,
                emission_file.codec,
                cradle_meta=cradle_meta,
            )
            if isinstance(cradle_meta, dict) and cradle_meta:
                proc_config["cradle_spec_metadata"] = dict(cradle_meta)
            if inferred_profile:
                proc_config["spec_profile_id"] = inferred_profile
                proc_config["spec_auto_detected"] = True
                proc_config.pop("spec_qa_skip_reason", None)
                if inferred_duration is not None and not proc_config.get("expected_duration_s"):
                    proc_config["expected_duration_s"] = inferred_duration
            elif not proc_config.get("spec_profile_id"):
                proc_config["spec_qa_skip_reason"] = explain_spec_skip_reason(
                    emission_file.original_name or emission_file.filename,
                    emission_file.width,
                    emission_file.height,
                    emission_file.file_format,
                    emission_file.codec,
                    cradle_meta=cradle_meta,
                )

    from services.publisher_service import extract_publisher_for_job, upsert_publisher_in_db

    re_pub, re_pub_fmt, re_source, re_pid = extract_publisher_for_job(
        explicit_publisher=original_job.publisher,
        explicit_publisher_format=original_job.publisher_format,
        processing_config=proc_config,
    )

    # Create new job with same files but new sensitivity/type
    new_job = ComparisonJobModel(
        job_name=f"{original_job.job_name} (re-analyzed: {sensitivity_level}, {new_comparison_type.value})",
        job_description=f"Re-analysis of job #{job_id} with {sensitivity_level} sensitivity ({new_comparison_type.value})",
        acceptance_file_id=original_job.acceptance_file_id,
        emission_file_id=original_job.emission_file_id,
        comparison_type=new_comparison_type,
        sensitivity_level=new_sensitivity,
        processing_config=proc_config,
        cradle_id=original_job.cradle_id,
        client_name=original_job.client_name,  # BUGFIX: propagate client name to re-analyzed jobs
        publisher=re_pub,
        publisher_format=re_pub_fmt,
        created_by=original_job.created_by,
        status=JobStatus.PENDING,
    )
    
    db.add(new_job)
    if re_pub:
        upsert_publisher_in_db(
            db,
            re_pub,
            source=re_source,
            default_profile_id=re_pid,
            increment_jobs=1,
            commit=False,
        )
    db.commit()
    db.refresh(new_job)
    
    logger.info(f"🔄 Created re-analysis job {new_job.id} from job {job_id} with sensitivity {sensitivity_level} and type {new_comparison_type.value}")
    
    # Start processing in background (using ProcessPoolExecutor wrapper)
    background_tasks.add_task(process_comparison_job, new_job.id)
    
    return {
        "message": "Re-analysis started",
        "original_job_id": job_id,
        "new_job_id": new_job.id,
        "sensitivity_level": sensitivity_level,
        "job_mode": get_job_mode(new_job),
    }


@router.post("/{job_id}/cancel", response_model=ComparisonJobResponse)
async def cancel_comparison_job(
    job_id: int,
    db: Session = Depends(get_db),
):
    """Cancel a running comparison job"""
    job = db.query(ComparisonJobModel).filter(ComparisonJobModel.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    if job.status in [JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED]:
        raise HTTPException(status_code=400, detail="Job is not in a cancellable state")

    job.status = JobStatus.CANCELLED
    job.error_message = "Cancelled by user"
    job.completed_at = datetime.now(timezone.utc)
    
    db.commit()
    db.refresh(job)
    
    return job


@router.post("/{job_id}/retry", response_model=ComparisonJobResponse)
async def retry_comparison_job(
    job_id: int,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Retry a failed or cancelled comparison job"""
    job = db.query(ComparisonJobModel).filter(ComparisonJobModel.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    
    # Check if files still exist
    job_mode = get_job_mode(job)
    try:
        if job_mode == "single":
            validate_single_file_for_qa(job.emission_file)
            proc_cfg = dict(job.processing_config or {})
            proc_cfg["job_mode"] = "single"
            job.processing_config = proc_cfg
            job.comparison_type = ComparisonType.SINGLE_QA
        else:
            validate_files_for_comparison(job.acceptance_file, job.emission_file)
    except HTTPException as e:
        raise HTTPException(status_code=400, detail=f"Cannot retry job (files missing): {e.detail}")

    # Reset job state
    job.status = JobStatus.PENDING
    job.error_message = None
    job.progress = 0.0
    job.started_at = None
    job.completed_at = None
    job.processing_duration = None
    
    # Clear previous results
    job.video_result = None
    job.audio_result = None
    job.differences = []
    job.results = []
    
    db.commit()
    db.refresh(job)
    
    # Start processing in background
    background_tasks.add_task(start_comparison_processing, job.id)
    
    return job


# =============================================================================
# QA KNOWLEDGE BASE ENDPOINTS
# =============================================================================


@router.post("/{job_id}/decision")
async def save_qa_decision(
    job_id: int,
    decision_data: QADecisionCreate,
    db: Session = Depends(get_db),
):
    """
    Save a QA decision (verdict + reasoning) for a comparison job.
    This is the primary data source for Agent 2 (Analyst) learning.
    """
    job = db.query(ComparisonJobModel).filter(ComparisonJobModel.id == job_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    # If a decision already exists for this job, update it
    existing = db.query(QADecision).filter(QADecision.job_id == job_id).first()

    # Build metrics snapshot from existing results (streamlined)
    metrics_snapshot = {}
    try:
        # Combined query or sequential check
        video_result = db.query(VideoComparisonResult).filter(VideoComparisonResult.job_id == job_id).order_by(VideoComparisonResult.created_at.desc()).first()
        audio_result = db.query(AudioComparisonResult).filter(AudioComparisonResult.job_id == job_id).order_by(AudioComparisonResult.created_at.desc()).first()
        comp_result = db.query(ComparisonResult).filter(ComparisonResult.job_id == job_id).order_by(ComparisonResult.created_at.desc()).first()
        
        if video_result:
            metrics_snapshot.update({
                "video_similarity": video_result.similarity_score,
                "different_frames": video_result.different_frames,
                "total_frames": video_result.total_frames
            })
        if audio_result:
            metrics_snapshot.update({
                "audio_similarity": audio_result.similarity_score,
                "mfcc_similarity": audio_result.mfcc_similarity,
                "spectral_similarity": audio_result.spectral_similarity
            })
        if comp_result:
            metrics_snapshot.update({
                "overall_similarity": comp_result.overall_similarity,
                "is_match": comp_result.is_match
            })
    except Exception as e:
        logger.warning(f"Could not build metrics snapshot for job {job_id}: {e}")

    verdict_enum = DecisionVerdict(decision_data.verdict.value)
    client_name = decision_data.client_name or job.client_name

    if existing:
        existing.verdict = verdict_enum
        existing.reasoning = decision_data.reasoning
        existing.comment = decision_data.comment
        existing.override_reason = decision_data.override_reason
        existing.client_name = client_name
        existing.decided_by = decision_data.decided_by
        existing.metrics_snapshot = metrics_snapshot
        db.commit()
        db.refresh(existing)
        logger.info(f"✅ Updated QA decision for job {job_id}: {verdict_enum.value}")
        return {"success": True, "decision_id": existing.id, "job_id": job_id, "verdict": verdict_enum.value}
    else:
        new_decision = QADecision(
            job_id=job_id,
            verdict=verdict_enum,
            reasoning=decision_data.reasoning,
            comment=decision_data.comment,
            override_reason=decision_data.override_reason,
            client_name=client_name,
            cradle_id=job.cradle_id,
            metrics_snapshot=metrics_snapshot,
            decided_by=decision_data.decided_by,
        )
        db.add(new_decision)
        db.commit()
        db.refresh(new_decision)
        logger.info(f"✅ Saved new QA decision for job {job_id}: {verdict_enum.value}")
        return {"success": True, "decision_id": new_decision.id, "job_id": job_id, "verdict": verdict_enum.value}


@router.get("/{job_id}/decision")
async def get_qa_decision(job_id: int, db: Session = Depends(get_db)):
    """Get existing QA decision for a comparison job"""
    from models.models import QADecision

    decision = db.query(QADecision).filter(QADecision.job_id == job_id).first()
    if not decision:
        return {"exists": False}

    return {
        "exists": True,
        "id": decision.id,
        "verdict": decision.verdict.value,
        "reasoning": decision.reasoning,
        "ai_reasoning": decision.ai_reasoning,
        "comment": decision.comment,
        "override_reason": decision.override_reason,
        "client_name": decision.client_name,
        "decided_by": decision.decided_by,
        "knowledge_snapshot": decision.knowledge_snapshot,
        "created_at": decision.created_at.isoformat() if decision.created_at else None,
    }

