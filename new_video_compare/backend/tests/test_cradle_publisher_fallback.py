from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from main import app
from models.database import Base, get_db
from models.models import ComparisonJob, File, FileFormat, FileType
from services.publisher_service import clean_publisher_value
from services.spec_qa_service import infer_spec_params


def test_clean_publisher_value_filters_placeholders():
    for raw in ("n/a", "N/A", "-", "--", "none", "null", "   ", "", None):
        assert clean_publisher_value(raw) is None
    assert clean_publisher_value("  Meta   Feed ") == "Meta Feed"


def test_infer_spec_params_filters_na_and_uses_meta_feed_1080x1080():
    # 1. Explicit Meta Feed + 1080x1080 -> meta.feed.1x1
    pid, dur = infer_spec_params(
        "generic_15s_emis.mp4",
        1080,
        1080,
        "MP4",
        "h264",
        cradle_meta={"publisher_title": "Meta Feed", "dimensions": "015s_1x1", "asset_type": "Social Video"},
    )
    assert pid == "meta.feed.1x1"
    assert dur == 15.0

    # 2. Placeholder 'n/a' + SOC_ME_VID 1x1 filename -> filename_hint -> meta.feed.1x1
    meta = {"publisher_title": "n/a", "dimensions": "015s_1x1", "asset_type": "Social Video"}
    pid_hint, _ = infer_spec_params(
        "1607774_SOC_ME_VID_Meta_Feed_015s_1x1_emis.mp4",
        1080,
        1080,
        "MP4",
        "h264",
        cradle_meta=meta,
    )
    assert pid_hint == "meta.feed.1x1"
    assert meta["publisher_title"] == "Meta Feed"
    assert meta["publisher_source"] == "filename_hint"


