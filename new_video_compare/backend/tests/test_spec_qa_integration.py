"""Unit and integration tests for spec-qa-engine backend integration."""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services import spec_qa_service
from main import app, ensure_spec_qa_column


def test_list_profile_options_returns_profiles():
    options = spec_qa_service.list_profile_options()
    assert isinstance(options, list)
    assert len(options) >= 2
    by_id = {opt["profile_id"]: opt for opt in options}
    assert "broadcast.hd.1080p25" in by_id
    assert "social.vertical.1080p" in by_id
    assert by_id["broadcast.hd.1080p25"]["requires_order_duration"] is True
    assert len(by_id["broadcast.hd.1080p25"]["safe_zones"]) >= 2
    assert len(by_id["social.vertical.1080p"]["safe_zones"]) >= 2


def test_list_profile_options_graceful_when_dir_missing(tmp_path):
    missing = tmp_path / "does_not_exist"
    assert spec_qa_service.list_profile_options(profiles_dir=missing) == []


def test_get_spec_profiles_endpoint():
    with TestClient(app) as client:
        resp = client.get("/api/v1/spec-profiles")
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, list)
        ids = {item["profile_id"] for item in data}
        assert "broadcast.hd.1080p25" in ids
        assert "social.vertical.1080p" in ids


def test_ensure_spec_qa_column_is_idempotent(tmp_path):
    db_path = tmp_path / "legacy.db"
    test_engine = create_engine(f"sqlite:///{db_path}")
    with test_engine.begin() as conn:
        conn.execute(text("CREATE TABLE comparison_jobs (id INTEGER PRIMARY KEY, job_name TEXT)"))

    ensure_spec_qa_column(db_engine=test_engine)
    cols = {c["name"] for c in inspect(test_engine).get_columns("comparison_jobs")}
    assert "spec_qa_report" in cols

    # Second call must be a no-op without raising
    ensure_spec_qa_column(db_engine=test_engine)
    cols_after = {c["name"] for c in inspect(test_engine).get_columns("comparison_jobs")}
    assert "spec_qa_report" in cols_after


def test_evaluate_emission_file_passes_order_context_and_profile():
    from engine.schema import CheckResult, CheckSource, CheckStatus, RuleStrength, Verdict, VerdictStatus

    mock_verdict = Verdict(
        verdict=VerdictStatus.PASS,
        flags=[],
        profile_id="broadcast.hd.1080p25",
        profile_sha256="a" * 64,
        checks=[
            CheckResult(
                rule_id="video.duration_s",
                status=CheckStatus.PASS,
                strength=RuleStrength.REQUIRED,
                source=CheckSource.ORDER,
                measured=15.0,
                required=15.0,
                message="ok",
            )
        ],
    )

    with patch("engine.runner.QAEngine.evaluate_file", return_value=mock_verdict) as mock_eval:
        report = spec_qa_service.evaluate_emission_file(
            "/tmp/fake_emis.mp4",
            "broadcast.hd.1080p25",
            expected_duration_s=15.0,
        )

    assert mock_eval.called
    _, kwargs = mock_eval.call_args
    assert kwargs["order_context"] is not None
    assert kwargs["order_context"].values == {"video.duration_s": 15.0}
    assert report["verdict"] == "PASS"
    assert report["profile_id"] == "broadcast.hd.1080p25"
    assert len(report["passed_items"]) == 1
    assert len(report["safe_zones"]) >= 2


def test_evaluate_emission_file_error_fallback_returns_valid_report():
    with patch("services.spec_qa_service._load_registry", return_value=None):
        report = spec_qa_service.evaluate_emission_file(
            "/tmp/fake_emis.mp4",
            "broadcast.hd.1080p25",
        )
    assert report["verdict"] == "ERROR"
    assert report["profile_id"] == "broadcast.hd.1080p25"
    assert isinstance(report["failed_items"], list)
    assert isinstance(report["review_items"], list)
    assert isinstance(report["passed_items"], list)


@pytest.mark.parametrize(
    "original_name,width,height,file_format,codec,expected_profile,expected_dur",
    [
        # Stellantis SZ30s 16:9 MP4 -> digital.olv.16x9 + 30.0
        (
            "CDHBO-None_LGITE_CANone_SZ30s_16x9_PRCitroen_emis.mp4",
            1920,
            1080,
            "MP4",
            "h264",
            "digital.olv.16x9",
            30.0,
        ),
        # Philips _007s_ 9:16 MP4 -> social.vertical.1080p + 7.0
        (
            "1121099_WER_SOC_TK_VID_007s_RGB_9x16_LOC-M_emis.mp4",
            1080,
            1920,
            "MP4",
            "h264",
            "social.vertical.1080p",
            7.0,
        ),
        # LEGO _15s_ 16:9 MP4 -> digital.olv.16x9 + 15.0
        (
            "FLM_LEGO_CUT-DOWN_IN_15s_16x9_25p_OLV_emis.mp4",
            1920,
            1080,
            "MP4",
            "h264",
            "digital.olv.16x9",
            15.0,
        ),
        # P2P _Video_15_ MXF 1920x1080 -> broadcast.hd.1080p25 + 15.0
        (
            "1213268_P2P_Family_BOOK_SkySports_Video_15_1920x1080_DEE_emis.mxf",
            1920,
            1080,
            "MXF",
            "mpeg2video",
            "broadcast.hd.1080p25",
            15.0,
        ),
        # 1440x2560 9:16 MP4 (Meta Reels) -> social.vertical.1080p + 15.0
        (
            "CDMETA-208_interieur_15s_Reels_9X16_SZ15s_1440x2560_emis.mp4",
            1440,
            2560,
            "MP4",
            "h264",
            "social.vertical.1080p",
            15.0,
        ),
        # 1:1 square MP4 -> social.square.1x1 + 6.0
        (
            "1607774_SOC_ME_VID_Meta_Feed_006s_RGB_1x1_emis.mp4",
            1080,
            1080,
            "MP4",
            "h264",
            "social.square.1x1",
            6.0,
        ),
        # 4:5 portrait MP4 -> social.portrait.4x5 + 10.0
        (
            "1103999_META_Feed_10s_4x5_emis.mp4",
            1080,
            1350,
            "MP4",
            "h264",
            "social.portrait.4x5",
            10.0,
        ),
        # Ambiguous 1080x1080 ProRes MOV -> None (fail-closed)
        (
            "BRAND_SOCIAL_1080x1080_15s_emis.mov",
            1080,
            1080,
            "MOV",
            "prores",
            None,
            15.0,
        ),
        # Zero duration token ignored -> None
        (
            "ASSET_000s_16x9_emis.mp4",
            1920,
            1080,
            "MP4",
            "h264",
            "digital.olv.16x9",
            None,
        ),
    ],
)
def test_infer_spec_params_conventions(
    original_name, width, height, file_format, codec, expected_profile, expected_dur
):
    profile_id, duration_s = spec_qa_service.infer_spec_params(
        original_name, width, height, file_format, codec
    )
    assert profile_id == expected_profile
    assert duration_s == expected_dur


def test_reload_registry_refreshes_profiles():
    reg = spec_qa_service.reload_registry()
    assert reg is not None
    ids = set(reg.list_ids())
    assert {
        "broadcast.hd.1080p25",
        "digital.olv.16x9",
        "social.vertical.1080p",
        "social.square.1x1",
        "social.portrait.4x5",
    }.issubset(ids)


def test_video_extractor_config_resolves_executable_binaries():
    from domains.video.extractor import VideoExtractor, VideoExtractorConfig
    from domains.video.probe import resolve_ffmpeg_binary, resolve_ffprobe_binary

    ffprobe_bin = spec_qa_service._resolve_media_binary("ffprobe", "ffprobe")
    ffmpeg_bin = spec_qa_service._resolve_media_binary("ffmpeg", "ffmpeg")

    assert ffprobe_bin is not None and ffprobe_bin.is_file()
    assert ffmpeg_bin is not None and ffmpeg_bin.is_file()

    cfg = VideoExtractorConfig(ffprobe_bin=ffprobe_bin, ffmpeg_bin=ffmpeg_bin)
    extractor = VideoExtractor(cfg)
    assert extractor.config.ffprobe_bin == ffprobe_bin
    assert extractor.config.ffmpeg_bin == ffmpeg_bin
    assert resolve_ffprobe_binary(cfg.ffprobe_bin) == ffprobe_bin
    assert resolve_ffmpeg_binary(cfg.ffmpeg_bin) == ffmpeg_bin


