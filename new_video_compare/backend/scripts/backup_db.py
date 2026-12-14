#!/usr/bin/env python3
"""
backup_db.py — Automatyczny bezpieczny backup bazy danych SQLite oraz profili Spec QA / wydawców.
Korzysta z SQLite Online Backup API oraz deterministycznych archiwów .tar.gz, zgodnie z
knowledge/bulletproof_database.md.

ARCHITEKTURA I ZASADY BEZPIECZEŃSTWA:
1. Spójność transakcyjna: SQLite Online Backup API (src.backup(dst)) do pliku tymczasowego .tmp.
2. Weryfikacja integralności: PRAGMA integrity_check przed finalizacją kopii .db.
3. Snapshot profili Spec QA i wydawców: deterministyczne archiwum .tar.gz katalogu
   /Users/hubert.rycaj/Documents/spec-qa-engine/profiles/ (obejmujące .yaml, custom/,
   publisher_metadata.json, observed_cradle_publishers.json, logos/) zapisywane jako
   profiles_backup_YYYY-MM-DD_HHMMSS.tar.gz.
4. Deduplikacja po SHA-256: pomija zapis zarówno .db jak i .tar.gz, jeśli zawartość nie uległa
   zmianie od ostatniego backupu danego prefiksu.
5. Ochrona przed resztkami .tmp: blokada fail-closed przy >= 3 plikach *.tmp starszych niż 1h.
6. Atomowe linkowanie (os.link no-clobber) oraz zamrożenie flagą systemową macOS (chflags uchg).
7. Bezpieczna rotacja (30 dni): dla każdego prefiksu osobno (db_backup_, git_pre_op_backup_,
   profiles_backup_) usuwa kopie starsze niż 30 dni (po zdjęciu chflags nouchg), ale ZAWSZE
   bezwzględnie chroni minimum 5 najnowszych kopii każdego prefiksu oraz nigdy nie usuwa
   manual_backup_*.
"""
import argparse
import gzip
import hashlib
import io
import json
import logging
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timezone
from typing import List, Optional, Tuple

# Ścieżki domyślne (konfigurowalne przez ENV)
DB_PATH = Path(os.environ.get("DB_PATH", Path.home() / ".cradle_data/new_video_compare.db"))
BACKUPS_DIR = Path(os.environ.get("BACKUPS_DIR", Path.home() / ".cradle_data/backups"))
LOG_DIR = Path(os.environ.get("LOG_DIR", Path.home() / ".cradle_data/logs"))
PROFILES_DIR = Path(
    os.environ.get("PROFILES_DIR", "/Users/hubert.rycaj/Documents/spec-qa-engine/profiles")
)
RETENTION_DAYS = int(os.environ.get("BACKUP_RETENTION_DAYS", "30"))
MIN_BACKUPS_TO_KEEP = 5  # Bulletproof rule >= 3; hardened to 5 per prefix

LOG_PATH = LOG_DIR / "backup.log"
LEGACY_STATUS_FILE = LOG_DIR / "backup_status.json"

ALLOWED_PREFIXES = ("db_backup_", "git_pre_op_backup_")
ROTATION_SPECS: Tuple[Tuple[str, str], ...] = (
    ("db_backup_", ".db"),
    ("git_pre_op_backup_", ".db"),
    ("profiles_backup_", ".tar.gz"),
)


def get_status_file(prefix: str = "db_backup_", log_dir: Optional[Path] = None) -> Path:
    target_log_dir = log_dir or LOG_DIR
    clean_prefix = prefix.rstrip("_")
    return target_log_dir / f"backup_status_{clean_prefix}.json"


