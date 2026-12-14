"""CLI wrapper around retention_service for safe 30-day cleanup (dry-run by default)."""

import argparse
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parent.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from services.retention_service import RETENTION_DAYS, run_retention  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Safe 30-day retention cleanup for uploads and uploads_dev."
    )
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Execute actual file deletion (default is dry-run).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run in dry-run mode without deleting files (default).",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=RETENTION_DAYS,
        help=f"Retention period in days (default: {RETENTION_DAYS}).",
    )
    args = parser.parse_args()

    execute = bool(args.execute and not args.dry_run)
    mode_label = "EXECUTE" if execute else "DRY RUN"
    print(f"--- START RETENTION CLEANUP ({mode_label}, retention={args.days}d) ---")

    res = run_retention(execute=execute, retention_days=args.days)

    gb = 1024 ** 3
    u_info = res.breakdown.get("uploads", {"files": 0, "bytes": 0})
    ud_info = res.breakdown.get("uploads_dev", {"files": 0, "bytes": 0})
    print(f"Chronione zadania w bazie: {res.protected_jobs_count}")
    print(
        f"Kandydaci uploads: {u_info['files']} plików ({u_info['bytes'] / gb:.3f} GB) | "
        f"uploads_dev: {ud_info['files']} plików ({ud_info['bytes'] / gb:.3f} GB)"
    )

    if execute:
        print(
            f"USUNIĘTO: {res.deleted_count} plików "
            f"(logicznie: {res.deleted_logical_gb:.3f} GB, "
            f"fizycznie zwolnione na dysku: {res.freed_physical_gb:.3f} GB). "
            f"POMINIĘTO: {res.skipped_count}"
        )
    else:
        print(
            f"DRY RUN: {res.candidates_count} plików do usunięcia "
            f"(logicznie: {res.candidates_logical_bytes / gb:.3f} GB, "
            f"szacowane fizycznie zwolnione: {res.freed_physical_gb:.3f} GB)."
        )
        if res.report_path:
            print(f"Raport CSV: {res.report_path}")


if __name__ == "__main__":
    main()