def test_evaluate_emission_file_missing_file_returns_error_with_safe_detail(caplog):
    report = spec_qa_service.evaluate_emission_file(
        "/tmp/nonexistent_secret_dir/video_emis.mp4",
        "social.vertical.1080p",
    )
    assert report["verdict"] == "ERROR"
    assert "Szczegóły:" in report["summary"]
    assert "nonexistent_secret_dir" not in report["summary"]
    assert any("Spec QA ERROR" in rec.message for rec in caplog.records)


def test_infer_spec_params_cradle_dimensions_priority_over_filename(tmp_path, monkeypatch):
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    # Cradle dimensions (15s) takes priority over filename token (30s)
    profile_id, duration_s = spec_qa_service.infer_spec_params(
        "CAMPAIGN_SZ30s_9x16_emis.mp4",
        1080,
        1920,
        "MP4",
        "h264",
        cradle_meta={"dimensions": "15s_1080x1920", "publisher_title": "Meta"},
    )
    assert profile_id == "social.vertical.1080p"
    assert duration_s == 15.0

    # Zero duration in Cradle dimensions is ignored and falls back to filename
    profile_id_zero, duration_s_zero = spec_qa_service.infer_spec_params(
        "CAMPAIGN_SZ30s_16x9_emis.mp4",
        1920,
        1080,
        "MP4",
        "h264",
        cradle_meta={"dimensions": "0s_1920x1080"},
    )
    assert profile_id_zero == "digital.olv.16x9"
    assert duration_s_zero == 30.0


def test_infer_spec_params_matches_dedicated_publisher_profile():
    class _FakeLoaded:
        def __init__(self, metadata):
            self.profile = MagicMock(metadata=metadata)

    class _FakeRegistry:
        def __init__(self, items):
            self._items = items

        def list_ids(self):
            return list(self._items.keys())

        def get(self, profile_id):
            return _FakeLoaded(self._items[profile_id])

    fake_reg = _FakeRegistry(
        {
            "publisher.meta.feed": {
                "publisher_title": "Meta",
                "publisher_format_name": "Feed",
            },
            "publisher.meta.reels": {
                "publisher_title": "Meta",
                "publisher_format_name": "Reels",
                "aspect_ratio": "9:16",
            },
        }
    )

    with patch("services.spec_qa_service._load_registry", return_value=fake_reg):
        profile_id, duration_s = spec_qa_service.infer_spec_params(
            "GENERIC_ASSET_emis.mp4",
            1080,
            1920,
            "MP4",
            "h264",
            cradle_meta={
                "dimensions": "20s_1080x1920",
                "publisher_title": "meta",  # case-insensitive
                "publisher_format_name": "REELS",
            },
        )

    assert profile_id == "publisher.meta.reels"
    assert duration_s == 20.0


def test_infer_spec_params_empty_cradle_meta_fallback_and_missing_ffprobe():
    # Empty cradle_meta falls back cleanly to ffprobe + filename
    profile_id, duration_s = spec_qa_service.infer_spec_params(
        "BRAND_15s_16x9_emis.mp4",
        1920,
        1080,
        "MP4",
        "h264",
        cradle_meta={},
    )
    assert profile_id == "digital.olv.16x9"
    assert duration_s == 15.0

    # Missing ffprobe dims uses Cradle dimensions + publisher_file_type
    profile_id_no_probe, duration_no_probe = spec_qa_service.infer_spec_params(
        "NO_TOKENS_emis",
        None,
        None,
        None,
        None,
        cradle_meta={
            "dimensions": "12s_1080x1350",
            "publisher_file_type": "MP4",
        },
    )
    assert profile_id_no_probe == "social.portrait.4x5"
    assert duration_no_probe == 12.0

    # Aspect ratio conflict between ffprobe (16:9) and Cradle (9:16) fails closed
    profile_conflict, dur_conflict = spec_qa_service.infer_spec_params(
        "MISMATCH_emis.mp4",
        1920,
        1080,
        "MP4",
        "h264",
        cradle_meta={"dimensions": "15s_1080x1920"},
    )
    assert profile_conflict is None
    assert dur_conflict == 15.0


def test_create_custom_profile_clones_saves_yaml_with_publisher_and_safe_zones(tmp_path):
    import shutil
    import yaml

    # Copy one base profile into tmp_path so tests are isolated from real profiles dir
    src_base = Path("/Users/hubert.rycaj/Documents/spec-qa-engine/profiles/video/social_9x16_1080p.yaml")
    shutil.copy2(src_base, tmp_path / "social_9x16_1080p.yaml")

    with patch.object(spec_qa_service.settings, "spec_profiles_dir", tmp_path):
        spec_qa_service.reload_registry(profiles_dir=tmp_path)
        created = spec_qa_service.create_custom_profile(
            {
                "base_profile_id": "social.vertical.1080p",
                "profile_id": "google.pmax.vertical",
                "description": "Google PMax 9:16 1080p",
                "publisher_title": "Google",
                "publisher_format_name": "PMax Vertical",
                "source_url": "https://support.google.com/google-ads/answer/123",
                "review_by": "2026-12-10",
                "resolutions": ["1080x1920"],
                "loudness_target": -16,
                "loudness_tol": 1,
                "true_peak_max": -1,
                "safe_zones": [
                    {
                        "name": "pmax_safe",
                        "top_pct": 12,
                        "bottom_pct": 22,
                        "left_pct": 5,
                        "right_pct": 5,
                    },
                    {
                        "name": "cta_box",
                        "x_pct": 10,
                        "y_pct": 80,
                        "w_pct": 80,
                        "h_pct": 15,
                    },
                ],
            },
            profiles_dir=tmp_path,
        )

        assert created["profile_id"] == "google.pmax.vertical"
        assert created["description"] == "Google PMax 9:16 1080p"
        assert len(created["safe_zones"]) == 2

        saved_file = tmp_path / "google.pmax.vertical.yaml"
        assert saved_file.is_file()
        raw_text = saved_file.read_text(encoding="utf-8")
        assert "publisher_title: Google" in raw_text
        assert "-16.0" in raw_text
        assert "12.0" in raw_text

        parsed = yaml.safe_load(raw_text)
        assert parsed["profile_id"] == "google.pmax.vertical"
        assert parsed["source"]["url"] == "https://support.google.com/google-ads/answer/123"
        assert parsed["review"]["reviewed_on"] == "2026-12-10"
        assert parsed["rules"]["audio.loudness.integrated"]["target"] == -16.0

        # Publisher metadata matching works via infer_spec_params
        matched_id, _ = spec_qa_service.infer_spec_params(
            "GENERIC_emis.mp4",
            1080,
            1920,
            "MP4",
            "h264",
            cradle_meta={
                "publisher_title": "google",
                "publisher_format_name": "pmax vertical",
            },
        )
        assert matched_id == "google.pmax.vertical"


