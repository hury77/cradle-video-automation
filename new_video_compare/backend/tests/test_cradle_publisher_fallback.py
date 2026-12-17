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
