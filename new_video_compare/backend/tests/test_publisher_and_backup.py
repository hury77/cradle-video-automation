import json
import os
import sqlite3
import subprocess
import tarfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from api.v1.compare import auto_pair_files_for_comparison, create_comparison_job
from models.models import Base, ComparisonJob, File, FileFormat, FileType, Publisher
from models.schemas import ComparisonJobCreate, ComparisonJobResponse, ComparisonTypeEnum
from scripts.backup_db import (
    check_integrity,
    load_previous_status,
    rotate_old_backups,
    run_backup,
)
from services.publisher_service import ensure_publisher_schema, upsert_publisher_in_db
from services.spec_qa_service import (
    _record_observed_cradle_metadata,
    sync_job_publisher_from_profile,
)


def _set_mtime_days_ago(path: Path, days: int) -> None:
    ts = time.time() - (days * 86400)
    os.utime(path, (ts, ts))


def test_ensure_publisher_schema_migrates_and_backfills_idempotently(tmp_path):
    db_file = tmp_path / "legacy.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    SessionTest = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    # Create a legacy comparison_jobs table WITHOUT publisher/publisher_format and WITHOUT publishers table
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE files (
                    id INTEGER PRIMARY KEY,
                    filename VARCHAR(255) NOT NULL,
                    original_name VARCHAR(255) NOT NULL,
                    file_path VARCHAR(500) NOT NULL UNIQUE,
                    file_type VARCHAR(50) NOT NULL,
                    file_format VARCHAR(50) NOT NULL,
                    file_size INTEGER NOT NULL,
                    is_processed BOOLEAN DEFAULT 0,
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL
                )
                """
            )
        )
        conn.execute(
            text(
                """
                CREATE TABLE comparison_jobs (
                    id INTEGER PRIMARY KEY,
                    job_name VARCHAR(200) NOT NULL,
                    job_description TEXT,
                    acceptance_file_id INTEGER NOT NULL,
                    emission_file_id INTEGER NOT NULL,
                    comparison_type VARCHAR(50) NOT NULL,
                    sensitivity_level VARCHAR(50) NOT NULL,
                    processing_config JSON,
                    spec_qa_report JSON,
                    status VARCHAR(50) NOT NULL,
                    progress FLOAT DEFAULT 0.0,
                    error_message TEXT,
                    started_at DATETIME,
                    completed_at DATETIME,
                    processing_duration FLOAT,
                    cradle_id VARCHAR(100),
                    client_name VARCHAR(200),
                    external_job_id VARCHAR(100),
                    created_by VARCHAR(100),
                    created_at DATETIME DEFAULT CURRENT_TIMESTAMP NOT NULL,
                    updated_at DATETIME
                )
                """
            )
        )
        conn.execute(
            text(
                """
                INSERT INTO comparison_jobs
                (id, job_name, acceptance_file_id, emission_file_id, comparison_type, sensitivity_level, processing_config, spec_qa_report, status)
                VALUES
                (1, 'Cradle Meta Job', 1, 2, 'FULL', 'MEDIUM', :cfg1, NULL, 'COMPLETED'),
                (2, 'Spec Profile Job', 1, 2, 'FULL', 'MEDIUM', :cfg2, :rep2, 'COMPLETED'),
                (3, 'Legacy Empty Job', 1, 2, 'FULL', 'MEDIUM', '{}', NULL, 'COMPLETED')
                """
            ),
            {
                "cfg1": json.dumps(
                    {
                        "cradle_spec_metadata": {
                            "publisher_title": "Meta",
                            "publisher_format_name": "Reels",
                        }
                    }
                ),
                "cfg2": json.dumps({"spec_profile_id": "custom.youtube.shorts"}),
                "rep2": json.dumps({"profile_id": "custom.youtube.shorts", "verdict": "PASS"}),
            },
        )

    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "publisher_metadata.json").write_text(
        json.dumps(
            {
                "custom.youtube.shorts": {
                    "publisher_title": "YouTube",
                    "publisher_format_name": "Shorts",
                }
            }
        ),
        encoding="utf-8",
    )
    (profiles_dir / "observed_cradle_publishers.json").write_text(
        json.dumps(
            {
                "CradleOnlyNetwork||bvod||20_1920x1080": {
                    "publisher_title": "CradleOnlyNetwork",
                    "publisher_format_name": "bvod",
                    "dimensions": "20_1920x1080",
                    "count": 3,
                    "last_seen": "2026-12-11T12:30:37+00:00",
                },
                "n/a||||006s_16x9": {
                    "publisher_title": "n/a",
                    "publisher_format_name": "",
                    "dimensions": "006s_16x9",
                    "count": 1,
                },
            }
        ),
        encoding="utf-8",
    )

    stats1 = ensure_publisher_schema(
        db_engine=engine,
        db_session_factory=SessionTest,
        profiles_dir=profiles_dir,
    )
    assert stats1["columns_added"] == 2
    assert stats1["jobs_backfilled"] == 2

    # Run a second time to verify strict idempotency
    stats2 = ensure_publisher_schema(
        db_engine=engine,
        db_session_factory=SessionTest,
        profiles_dir=profiles_dir,
    )
    assert stats2["columns_added"] == 0
    assert stats2["jobs_backfilled"] == 0

    insp = inspect(engine)
    cj_cols = {c["name"] for c in insp.get_columns("comparison_jobs")}
    assert "publisher" in cj_cols
    assert "publisher_format" in cj_cols
    assert insp.has_table("publishers")

    with SessionTest() as db:
        j1 = db.query(ComparisonJob).filter(ComparisonJob.id == 1).one()
        j2 = db.query(ComparisonJob).filter(ComparisonJob.id == 2).one()
        j3 = db.query(ComparisonJob).filter(ComparisonJob.id == 3).one()
        assert j1.publisher == "Meta"
        assert j1.publisher_format == "Reels"
        assert j2.publisher == "YouTube"
        assert j2.publisher_format == "Shorts"
        assert j3.publisher is None
        assert j3.publisher_format is None

        meta_pub = db.query(Publisher).filter(Publisher.normalized_name == "meta").one()
        yt_pub = db.query(Publisher).filter(Publisher.normalized_name == "youtube").one()
        obs_pub = db.query(Publisher).filter(Publisher.normalized_name == "cradleonlynetwork").one()
        na_pub = db.query(Publisher).filter(Publisher.normalized_name == "n/a").first()

        assert meta_pub.jobs_count == 1
        assert yt_pub.jobs_count == 1
        assert obs_pub.jobs_count == 0
        assert obs_pub.source == "cradle"
        assert na_pub is None


@pytest.mark.asyncio
async def test_job_creation_spec_qa_sync_and_publishers_upsert(tmp_path):
    db_file = tmp_path / "jobs_pub.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionTest = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir()
    (profiles_dir / "publisher_metadata.json").write_text(
        json.dumps(
            {
                "tvn.hd.custom": {
                    "publisher_title": "TVN",
                    "publisher_format_name": "HD 1080i25",
                }
            }
        ),
        encoding="utf-8",
    )

    acc_disk = tmp_path / "acc.mp4"
    em_disk = tmp_path / "em.mp4"
    acc_disk.write_bytes(b"ACC")
    em_disk.write_bytes(b"EMI")

    with SessionTest() as db:
        f_acc = File(
            filename="acc.mp4",
            original_name="acc.mp4",
            file_path=str(acc_disk),
            file_type=FileType.ACCEPTANCE,
            file_format=FileFormat.MP4,
            file_size=1000,
            cradle_id="CRD-100",
        )
        f_em = File(
            filename="em.mp4",
            original_name="em.mp4",
            file_path=str(tmp_path / "em.mp4"),
            file_type=FileType.EMISSION,
            file_format=FileFormat.MP4,
            file_size=1000,
            cradle_id="CRD-100",
        )
        db.add_all([f_acc, f_em])
        db.commit()
        db.refresh(f_acc)
        db.refresh(f_em)

        bg = MagicMock(spec=BackgroundTasks)

        # 1. Create via auto_pair with cradle_spec_metadata (lowercase 'meta')
        job1 = await auto_pair_files_for_comparison(
            cradle_id="CRD-100",
            background_tasks=bg,
            db=db,
            job_name="Cradle Pair 1",
            comparison_type=ComparisonTypeEnum.FULL,
            spec_profile_id="none",
            expected_duration_s=None,
            cradle_spec_metadata=json.dumps(
                {"publisher_title": "meta", "publisher_format_name": "REELS"}
            ),
            publisher=None,
            publisher_format=None,
        )
        assert job1.publisher == "meta"
        assert job1.publisher_format == "REELS"

        # 2. Create via ComparisonJobCreate with capitalized 'Meta' -> deduplicates & upgrades display name
        job2_payload = ComparisonJobCreate(
            job_name="Manual Meta Job",
            acceptance_file_id=f_acc.id,
            emission_file_id=f_em.id,
            comparison_type=ComparisonTypeEnum.FULL,
            publisher="Meta",
            publisher_format="Feed 4:5",
            spec_profile_id="none",
        )
        job2 = await create_comparison_job(job2_payload, bg, db)
        assert job2.publisher == "Meta"
        assert job2.publisher_format == "Feed 4:5"

        resp2 = ComparisonJobResponse.model_validate(job2)
        assert resp2.publisher == "Meta"
        assert resp2.publisher_format == "Feed 4:5"

        meta_row = db.query(Publisher).filter(Publisher.normalized_name == "meta").one()
        assert meta_row.name == "Meta"
        assert meta_row.jobs_count == 2

        # 3. Job initially without publisher -> populated when Spec QA matches a profile
        job3 = ComparisonJob(
            job_name="Unassigned Spec Job",
            acceptance_file_id=f_acc.id,
            emission_file_id=f_em.id,
        )
        db.add(job3)
        db.commit()
        db.refresh(job3)
        assert job3.publisher is None

        synced_pub = sync_job_publisher_from_profile(
            job3,
            "tvn.hd.custom",
            db=db,
            profiles_dir=profiles_dir,
            commit=True,
        )
        assert synced_pub == "TVN"
        assert job3.publisher == "TVN"
        assert job3.publisher_format == "HD 1080i25"

        tvn_row = db.query(Publisher).filter(Publisher.normalized_name == "tvn").one()
        assert tvn_row.jobs_count == 1
        assert tvn_row.default_profile_id == "tvn.hd.custom"

    # 4. Passive observed_cradle_publishers.json observer also writes to SQLite
    _record_observed_cradle_metadata(
        {"publisher_title": "Atresmedia", "publisher_format_name": "HD", "dimensions": "1920x1080"},
        profiles_dir=profiles_dir,
        db_session_factory=SessionTest,
    )
    assert (profiles_dir / "observed_cradle_publishers.json").is_file()
    with SessionTest() as db:
        atres = db.query(Publisher).filter(Publisher.normalized_name == "atresmedia").one()
        assert atres.name == "Atresmedia"
        assert atres.source == "cradle"


def test_backup_profiles_archive_deduplication_and_safe_rotation(tmp_path):
    src_db = tmp_path / "live.db"
    conn = sqlite3.connect(str(src_db))
    conn.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT)")
    conn.execute("INSERT INTO items (name) VALUES ('alpha')")
    conn.commit()
    conn.close()

    profiles_dir = tmp_path / "profiles"
    (profiles_dir / "custom").mkdir(parents=True)
    (profiles_dir / "logos").mkdir(parents=True)
    (profiles_dir / "meta.reels.9x16.yaml").write_text("id: meta.reels.9x16\n", encoding="utf-8")
    (profiles_dir / "custom" / "my.custom.yaml").write_text("id: my.custom\n", encoding="utf-8")
    (profiles_dir / "publisher_metadata.json").write_text('{"meta.reels.9x16": {"publisher_title": "Meta"}}', encoding="utf-8")
    (profiles_dir / "observed_cradle_publishers.json").write_text("{}", encoding="utf-8")
    (profiles_dir / "logos" / "meta.png").write_bytes(b"PNGDATA")

    backups_dir = tmp_path / "backups"
    log_dir = tmp_path / "logs"

    def _cleanup_uchg():
        if backups_dir.exists():
            for p in backups_dir.iterdir():
                subprocess.run(["chflags", "nouchg", str(p)], check=False)

    try:
        # 1. Initial backup creates both db_backup_*.db and profiles_backup_*.tar.gz
        ok1 = run_backup(
            prefix="db_backup_",
            db_path=src_db,
            backups_dir=backups_dir,
            log_dir=log_dir,
            profiles_dir=profiles_dir,
            include_profiles=True,
            enable_rotation=False,
        )
        assert ok1 is True

        db_snaps = sorted(backups_dir.glob("db_backup_*.db"))
        prof_snaps = sorted(backups_dir.glob("profiles_backup_*.tar.gz"))
        assert len(db_snaps) == 1
        assert len(prof_snaps) == 1
        assert check_integrity(db_snaps[0]) is True

        with tarfile.open(prof_snaps[0], mode="r:gz") as tf:
            names = set(tf.getnames())
            assert "profiles/meta.reels.9x16.yaml" in names
            assert "profiles/custom/my.custom.yaml" in names
            assert "profiles/publisher_metadata.json" in names
            assert "profiles/observed_cradle_publishers.json" in names
            assert "profiles/logos/meta.png" in names

        # 2. Immediate second run without changes deduplicates both DB and profiles tar.gz
        time.sleep(1.1)
        ok2 = run_backup(
            prefix="db_backup_",
            db_path=src_db,
            backups_dir=backups_dir,
            log_dir=log_dir,
            profiles_dir=profiles_dir,
            include_profiles=True,
            enable_rotation=False,
        )
        assert ok2 is True
        assert len(list(backups_dir.glob("db_backup_*.db"))) == 1
        assert len(list(backups_dir.glob("profiles_backup_*.tar.gz"))) == 1
        assert load_previous_status("db_backup_", log_dir=log_dir)["result"] == "skipped_duplicate"
        assert load_previous_status("profiles_backup_", log_dir=log_dir)["result"] == "skipped_duplicate"

        # 3. Safe rotation test: >30 days old, uchg flags, min 5 kept per prefix, manual_backup_* untouched
        _cleanup_uchg()
        for existing in list(backups_dir.iterdir()):
            existing.unlink()

        # 7 old db_backup_ (>30d) -> oldest 2 must be deleted, newest 5 kept
        for i in range(7):
            p = backups_dir / f"db_backup_2026-09-0{i+1}_120000.db"
            p.write_bytes(b"DB" * 50)
            _set_mtime_days_ago(p, 60 - i)
            subprocess.run(["chflags", "uchg", str(p)], check=True)

        # 4 old git_pre_op_backup_ (>30d, <5 total) -> ALL 4 must be kept!
        for i in range(4):
            p = backups_dir / f"git_pre_op_backup_2026-09-0{i+1}_120000.db"
            p.write_bytes(b"GIT" * 50)
            _set_mtime_days_ago(p, 70 - i)
            subprocess.run(["chflags", "uchg", str(p)], check=True)

        # 6 old profiles_backup_ (>30d) -> oldest 1 deleted, newest 5 kept
        for i in range(6):
            p = backups_dir / f"profiles_backup_2026-09-0{i+1}_120000.tar.gz"
            p.write_bytes(b"TAR" * 50)
            _set_mtime_days_ago(p, 55 - i)
            subprocess.run(["chflags", "uchg", str(p)], check=True)

        # 1 ancient manual_backup_* -> MUST NEVER be deleted
        manual_p = backups_dir / "manual_backup_pre_cleanup_20250101.db"
        manual_p.write_bytes(b"MANUAL")
        _set_mtime_days_ago(manual_p, 400)
        subprocess.run(["chflags", "uchg", str(manual_p)], check=True)

        rot = rotate_old_backups(backups_dir=backups_dir, retention_days=30, min_keep=5)
        assert rot["deleted_count"] == 3  # 2 db_backup_ + 0 git_pre_op_backup_ + 1 profiles_backup_
        assert len(list(backups_dir.glob("db_backup_*.db"))) == 5
        assert len(list(backups_dir.glob("git_pre_op_backup_*.db"))) == 4
        assert len(list(backups_dir.glob("profiles_backup_*.tar.gz"))) == 5
        assert manual_p.exists()
    finally:
        _cleanup_uchg()