def test_post_spec_profile_endpoint_conflict_validation_and_path_traversal(tmp_path):
    import shutil

    src_base = Path("/Users/hubert.rycaj/Documents/spec-qa-engine/profiles/video/digital_olv_16x9.yaml")
    shutil.copy2(src_base, tmp_path / "digital_olv_16x9.yaml")

    with patch.object(spec_qa_service.settings, "spec_profiles_dir", tmp_path):
        spec_qa_service.reload_registry(profiles_dir=tmp_path)
        with TestClient(app) as client:
            # 1. Path traversal blocked (422)
            resp_trav = client.post(
                "/api/v1/spec-profiles",
                json={
                    "base_profile_id": "digital.olv.16x9",
                    "profile_id": "../evil.profile",
                    "description": "Traversal",
                },
            )
            assert resp_trav.status_code == 422

            # 2. Invalid Pydantic schema (safe_zones sum >= 100%) -> 422
            resp_invalid = client.post(
                "/api/v1/spec-profiles",
                json={
                    "base_profile_id": "digital.olv.16x9",
                    "profile_id": "custom.bad.zones",
                    "description": "Bad zones",
                    "safe_zones": [
                        {
                            "name": "bad_margin",
                            "top_pct": 60.0,
                            "bottom_pct": 50.0,
                            "left_pct": 5.0,
                            "right_pct": 5.0,
                        }
                    ],
                },
            )
            assert resp_invalid.status_code == 422

            # 3. Valid creation -> 201
            resp_ok = client.post(
                "/api/v1/spec-profiles",
                json={
                    "base_profile_id": "digital.olv.16x9",
                    "profile_id": "custom.olv.client",
                    "description": "Client OLV",
                },
            )
            assert resp_ok.status_code == 201
            assert resp_ok.json()["profile_id"] == "custom.olv.client"

            # 4. Duplicate without overwrite -> 409 Conflict
            resp_conflict = client.post(
                "/api/v1/spec-profiles",
                json={
                    "base_profile_id": "digital.olv.16x9",
                    "profile_id": "custom.olv.client",
                    "description": "Duplicate",
                },
            )
            assert resp_conflict.status_code == 409


def test_comparison_job_response_and_results_extract_publisher_safely(tmp_path):
    from datetime import datetime, timezone
    from models.schemas.jobs import ComparisonJobResponse
    from models.schemas.enums import JobStatusEnum, ComparisonTypeEnum
    from models.database import SessionLocal, Base, engine
    from models.models import ComparisonJob, File, ComparisonResult, JobStatus, ComparisonType, FileType, FileFormat

    # 1. Schema-level extraction with metadata and without metadata (legacy None)
    now = datetime.now(timezone.utc)
    resp_with_meta = ComparisonJobResponse(
        id=1,
        job_name="Test Job",
        comparison_type=ComparisonTypeEnum.FULL,
        acceptance_file_id=10,
        emission_file_id=20,
        status=JobStatusEnum.COMPLETED,
        progress=100.0,
        created_at=now,
        processing_config={
            "cradle_spec_metadata": {
                "publisher_title": "Meta",
                "publisher_format_name": "Reels 9:16",
            }
        },
    )
    assert resp_with_meta.publisher == "Meta"
    assert resp_with_meta.publisher_format == "Reels 9:16"

    resp_legacy = ComparisonJobResponse(
        id=2,
        job_name="Legacy Job",
        comparison_type=ComparisonTypeEnum.FULL,
        acceptance_file_id=11,
        emission_file_id=21,
        status=JobStatusEnum.COMPLETED,
        progress=100.0,
        created_at=now,
        processing_config=None,
    )
    assert resp_legacy.publisher is None
    assert resp_legacy.publisher_format is None

    # 2. Endpoint-level test for GET /api/v1/compare/{job_id}/results
    test_db_engine = create_engine(f"sqlite:///{tmp_path / 'pub_test.db'}")
    Base.metadata.create_all(bind=test_db_engine)
    from sqlalchemy.orm import sessionmaker
    TestSession = sessionmaker(bind=test_db_engine)

    with TestSession() as db:
        acc = File(filename="acc.mp4", original_name="acc.mp4", file_path="/tmp/acc.mp4", file_type=FileType.ACCEPTANCE, file_format=FileFormat.MP4, file_size=100)
        emi = File(filename="emi.mp4", original_name="emi.mp4", file_path="/tmp/emi.mp4", file_type=FileType.EMISSION, file_format=FileFormat.MP4, file_size=100)
        db.add_all([acc, emi])
        db.flush()

        job_meta = ComparisonJob(
            job_name="Pub Job",
            cradle_id="CR-100",
            acceptance_file_id=acc.id,
            emission_file_id=emi.id,
            comparison_type=ComparisonType.FULL,
            status=JobStatus.COMPLETED,
            progress=100.0,
            processing_config={
                "cradle_spec_metadata": {
                    "publisher_title": "TVN",
                    "publisher_format_name": "HD 1080p25",
                }
            },
        )
        job_legacy = ComparisonJob(
            job_name="Old Job",
            cradle_id="CR-101",
            acceptance_file_id=acc.id,
            emission_file_id=emi.id,
            comparison_type=ComparisonType.FULL,
            status=JobStatus.COMPLETED,
            progress=100.0,
            processing_config=None,
        )
        db.add_all([job_meta, job_legacy])
        db.flush()
        meta_id = job_meta.id
        legacy_id = job_legacy.id
        db.commit()

    from models.database import get_db

    def _override_get_db():
        with TestSession() as s:
            yield s

    app.dependency_overrides[get_db] = _override_get_db
    try:
        with TestClient(app) as client:
            res_meta = client.get(f"/api/v1/compare/{meta_id}/results")
            assert res_meta.status_code == 200
            assert res_meta.json()["publisher"] == "TVN"
            assert res_meta.json()["publisher_format"] == "HD 1080p25"

            res_legacy = client.get(f"/api/v1/compare/{legacy_id}/results")
            assert res_legacy.status_code == 200
            assert res_legacy.json()["publisher"] is None
            assert res_legacy.json()["publisher_format"] is None
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_spec_profile_logo_upload_get_and_validation(tmp_path, monkeypatch):
    import io
    import shutil
    from PIL import Image

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    created = spec_qa_service.create_custom_profile(
        {
            "base_profile_id": "social.vertical.1080p",
            "profile_id": "meta.reels.custom",
            "description": "Meta Reels Pionowe 9:16",
            "publisher_title": "Meta",
            "publisher_format_name": "Reels",
        },
        profiles_dir=tmp_path,
    )
    assert created["profile_id"] == "meta.reels.custom"

    img_buf = io.BytesIO()
    Image.new("RGBA", (32, 32), color=(30, 64, 175, 255)).save(img_buf, format="PNG")
    png_bytes = img_buf.getvalue()

    with TestClient(app) as client:
        # Upload PNG logo
        resp_up = client.post(
            "/api/v1/spec-profiles/meta.reels.custom/logo",
            files={"file": ("meta_logo.png", png_bytes, "image/png")},
        )
        assert resp_up.status_code == 200
        assert resp_up.json()["logo_url"] == "/api/v1/spec-profiles/meta.reels.custom/logo"

        # Fetch logo
        resp_get = client.get("/api/v1/spec-profiles/meta.reels.custom/logo")
        assert resp_get.status_code == 200
        assert resp_get.headers["content-type"].startswith("image/png")
        assert resp_get.content == png_bytes

        # Detail & list include logo_url and is_custom
        resp_detail = client.get("/api/v1/spec-profiles/meta.reels.custom")
        assert resp_detail.status_code == 200
        assert resp_detail.json()["logo_url"] == "/api/v1/spec-profiles/meta.reels.custom/logo"
        assert resp_detail.json()["is_custom"] is True

        # Validation: unsupported extension
        resp_bad_ext = client.post(
            "/api/v1/spec-profiles/meta.reels.custom/logo",
            files={"file": ("logo.txt", b"hello", "text/plain")},
        )
        assert resp_bad_ext.status_code == 422

        # Validation: > 2 MB
        resp_too_big = client.post(
            "/api/v1/spec-profiles/meta.reels.custom/logo",
            files={"file": ("big.png", b"x" * (2 * 1024 * 1024 + 10), "image/png")},
        )
        assert resp_too_big.status_code == 422

        # 404 for unknown profile
        resp_missing = client.post(
            "/api/v1/spec-profiles/unknown.profile.id/logo",
            files={"file": ("meta_logo.png", png_bytes, "image/png")},
        )
        assert resp_missing.status_code == 404


