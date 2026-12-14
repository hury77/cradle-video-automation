"""Unified 30-day file retention service for uploads and uploads_dev."""

from __future__ import annotations

import csv
import json
import logging
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPLOADS_DIR = BACKEND_ROOT / "uploads"
DEFAULT_UPLOADS_DEV_DIR = BACKEND_ROOT / "uploads_dev"
DEFAULT_DB_PATH = Path(os.path.expanduser("~/.cradle_data/new_video_compare.db"))

RETENTION_DAYS = 30
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg"}
MEDIA_EXTENSIONS = {
    ".mp4",
    ".mov",
    ".mxf",
    ".avi",
    ".mkv",
    ".prores",
    ".gif",
    ".webm",
    ".wav",
    ".mp3",
    ".aac",
    ".flac",
    ".zip",
}


@dataclass
class RetentionCandidate:
    path: Path
    root_label: str  # "uploads" | "uploads_dev"
    category: str    # "raw" | "proxy" | "temp_non_image"
    size: int
    mtime_ns: int
    inode: Tuple[int, int]


@dataclass
class RetentionResult:
    execute: bool
    retention_days: int
    candidates_count: int
    candidates_logical_bytes: int
    deleted_count: int
    deleted_logical_bytes: int
    freed_physical_bytes: int
    skipped_count: int
    protected_jobs_count: int
    report_path: Optional[Path] = None
    breakdown: Dict[str, Dict[str, int]] = field(default_factory=dict)

    @property
    def freed_physical_gb(self) -> float:
        return self.freed_physical_bytes / (1024 ** 3)

    @property
    def deleted_logical_gb(self) -> float:
        return self.deleted_logical_bytes / (1024 ** 3)


def parse_dt(value: Optional[str]) -> Optional[datetime]:
    """Parse ISO or SQLite timestamp string into UTC-aware datetime."""
    if not value:
        return None
    try:
        cleaned = str(value).strip().replace("Z", "+00:00")
        if "." in cleaned and "+" not in cleaned and "-" not in cleaned[10:]:
            dt = datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S.%f")
        elif "." not in cleaned and "+" not in cleaned and "T" not in cleaned:
            dt = datetime.strptime(cleaned, "%Y-%m-%d %H:%M:%S")
        else:
            dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def is_job_protected(job_row: dict, cutoff_dt: datetime) -> Tuple[bool, str]:
    """
    Determine whether a job's media files must be protected from deletion.

    Protected when:
    - status is PENDING or PROCESSING
    - created_at or completed_at is within retention_days (<= 30 days)
    - status is FAILED (technical error)
    - qa_decisions.verdict is REJECT or REVIEW
    - spec_qa_report.verdict is FAIL or ERROR
    """
    status = str(job_row.get("status") or "").upper()
    if status in ("PENDING", "PROCESSING"):
        return True, "ACTIVE_JOB"

    created_dt = parse_dt(job_row.get("created_at"))
    completed_dt = parse_dt(job_row.get("completed_at"))
    if (created_dt and created_dt >= cutoff_dt) or (completed_dt and completed_dt >= cutoff_dt):
        return True, "RECENT_30D"

    if status == "FAILED":
        return True, "FAILED_JOB"

    verdict = str(job_row.get("qa_verdict") or "").upper()
    if verdict in ("REJECT", "REVIEW"):
        return True, f"QA_{verdict}"

    spec_raw = job_row.get("spec_qa_report")
    if spec_raw:
        try:
            spec_data = json.loads(spec_raw) if isinstance(spec_raw, str) else spec_raw
            if isinstance(spec_data, dict):
                spec_verdict = str(spec_data.get("verdict") or "").upper()
                if spec_verdict in ("FAIL", "ERROR"):
                    return True, f"SPEC_QA_{spec_verdict}"
        except Exception:
            pass

    return False, "EXPIRED_CLEAN"


def _get_ro_connection(db_path: Path) -> sqlite3.Connection:
    uri = f"file:{db_path.resolve()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def collect_protected_file_names(
    conn: sqlite3.Connection,
    cutoff_dt: datetime,
) -> Tuple[Set[str], Set[str], int]:
    """Return (protected_raw_filenames, protected_proxy_filenames, protected_jobs_count)."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT j.id, j.status, j.created_at, j.completed_at,
               j.acceptance_file_id, j.emission_file_id, j.spec_qa_report,
               q.verdict AS qa_verdict
        FROM comparison_jobs j
        LEFT JOIN qa_decisions q ON j.id = q.job_id
        """
    )
    jobs = cur.fetchall()

    protected_file_ids: Set[int] = set()
    protected_jobs_count = 0

    for row in jobs:
        job_dict = dict(row)
        protected, _ = is_job_protected(job_dict, cutoff_dt)
        if protected:
            protected_jobs_count += 1
            if job_dict.get("acceptance_file_id") is not None:
                protected_file_ids.add(int(job_dict["acceptance_file_id"]))
            if job_dict.get("emission_file_id") is not None:
                protected_file_ids.add(int(job_dict["emission_file_id"]))

    protected_raw_names: Set[str] = set()
    protected_proxy_names: Set[str] = set()

    if protected_file_ids:
        cur.execute("SELECT id, filename, file_path FROM files")
        for frow in cur.fetchall():
            if int(frow["id"]) in protected_file_ids:
                fpath = frow["file_path"] or ""
                fname = Path(fpath).name if fpath else (frow["filename"] or "")
                if fname:
                    protected_raw_names.add(fname)
                    protected_proxy_names.add(f"{Path(fname).stem}_proxy.mp4")

    return protected_raw_names, protected_proxy_names, protected_jobs_count


