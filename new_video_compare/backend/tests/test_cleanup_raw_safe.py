import json
import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from services.retention_service import is_job_protected, run_retention


def _create_test_db(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(
        """
        CREATE TABLE files (
            id INTEGER PRIMARY KEY,
            filename TEXT NOT NULL,
            file_path TEXT NOT NULL
        );
        CREATE TABLE comparison_jobs (
            id INTEGER PRIMARY KEY,
            status TEXT NOT NULL,
            created_at TEXT,
            completed_at TEXT,
            acceptance_file_id INTEGER,
            emission_file_id INTEGER,
            spec_qa_report TEXT
        );
        CREATE TABLE qa_decisions (
            id INTEGER PRIMARY KEY,
            job_id INTEGER,
            verdict TEXT NOT NULL
        );
        """
    )
    return conn


def _set_old_mtime(path: Path, days_ago: int = 45) -> None:
    ts = (datetime.now(timezone.utc) - timedelta(days=days_ago)).timestamp()
    os.utime(path, (ts, ts))


class TestRetentionPolicy(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.uploads = self.root / "uploads"
        self.uploads_dev = self.root / "uploads_dev"
        (self.uploads / "proxies").mkdir(parents=True)
        (self.uploads / "temp" / "job_1" / "diff_frames").mkdir(parents=True)
        (self.uploads / "temp" / "job_1" / "acceptance_frames").mkdir(parents=True)
        self.uploads_dev.mkdir(parents=True)
        self.db_path = self.root / "test.db"
        self.conn = _create_test_db(self.db_path)
        self.now = datetime.now(timezone.utc)
        self.cutoff = self.now - timedelta(days=30)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_is_job_protected_rules(self):
        old_ts = (self.now - timedelta(days=40)).isoformat()
        recent_ts = (self.now - timedelta(days=10)).isoformat()

        # Recent <= 30 days
        self.assertTrue(
            is_job_protected({"status": "COMPLETED", "created_at": recent_ts}, self.cutoff)[0]
        )
        # Active job
        self.assertTrue(
            is_job_protected({"status": "PROCESSING", "created_at": old_ts}, self.cutoff)[0]
        )
        # Older FAILED
        self.assertTrue(
            is_job_protected({"status": "FAILED", "created_at": old_ts}, self.cutoff)[0]
        )
        # Older QA REJECT / REVIEW
        self.assertTrue(
            is_job_protected(
                {"status": "COMPLETED", "created_at": old_ts, "qa_verdict": "REJECT"},
                self.cutoff,
            )[0]
        )
        self.assertTrue(
            is_job_protected(
                {"status": "COMPLETED", "created_at": old_ts, "qa_verdict": "REVIEW"},
                self.cutoff,
            )[0]
        )
        # Older Spec QA FAIL / ERROR
        self.assertTrue(
            is_job_protected(
                {
                    "status": "COMPLETED",
                    "created_at": old_ts,
                    "spec_qa_report": json.dumps({"verdict": "FAIL"}),
                },
                self.cutoff,
            )[0]
        )
        self.assertTrue(
            is_job_protected(
                {
                    "status": "COMPLETED",
                    "created_at": old_ts,
                    "spec_qa_report": json.dumps({"verdict": "ERROR"}),
                },
                self.cutoff,
            )[0]
        )
        # Older clean APPROVE + PASS -> not protected
        self.assertFalse(
            is_job_protected(
                {
                    "status": "COMPLETED",
                    "created_at": old_ts,
                    "completed_at": old_ts,
                    "qa_verdict": "APPROVE",
                    "spec_qa_report": json.dumps({"verdict": "PASS"}),
                },
                self.cutoff,
            )[0]
        )

    def test_retention_protects_and_deletes_with_hardlinks(self):
        old_dt = (self.now - timedelta(days=45)).isoformat()
        recent_dt = (self.now - timedelta(days=5)).isoformat()

        # 1. Old clean APPROVE job (should be deleted from both uploads & uploads_dev + proxy)
        clean_acc = self.uploads / "clean_acc.mp4"
        clean_acc.write_bytes(b"A" * 1024)
        _set_old_mtime(clean_acc, 45)
        clean_acc_dev = self.uploads_dev / "clean_acc.mp4"
        os.link(clean_acc, clean_acc_dev)
        clean_proxy = self.uploads / "proxies" / "clean_acc_proxy.mp4"
        clean_proxy.write_bytes(b"P" * 512)
        _set_old_mtime(clean_proxy, 45)

        # 2. Recent <= 30d job (must be kept)
        recent_acc = self.uploads / "recent_acc.mp4"
        recent_acc.write_bytes(b"R" * 1024)
        _set_old_mtime(recent_acc, 5)

        # 3. Old FAILED job (must be kept)
        failed_acc = self.uploads / "failed_acc.mp4"
        failed_acc.write_bytes(b"F" * 1024)
        _set_old_mtime(failed_acc, 45)

        # 4. Old QA REJECT job (must be kept)
        reject_acc = self.uploads / "reject_acc.mp4"
        reject_acc.write_bytes(b"J" * 1024)
        _set_old_mtime(reject_acc, 45)

        # 5. Old Spec QA FAIL job (must be kept)
        spec_fail_acc = self.uploads / "spec_fail_acc.mp4"
        spec_fail_acc.write_bytes(b"S" * 1024)
        _set_old_mtime(spec_fail_acc, 45)

        # 6. Old orphan test file in uploads_dev (must be deleted)
        orphan_dev = self.uploads_dev / "orphan_test.mp4"
        orphan_dev.write_bytes(b"O" * 2048)
        _set_old_mtime(orphan_dev, 45)

        # 7. Old diff_frames PNG & non-image temp file
        diff_png = self.uploads / "temp" / "job_1" / "diff_frames" / "diff_001.png"
        diff_png.write_bytes(b"PNG" * 100)
        _set_old_mtime(diff_png, 45)

        temp_wav = self.uploads / "temp" / "job_1" / "acceptance_frames" / "audio.wav"
        temp_wav.write_bytes(b"WAV" * 100)
        _set_old_mtime(temp_wav, 45)

        # Populate DB
        self.conn.executemany(
            "INSERT INTO files (id, filename, file_path) VALUES (?, ?, ?)",
            [
                (1, "clean_acc.mp4", "uploads/clean_acc.mp4"),
                (2, "recent_acc.mp4", "uploads/recent_acc.mp4"),
                (3, "failed_acc.mp4", "uploads/failed_acc.mp4"),
                (4, "reject_acc.mp4", "uploads/reject_acc.mp4"),
                (5, "spec_fail_acc.mp4", "uploads/spec_fail_acc.mp4"),
            ],
        )
        self.conn.executemany(
            "INSERT INTO comparison_jobs (id, status, created_at, completed_at, acceptance_file_id, emission_file_id, spec_qa_report) VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (1, "COMPLETED", old_dt, old_dt, 1, 1, None),
                (2, "COMPLETED", recent_dt, recent_dt, 2, 2, None),
                (3, "FAILED", old_dt, old_dt, 3, 3, None),
                (4, "COMPLETED", old_dt, old_dt, 4, 4, None),
                (5, "COMPLETED", old_dt, old_dt, 5, 5, json.dumps({"verdict": "FAIL"})),
            ],
        )
        self.conn.executemany(
            "INSERT INTO qa_decisions (id, job_id, verdict) VALUES (?, ?, ?)",
            [
                (1, 1, "APPROVE"),
                (2, 4, "REJECT"),
            ],
        )
        self.conn.commit()

        # Dry-run first
        dry_res = run_retention(
            execute=False,
            uploads_dir=self.uploads,
            uploads_dev_dir=self.uploads_dev,
            db_conn=self.conn,
            report_dir=self.root / "reports",
            now=self.now,
        )
        self.assertEqual(dry_res.candidates_count, 5)  # clean_acc (x2), clean_proxy, orphan_dev, temp_wav
        self.assertTrue(clean_acc.exists())

        # Execute
        exec_res = run_retention(
            execute=True,
            uploads_dir=self.uploads,
            uploads_dev_dir=self.uploads_dev,
            db_conn=self.conn,
            now=self.now,
        )
        self.assertEqual(exec_res.deleted_count, 5)
        self.assertEqual(exec_res.skipped_count, 0)
        # Physical freed: 1024 (hardlinked clean_acc) + 512 (proxy) + 2048 (orphan) + 300 (temp_wav) = 3884
        self.assertEqual(exec_res.freed_physical_bytes, 1024 + 512 + 2048 + 300)

        # Verify deletions
        self.assertFalse(clean_acc.exists())
        self.assertFalse(clean_acc_dev.exists())
        self.assertFalse(clean_proxy.exists())
        self.assertFalse(orphan_dev.exists())
        self.assertFalse(temp_wav.exists())

        # Verify protections
        self.assertTrue(recent_acc.exists())
        self.assertTrue(failed_acc.exists())
        self.assertTrue(reject_acc.exists())
        self.assertTrue(spec_fail_acc.exists())
        self.assertTrue(diff_png.exists())


if __name__ == "__main__":
    unittest.main()