def test_spec_profile_pdf_generation_with_safe_zones_and_polish_chars(tmp_path, monkeypatch):
    import io
    import shutil
    from PIL import Image

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    spec_qa_service.create_custom_profile(
        {
            "base_profile_id": "social.vertical.1080p",
            "profile_id": "tiktok.pl.vertical",
            "description": "Specyfikacja TikTok Polska — Żółć gęślą jaźń (9:16, 1080×1920)",
            "publisher_title": "TikTok",
            "publisher_format_name": "In-Feed Pionowy",
            "source_url": "https://ads.tiktok.com/help/article/video-specs",
            "review_by": "2026-12-31",
            "safe_zones": [
                {"name": "title_safe", "top_pct": 14.0, "bottom_pct": 22.0, "left_pct": 6.0, "right_pct": 12.0},
                {"name": "cta_overlay", "x_pct": 0.0, "y_pct": 78.0, "w_pct": 100.0, "h_pct": 22.0},
            ],
        },
        profiles_dir=tmp_path,
    )

    img_buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(15, 23, 42)).save(img_buf, format="PNG")
    spec_qa_service.save_profile_logo("tiktok.pl.vertical", "tt.png", img_buf.getvalue(), profiles_dir=tmp_path)

    with TestClient(app) as client:
        # Custom profile with logo + Polish chars + safe_zones
        resp_pdf = client.get("/api/v1/spec-profiles/tiktok.pl.vertical/pdf")
        assert resp_pdf.status_code == 200
        assert resp_pdf.headers["content-type"].startswith("application/pdf")
        assert 'filename="tiktok.pl.vertical_spec.pdf"' in resp_pdf.headers.get("content-disposition", "")
        assert resp_pdf.content.startswith(b"%PDF-")
        assert len(resp_pdf.content) > 2000

        # Base profile without logo (uses vector monogram)
        resp_base_pdf = client.get("/api/v1/spec-profiles/social.vertical.1080p/pdf")
        assert resp_base_pdf.status_code == 200
        assert resp_base_pdf.content.startswith(b"%PDF-")

        # 404 for non-existent profile (PDF & logo)
        assert client.get("/api/v1/spec-profiles/nonexistent.profile.v1/pdf").status_code == 404
        assert client.get("/api/v1/spec-profiles/nonexistent.profile.v1/logo").status_code == 404


def test_publisher_aliases_matching_case_insensitive(tmp_path, monkeypatch):
    import json
    import shutil

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    spec_qa_service.create_custom_profile(
        {
            "base_profile_id": "social.vertical.1080p",
            "profile_id": "meta.reels.alias_test",
            "description": "Meta Reels Alias Test",
            "publisher_title": "Meta",
            "publisher_aliases": ["Facebook", "Instagram", "IG Reels"],
        },
        profiles_dir=tmp_path,
    )

    pub_meta_file = tmp_path / "publisher_metadata.json"
    assert pub_meta_file.is_file()
    saved_meta = json.loads(pub_meta_file.read_text(encoding="utf-8"))
    assert saved_meta["meta.reels.alias_test"]["publisher_aliases"] == [
        "Facebook",
        "Instagram",
        "IG Reels",
    ]

    for alias in ("instagram", "FACEBOOK", "ig reels"):
        matched_id, _ = spec_qa_service.infer_spec_params(
            "GENERIC_ASSET_emis.mp4",
            1080,
            1920,
            "MP4",
            "h264",
            cradle_meta={"publisher_title": alias},
        )
        assert matched_id == "meta.reels.alias_test"


def test_publisher_aspect_ratio_tie_breaking_and_fail_closed(tmp_path, monkeypatch):
    import shutil

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    spec_qa_service.create_custom_profile(
        {
            "base_profile_id": "social.vertical.1080p",
            "profile_id": "meta.reels.9x16",
            "description": "Meta Reels 9:16",
            "publisher_title": "Meta",
            "publisher_aliases": ["Facebook", "Instagram"],
        },
        profiles_dir=tmp_path,
    )
    spec_qa_service.create_custom_profile(
        {
            "base_profile_id": "social.square.1x1",
            "profile_id": "meta.feed.1x1",
            "description": "Meta Feed 1:1",
            "publisher_title": "Meta",
            "publisher_aliases": ["Facebook", "Instagram"],
        },
        profiles_dir=tmp_path,
    )

    # 9:16 breaks tie to meta.reels.9x16
    pid_9x16, _ = spec_qa_service.infer_spec_params(
        "GENERIC_emis.mp4",
        1080,
        1920,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "Instagram"},
    )
    assert pid_9x16 == "meta.reels.9x16"

    # 1:1 breaks tie to meta.feed.1x1 (via cradle_meta dimensions)
    pid_1x1, dur_1x1 = spec_qa_service.infer_spec_params(
        "GENERIC_emis.mp4",
        None,
        None,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "Meta", "dimensions": "15s_1080x1080"},
    )
    assert pid_1x1 == "meta.feed.1x1"
    assert dur_1x1 == 15.0

    # Without any dimensions, tie remains unresolved -> fail-closed (None)
    pid_ambiguous, _ = spec_qa_service.infer_spec_params(
        "GENERIC_emis.mp4",
        None,
        None,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "Meta"},
    )
    assert pid_ambiguous is None


def test_observed_cradle_publishers_passive_logging(tmp_path, monkeypatch):
    import json
    import shutil

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    # Empty cradle_meta should not be logged
    spec_qa_service.infer_spec_params("ASSET_15s_16x9_emis.mp4", 1920, 1080, "MP4", "h264", cradle_meta={})
    obs_path = tmp_path / "observed_cradle_publishers.json"
    assert not obs_path.exists()

    # Two identical observations + one distinct
    meta_a = {
        "publisher_title": "Instagram",
        "publisher_format_name": "Reels",
        "dimensions": "15s_1080x1920",
    }
    meta_b = {
        "publisher_title": "TikTok",
        "publisher_format_name": "In-Feed",
        "dimensions": "10s_1080x1920",
    }
    spec_qa_service.infer_spec_params("A_emis.mp4", 1080, 1920, "MP4", "h264", cradle_meta=meta_a)
    spec_qa_service.infer_spec_params("A_emis.mp4", 1080, 1920, "MP4", "h264", cradle_meta=meta_a)
    spec_qa_service.infer_spec_params("B_emis.mp4", 1080, 1920, "MP4", "h264", cradle_meta=meta_b)

    assert obs_path.is_file()
    observed = json.loads(obs_path.read_text(encoding="utf-8"))
    assert len(observed) == 2
    key_a = "Instagram||Reels||15s_1080x1920"
    assert observed[key_a]["count"] == 2
    assert observed[key_a]["publisher_title"] == "Instagram"
    assert observed[key_a]["last_seen"]


def test_import_emea_catalog_dry_run(tmp_path, monkeypatch):
    import shutil
    from scripts.import_emea_profiles import DEFAULT_CATALOG_PATH, import_catalog, main

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    results = import_catalog(
        catalog_path=DEFAULT_CATALOG_PATH,
        dry_run=True,
        profiles_dir=tmp_path,
    )
    assert len(results) == 39
    assert all(r["status"] == "valid (dry-run)" for r in results)
    # Dry-run must not write custom YAML files or logos to disk
    assert list(tmp_path.glob("*.yaml")) == []
    assert not (tmp_path / "logos").exists()

    exit_code = main(["--catalog", str(DEFAULT_CATALOG_PATH), "--dry-run", "--profiles-dir", str(tmp_path)])
    assert exit_code == 0


def test_emea_wave2_tv_alias_matching(tmp_path, monkeypatch):
    import shutil
    from scripts.import_emea_profiles import DEFAULT_CATALOG_PATH, import_catalog

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    results = import_catalog(
        catalog_path=DEFAULT_CATALOG_PATH,
        dry_run=False,
        overwrite=True,
        profiles_dir=tmp_path,
    )
    assert len(results) == 39

    pid_tvn, _ = spec_qa_service.infer_spec_params(
        "SPOT_TVN_emis.mxf",
        1920,
        1080,
        "MXF",
        "h264",
        cradle_meta={"publisher_title": "TVN Media"},
    )
    assert pid_tvn == "pl.tvn.hd.1080i25"

    pid_itv, _ = spec_qa_service.infer_spec_params(
        "SPOT_UK_emis.mxf",
        1920,
        1080,
        "MXF",
        "prores",
        cradle_meta={"publisher_title": "ITV"},
    )
    assert pid_itv == "uk.clearcast.hd.1080i25"