LOG_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [BACKUP] %(message)s",
    handlers=[
        logging.FileHandler(LOG_PATH, encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger(__name__)


def send_macos_notification(title: str, message: str, timeout: int = 5):
    """Wysyła powiadomienie macOS przez osascript (timeout 5 s, non-blocking dla wyniku)."""
    try:
        safe_title = title.replace('"', '\\"')
        safe_msg = message.replace('"', '\\"')
        script = f'display notification "{safe_msg}" with title "{safe_title}"'
        subprocess.run(
            ["osascript", "-e", script],
            check=False,
            timeout=timeout,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        logger.warning(f"⚠️ Przekroczono limit czasu ({timeout}s) dla powiadomienia macOS.")
    except Exception as e:
        logger.warning(f"Nie udało się wysłać powiadomienia macOS: {e}")


def check_integrity(db_path: Path) -> bool:
    try:
        conn = sqlite3.connect(str(db_path))
        cursor = conn.cursor()
        cursor.execute("PRAGMA integrity_check;")
        result = cursor.fetchone()
        conn.close()
        if result and result[0].lower() == "ok":
            return True
        logger.error(f"❌ Błąd integralności bazy (PRAGMA integrity_check): {result}")
        return False
    except Exception as e:
        logger.error(f"❌ Wyjątek podczas sprawdzania integralności: {e}")
        return False


def calculate_sha256(filepath: Path) -> str:
    h = hashlib.sha256()
    with open(filepath, "rb") as f:
        while chunk := f.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def load_previous_status(prefix: str = "db_backup_", log_dir: Optional[Path] = None) -> dict:
    target_log_dir = log_dir or LOG_DIR
    status_file = get_status_file(prefix, log_dir=target_log_dir)
    legacy = target_log_dir / "backup_status.json"
    if not status_file.exists() and prefix == "db_backup_" and legacy.exists():
        status_file = legacy

    if status_file.exists():
        try:
            return json.loads(status_file.read_text(encoding="utf-8"))
        except Exception as e:
            logger.warning(f"Nie udało się odczytać pliku stanu {status_file}: {e}")
    return {}


def update_status(
    result: str,
    last_backup_name: Optional[str],
    error_message: Optional[str] = None,
    prefix: str = "db_backup_",
    log_dir: Optional[Path] = None,
):
    """Zapisuje stan wykonania atomowo (plik tymczasowy + rename) w LOG_DIR per prefix."""
    target_log_dir = log_dir or LOG_DIR
    target_log_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    status_file = get_status_file(prefix, log_dir=target_log_dir)
    try:
        prev = load_previous_status(prefix=prefix, log_dir=target_log_dir)
        consecutive_skips = prev.get("consecutive_skips", 0)
        consecutive_failures = prev.get("consecutive_failures", 0)
        now_iso = datetime.now(timezone.utc).isoformat()

        if result == "skipped_duplicate":
            consecutive_skips += 1
            consecutive_failures = 0
        elif result == "created":
            consecutive_skips = 0
            consecutive_failures = 0
        elif result == "failed":
            consecutive_failures += 1

        effective_last_backup = last_backup_name or prev.get("last_successful_backup")

        status_data = {
            "timestamp": now_iso,
            "result": result,
            "last_successful_backup": effective_last_backup,
            "consecutive_skips": consecutive_skips,
            "consecutive_failures": consecutive_failures,
        }

        if result == "created":
            status_data["last_created_at"] = now_iso
            status_data["last_success_at"] = now_iso
        elif result == "skipped_duplicate":
            if "last_created_at" in prev:
                status_data["last_created_at"] = prev["last_created_at"]
            status_data["last_success_at"] = now_iso
        else:
            if "last_created_at" in prev:
                status_data["last_created_at"] = prev["last_created_at"]
            if "last_success_at" in prev:
                status_data["last_success_at"] = prev["last_success_at"]

        if result == "failed":
            status_data["last_failure_at"] = now_iso
            status_data["last_failure_reason"] = error_message or "Unknown failure"
        else:
            status_data["last_failure_at"] = None
            status_data["last_failure_reason"] = None

        clean_prefix = prefix.rstrip("_")
        tmp_status = (
            target_log_dir
            / f"backup_status_{clean_prefix}_{os.getpid()}_{int(time.time()*1000)}.tmp"
        )
        tmp_status.write_text(json.dumps(status_data, indent=2), encoding="utf-8")
        os.replace(str(tmp_status), str(status_file))

        if result == "failed" and consecutive_failures >= 3:
            send_macos_notification(
                "Cradle DB Backup Alert",
                f"Kolejna awaria ({consecutive_failures}/3)! Powód: {error_message or 'Błąd zrzutu'}",
            )
    except Exception as e:
        logger.warning(f"Nie udało się zaktualizować pliku stanu {status_file}: {e}")


def check_stale_tmp_files(backups_dir: Optional[Path] = None) -> bool:
    """Zwraca False (blokada wykonania), jeśli w BACKUPS_DIR jest >= 3 plików *.tmp starszych niż 1h."""
    target_backups = backups_dir or BACKUPS_DIR
    if not target_backups.exists():
        return True

    now = time.time()
    one_hour_ago = now - 3600
    stale_tmps = []

    for tmp_file in target_backups.glob("*.tmp"):
        try:
            mtime = tmp_file.stat().st_mtime
            if mtime < one_hour_ago:
                stale_tmps.append((tmp_file, mtime))
        except Exception:
            pass

    if stale_tmps:
        logger.warning(
            f"⚠️ Wykryto {len(stale_tmps)} porzuconych plików *.tmp starszych niż 1h w {target_backups}: "
            f"{[f[0].name for f in stale_tmps]}. Pliki te nie są usuwane automatycznie."
        )

    if len(stale_tmps) >= 3:
        msg = f"Blokada: {len(stale_tmps)} starych plików *.tmp w katalogu backups!"
        logger.error(
            f"❌ BLOKADA FAIL-CLOSED: {msg} Przerywam cykl, aby zapobiec nawarstwianiu niespójnych danych na dysku."
        )
        send_macos_notification("Cradle DB Backup Blokada", msg)
        return False

    return True


def _set_immutable_flag(filepath: Path, immutable: bool = True) -> None:
    flag = "uchg" if immutable else "nouchg"
    subprocess.run(["chflags", flag, str(filepath)], check=True)


def build_deterministic_profiles_tar_gz(profiles_dir: Path, dst_tar_gz: Path) -> int:
    """
    Tworzy deterministyczne archiwum .tar.gz katalogu profili Spec QA (mtime gzip=0,
    posortowane ścieżki, pominięcie ukrytych plików i *.tmp), umożliwiając niezawodną
    deduplikację po SHA-256. Zwraca liczbę spakowanych plików.
    """
    files_added = 0
    all_paths = sorted(profiles_dir.rglob("*"), key=lambda p: p.relative_to(profiles_dir).as_posix())

    with open(dst_tar_gz, "wb") as raw_fh:
        with gzip.GzipFile(filename="", mode="wb", fileobj=raw_fh, mtime=0) as gz_fh:
            with tarfile.open(mode="w", fileobj=gz_fh, format=tarfile.PAX_FORMAT) as tf:
                for p in all_paths:
                    rel = p.relative_to(profiles_dir)
                    # Pomijaj pliki ukryte (.DS_Store, .publisher_metadata.*.tmp) i tymczasowe
                    if any(part.startswith(".") for part in rel.parts) or p.name.endswith(".tmp"):
                        continue
                    if p.is_symlink():
                        continue
                    st = p.stat()
                    arcname = f"profiles/{rel.as_posix()}"
                    ti = tarfile.TarInfo(name=arcname)
                    ti.uid = 0
                    ti.gid = 0
                    ti.uname = ""
                    ti.gname = ""
                    if p.is_dir():
                        ti.type = tarfile.DIRTYPE
                        ti.mode = 0o755
                        ti.mtime = 0
                        tf.addfile(ti)
                    elif p.is_file():
                        data = p.read_bytes()
                        ti.type = tarfile.REGTYPE
                        ti.mode = 0o644
                        ti.size = len(data)
                        ti.mtime = int(st.st_mtime)
                        tf.addfile(ti, io.BytesIO(data))
                        files_added += 1
    return files_added


def run_profiles_backup(
    profiles_dir: Optional[Path] = None,
    backups_dir: Optional[Path] = None,
    log_dir: Optional[Path] = None,
) -> bool:
    """
    Tworzy archiwum profiles_backup_YYYY-MM-DD_HHMMSS.tar.gz z deduplikacją SHA-256
    i zamrożeniem chflags uchg.
    """
    target_profiles = profiles_dir or PROFILES_DIR
    target_backups = backups_dir or BACKUPS_DIR
    target_logs = log_dir or LOG_DIR
    prefix = "profiles_backup_"

    if not target_profiles.exists() or not target_profiles.is_dir():
        logger.warning(f"⚠️ Katalog profili Spec QA nie istnieje ({target_profiles}) — pomijam snapshot profili.")
        return True

    target_backups.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    final_name = f"{prefix}{timestamp}.tar.gz"
    final_path = target_backups / final_name
    tmp_path = target_backups / f"{final_name}.tmp"

    if final_path.exists() or tmp_path.exists():
        logger.error(f"❌ Plik docelowy lub tymczasowy profili już istnieje: {final_name}")
        update_status("failed", None, error_message=f"Collision: {final_name}", prefix=prefix, log_dir=target_logs)
        return False

    try:
        files_count = build_deterministic_profiles_tar_gz(target_profiles, tmp_path)

        # Weryfikacja czytelności archiwum tar.gz
        with tarfile.open(tmp_path, mode="r:gz") as verify_tf:
            _ = verify_tf.getnames()

        existing = sorted(
            [
                f
                for f in target_backups.glob(f"{prefix}*.tar.gz")
                if f.is_file() and not f.name.endswith(".tmp")
            ],
            key=lambda p: p.stat().st_mtime,
        )
        if existing:
            latest_existing = existing[-1]
            try:
                tmp_sha = calculate_sha256(tmp_path)
                latest_sha = calculate_sha256(latest_existing)
                if tmp_sha and tmp_sha == latest_sha:
                    logger.info(
                        f"🛡️ Deduplikacja ({prefix}): Profile Spec QA są identyczne z najnowszą kopią "
                        f"({latest_existing.name}). Pomijam zrzut."
                    )
                    tmp_path.unlink(missing_ok=True)
                    update_status("skipped_duplicate", latest_existing.name, prefix=prefix, log_dir=target_logs)
                    return True
            except Exception as dedup_err:
                logger.warning(f"⚠️ Błąd deduplikacji profili ({dedup_err}). Kontynuuję zapis.")

        os.link(str(tmp_path), str(final_path))
        tmp_path.unlink()
        _set_immutable_flag(final_path, immutable=True)
        size_kb = final_path.stat().st_size / 1024.0
        logger.info(
            f"✅ Snapshot profili Spec QA zapisany i zamrożony (uchg): "
            f"{final_name} ({files_count} plików, {size_kb:.1f} KB)"
        )
        update_status("created", final_name, prefix=prefix, log_dir=target_logs)
        return True
    except Exception as exc:
        logger.error(f"❌ Błąd podczas tworzenia archiwum profili Spec QA: {exc}")
        tmp_path.unlink(missing_ok=True)
        update_status("failed", None, error_message=str(exc), prefix=prefix, log_dir=target_logs)
        return False


def rotate_old_backups(
    backups_dir: Optional[Path] = None,
    retention_days: int = RETENTION_DAYS,
    min_keep: int = MIN_BACKUPS_TO_KEEP,
    now_ts: Optional[float] = None,
) -> dict:
    """
    Bezpieczna rotacja starych backupów zgodna z bulletproof_database.md:
    - Działa osobno dla każdego prefiksu: db_backup_, git_pre_op_backup_, profiles_backup_.
    - NIGDY nie usuwa manual_backup_* ani żadnych innych plików spoza zarządzanych prefiksów.
    - ZAWSZE bezwzględnie chroni minimum `max(min_keep, 5)` najnowszych kopii każdego prefiksu
      (co spełnia i przewyższa zasadę >= 3 z bulletproof_database.md).
    - Przed usunięciem kopii starszej niż `retention_days` zdejmuje flagę `chflags nouchg`.
    """
    target_backups = backups_dir or BACKUPS_DIR
    effective_min_keep = max(int(min_keep), 5)
    current_ts = now_ts if now_ts is not None else time.time()
    cutoff_ts = current_ts - (retention_days * 86400)

    summary = {"deleted_count": 0, "deleted_bytes": 0, "deleted_files": [], "kept_per_prefix": {}}

    if not target_backups.exists():
        return summary

    for prefix, suffix in ROTATION_SPECS:
        matched: List[Path] = []
        for item in target_backups.iterdir():
            if not item.is_file() or item.is_symlink():
                continue
            if item.name.startswith("manual_backup_"):
                continue
            if item.name.endswith(".tmp"):
                continue
            if item.name.startswith(prefix) and item.name.endswith(suffix):
                matched.append(item)

        # Sort ascending by mtime (oldest first, newest at the end)
        matched.sort(key=lambda p: (p.stat().st_mtime, p.name))

        if len(matched) <= effective_min_keep:
            summary["kept_per_prefix"][prefix] = len(matched)
            continue

        protected_newest = set(matched[-effective_min_keep:])
        older_pool = matched[:-effective_min_keep]
        kept_count = len(protected_newest)

        for candidate in older_pool:
            if candidate in protected_newest or candidate.name.startswith("manual_backup_"):
                kept_count += 1
                continue
            try:
                st = candidate.stat()
                if st.st_mtime >= cutoff_ts:
                    kept_count += 1
                    continue
                _set_immutable_flag(candidate, immutable=False)
                candidate.unlink()
                summary["deleted_count"] += 1
                summary["deleted_bytes"] += st.st_size
                summary["deleted_files"].append(candidate.name)
                logger.info(f"🧹 [ROTACJA] Usunięto przeterminowany backup (>{retention_days}d): {candidate.name}")
            except Exception as exc:
                kept_count += 1
                logger.warning(f"⚠️ [ROTACJA] Nie udało się usunąć starego backupu {candidate.name}: {exc}")

        summary["kept_per_prefix"][prefix] = kept_count

    if summary["deleted_count"] > 0:
        freed_gb = summary["deleted_bytes"] / (1024 ** 3)
        logger.info(
            f"🧹 [ROTACJA] Podsumowanie: usunięto {summary['deleted_count']} starych kopii "
            f"({freed_gb:.2f} GB), zachowano per prefiks: {summary['kept_per_prefix']}"
        )
    return summary


def run_backup(
    prefix: str = "db_backup_",
    db_path: Optional[Path] = None,
    backups_dir: Optional[Path] = None,
    log_dir: Optional[Path] = None,
    profiles_dir: Optional[Path] = None,
    include_profiles: bool = True,
    enable_rotation: bool = True,
    retention_days: int = RETENTION_DAYS,
) -> bool:
    target_db = db_path or DB_PATH
    target_backups = backups_dir or BACKUPS_DIR
    target_logs = log_dir or LOG_DIR
    target_profiles = profiles_dir or PROFILES_DIR

    if prefix not in ALLOWED_PREFIXES:
        logger.error(f"❌ Niedozwolony prefiks backupu: '{prefix}'. Dozwolone: {ALLOWED_PREFIXES}")
        return False

    # 0. Sprawdzenie resztek .tmp przed jakimkolwiek zapisem
    if not check_stale_tmp_files(backups_dir=target_backups):
        update_status(
            "failed", None, error_message="Blocked by >= 3 stale .tmp files", prefix=prefix, log_dir=target_logs
        )
        return False

    if not target_db.exists():
        logger.error(f"❌ Plik bazy nie istnieje: {target_db}")
        update_status(
            "failed", None, error_message=f"DB file not found: {target_db}", prefix=prefix, log_dir=target_logs
        )
        return False

    target_backups.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    final_backup_name = f"{prefix}{timestamp}.db"
    final_backup_path = target_backups / final_backup_name
    tmp_backup_path = target_backups / f"{final_backup_name}.tmp"

    if final_backup_path.exists() or tmp_backup_path.exists():
        logger.error(f"❌ Plik docelowy lub tymczasowy już istnieje: {final_backup_name}")
        update_status(
            "failed",
            None,
            error_message=f"Target or tmp file collision: {final_backup_name}",
            prefix=prefix,
            log_dir=target_logs,
        )
        return False

    try:
        # 1. Kopiowanie SQLite Online Backup
        logger.info(f"Tworzenie kopii bazy online do pliku tymczasowego: {tmp_backup_path.name}")
        src = sqlite3.connect(str(target_db))
        dst = sqlite3.connect(str(tmp_backup_path))
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()

        # 2. Test Integralności
        if not check_integrity(tmp_backup_path):
            logger.error(
                "❌ SKORUMPOWANY BACKUP! Plik .tmp nie przeszedł PRAGMA integrity_check. "
                "Pozostawiam do analizy bez flagi uchg."
            )
            update_status(
                "failed",
                None,
                error_message="Integrity check failed on .tmp backup",
                prefix=prefix,
                log_dir=target_logs,
            )
            return False

        # 3. Deduplikacja po SHA-256
        existing_prefix_backups = sorted(
            [f for f in target_backups.glob(f"{prefix}*.db") if f.is_file() and not f.name.endswith(".tmp")],
            key=lambda p: p.stat().st_mtime,
        )
        deduplicated = False
        if existing_prefix_backups:
            latest_existing = existing_prefix_backups[-1]
            try:
                if tmp_backup_path.stat().st_size == latest_existing.stat().st_size:
                    tmp_sha = calculate_sha256(tmp_backup_path)
                    latest_sha = calculate_sha256(latest_existing)
                    if tmp_sha and latest_sha and tmp_sha == latest_sha:
                        logger.info(
                            f"🛡️ Deduplikacja ({prefix}): Baza danych jest identyczna z najnowszą kopią "
                            f"({latest_existing.name}). Pomijam zrzut."
                        )
                        tmp_backup_path.unlink()
                        update_status(
                            "skipped_duplicate", latest_existing.name, prefix=prefix, log_dir=target_logs
                        )
                        deduplicated = True
            except Exception as dedup_err:
                logger.warning(
                    f"⚠️ Błąd podczas sprawdzania deduplikacji ({dedup_err}). Kontynuuję standardowy zapis."
                )

        if not deduplicated:
            # 4. Zmiana nazwy z .tmp na finalną (Atomic No-Clobber)
            try:
                os.link(str(tmp_backup_path), str(final_backup_path))
                tmp_backup_path.unlink()
            except FileExistsError:
                logger.error(
                    f"❌ Kolizja! Plik docelowy {final_backup_name} niespodziewanie istnieje podczas próby zapisu."
                )
                update_status(
                    "failed",
                    None,
                    error_message=f"Collision during os.link: {final_backup_name}",
                    prefix=prefix,
                    log_dir=target_logs,
                )
                return False

            # 5. Zamrożenie (uchg)
            _set_immutable_flag(final_backup_path, immutable=True)
            size_mb = final_backup_path.stat().st_size / (1024 * 1024)
            logger.info(
                f"✅ Backup zapisany, sprawdzony (ok) i zamrożony (uchg): {final_backup_name} ({size_mb:.1f} MB)"
            )
            update_status("created", final_backup_name, prefix=prefix, log_dir=target_logs)
    except Exception as e:
        logger.error(f"❌ Błąd podczas wykonywania zrzutu bazy: {e}")
        update_status("failed", None, error_message=str(e), prefix=prefix, log_dir=target_logs)
        return False

    # 6. Snapshot profili Spec QA i wydawców (.tar.gz)
    if include_profiles:
        profiles_ok = run_profiles_backup(
            profiles_dir=target_profiles,
            backups_dir=target_backups,
            log_dir=target_logs,
        )
        if not profiles_ok:
            logger.warning("⚠️ Snapshot profili Spec QA zakończony ostrzeżeniem/błędem.")

    # 7. Bezpieczna rotacja przeterminowanych backupów (>30 dni, min 5 najnowszych per prefiks)
    if enable_rotation:
        rotate_old_backups(
            backups_dir=target_backups,
            retention_days=retention_days,
            min_keep=MIN_BACKUPS_TO_KEEP,
        )

    all_db_backups = sorted(target_backups.glob("db_backup_*.db"))
    all_prof_backups = sorted(target_backups.glob("profiles_backup_*.tar.gz"))
    logger.info(
        f"📦 Łącznie backupów lokalnych: db_backup={len(all_db_backups)}, profiles_backup={len(all_prof_backups)}"
    )
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Bezpieczny zrzut bazy SQLite (Online Backup API) + snapshot profili Spec QA."
    )
    parser.add_argument(
        "--prefix",
        default="db_backup_",
        choices=list(ALLOWED_PREFIXES),
        help=f"Prefiks nazwy pliku kopii (dozwolone: {ALLOWED_PREFIXES}, domyślnie: db_backup_)",
    )
    args = parser.parse_args()

    logger.info("=" * 50)
    logger.info(f"🔒 Cradle DB Backup — start (prefix: {args.prefix})")
    success = run_backup(prefix=args.prefix)
    if success:
        logger.info("✅ Zakończono pomyślnie")
        logger.info("=" * 50)
        sys.exit(0)
    else:
        logger.info("❌ Zakończono z błędem")
        logger.info("=" * 50)
        sys.exit(1)
