from pydantic import BaseModel, Field, ConfigDict, validator, model_validator
from typing import Optional, List, Dict, Any, Literal
from datetime import datetime
from .enums import JobStatusEnum, ComparisonTypeEnum, SensitivityLevel
from .files import FileResponse
# COMPARISON JOB SCHEMAS
# =============================================================================


class ComparisonJobBase(BaseModel):
    """Base comparison job schema"""

    job_name: str = Field(..., min_length=1, max_length=200)
    job_description: Optional[str] = Field(None, max_length=1000)
    comparison_type: ComparisonTypeEnum = ComparisonTypeEnum.FULL
    cradle_id: Optional[str] = Field(None, max_length=100)
    client_name: Optional[str] = Field(None, max_length=200)
    publisher: Optional[str] = Field(None, max_length=200)
    publisher_format: Optional[str] = Field(None, max_length=200)


class ComparisonJobCreate(ComparisonJobBase):
    """Schema for creating comparison job (supports both 'pair' and 'single' video QA)"""

    job_name: Optional[str] = Field(None, max_length=200)
    job_mode: Literal["pair", "single"] = "pair"
    acceptance_file_id: Optional[int] = Field(None)
    emission_file_id: int = Field(..., gt=0)
    cradle_id: Optional[str] = Field(None, max_length=100)
    client_name: Optional[str] = Field(None, max_length=200)
    publisher: Optional[str] = Field(None, max_length=200)
    publisher_format: Optional[str] = Field(None, max_length=200)
    sensitivity_level: SensitivityLevel = Field(
        default=SensitivityLevel.MEDIUM,
        description="Comparison sensitivity: low (tolerant), medium (recommended), high (strict)"
    )
    # OCR fields removed — visual differences detected by SSIM+pixel diff
    processing_config: Optional[Dict[str, Any]] = None
    spec_profile_id: Optional[str] = Field(None, max_length=200)
    expected_duration_s: Optional[float] = Field(None, gt=0)
    created_by: Optional[str] = Field(None, max_length=100)

    @validator("emission_file_id")
    def validate_emission_file_id(cls, v):
        if v <= 0:
            raise ValueError("File ID must be positive")
        return v

    @validator("acceptance_file_id")
    def validate_acceptance_file_id(cls, v):
        if v is not None and v <= 0:
            raise ValueError("File ID must be positive")
        return v

    @model_validator(mode="after")
    def _validate_mode_requirements(self) -> "ComparisonJobCreate":
        cfg_mode = (
            self.processing_config.get("job_mode")
            if isinstance(self.processing_config, dict)
            else None
        )
        is_single = (
            self.job_mode == "single"
            or self.comparison_type == ComparisonTypeEnum.SINGLE_QA
            or cfg_mode == "single"
        )
        if is_single:
            self.job_mode = "single"
            self.comparison_type = ComparisonTypeEnum.SINGLE_QA
            if self.job_name is not None:
                self.job_name = self.job_name.strip() or None
        else:
            if self.acceptance_file_id is None or self.acceptance_file_id <= 0:
                raise ValueError("acceptance_file_id is required and must be positive for pair mode")
            if not self.job_name or not self.job_name.strip():
                raise ValueError("job_name is required for pair mode")
        return self


class ComparisonJobUpdate(BaseModel):
    """Schema for updating comparison job"""

    job_name: Optional[str] = Field(None, min_length=1, max_length=200)
    job_description: Optional[str] = Field(None, max_length=1000)
    status: Optional[JobStatusEnum] = None
    progress: Optional[float] = Field(None, ge=0, le=100)
    error_message: Optional[str] = None
    processing_config: Optional[Dict[str, Any]] = None
    publisher: Optional[str] = Field(None, max_length=200)
    publisher_format: Optional[str] = Field(None, max_length=200)


class JobMetricsResponse(BaseModel):
    """Simplified metrics for job list view"""

    video_similarity: Optional[float] = None
    audio_similarity: Optional[float] = None
    overall_similarity: Optional[float] = None



class ComparisonJobResponse(ComparisonJobBase):
    """Schema for comparison job API response"""

    id: int
    job_mode: str = "pair"
    acceptance_file_id: int
    emission_file_id: int
    sensitivity_level: Optional[SensitivityLevel] = SensitivityLevel.MEDIUM
    status: JobStatusEnum
    progress: float
    error_message: Optional[str] = None
    processing_config: Optional[Dict[str, Any]] = None

    # Timing
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    processing_duration: Optional[float] = None

    # User info
    created_by: Optional[str] = None

    # Timestamps
    created_at: datetime
    updated_at: Optional[datetime] = None

    # Related files (optional, can be loaded)
    acceptance_file: Optional[FileResponse] = None
    emission_file: Optional[FileResponse] = None

    # Results summary (optional metrics)
    metrics: Optional[JobMetricsResponse] = None

    # Spec QA Engine report
    spec_qa_report: Optional[Dict[str, Any]] = None

    # Publisher metadata (extracted safely from processing_config.cradle_spec_metadata)
    publisher: Optional[str] = None
    publisher_format: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)

    @model_validator(mode="after")
    def _populate_publisher_from_config(self) -> "ComparisonJobResponse":
        comp_val = (
            self.comparison_type.value
            if hasattr(self.comparison_type, "value")
            else str(self.comparison_type or "")
        ).lower()
        cfg_mode = (
            self.processing_config.get("job_mode")
            if isinstance(self.processing_config, dict)
            else None
        )
        if comp_val == "single_qa" or cfg_mode == "single" or self.job_mode == "single":
            self.job_mode = "single"
        else:
            self.job_mode = "pair"

        if isinstance(self.publisher, str):
            self.publisher = self.publisher.strip() or None
        if isinstance(self.publisher_format, str):
            self.publisher_format = self.publisher_format.strip() or None
        if isinstance(self.processing_config, dict):
            meta = self.processing_config.get("cradle_spec_metadata")
            if isinstance(meta, dict):
                if self.publisher is None:
                    raw_pub = meta.get("publisher_title")
                    if isinstance(raw_pub, str) and raw_pub.strip():
                        self.publisher = raw_pub.strip()
                if self.publisher_format is None:
                    raw_fmt = meta.get("publisher_format_name")
                    if isinstance(raw_fmt, str) and raw_fmt.strip():
                        self.publisher_format = raw_fmt.strip()
        return self


# =============================================================================