def test_emea_wave3_it_pt_alias_matching(tmp_path, monkeypatch):
    import shutil
    from scripts.import_emea_profiles import DEFAULT_CATALOG_PATH, import_catalog

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    results = import_catalog(
        catalog_path=DEFAULT_CATALOG_PATH,
        dry_run=False,
        overwrite=True,
        profiles_dir=tmp_path,
    )
    assert len(results) == 39

    pid_it, _ = spec_qa_service.infer_spec_params(
        "SPOT_IT_emis.mxf",
        1920,
        1080,
        "MXF",
        "h264",
        cradle_meta={"publisher_title": "Mediaset Italia"},
    )
    assert pid_it == "it.publitalia.hd.1080i25"

    pid_pt, _ = spec_qa_service.infer_spec_params(
        "SPOT_PT_emis.mxf",
        1920,
        1080,
        "MXF",
        "prores",
        cradle_meta={"publisher_title": "Media Capital"},
    )
    assert pid_pt == "pt.tvi.hd.1080i25"


def test_emea_dpg_media_alias_matching(tmp_path, monkeypatch):
    import shutil
    from scripts.import_emea_profiles import DEFAULT_CATALOG_PATH, import_catalog

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    results = import_catalog(
        catalog_path=DEFAULT_CATALOG_PATH,
        dry_run=False,
        overwrite=True,
        profiles_dir=tmp_path,
    )
    assert len(results) == 39

    pid_olv, _ = spec_qa_service.infer_spec_params(
        "SPOT_DPG_OLV_emis.mp4",
        1920,
        1080,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "dpgmedia"},
    )
    assert pid_olv == "benelux.dpgmedia.olv.16x9"

    pid_tv, _ = spec_qa_service.infer_spec_params(
        "SPOT_DPG_TV_emis.mxf",
        1920,
        1080,
        "MXF",
        "prores",
        cradle_meta={"publisher_title": "dpgmedia", "publisher_format_name": "TV"},
    )
    assert pid_tv == "be.dpgmedia.tv.1080i25"


def test_emea_x_twitter_aspect_ratio_matching(tmp_path, monkeypatch):
    import shutil
    from scripts.import_emea_profiles import DEFAULT_CATALOG_PATH, import_catalog

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    results = import_catalog(
        catalog_path=DEFAULT_CATALOG_PATH,
        dry_run=False,
        overwrite=True,
        profiles_dir=tmp_path,
    )
    assert len(results) == 39

    # 16:9 Landscape via "X" and "Twitter"
    pid_x_16x9, _ = spec_qa_service.infer_spec_params(
        "AD_X_16x9_emis.mp4",
        1920,
        1080,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "X"},
    )
    assert pid_x_16x9 == "x.video.16x9"

    pid_tw_16x9, _ = spec_qa_service.infer_spec_params(
        "AD_TW_16x9_emis.mp4",
        1280,
        720,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "Twitter"},
    )
    assert pid_tw_16x9 == "x.video.16x9"

    # 1:1 Square via "X" and "Twitter" (including 1200x1200 / 1440x1440)
    pid_x_1x1, _ = spec_qa_service.infer_spec_params(
        "AD_X_1x1_emis.mp4",
        1080,
        1080,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "X"},
    )
    assert pid_x_1x1 == "x.video.1x1"

    pid_tw_1x1, _ = spec_qa_service.infer_spec_params(
        "AD_TW_1x1_emis.mov",
        1200,
        1200,
        "MOV",
        "h264",
        cradle_meta={"publisher_title": "Twitter"},
    )
    assert pid_tw_1x1 == "x.video.1x1"

    # 9:16 Vertical via "X" and "Twitter"
    pid_x_9x16, _ = spec_qa_service.infer_spec_params(
        "AD_X_9x16_emis.mp4",
        1080,
        1920,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "X"},
    )
    assert pid_x_9x16 == "x.vertical.9x16"

    pid_tw_9x16, _ = spec_qa_service.infer_spec_params(
        "AD_TW_9x16_emis.mp4",
        None,
        None,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "Twitter", "dimensions": "15s_1080x1920"},
    )
    assert pid_tw_9x16 == "x.vertical.9x16"


def test_emea_xr_spain_alias_matching(tmp_path, monkeypatch):
    import shutil
    from scripts.import_emea_profiles import DEFAULT_CATALOG_PATH, import_catalog

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    results = import_catalog(
        catalog_path=DEFAULT_CATALOG_PATH,
        dry_run=False,
        overwrite=True,
        profiles_dir=tmp_path,
    )
    assert len(results) == 39

    for alias in ("XR", "XR Spain", "Extreme Reach"):
        pid_tv, _ = spec_qa_service.infer_spec_params(
            "SPOT_XR_ES_emis.mxf",
            1920,
            1080,
            "MXF",
            "h264",
            cradle_meta={"publisher_title": alias},
        )
        assert pid_tv == "es.xr.hd.1080p25"

    pid_olv, _ = spec_qa_service.infer_spec_params(
        "SPOT_XR_ES_OLV_emis.mp4",
        1920,
        1080,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "XR", "publisher_format_name": "OLV"},
    )
    assert pid_olv == "es.xr.olv.16x9"


def test_audio_service_measure_loudness_uses_ebur128_and_handles_no_audio():
    from services import audio_service

    fake_stderr = (
        b"[Parsed_ebur128_0 @ 0x7f8] Summary:\n\n"
        b"  Integrated loudness:\n"
        b"    I:         -23.1 LUFS\n"
        b"    Threshold: -33.5 LUFS\n\n"
        b"  Loudness range:\n"
        b"    LRA:         4.2 LU\n"
        b"    Threshold: -43.5 LUFS\n"
        b"    LRA low:   -26.0 LUFS\n"
        b"    LRA high:  -21.8 LUFS\n\n"
        b"  True peak:\n"
        b"    Peak:       -1.2 dBFS\n"
    )
    mock_proc = MagicMock(returncode=0, stderr=fake_stderr)
    with patch("services.audio_service.subprocess.run", return_value=mock_proc) as mock_run:
        res = audio_service.measure_loudness("dummy.wav")

    assert res["integrated_lufs"] == -23.1
    assert res["true_peak_db"] == -1.2
    assert res["loudness_range_lu"] == 4.2
    called_cmd = mock_run.call_args[0][0]
    assert "ebur128=peak=true" in " ".join(called_cmd)

    no_audio_proc = MagicMock(
        returncode=1,
        stderr=b"Input #0, mov,mp4, from 'silent.mp4':\nStream specifier ':a:0' in filtergraph description [0:a:0]ebur128=peak=true[out] matches no streams.\n",
    )
    with patch("services.audio_service.subprocess.run", return_value=no_audio_proc):
        silent_res = audio_service.measure_loudness("silent.mp4")

    assert silent_res["integrated_lufs"] is None
    assert silent_res["true_peak_db"] is None


def test_emea_x_twitter_608x1080_aspect_tolerance(tmp_path, monkeypatch):
    import shutil
    from scripts.import_emea_profiles import DEFAULT_CATALOG_PATH, import_catalog

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    import_catalog(
        catalog_path=DEFAULT_CATALOG_PATH,
        dry_run=False,
        overwrite=True,
        profiles_dir=tmp_path,
    )

    pid, _ = spec_qa_service.infer_spec_params(
        "SPOT_X_608x1080_emis.mp4",
        608,
        1080,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "x"},
    )
    assert pid == "x.vertical.9x16"


