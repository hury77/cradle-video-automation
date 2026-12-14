"""Unit and integration tests for Single Video QA (Spec + Loudness + Manual Check) mode."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from main import app
from models.database import Base, get_db
from models.models import (
    AudioComparisonResult,
    ComparisonJob,
    ComparisonResult,
    ComparisonType,
    File,
    FileFormat,
    FileType,
    JobStatus,
    Publisher,
    SensitivityLevel,
    VideoComparisonResult,
)
from models.schemas.enums import ComparisonTypeEnum, JobStatusEnum
from models.schemas.jobs import ComparisonJobCreate, ComparisonJobResponse
from services.comparison_service import ComparisonService


def test_schema_single_vs_pair_validation():
    # Single mode allows omitting acceptance_file_id and job_name
    single_payload = ComparisonJobCreate(
        job_mode="single",
        emission_file_id=42,
        publisher="TikTok",
    )
    assert single_payload.job_mode == "single"
    assert single_payload.comparison_type == ComparisonTypeEnum.SINGLE_QA
    assert single_payload.acceptance_file_id is None

    # Passing comparison_type="single_qa" also activates single mode
    single_by_type = ComparisonJobCreate(
        comparison_type=ComparisonTypeEnum.SINGLE_QA,
        emission_file_id=99,
    )
    assert single_by_type.job_mode == "single"
    assert single_by_type.acceptance_file_id is None

    # Pair mode still strictly requires acceptance_file_id > 0 and job_name
    with pytest.raises(ValidationError):
        ComparisonJobCreate(
            job_mode="pair",
            job_name="Missing Acceptance",
            emission_file_id=42,
        )

    with pytest.raises(ValidationError):
        ComparisonJobCreate(
            job_mode="pair",
            acceptance_file_id=10,
            emission_file_id=42,
        )

    # Response schema derives job_mode from comparison_type or processing_config
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    resp_single = ComparisonJobResponse(
        id=1,
        job_name="Single Spot",
        comparison_type=ComparisonTypeEnum.SINGLE_QA,
        acceptance_file_id=42,
        emission_file_id=42,
        status=JobStatusEnum.COMPLETED,
        progress=100.0,
        created_at=now,
    )
    assert resp_single.job_mode == "single"

    resp_cfg_single = ComparisonJobResponse(
        id=2,
        job_name="Config Single Spot",
        comparison_type=ComparisonTypeEnum.FULL,
        acceptance_file_id=42,
        emission_file_id=42,
        status=JobStatusEnum.COMPLETED,
        progress=100.0,
        processing_config={"job_mode": "single"},
        created_at=now,
    )
    assert resp_cfg_single.job_mode == "single"

    resp_pair = ComparisonJobResponse(
        id=3,
        job_name="Pair Spot",
        comparison_type=ComparisonTypeEnum.FULL,
        acceptance_file_id=10,
        emission_file_id=42,
        status=JobStatusEnum.COMPLETED,
        progress=100.0,
        created_at=now,
    )
    assert resp_pair.job_mode == "pair"


def test_create_single_video_job_endpoint_and_lifecycle(tmp_path):
    db_path = tmp_path / "single_endpoint.db"
    test_engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(bind=test_engine)

    media_path = tmp_path / "7654321_PRCitroen_Tiktok_9x16_15s.mp4"
    media_path.write_bytes(b"\x00\x00\x00\x18ftypmp42fakevideo")

    with TestSession() as db:
        emi_file = File(
            filename="7654321_PRCitroen_Tiktok_9x16_15s_abcd1234.mp4",
            original_name="7654321_PRCitroen_Tiktok_9x16_15s.mp4",
            file_path=str(media_path),
            file_type=FileType.EMISSION,
            file_format=FileFormat.MP4,
            file_size=media_path.stat().st_size,
            duration=15.0,
            width=1080,
            height=1920,
            fps=25.0,
            codec="h264",
        )
        db.add(emi_file)
        db.commit()
        emi_id = emi_file.id

    def _override_get_db():
        with TestSession() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with patch("api.v1.compare.start_comparison_processing", return_value=None), patch(
            "api.v1.compare.process_comparison_job", return_value={"success": True}
        ):
            with TestClient(app) as client:
                resp = client.post(
                    "/api/v1/compare/",
                    json={
                        "job_mode": "single",
                        "emission_file_id": emi_id,
                        "publisher": "TikTok",
                        "spec_profile_id": "social.vertical.1080p",
                        "expected_duration_s": 15.0,
                    },
                )
                assert resp.status_code == 200, resp.text
                data = resp.json()
                job_id = data["id"]

                assert data["job_mode"] == "single"
                assert data["comparison_type"] == "single_qa"
                assert data["acceptance_file_id"] == emi_id
                assert data["emission_file_id"] == emi_id
                assert data["job_name"] == "7654321_PRCitroen_Tiktok_9x16_15s"
                assert data["cradle_id"] == "7654321"
                assert data["client_name"] == "Citroen"
                assert data["publisher"] == "TikTok"
                assert data["processing_config"]["job_mode"] == "single"

                # Verify publisher upserted in DB
                with TestSession() as db:
                    pub_row = (
                        db.query(Publisher)
                        .filter(Publisher.normalized_name == "tiktok")
                        .first()
                    )
                    assert pub_row is not None
                    assert pub_row.name == "TikTok"

                    # Mark job failed so we can test /retry validation on single emission file
                    db_job = db.query(ComparisonJob).filter(ComparisonJob.id == job_id).first()
                    db_job.status = JobStatus.FAILED
                    db.commit()

                retry_resp = client.post(f"/api/v1/compare/{job_id}/retry")
                assert retry_resp.status_code == 200, retry_resp.text
                assert retry_resp.json()["job_mode"] == "single"
                assert retry_resp.json()["comparison_type"] == "single_qa"

                reanalyze_resp = client.post(
                    f"/api/v1/compare/{job_id}/reanalyze",
                    data={"sensitivity_level": "high"},
                )
                assert reanalyze_resp.status_code == 200, reanalyze_resp.text
                assert reanalyze_resp.json()["job_mode"] == "single"
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_single_video_pipeline_runs_spec_qa_and_loudness_without_frame_diff(
    tmp_path, monkeypatch
):
    db_path = tmp_path / "single_pipeline.db"
    test_engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(bind=test_engine)
    TestSession = sessionmaker(bind=test_engine)

    media_path = tmp_path / "spot_single.mp4"
    media_path.write_bytes(b"\x00\x00\x00\x18ftypmp42fakevideo")

    with TestSession() as db:
        emi_file = File(
            filename="spot_single.mp4",
            original_name="spot_single.mp4",
            file_path=str(media_path),
            file_type=FileType.EMISSION,
            file_format=FileFormat.MP4,
            file_size=media_path.stat().st_size,
            duration=15.0,
            width=1080,
            height=1920,
            fps=25.0,
            codec="h264",
            audio_channels=2,
            audio_sample_rate=48000,
        )
        db.add(emi_file)
        db.flush()

        job = ComparisonJob(
            job_name="Single Video Pipeline Test",
            acceptance_file_id=emi_file.id,
            emission_file_id=emi_file.id,
            comparison_type=ComparisonType.SINGLE_QA,
            sensitivity_level=SensitivityLevel.HIGH,
            status=JobStatus.PENDING,
            cradle_id="8889991",
            client_name="Peugeot",
            publisher="TikTok",
            processing_config={
                "job_mode": "single",
                "spec_profile_id": "social.vertical.1080p",
                "expected_duration_s": 15.0,
            },
        )
        db.add(job)
        db.commit()
        job_id = job.id

    monkeypatch.setattr("services.comparison_service.SessionLocal", TestSession)

    fake_spec_report = {
        "verdict": "PASS",
        "status_label": "ZGODNY ZE SPECYFIKACJĄ",
        "summary": "Wszystkie parametry techniczne w normie.",
        "profile_id": "social.vertical.1080p",
        "profile_sha256": "f" * 64,
        "profile_description": "Vertical Social 1080x1920",
        "flags": [],
        "failed_items": [],
        "review_items": [],
        "passed_items": [{"rule_id": "video.resolution", "status": "PASS"}],
        "info_items": [],
        "safe_zones": [
            {"name": "title_safe", "top_pct": 14, "bottom_pct": 20, "left_pct": 6, "right_pct": 6}
        ],
    }

    with patch(
        "services.utils.ffmpeg_utils.FFmpegUtils._validate_ffmpeg",
        return_value=None,
    ):
        service = ComparisonService(temp_dir=str(tmp_path))
    mock_video_proc = MagicMock()
    service.video_processor.process_comparison = mock_video_proc

    with patch(
        "services.spec_qa_service.evaluate_emission_file",
        return_value=fake_spec_report,
    ) as mock_eval_spec, patch(
        "services.audio_service.get_audio_stream_count",
        return_value=1,
    ) as mock_stream_count, patch(
        "services.audio_service.measure_loudness",
        return_value={
            "integrated_lufs": -14.2,
            "true_peak_db": -1.1,
            "duration_seconds": 15.0,
            "sample_rate": 48000,
        },
    ) as mock_measure_loudness, patch(
        "services.comparison_service.compare_loudness"
    ) as mock_pair_loudness, patch(
        "services.comparison_service.compare_audio_similarity"
    ) as mock_pair_audio_sim:
        res = service.process_job(job_id)

    assert res["success"] is True
    assert res["job_mode"] == "single"

    # Must NOT execute pair frame or pair audio comparison
    mock_video_proc.assert_not_called()
    mock_pair_loudness.assert_not_called()
    mock_pair_audio_sim.assert_not_called()

    # Must execute Spec QA and single-file loudness measurement
    mock_eval_spec.assert_called_once()
    mock_stream_count.assert_called_once()
    mock_measure_loudness.assert_called_once()

    with TestSession() as db:
        saved_job = db.query(ComparisonJob).filter(ComparisonJob.id == job_id).first()
        assert saved_job.status == JobStatus.COMPLETED
        assert saved_job.progress == 100.0
        assert saved_job.spec_qa_report["verdict"] == "PASS"

        comp_res = db.query(ComparisonResult).filter(ComparisonResult.job_id == job_id).first()
        assert comp_res is not None
        assert comp_res.overall_similarity is None
        assert comp_res.is_match is None
        assert comp_res.video_similarity is None
        assert comp_res.audio_similarity is None
        assert comp_res.report_data["job_mode"] == "single"
        assert comp_res.report_data["audio"]["emission_lufs"] == -14.2
        assert comp_res.report_data["audio"]["emission_true_peak"] == -1.1
        assert comp_res.report_data["audio"]["acceptance_lufs"] is None
        assert comp_res.report_data["audio"]["lufs_difference"] is None

        vid_res = db.query(VideoComparisonResult).filter(VideoComparisonResult.job_id == job_id).first()
        assert vid_res is None

        aud_res = db.query(AudioComparisonResult).filter(AudioComparisonResult.job_id == job_id).first()
        assert aud_res is not None
        assert aud_res.similarity_score is None
        assert aud_res.lufs_difference is None
        assert aud_res.audio_analysis_data["emission_lufs"] == -14.2
        assert aud_res.audio_analysis_data["emission_true_peak"] == -1.1
        assert aud_res.audio_analysis_data["acceptance_lufs"] is None

    # Verify GET /api/v1/compare/{job_id}/results returns job_mode == "single" and single loudness data
    def _override_get_db():
        with TestSession() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            results_resp = client.get(f"/api/v1/compare/{job_id}/results")
            assert results_resp.status_code == 200
            payload = results_resp.json()
            assert payload["job_mode"] == "single"
            assert payload["comparison_type"] == "single_qa"
            assert payload["spec_qa_report"]["verdict"] == "PASS"
            assert payload["overall_result"]["overall_similarity"] is None
            assert payload["overall_result"]["is_match"] is None
            assert payload["audio_result"]["emission_lufs"] == -14.2
            assert payload["audio_result"]["emission_true_peak"] == -1.1
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_single_video_pipeline_migrates_legacy_not_null_audio_similarity_and_saves_results(
    tmp_path, monkeypatch
):
    from sqlalchemy import inspect, text
    from main import ensure_audio_comparison_results_nullable
    from models.schemas.results import AudioComparisonResultResponse

    db_path = tmp_path / "legacy_live_schema.db"
    test_engine = create_engine(f"sqlite:///{db_path}")
    Base.metadata.create_all(bind=test_engine)

    # Simulate legacy LIVE SQLite table where audio_comparison_results.similarity_score was NOT NULL
    with test_engine.begin() as conn:
        conn.execute(text("DROP TABLE audio_comparison_results"))
        conn.execute(
            text(
                """
                CREATE TABLE audio_comparison_results (
                    id INTEGER NOT NULL,
                    job_id INTEGER NOT NULL,
                    similarity_score FLOAT NOT NULL,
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
                "CREATE INDEX ix_audio_comparison_results_id ON audio_comparison_results (id)"
            )
        )
        conn.execute(
            text(
                "CREATE UNIQUE INDEX ix_audio_comparison_results_job_id ON audio_comparison_results (job_id)"
            )
        )

    # Verify NOT NULL is present before migration
    cols_before = {
        c["name"]: c for c in inspect(test_engine).get_columns("audio_comparison_results")
    }
    assert cols_before["similarity_score"]["nullable"] is False

    # Run idempotent startup migration (and verify second call is a safe no-op)
    ensure_audio_comparison_results_nullable(test_engine)
    ensure_audio_comparison_results_nullable(test_engine)

    cols_after = {
        c["name"]: c for c in inspect(test_engine).get_columns("audio_comparison_results")
    }
    assert cols_after["similarity_score"]["nullable"] is True

    TestSession = sessionmaker(bind=test_engine)
    media_path = tmp_path / "tiktok_single.mp4"
    media_path.write_bytes(b"\x00\x00\x00\x18ftypmp42fakevideo")

    with TestSession() as db:
        emi_file = File(
            filename="tiktok_single.mp4",
            original_name="tiktok_single.mp4",
            file_path=str(media_path),
            file_type=FileType.EMISSION,
            file_format=FileFormat.MP4,
            file_size=media_path.stat().st_size,
            duration=6.0,
            width=1080,
            height=1920,
            fps=25.0,
            codec="h264",
            audio_channels=2,
            audio_sample_rate=48000,
        )
        db.add(emi_file)
        db.flush()

        job = ComparisonJob(
            job_name="Legacy DB Single QA Test",
            acceptance_file_id=emi_file.id,
            emission_file_id=emi_file.id,
            comparison_type=ComparisonType.SINGLE_QA,
            sensitivity_level=SensitivityLevel.MEDIUM,
            status=JobStatus.PENDING,
            cradle_id="1644336",
            publisher="TikTok",
            processing_config={
                "job_mode": "single",
                "spec_profile_id": "tiktok.infeed.9x16",
                "spec_auto_detected": False,
                "expected_duration_s": 6.0,
            },
        )
        db.add(job)
        db.commit()
        job_id = job.id

    monkeypatch.setattr("services.comparison_service.SessionLocal", TestSession)

    fake_spec_report = {
        "verdict": "PASS",
        "status_label": "ZGODNY ZE SPECYFIKACJĄ",
        "summary": "Spec OK",
        "profile_id": "tiktok.infeed.9x16",
        "flags": [],
        "failed_items": [],
        "review_items": [],
        "passed_items": [{"rule_id": "video.resolution", "status": "PASS"}],
        "info_items": [],
    }

    with patch(
        "services.utils.ffmpeg_utils.FFmpegUtils._validate_ffmpeg",
        return_value=None,
    ):
        service = ComparisonService(temp_dir=str(tmp_path))

    with patch(
        "services.spec_qa_service.evaluate_emission_file",
        return_value=fake_spec_report,
    ), patch(
        "services.audio_service.get_audio_stream_count",
        return_value=1,
    ), patch(
        "services.audio_service.measure_loudness",
        return_value={
            "integrated_lufs": -15.6,
            "true_peak_db": -5.3,
            "duration_seconds": 6.0,
            "sample_rate": 48000,
        },
    ):
        res = service.process_job(job_id)

    assert res["success"] is True
    assert res["job_mode"] == "single"

    with TestSession() as db:
        saved_job = db.query(ComparisonJob).filter(ComparisonJob.id == job_id).first()
        assert saved_job.status == JobStatus.COMPLETED
        assert saved_job.error_message is None
        assert saved_job.spec_qa_report["verdict"] == "PASS"

        aud_res = (
            db.query(AudioComparisonResult)
            .filter(AudioComparisonResult.job_id == job_id)
            .first()
        )
        assert aud_res is not None
        assert aud_res.similarity_score is None
        assert "similarity=None" in repr(aud_res)
        validated = AudioComparisonResultResponse.model_validate(aud_res)
        assert validated.similarity_score is None