def _is_confined_regular_file(path: Path, allowed_root: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    try:
        resolved = path.resolve(strict=True)
        resolved.relative_to(allowed_root.resolve(strict=True))
        return True
    except Exception:
        return False


def _scan_directory_tree(
    root_dir: Path,
    root_label: str,
    protected_raw_names: Set[str],
    protected_proxy_names: Set[str],
    cutoff_ts: float,
    candidates: List[RetentionCandidate],
    kept_inodes: Set[Tuple[int, int]],
) -> None:
    if not root_dir.exists() or not root_dir.is_dir():
        return

    resolved_root = root_dir.resolve(strict=True)

    # 1. Top-level raw media files in uploads/ or uploads_dev/
    for item in root_dir.iterdir():
        if not _is_confined_regular_file(item, resolved_root):
            continue
        if item.suffix.lower() not in MEDIA_EXTENSIONS:
            continue
        st = item.stat()
        inode = (st.st_dev, st.st_ino)
        if st.st_mtime >= cutoff_ts or item.name in protected_raw_names:
            kept_inodes.add(inode)
            continue
        candidates.append(
            RetentionCandidate(
                path=item.resolve(strict=True),
                root_label=root_label,
                category="raw",
                size=st.st_size,
                mtime_ns=st.st_mtime_ns,
                inode=inode,
            )
        )

    # 2. Proxies directory (uploads/proxies/ or uploads_dev/proxies/)
    proxies_dir = root_dir / "proxies"
    if proxies_dir.exists() and proxies_dir.is_dir() and not proxies_dir.is_symlink():
        for item in proxies_dir.iterdir():
            if not _is_confined_regular_file(item, resolved_root):
                continue
            if item.suffix.lower() not in MEDIA_EXTENSIONS:
                continue
            st = item.stat()
            inode = (st.st_dev, st.st_ino)
            if st.st_mtime >= cutoff_ts or item.name in protected_proxy_names:
                kept_inodes.add(inode)
                continue
            candidates.append(
                RetentionCandidate(
                    path=item.resolve(strict=True),
                    root_label=root_label,
                    category="proxy",
                    size=st.st_size,
                    mtime_ns=st.st_mtime_ns,
                    inode=inode,
                )
            )

    # 3. Temp directory (temp/job_*/...) — 100% protection for diff_frames/ and all images
    temp_dir = root_dir / "temp"
    if temp_dir.exists() and temp_dir.is_dir() and not temp_dir.is_symlink():
        for dirpath, _, filenames in os.walk(temp_dir):
            current_dir = Path(dirpath)
            if current_dir.is_symlink():
                continue
            rel_parts = current_dir.relative_to(temp_dir).parts
            in_diff_frames = "diff_frames" in rel_parts
            for fname in filenames:
                fpath = current_dir / fname
                if not _is_confined_regular_file(fpath, resolved_root):
                    continue
                st = fpath.stat()
                inode = (st.st_dev, st.st_ino)
                # Protect all diff_frames and any image files in temp/
                if in_diff_frames or fpath.suffix.lower() in IMAGE_EXTENSIONS:
                    kept_inodes.add(inode)
                    continue
                if st.st_mtime >= cutoff_ts:
                    kept_inodes.add(inode)
                    continue
                candidates.append(
                    RetentionCandidate(
                        path=fpath.resolve(strict=True),
                        root_label=root_label,
                        category="temp_non_image",
                        size=st.st_size,
                        mtime_ns=st.st_mtime_ns,
                        inode=inode,
                    )
                )


def run_retention(
    execute: bool = False,
    retention_days: int = RETENTION_DAYS,
    uploads_dir: Optional[Path] = None,
    uploads_dev_dir: Optional[Path] = None,
    db_path: Optional[Path] = None,
    db_conn: Optional[sqlite3.Connection] = None,
    report_dir: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> RetentionResult:
    """
    Evaluate and optionally execute 30-day retention across uploads and uploads_dev.

    In dry-run mode (execute=False), writes a CSV report if report_dir is provided
    (or defaults to repo scratch/) and returns statistics without deleting anything.
    """
    target_uploads = uploads_dir or DEFAULT_UPLOADS_DIR
    target_uploads_dev = uploads_dev_dir or DEFAULT_UPLOADS_DEV_DIR
    target_db = db_path or DEFAULT_DB_PATH

    current_dt = now or datetime.now(timezone.utc)
    if current_dt.tzinfo is None:
        current_dt = current_dt.replace(tzinfo=timezone.utc)
    cutoff_dt = current_dt - timedelta(days=retention_days)
    cutoff_ts = cutoff_dt.timestamp()

    own_conn = db_conn is None
    conn = db_conn if db_conn is not None else _get_ro_connection(target_db)
    try:
        protected_raw, protected_proxies, protected_jobs_count = collect_protected_file_names(
            conn, cutoff_dt
        )
    finally:
        if own_conn:
            conn.close()

    candidates: List[RetentionCandidate] = []
    kept_inodes: Set[Tuple[int, int]] = set()

    _scan_directory_tree(
        target_uploads,
        "uploads",
        protected_raw,
        protected_proxies,
        cutoff_ts,
        candidates,
        kept_inodes,
    )
    _scan_directory_tree(
        target_uploads_dev,
        "uploads_dev",
        protected_raw,
        protected_proxies,
        cutoff_ts,
        candidates,
        kept_inodes,
    )

    breakdown: Dict[str, Dict[str, int]] = {
        "uploads": {"files": 0, "bytes": 0},
        "uploads_dev": {"files": 0, "bytes": 0},
    }
    for cand in candidates:
        breakdown[cand.root_label]["files"] += 1
        breakdown[cand.root_label]["bytes"] += cand.size

    candidates_logical_bytes = sum(c.size for c in candidates)

    if not execute:
        written_report: Optional[Path] = None
        target_report_dir = report_dir or (BACKEND_ROOT.parent.parent / "scratch")
        if target_report_dir.exists() or report_dir is not None:
            target_report_dir.mkdir(parents=True, exist_ok=True)
            ts = current_dt.strftime("%Y%m%d_%H%M%S")
            written_report = target_report_dir / f"retention_dry_run_{ts}.csv"
            with open(written_report, "w", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(
                    fh, fieldnames=["root", "category", "path", "size", "mtime_ns"]
                )
                writer.writeheader()
                for c in candidates:
                    writer.writerow(
                        {
                            "root": c.root_label,
                            "category": c.category,
                            "path": str(c.path),
                            "size": c.size,
                            "mtime_ns": c.mtime_ns,
                        }
                    )

        # Estimate physical freed bytes for dry-run
        cand_inodes = {c.inode: c.size for c in candidates}
        est_freed_phys = sum(
            sz for ino, sz in cand_inodes.items() if ino not in kept_inodes
        )
        return RetentionResult(
            execute=False,
            retention_days=retention_days,
            candidates_count=len(candidates),
            candidates_logical_bytes=candidates_logical_bytes,
            deleted_count=0,
            deleted_logical_bytes=0,
            freed_physical_bytes=est_freed_phys,
            skipped_count=0,
            protected_jobs_count=protected_jobs_count,
            report_path=written_report,
            breakdown=breakdown,
        )

    # EXECUTE MODE
    deleted_count = 0
    deleted_logical_bytes = 0
    skipped_count = 0
    deleted_inodes: Dict[Tuple[int, int], int] = {}

    allowed_roots = {
        "uploads": target_uploads.resolve(strict=True) if target_uploads.exists() else None,
        "uploads_dev": target_uploads_dev.resolve(strict=True) if target_uploads_dev.exists() else None,
    }

    for cand in candidates:
        allowed_root = allowed_roots.get(cand.root_label)
        if allowed_root is None or not _is_confined_regular_file(cand.path, allowed_root):
            skipped_count += 1
            continue
        try:
            st = cand.path.stat()
            if st.st_size != cand.size or st.st_mtime_ns != cand.mtime_ns:
                skipped_count += 1
                continue
            cand.path.unlink()
            deleted_count += 1
            deleted_logical_bytes += cand.size
            deleted_inodes[cand.inode] = cand.size
        except Exception as exc:
            logger.warning(f"⚠️ [RETENTION] Failed to unlink {cand.path}: {exc}")
            skipped_count += 1

    freed_physical_bytes = sum(
        sz for ino, sz in deleted_inodes.items() if ino not in kept_inodes
    )

    return RetentionResult(
        execute=True,
        retention_days=retention_days,
        candidates_count=len(candidates),
        candidates_logical_bytes=candidates_logical_bytes,
        deleted_count=deleted_count,
        deleted_logical_bytes=deleted_logical_bytes,
        freed_physical_bytes=freed_physical_bytes,
        skipped_count=skipped_count,
        protected_jobs_count=protected_jobs_count,
        report_path=None,
        breakdown=breakdown,
    )