def test_evaluate_emission_file_normalizes_ffprobe_container_list(tmp_path, monkeypatch):
    import shutil
    from engine.schema import Domain, FactSet
    from scripts.import_emea_profiles import DEFAULT_CATALOG_PATH, import_catalog

    src_profiles = Path(spec_qa_service.settings.spec_profiles_dir)
    if (src_profiles / "video").is_dir():
        shutil.copytree(src_profiles / "video", tmp_path / "video")
    monkeypatch.setattr(spec_qa_service.settings, "spec_profiles_dir", tmp_path)
    spec_qa_service.reload_registry(profiles_dir=tmp_path)

    import_catalog(
        catalog_path=DEFAULT_CATALOG_PATH,
        dry_run=False,
        overwrite=True,
        profiles_dir=tmp_path,
    )

    fake_video = tmp_path / "dpg_olv_emis.mp4"
    fake_video.write_bytes(b"fake-mp4")

    fake_facts = FactSet(
        schema_version="1.0",
        domain=Domain.VIDEO,
        file_extension=".mp4",
        file_size_bytes=8,
        facts={
            "container.format": "mov,mp4,m4a,3gp,3g2,mj2",
            "video.codec": "h264",
            "video.resolution": "1920x1080",
            "video.fps": "25/1",
            "video.duration_s": 15.0,
            "audio.codec": "aac",
            "audio.sample_rate": 48000,
            "audio.loudness.integrated": -23.0,
            "audio.true_peak_db": -1.5,
        },
        raw_probe={},
        extraction_errors=[],
    )

    class _FakeExtractor:
        domain = Domain.VIDEO

        def __init__(self, *args, **kwargs):
            pass

        def extract(self, file_path: str):
            return fake_facts

    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _FakeExtractor)

    report = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "benelux.dpgmedia.olv.16x9",
        expected_duration_s=15.0,
        profiles_dir=tmp_path,
    )
    failed_ids = {item["rule_id"] for item in report.get("failed_items", [])}
    passed_ids = {item["rule_id"] for item in report.get("passed_items", [])}
    assert "container.format" not in failed_ids
    assert "container.format" in passed_ids


def test_spec_qa_skip_reason_saved_and_exposed_in_results(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy.orm import sessionmaker
    from main import app
    from models.database import Base, get_db
    from models.models import File, FileFormat, FileType
    from models.schemas.jobs import ComparisonJobCreate

    test_db_engine = create_engine(
        f"sqlite:///{tmp_path / 'skip_reason.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=test_db_engine)
    TestSession = sessionmaker(bind=test_db_engine)

    acc_file = tmp_path / "acc_skip.mp4"
    emi_file = tmp_path / "emi_skip.bin"
    acc_file.write_bytes(b"acc")
    emi_file.write_bytes(b"emi")

    with TestSession() as db:
        acc = File(
            filename="acc_skip.mp4",
            original_name="acc_skip.mp4",
            file_path=str(acc_file),
            file_type=FileType.ACCEPTANCE,
            file_format=FileFormat.MP4,
            file_size=100,
            width=1920,
            height=1080,
        )
        emi = File(
            filename="emi_skip.bin",
            original_name="emi_skip.bin",
            file_path=str(emi_file),
            file_type=FileType.EMISSION,
            file_format=FileFormat.UNKNOWN if hasattr(FileFormat, "UNKNOWN") else FileFormat.MP4,
            file_size=100,
            width=500,
            height=300,
        )
        db.add_all([acc, emi])
        db.commit()
        acc_id, emi_id = acc.id, emi.id

    def _override_get_db():
        with TestSession() as session:
            yield session

    app.dependency_overrides[get_db] = _override_get_db
    monkeypatch.setattr(
        "services.spec_qa_service.infer_spec_params",
        lambda *args, **kwargs: (None, None),
    )

    try:
        from fastapi import BackgroundTasks
        from api.v1.compare import create_comparison_job, get_comparison_results
        import asyncio

        with TestSession() as db:
            job_resp = asyncio.run(
                create_comparison_job(
                    ComparisonJobCreate(
                        job_name="Skip Reason Job",
                        acceptance_file_id=acc_id,
                        emission_file_id=emi_id,
                        processing_config={
                            "cradle_spec_metadata": {"publisher_title": "UnknownPub"}
                        },
                    ),
                    background_tasks=BackgroundTasks(),
                    db=db,
                )
            )
            assert "spec_qa_skip_reason" in (job_resp.processing_config or {})
            assert "UnknownPub" in job_resp.processing_config["spec_qa_skip_reason"]

            from models.models import ComparisonJob, JobStatus
            db_job = db.query(ComparisonJob).filter(ComparisonJob.id == job_resp.id).first()
            db_job.status = JobStatus.COMPLETED
            db.commit()

            results_resp = asyncio.run(get_comparison_results(job_resp.id, db=db))
            assert results_resp["spec_qa_report"] is None
            assert "UnknownPub" in (results_resp.get("spec_qa_skip_reason") or "")
    finally:
        app.dependency_overrides.clear()


def test_compare_audio_loudness_measures_original_files_directly():
    from services import audio_service

    with (
        patch("services.audio_service.extract_audio_from_video") as mock_extract,
        patch(
            "services.audio_service.measure_loudness",
            side_effect=[
                {"integrated_lufs": -23.1, "true_peak_db": -1.2},
                {"integrated_lufs": -23.0, "true_peak_db": -1.1},
            ],
        ) as mock_measure,
    ):
        res = audio_service.compare_loudness("acc.mp4", "emi.mp4")

    mock_extract.assert_not_called()
    assert mock_measure.call_count == 2
    assert mock_measure.call_args_list[0][0][0] == "acc.mp4"
    assert mock_measure.call_args_list[1][0][0] == "emi.mp4"
    assert res["has_loudness_differences"] is False
    assert res["comparison"]["lufs_difference"] == 0.1


def test_evaluate_emission_file_concise_descriptions_and_source_url_for_x_vertical(tmp_path, monkeypatch):
    from engine.schema import Domain, FactSet

    fake_video = tmp_path / "x_vertical_emis.mp4"
    fake_video.write_bytes(b"fake-mp4")

    fake_facts = FactSet(
        schema_version="1.0",
        domain=Domain.VIDEO,
        file_extension=".mp4",
        file_size_bytes=1024,
        facts={
            "container.format": "mov,mp4,m4a,3gp,3g2,mj2",
            "video.codec": "h264",
            "video.resolution": "1080x1920",
            "video.fps": "30/1",
            "video.duration_s": 15.0,
            "audio.codec": "aac",
            "audio.loudness.integrated": -22.0,  # exceeds/fails or differs from -14.0 (±3.0)
            "audio.true_peak_db": -1.5,
        },
        raw_probe={},
        extraction_errors=[],
    )

    class _FakeExtractor:
        domain = Domain.VIDEO

        def __init__(self, *args, **kwargs):
            pass

        def extract(self, file_path: str):
            return fake_facts

    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _FakeExtractor)

    report = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "x.vertical.9x16",
        expected_duration_s=15.0,
    )

    assert report["profile_id"] == "x.vertical.9x16"
    assert (
        report["source_url"]
        == "https://help.x.com/en/business-and-advertising/creative-ad-specifications"
    )
    assert report["source_verified"] is True

    flag_codes = {flag.get("code") for flag in report.get("flags", [])}
    assert "SPEC_HASH_UNVERIFIED" not in flag_codes

    all_items = (
        report.get("passed_items", [])
        + report.get("failed_items", [])
        + report.get("review_items", [])
    )
    assert len(all_items) > 0
    for item in all_items:
        desc = item.get("description", "")
        assert not desc.startswith("Parametr spełnia wymóg specyfikacji profilu")
        assert not desc.startswith(
            "Wartość parametru przekracza limit lub nie spełnia wymogu specyfikacji profilu"
        )

    assert any("zmierzono:" in item.get("description", "") for item in all_items)