def test_cradle_metadata_cache_and_auto_pair_replaces_na_for_1611529(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'cache_test.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(bind=engine)

    def _override_get_db():
        db = TestSession()
        try:
            yield db
        finally:
            db.close()

    monkeypatch.setattr("services.comparison_service.process_comparison_job", lambda *a, **kw: None)
    app.dependency_overrides[get_db] = _override_get_db
    try:
        acc_path = tmp_path / "acc_1611529.mp4"
        emi_path = tmp_path / "emi_1611529.mp4"
        acc_path.write_bytes(b"acc")
        emi_path.write_bytes(b"emi")

        with TestSession() as db:
            db.add(
                File(
                    filename="acc_1611529.mp4",
                    original_name="acc_1611529.mp4",
                    file_path=str(acc_path),
                    file_type=FileType.ACCEPTANCE,
                    file_format=FileFormat.MP4,
                    file_size=3,
                    width=1080,
                    height=1080,
                    codec="h264",
                    cradle_id="1611529",
                )
            )
            db.add(
                File(
                    filename="emi_1611529.mp4",
                    original_name="emi_1611529.mp4",
                    file_path=str(emi_path),
                    file_type=FileType.EMISSION,
                    file_format=FileFormat.MP4,
                    file_size=3,
                    width=1080,
                    height=1080,
                    codec="h264",
                    cradle_id="1611529",
                )
            )
            db.commit()

        client = TestClient(app)

        # 1. Cache Pub.Name from My Team Tasks
        resp_cache = client.post(
            "/api/v1/compare/cradle-metadata-cache",
            json={"items": [{"cradle_id": "1611529", "pub_name": "Meta Feed"}]},
        )
        assert resp_cache.status_code == 200
        assert resp_cache.json()["saved"] == 1

        # 2. auto-pair with publisher_title='n/a' -> falls back to 'Meta Feed' and meta.feed.1x1
        resp_pair = client.post(
            "/api/v1/compare/auto-pair/1611529",
            data={
                "cradle_spec_metadata": '{"dimensions":"015s_1x1","publisher_title":"n/a","asset_type":"Social Video"}',
            },
        )
        assert resp_pair.status_code == 200
        body = resp_pair.json()
        assert body["publisher"] == "Meta Feed"
        assert body["processing_config"]["spec_profile_id"] == "meta.feed.1x1"
        assert body["processing_config"]["cradle_spec_metadata"]["publisher_source"] == "my_team_tasks"

        with TestSession() as db:
            job = db.query(ComparisonJob).filter(ComparisonJob.id == body["id"]).first()
            assert job is not None
            assert job.publisher == "Meta Feed"
    finally:
        app.dependency_overrides.clear()


def test_youtube_non_skippable_and_compound_prefix_matching():
    for title, expected_pid in (
        ("YouTube Non-skippable", "google.youtube.non_skippable.16x9"),
        ("YouTube Unskippable", "google.youtube.non_skippable.16x9"),
        ("YouTube Bumper", "google.youtube.instream.16x9"),
        ("YouTube Live", "google.youtube.instream.16x9"),
    ):
        pid, dur = infer_spec_params(
            "1611371_youtube_030s_16x9_emis.mp4",
            1920,
            1080,
            "MP4",
            "h264",
            cradle_meta={"publisher_title": title, "dimensions": "030s_16x9", "asset_type": "Olv"},
        )
        assert pid == expected_pid
        assert dur == 30.0


def test_evaluate_emission_file_filters_placeholder_source_urls(tmp_path, monkeypatch):
    from engine.schema import Domain, FactSet
    from services import spec_qa_service

    fake_video = tmp_path / "yt_emis.mp4"
    fake_video.write_bytes(b"fake-mp4")

    fake_facts = FactSet(
        schema_version="1.0",
        domain=Domain.VIDEO,
        file_extension=".mp4",
        file_size_bytes=8,
        facts={
            "container.format": "mp4",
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

    monkeypatch.setattr("domains.video.extractor.VideoExtractor", _FakeExtractor)

    # 1. Placeholder example.com URL in custom YAML -> filtered to None
    (tmp_path / "digital_olv_placeholder.yaml").write_text(
        """
profile_id: digital.olv.placeholder
domain: video
version: 1.0.0
description: Placeholder test
source:
  url: "https://example.com/specs/video/digital-olv-16x9"
  files: []
review:
  reviewed_by: qa
  reviewed_on: '2026-12-01'
  valid_months: 6
rules:
  container.format:
    allowed: ["mp4"]
    strength: required
    on_missing: fail
variants: []
safe_zones: []
""",
        encoding="utf-8",
    )
    rep_placeholder = spec_qa_service.evaluate_emission_file(
        str(fake_video), "digital.olv.placeholder", expected_duration_s=30.0, profiles_dir=tmp_path
    )
    assert rep_placeholder["source_url"] is None
    assert rep_placeholder["source_verified"] is False

    # 2. Real YouTube URL -> preserved
    rep_real = spec_qa_service.evaluate_emission_file(
        str(fake_video), "google.youtube.instream.16x9", expected_duration_s=30.0
    )
    assert rep_real["source_url"] == "https://support.google.com/youtube/answer/1722171"
    assert rep_real["source_verified"] is True


def test_abc_broadcast_1080i25_profile_matching_and_validation(tmp_path, monkeypatch):
    from engine.schema import Domain, FactSet
    from services import spec_qa_service

    for alias in ("ABC", "abc", "Abc"):
        pid, _ = spec_qa_service.infer_spec_params(
            "L27.00024.050.mxf",
            1920,
            1080,
            "MXF",
            "h264",
            cradle_meta={"publisher_title": alias},
        )
        assert pid == "custom.abc.broadcast.1080i25"

    fake_mxf = tmp_path / "abc_spot.mxf"
    fake_mxf.write_bytes(b"fake-mxf")

    fake_facts = FactSet(
        schema_version="1.0",
        domain=Domain.VIDEO,
        file_extension=".mxf",
        file_size_bytes=8,
        facts={
            "container.format": "mxf",
            "video.codec": "h264",
            "video.resolution": "1920x1080",
            "video.aspect_ratio": "16:9",
            "video.fps": "25/1",
            "video.duration_s": 5.0,
            "audio.present": True,
            "audio.codec": "pcm_s16le",
            "audio.sample_rate_hz": 48000,
            "audio.channels": 2,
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
    rep = spec_qa_service.evaluate_emission_file(
        str(fake_mxf), "custom.abc.broadcast.1080i25", expected_duration_s=5.0
    )
    assert rep["verdict"] == "PASS"
    assert rep["profile_source_type"] == "inferred_campaign_baseline"
    assert rep["source_url"] is None