def test_container_format_passes_for_base_and_emea_profiles_and_cleans_production_order_prefix(tmp_path, monkeypatch):
    from engine.schema import Domain, FactSet

    fake_video = tmp_path / "spot_16x9.mp4"
    fake_video.write_bytes(b"fake-mp4")

    raw_ffprobe_container = "mov,mp4,m4a,3gp,3g2,mj2"

    def _make_fake_extractor(duration_s: float):
        fake_facts = FactSet(
            schema_version="1.0",
            domain=Domain.VIDEO,
            file_extension=".mp4",
            file_size_bytes=2048,
            facts={
                "container.format": raw_ffprobe_container,
                "video.codec": "h264",
                "video.pix_fmt": "yuv420p",
                "video.resolution": "1920x1080",
                "video.aspect_ratio": "16:9",
                "video.fps": "25/1",
                "video.duration_s": duration_s,
                "audio.present": True,
                "audio.codec": "aac",
                "audio.sample_rate_hz": 48000,
                "audio.channels": 2,
                "audio.loudness.integrated": -14.0,
                "audio.true_peak_db": -1.5,
            },
            raw_probe={},
            extraction_errors=[],
        )

        class _FakeExtractor:
            domain = Domain.VIDEO

            def __init__(self, *args, **kwargs):
                pass

            def extract(self, file_path: str):
                return fake_facts

        return _FakeExtractor

    # 1. Base profile (digital.olv.16x9) expects raw ffprobe string in allowed_containers
    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(49.2))
    base_report = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "digital.olv.16x9",
        expected_duration_s=49.0,
    )
    assert base_report["profile_id"] == "digital.olv.16x9"
    base_passed_ids = {item["rule_id"] for item in base_report.get("passed_items", [])}
    assert "container.format" in base_passed_ids

    # Production Order failure prefix should be stripped from video.duration_s
    base_failed_by_id = {item["rule_id"]: item for item in base_report.get("failed_items", [])}
    assert "video.duration_s" in base_failed_by_id
    dur_desc = base_failed_by_id["video.duration_s"]["description"]
    assert not dur_desc.startswith("Wartość parametru nie spełnia wymogu ze zlecenia produkcyjnego")
    assert "49.2" in dur_desc

    # 2. EMEA profile (benelux.dpgmedia.olv.16x9) expects normalized token ("mp4" / "mov")
    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(49.0))
    emea_report = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "benelux.dpgmedia.olv.16x9",
        expected_duration_s=49.0,
    )
    assert emea_report["profile_id"] == "benelux.dpgmedia.olv.16x9"
    emea_passed_ids = {item["rule_id"] for item in emea_report.get("passed_items", [])}
    assert "container.format" in emea_passed_ids

    # 3. Direct prefix cleaning check for Production Order messages
    assert (
        spec_qa_service._clean_check_item_description(
            "Wartość parametru nie spełnia wymogu ze zlecenia produkcyjnego (measured: 49.2; required: target=49.0, tol_frames=1)."
        )
        == "measured: 49.2; required: target=49.0, tol_frames=1"
    )
    assert (
        spec_qa_service._clean_check_item_description(
            "Parametr spełnia wymóg ze zlecenia produkcyjnego (measured: 49.0; required: target=49.0, tol_frames=1)."
        )
        == "measured: 49.0; required: target=49.0, tol_frames=1"
    )


def test_alphonso_lg_ad_solutions_profile_and_baseline_audio_review(tmp_path, monkeypatch):
    import shutil
    from engine.schema import Domain, FactSet
    from services import spec_qa_service

    # 1. Verify custom.alphonso.digital alias matching for LG Ads / LG Ad Solutions
    for alias in ("Alphonso", "LG Ads", "LG Ad Solutions"):
        pid, _ = spec_qa_service.infer_spec_params(
            "campaign_1920x1080_30s_emis.mp4",
            1920,
            1080,
            "MP4",
            "h264",
            cradle_meta={"publisher_title": alias, "publisher_format_name": "VOD", "dimensions": "30s_16x9"},
        )
        assert pid == "custom.alphonso.digital"

    fake_video = tmp_path / "lg_ads_emis.mp4"
    fake_video.write_bytes(b"fake-mp4")

    def _make_fake_extractor(lufs: float, true_peak: float):
        facts = FactSet(
            schema_version="1.0",
            domain=Domain.VIDEO,
            file_extension=".mp4",
            file_size_bytes=8,
            facts={
                "container.format": "mov,mp4,m4a,3gp,3g2,mj2",
                "video.codec": "h264",
                "video.pix_fmt": "yuv420p",
                "video.resolution": "1920x1080",
                "video.aspect_ratio": "16:9",
                "video.fps": "25/1",
                "video.duration_s": 30.0,
                "audio.present": True,
                "audio.codec": "aac",
                "audio.sample_rate_hz": 48000,
                "audio.channels": 2,
                "audio.loudness.integrated": lufs,
                "audio.true_peak_db": true_peak,
            },
            raw_probe={},
            extraction_errors=[],
        )

        class _FakeExtractor:
            domain = Domain.VIDEO

            def __init__(self, *args, **kwargs):
                pass

            def extract(self, file_path: str):
                return facts

        return _FakeExtractor

    # 2. Alphonso / LG Ad Solutions: LUFS -10.0 -> REVIEW, True Peak -0.5 -> PASS
    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(-10.0, -0.5))
    rep_alphonso = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "custom.alphonso.digital",
        expected_duration_s=30.0,
    )
    assert rep_alphonso["verdict"] == "REVIEW"
    assert rep_alphonso["source_url"] == "https://specs.egplusww.pl/media/specifications/LG_Ad_Carousel_Unit_Ad_Specs_fHAUPAn.pdf"
    assert rep_alphonso["profile_source_type"] == "official_carousel_spec_audio_review"
    assert {i["rule_id"] for i in rep_alphonso["review_items"]} == {"audio.loudness.integrated"}
    assert rep_alphonso["failed_items"] == []

    # 3. Alphonso / LG Ad Solutions: True Peak +0.5 dBTP (clipping) -> FAIL
    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(-10.0, 0.5))
    rep_clip = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "custom.alphonso.digital",
        expected_duration_s=30.0,
    )
    assert rep_clip["verdict"] == "FAIL"
    assert {i["rule_id"] for i in rep_clip["failed_items"]} == {"audio.true_peak_db"}

    # 4. Baseline template (inferred_campaign_baseline, no source_url):
    # LUFS -10.0 & True Peak -0.5 (<= 0.0) -> downgraded to REVIEW with template note
    custom_dir = tmp_path / "custom"
    custom_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(
        Path("/Users/hubert.rycaj/Documents/spec-qa-engine/profiles/custom/custom.good_loop.digital.yaml"),
        custom_dir / "custom.good_loop.digital.yaml",
    )
    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(-10.0, -0.5))
    rep_baseline = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "custom.good_loop.digital",
        expected_duration_s=30.0,
        profiles_dir=tmp_path,
    )
    assert rep_baseline["profile_source_type"] == "inferred_campaign_baseline"
    assert rep_baseline["source_url"] is None
    assert rep_baseline["verdict"] == "REVIEW"
    assert rep_baseline["failed_items"] == []
    rev_by_id = {i["rule_id"]: i for i in rep_baseline["review_items"]}
    assert set(rev_by_id.keys()) == {"audio.loudness.integrated", "audio.true_peak_db"}
    assert "domyślnego szablonu Digital/TV" in rev_by_id["audio.loudness.integrated"]["description"]
    assert "domyślnego szablonu Digital/TV" in rev_by_id["audio.true_peak_db"]["description"]

    # 5. Baseline template with clipping True Peak (+0.5 > 0.0) -> stays FAIL
    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(-10.0, 0.5))
    rep_baseline_clip = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "custom.good_loop.digital",
        expected_duration_s=30.0,
        profiles_dir=tmp_path,
    )
    assert rep_baseline_clip["verdict"] == "FAIL"
    assert {i["rule_id"] for i in rep_baseline_clip["failed_items"]} == {"audio.true_peak_db"}


def test_netflix_official_spec_profile_validation_and_evaluate(tmp_path, monkeypatch):
    from engine.schema import Domain, FactSet
    from services import spec_qa_service

    for alias in ("Netflix", "NETFLIX", "Netflix APEX", "Netflix Ads"):
        pid, _ = spec_qa_service.infer_spec_params(
            "netflix_spot_1920x1080_30s_emis.mp4",
            1920,
            1080,
            "MP4",
            "h264",
            cradle_meta={"publisher_title": alias, "publisher_format_name": "netflix ctv", "dimensions": "30s_16x9"},
        )
        assert pid == "custom.netflix.digital"

    fake_video = tmp_path / "netflix_emis.mp4"
    fake_video.write_bytes(b"fake-mp4")

    def _make_fake_extractor(lufs: float, true_peak: float, bitrate_kbps: int):
        facts = FactSet(
            schema_version="1.0",
            domain=Domain.VIDEO,
            file_extension=".mp4",
            file_size_bytes=8,
            facts={
                "container.format": "mov,mp4,m4a,3gp,3g2,mj2",
                "video.codec": "h264",
                "video.pix_fmt": "yuv420p",
                "video.resolution": "1920x1080",
                "video.aspect_ratio": "16:9",
                "video.fps": "24000/1001",
                "video.bitrate_kbps": bitrate_kbps,
                "video.duration_s": 30.0,
                "audio.present": True,
                "audio.codec": "aac",
                "audio.sample_rate_hz": 48000,
                "audio.channels": 2,
                "audio.loudness.integrated": lufs,
                "audio.true_peak_db": true_peak,
            },
            raw_probe={},
            extraction_errors=[],
        )

        class _FakeExtractor:
            domain = Domain.VIDEO

            def __init__(self, *args, **kwargs):
                pass

            def extract(self, file_path: str):
                return facts

        return _FakeExtractor

    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(-24.0, -2.5, 10000))
    rep_pass = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "custom.netflix.digital",
        expected_duration_s=30.0,
    )
    assert rep_pass["verdict"] == "PASS"
    assert rep_pass["source_url"] == "https://advertising.netflix.com/en-us/creative-specs"
    assert rep_pass["profile_source_type"] == "official_spec"
    assert len(rep_pass["safe_zones"]) == 3

    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(-14.0, -1.0, 4000))
    rep_fail = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "custom.netflix.digital",
        expected_duration_s=30.0,
    )
    assert rep_fail["verdict"] == "FAIL"
    failed_ids = {i["rule_id"] for i in rep_fail["failed_items"]}
    assert {"video.bitrate_kbps", "audio.loudness.integrated", "audio.true_peak_db"} <= failed_ids


def test_digital_social_audio_advisory_vs_strict_netflix(tmp_path, monkeypatch):
    from engine.schema import Domain, FactSet
    from services import spec_qa_service

    fake_video = tmp_path / "yt_spot.mp4"
    fake_video.write_bytes(b"fake-mp4")

    def _make_fake_extractor(lufs: float, true_peak: float):
        facts = FactSet(
            schema_version="1.0",
            domain=Domain.VIDEO,
            file_extension=".mp4",
            file_size_bytes=8,
            facts={
                "container.format": "mov,mp4,m4a,3gp,3g2,mj2",
                "video.codec": "h264",
                "video.pix_fmt": "yuv420p",
                "video.resolution": "1920x1080",
                "video.aspect_ratio": "16:9",
                "video.fps": "25/1",
                "video.bitrate_kbps": 10000,
                "video.duration_s": 30.0,
                "audio.present": True,
                "audio.codec": "aac",
                "audio.sample_rate_hz": 48000,
                "audio.channels": 2,
                "audio.loudness.integrated": lufs,
                "audio.true_peak_db": true_peak,
            },
            raw_probe={},
            extraction_errors=[],
        )

        class _FakeExtractor:
            domain = Domain.VIDEO

            def __init__(self, *args, **kwargs):
                pass

            def extract(self, file_path: str):
                return facts

        return _FakeExtractor

    # 1. YouTube In-Stream with -11.1 LUFS and +0.5 dBTP -> REVIEW (0 FAIL, 2 REVIEW)
    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(-11.1, 0.5))
    rep_yt_rev = spec_qa_service.evaluate_emission_file(
        str(fake_video), "google.youtube.instream.16x9", expected_duration_s=30.0
    )
    assert rep_yt_rev["verdict"] == "REVIEW"
    assert rep_yt_rev["failed_items"] == []
    assert {i["rule_id"] for i in rep_yt_rev["review_items"]} == {
        "audio.loudness.integrated",
        "audio.true_peak_db",
    }

    # 2. YouTube In-Stream with -11.5 LUFS and +1.2 dBTP -> FAIL (severe clipping > +1.0 dBTP blocks)
    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(-11.5, 1.2))
    rep_yt_fail = spec_qa_service.evaluate_emission_file(
        str(fake_video), "google.youtube.instream.16x9", expected_duration_s=30.0
    )
    assert rep_yt_fail["verdict"] == "FAIL"
    assert {i["rule_id"] for i in rep_yt_fail["failed_items"]} == {"audio.true_peak_db"}
    assert {i["rule_id"] for i in rep_yt_fail["review_items"]} == {"audio.loudness.integrated"}

    # 3. Netflix CALM with -14.0 LUFS / -1.0 dBTP -> stays FAIL
    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _make_fake_extractor(-14.0, -1.0))
    rep_nf = spec_qa_service.evaluate_emission_file(
        str(fake_video), "custom.netflix.digital", expected_duration_s=30.0
    )
    assert rep_nf["verdict"] == "FAIL"
    assert {"audio.loudness.integrated", "audio.true_peak_db"} <= {
        i["rule_id"] for i in rep_nf["failed_items"]
    }


def test_youtube_non_skippable_profile_matching_and_acceptance_origin(tmp_path, monkeypatch):
    from engine.schema import Domain, FactSet
    from services import spec_qa_service

    # 1. YOUTUBE + Non-skippable in-stream ads -> google.youtube.non_skippable.16x9
    pid, dur = spec_qa_service.infer_spec_params(
        "CDYOUTUBE-CORSA_LGFRB_CANone_SZ30s_16x9_PROpel-OPEL_FMVideo_FF1704153.mp4_emis.mp4",
        1920,
        1080,
        "MP4",
        "h264",
        cradle_meta={
            "publisher_title": "YOUTUBE",
            "publisher_format_name": "Non-skippable in-stream ads",
            "dimensions": "30s_16x9",
            "asset_type": "Video",
        },
    )
    assert pid == "google.youtube.non_skippable.16x9"
    assert dur == 30.0

    fake_video = tmp_path / "yt_nonskip.mp4"
    fake_video.write_bytes(b"fake-mp4")

    facts = FactSet(
        schema_version="1.0",
        domain=Domain.VIDEO,
        file_extension=".mp4",
        file_size_bytes=8,
        facts={
            "container.format": "mov,mp4,m4a,3gp,3g2,mj2",
            "video.codec": "h264",
            "video.pix_fmt": "yuv420p",
            "video.resolution": "1920x1080",
            "video.aspect_ratio": "16:9",
            "video.fps": "25/1",
            "video.bitrate_kbps": 16479,
            "video.duration_s": 30.0,
            "audio.present": True,
            "audio.codec": "aac",
            "audio.sample_rate_hz": 48000,
            "audio.channels": 2,
            "audio.loudness.integrated": -10.1,
            "audio.true_peak_db": 0.5,
        },
        raw_probe={},
        extraction_errors=[],
    )

    class _FakeExtractor:
        domain = Domain.VIDEO

        def __init__(self, *args, **kwargs):
            pass

        def extract(self, file_path: str):
            return facts

    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _FakeExtractor)

    rep = spec_qa_service.evaluate_emission_file(
        str(fake_video),
        "google.youtube.non_skippable.16x9",
        expected_duration_s=30.0,
        acceptance_lufs=-10.1,
        acceptance_true_peak_db=0.5,
    )
    assert rep["profile_id"] == "google.youtube.non_skippable.16x9"
    assert rep["source_url"] == "https://support.google.com/google-ads/answer/11462260"
    assert [sz["name"] for sz in rep["safe_zones"]] == ["youtube_instream_safe"]
    assert rep["verdict"] == "REVIEW"
    assert rep["failed_items"] == []
    review_by_id = {i["rule_id"]: i for i in rep["review_items"]}
    assert set(review_by_id) == {
        "audio.loudness.integrated",
        "audio.true_peak_db",
        "video.duration_s",
    }
    assert "taki sam poziom występował już w pliku Acceptance" in review_by_id["audio.true_peak_db"]["description"]
    assert "taki sam poziom występował już w pliku Acceptance" in review_by_id["audio.loudness.integrated"]["description"]
    assert "CTV" in review_by_id["video.duration_s"]["description"]









