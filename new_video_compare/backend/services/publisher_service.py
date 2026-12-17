"""Publisher persistence, profile-to-publisher resolution, and idempotent SQLite schema migration."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import yaml
from sqlalchemy import inspect, text
from sqlalchemy.orm import Session

from config import settings
from models.models import Base, ComparisonJob, Publisher

logger = logging.getLogger(__name__)

BACKEND_ROOT = Path(__file__).resolve().parent.parent
EMEA_CATALOG_PATH = BACKEND_ROOT / "data" / "emea_catalog.yaml"
_PLACEHOLDER_NAMES = {"", "n/a", "na", "none", "null", "-", "--"}


def clean_publisher_value(raw: Optional[str]) -> Optional[str]:
    """Strip and collapse whitespace; return None for empty or N/A placeholders."""
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.strip().split())
    if not cleaned or cleaned.lower() in _PLACEHOLDER_NAMES:
        return None
    return cleaned[:200]


def normalize_publisher_name(raw: Optional[str]) -> Optional[str]:
    """Return canonical lowercase normalized publisher name, or None if invalid/placeholder."""
    cleaned = clean_publisher_value(raw)
    return cleaned.lower() if cleaned else None


def _parse_iso_dt(val: Any) -> Optional[datetime]:
    if isinstance(val, datetime):
        return val if val.tzinfo else val.replace(tzinfo=timezone.utc)
    if not isinstance(val, str) or not val.strip():
        return None
    try:
        s = val.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _load_emea_catalog_map(catalog_path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    target = catalog_path or EMEA_CATALOG_PATH
    if not target.is_file():
        return {}
    try:
        data = yaml.safe_load(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        out: Dict[str, Dict[str, Any]] = {}
        for item in data.get("profiles") or []:
            if isinstance(item, dict) and isinstance(item.get("profile_id"), str):
                out[item["profile_id"].strip()] = item
        return out
    except Exception as exc:
        logger.debug(f"Could not parse emea_catalog.yaml: {exc}")
        return {}


def collect_profile_publishers_map(
    profiles_dir: Optional[Path] = None,
) -> Dict[str, Tuple[Optional[str], Optional[str]]]:
    """
    Build a mapping {profile_id: (publisher_title, publisher_format_name)} from:
    1. spec_profiles_dir/publisher_metadata.json
    2. Loaded YAML profiles (profile.metadata) in spec_profiles_dir (including custom/)
    3. backend/data/emea_catalog.yaml
    """
    result: Dict[str, Tuple[Optional[str], Optional[str]]] = {}

    # 1. EMEA catalog fallback base
    for pid, entry in _load_emea_catalog_map().items():
        pub = clean_publisher_value(entry.get("publisher_title"))
        fmt = clean_publisher_value(entry.get("publisher_format_name"))
        if pub or fmt:
            result[pid] = (pub, fmt)

    target_dir = Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)
    if target_dir.is_dir():
        # 2. publisher_metadata.json
        meta_path = target_dir / "publisher_metadata.json"
        if meta_path.is_file():
            try:
                loaded = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for pid, meta in loaded.items():
                        if isinstance(meta, dict):
                            pub = clean_publisher_value(meta.get("publisher_title"))
                            fmt = clean_publisher_value(meta.get("publisher_format_name"))
                            prev_pub, prev_fmt = result.get(pid, (None, None))
                            result[pid] = (pub or prev_pub, fmt or prev_fmt)
            except Exception as exc:
                logger.debug(f"Could not load publisher_metadata.json: {exc}")

        # 3. Direct YAML files / ProfileRegistry metadata (including custom profiles)
        try:
            from services.spec_qa_service import _load_registry

            reg = _load_registry(profiles_dir=target_dir)
            if reg is not None:
                for pid in reg.list_ids():
                    try:
                        prof = reg.get(pid).profile
                        pmeta = getattr(prof, "metadata", None)
                        if isinstance(pmeta, dict):
                            pub = clean_publisher_value(pmeta.get("publisher_title"))
                            fmt = clean_publisher_value(pmeta.get("publisher_format_name"))
                            prev_pub, prev_fmt = result.get(pid, (None, None))
                            if pub or fmt or pid not in result:
                                result[pid] = (pub or prev_pub, fmt or prev_fmt)
                    except Exception:
                        continue
        except Exception:
            pass

        # Also scan YAML header comments (# publisher_title: ...) for custom profiles if needed
        for ypath in sorted(target_dir.rglob("*.yaml")):
            pid_guess = ypath.stem
            prev_pub, prev_fmt = result.get(pid_guess, (None, None))
            if prev_pub:
                continue
            try:
                head_lines = ypath.read_text(encoding="utf-8").splitlines()[:20]
                h_pub: Optional[str] = None
                h_fmt: Optional[str] = None
                for line in head_lines:
                    stripped = line.strip()
                    if stripped.startswith("# publisher_title:"):
                        h_pub = clean_publisher_value(stripped.split(":", 1)[1])
                    elif stripped.startswith("# publisher_format_name:"):
                        h_fmt = clean_publisher_value(stripped.split(":", 1)[1])
                if h_pub or h_fmt:
                    result[pid_guess] = (h_pub or prev_pub, h_fmt or prev_fmt)
            except Exception:
                continue

    return result


def resolve_profile_publisher(
    profile_id: Optional[str],
    profiles_dir: Optional[Path] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Return (publisher_title, publisher_format_name) for a given spec profile_id."""
    if not isinstance(profile_id, str) or not profile_id.strip():
        return None, None
    pid = profile_id.strip()
    mapping = collect_profile_publishers_map(profiles_dir=profiles_dir)
    return mapping.get(pid, (None, None))


def extract_publisher_for_job(
    *,
    explicit_publisher: Optional[str] = None,
    explicit_publisher_format: Optional[str] = None,
    processing_config: Optional[Dict[str, Any]] = None,
    spec_qa_report: Optional[Dict[str, Any]] = None,
    profiles_dir: Optional[Path] = None,
) -> Tuple[Optional[str], Optional[str], str, Optional[str]]:
    """
    Determine (publisher, publisher_format, source, matched_profile_id) for a job.
    Priority:
      1. Explicit form/API fields (`manual`)
      2. processing_config["cradle_spec_metadata"] (`cradle`)
      3. Matched Spec QA profile from spec_qa_report["profile_id"] or processing_config["spec_profile_id"] (`spec_profile`)
    """
    pub = clean_publisher_value(explicit_publisher)
    fmt = clean_publisher_value(explicit_publisher_format)
    source = "manual" if pub else "cradle"

    cfg = processing_config if isinstance(processing_config, dict) else {}
    cradle_meta = cfg.get("cradle_spec_metadata")
    if isinstance(cradle_meta, dict):
        c_pub = clean_publisher_value(cradle_meta.get("publisher_title"))
        c_fmt = clean_publisher_value(cradle_meta.get("publisher_format_name"))
        if not pub and c_pub:
            pub = c_pub
            source = "cradle"
        if not fmt and c_fmt:
            fmt = c_fmt

    matched_profile_id: Optional[str] = None
    if isinstance(spec_qa_report, dict) and isinstance(spec_qa_report.get("profile_id"), str):
        matched_profile_id = spec_qa_report["profile_id"].strip() or None
    if not matched_profile_id and isinstance(cfg.get("spec_profile_id"), str):
        matched_profile_id = cfg["spec_profile_id"].strip() or None

    if matched_profile_id and (not pub or not fmt):
        p_pub, p_fmt = resolve_profile_publisher(matched_profile_id, profiles_dir=profiles_dir)
        if not pub and p_pub:
            pub = p_pub
            source = "spec_profile"
        if not fmt and p_fmt:
            fmt = p_fmt

    return pub, fmt, source, matched_profile_id


def upsert_publisher_in_db(
    db: Session,
    name: Optional[str],
    *,
    source: str = "cradle",
    default_profile_id: Optional[str] = None,
    increment_jobs: int = 0,
    seen_at: Optional[datetime] = None,
    commit: bool = True,
) -> Optional[Publisher]:
    """
    Create or update a canonical Publisher row in SQLite.
    Deduplicates case-insensitively via `normalized_name`.
    """
    cleaned_name = clean_publisher_value(name)
    norm_name = normalize_publisher_name(cleaned_name)
    if not cleaned_name or not norm_name:
        return None

    ts = seen_at or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)

    existing = db.query(Publisher).filter(Publisher.normalized_name == norm_name).first()
    if existing is not None:
        existing_last = _parse_iso_dt(existing.last_seen_at)
        existing_first = _parse_iso_dt(existing.first_seen_at)
        if existing_last is None or ts > existing_last:
            existing.last_seen_at = ts
        if existing_first is None or ts < existing_first:
            existing.first_seen_at = ts
        if increment_jobs > 0:
            existing.jobs_count = int(existing.jobs_count or 0) + int(increment_jobs)
        if default_profile_id and not existing.default_profile_id:
            existing.default_profile_id = default_profile_id
        # Prefer capitalized display name if current name is all-lowercase
        if existing.name.islower() and not cleaned_name.islower():
            conflict = (
                db.query(Publisher)
                .filter(Publisher.name == cleaned_name, Publisher.id != existing.id)
                .first()
            )
            if conflict is None:
                existing.name = cleaned_name
        if commit:
            db.commit()
            db.refresh(existing)
        else:
            db.flush()
        return existing

    pub_row = Publisher(
        name=cleaned_name,
        normalized_name=norm_name,
        source=source or "cradle",
        default_profile_id=default_profile_id,
        jobs_count=max(0, int(increment_jobs)),
        first_seen_at=ts,
        last_seen_at=ts,
    )
    db.add(pub_row)
    if commit:
        db.commit()
        db.refresh(pub_row)
    else:
        db.flush()
    return pub_row


def record_observed_publisher_to_sqlite(
    name: Optional[str],
    *,
    source: str = "cradle",
    default_profile_id: Optional[str] = None,
    db_session_factory=None,
) -> None:
    """Best-effort helper for non-request contexts (e.g. passive Cradle metadata observer)."""
    norm = normalize_publisher_name(name)
    if not norm:
        return
    try:
        from models.database import SessionLocal

        factory = db_session_factory or SessionLocal
        with factory() as db:
            upsert_publisher_in_db(
                db,
                name,
                source=source,
                default_profile_id=default_profile_id,
                increment_jobs=0,
                commit=True,
            )
    except Exception as exc:
        logger.debug(f"Could not persist observed publisher '{name}' to SQLite: {exc}")


def ensure_publisher_schema(
    db_engine=None,
    db_session_factory=None,
    profiles_dir: Optional[Path] = None,
) -> Dict[str, int]:
    """
    Idempotently migrate SQLite schema (`comparison_jobs.publisher`, `publisher_format`,
    and `publishers` table) and backfill historical jobs + Spec QA / Cradle publishers.
    """
    from models.database import SessionLocal, engine as default_engine

    target_engine = db_engine or default_engine
    factory = db_session_factory or SessionLocal
    stats = {"columns_added": 0, "jobs_backfilled": 0, "publishers_total": 0}

    try:
        inspector = inspect(target_engine)
        if inspector.has_table("comparison_jobs"):
            columns = {col["name"] for col in inspector.get_columns("comparison_jobs")}
            with target_engine.begin() as conn:
                if "publisher" not in columns:
                    conn.execute(text("ALTER TABLE comparison_jobs ADD COLUMN publisher VARCHAR(200)"))
                    stats["columns_added"] += 1
                    logger.info("✅ Added publisher column to comparison_jobs table.")
                if "publisher_format" not in columns:
                    conn.execute(
                        text("ALTER TABLE comparison_jobs ADD COLUMN publisher_format VARCHAR(200)")
                    )
                    stats["columns_added"] += 1
                    logger.info("✅ Added publisher_format column to comparison_jobs table.")
                conn.execute(
                    text(
                        "CREATE INDEX IF NOT EXISTS ix_comparison_jobs_publisher "
                        "ON comparison_jobs (publisher)"
                    )
                )

        # Ensure `publishers` table exists
        Publisher.__table__.create(bind=target_engine, checkfirst=True)

        if not inspect(target_engine).has_table("comparison_jobs"):
            return stats

        prof_map = collect_profile_publishers_map(profiles_dir=profiles_dir)
        target_profiles_dir = (
            Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)
        )

        db = factory()
        try:
            # 1. Seed publishers from Spec QA profiles
            for pid, (p_title, _) in prof_map.items():
                if p_title:
                    upsert_publisher_in_db(
                        db,
                        p_title,
                        source="spec_profile",
                        default_profile_id=pid,
                        increment_jobs=0,
                        commit=False,
                    )

            # 1b. Seed canonical publisher aliases mapped in publisher_metadata.json
            meta_path = target_profiles_dir / "publisher_metadata.json"
            if meta_path.is_file():
                try:
                    meta_data = json.loads(meta_path.read_text(encoding="utf-8"))
                    if isinstance(meta_data, dict):
                        for pid, pmeta in meta_data.items():
                            if not isinstance(pmeta, dict):
                                continue
                            canonical_list = pmeta.get("canonical_publishers")
                            if isinstance(canonical_list, list):
                                for c_pub in canonical_list:
                                    c_clean = clean_publisher_value(c_pub)
                                    if c_clean:
                                        upsert_publisher_in_db(
                                            db,
                                            c_clean,
                                            source="spec_profile",
                                            default_profile_id=pid,
                                            increment_jobs=0,
                                            commit=False,
                                        )
                except Exception as exc:
                    logger.debug(f"Could not seed canonical_publishers from publisher_metadata.json: {exc}")

            # 2. Seed publishers from observed_cradle_publishers.json
            obs_path = target_profiles_dir / "observed_cradle_publishers.json"
            if obs_path.is_file():
                try:
                    obs_data = json.loads(obs_path.read_text(encoding="utf-8"))
                    if isinstance(obs_data, dict):
                        for entry in obs_data.values():
                            if isinstance(entry, dict):
                                o_pub = clean_publisher_value(entry.get("publisher_title"))
                                o_seen = _parse_iso_dt(entry.get("last_seen"))
                                if o_pub:
                                    upsert_publisher_in_db(
                                        db,
                                        o_pub,
                                        source="cradle",
                                        increment_jobs=0,
                                        seen_at=o_seen,
                                        commit=False,
                                    )
                except Exception as exc:
                    logger.debug(f"Could not read observed_cradle_publishers.json during backfill: {exc}")

            # 3. Backfill comparison_jobs.publisher & publisher_format
            jobs = db.query(ComparisonJob).all()
            job_counts_by_norm: Dict[str, int] = {}
            first_seen_by_norm: Dict[str, datetime] = {}
            last_seen_by_norm: Dict[str, datetime] = {}
            display_name_by_norm: Dict[str, str] = {}
            source_by_norm: Dict[str, str] = {}
            profile_by_norm: Dict[str, Optional[str]] = {}

            for job in jobs:
                curr_pub = clean_publisher_value(job.publisher)
                curr_fmt = clean_publisher_value(job.publisher_format)

                cfg = job.processing_config
                if isinstance(cfg, str):
                    try:
                        cfg = json.loads(cfg)
                    except Exception:
                        cfg = {}
                rep = job.spec_qa_report
                if isinstance(rep, str):
                    try:
                        rep = json.loads(rep)
                    except Exception:
                        rep = {}

                inferred_pub, inferred_fmt, src, matched_pid = extract_publisher_for_job(
                    explicit_publisher=curr_pub,
                    explicit_publisher_format=curr_fmt,
                    processing_config=cfg if isinstance(cfg, dict) else None,
                    spec_qa_report=rep if isinstance(rep, dict) else None,
                    profiles_dir=profiles_dir,
                )
                updated = False
                if not curr_pub and inferred_pub:
                    job.publisher = inferred_pub
                    curr_pub = inferred_pub
                    updated = True
                if not curr_fmt and inferred_fmt:
                    job.publisher_format = inferred_fmt
                    updated = True
                if updated:
                    stats["jobs_backfilled"] += 1

                if curr_pub:
                    norm = normalize_publisher_name(curr_pub)
                    if norm:
                        job_counts_by_norm[norm] = job_counts_by_norm.get(norm, 0) + 1
                        if norm not in display_name_by_norm or display_name_by_norm[norm].islower():
                            display_name_by_norm[norm] = curr_pub
                        source_by_norm.setdefault(norm, src)
                        if matched_pid and not profile_by_norm.get(norm):
                            profile_by_norm[norm] = matched_pid
                        j_dt = _parse_iso_dt(job.created_at) or datetime.now(timezone.utc)
                        if norm not in first_seen_by_norm or j_dt < first_seen_by_norm[norm]:
                            first_seen_by_norm[norm] = j_dt
                        if norm not in last_seen_by_norm or j_dt > last_seen_by_norm[norm]:
                            last_seen_by_norm[norm] = j_dt

            # 4. Sync exact job counts & timestamps into publishers (idempotent across restarts)
            for norm, cnt in job_counts_by_norm.items():
                pub_obj = upsert_publisher_in_db(
                    db,
                    display_name_by_norm[norm],
                    source=source_by_norm.get(norm, "cradle"),
                    default_profile_id=profile_by_norm.get(norm),
                    increment_jobs=0,
                    seen_at=last_seen_by_norm.get(norm),
                    commit=False,
                )
                if pub_obj is not None:
                    pub_obj.jobs_count = max(int(pub_obj.jobs_count or 0), cnt)
                    f_dt = first_seen_by_norm.get(norm)
                    existing_f = _parse_iso_dt(pub_obj.first_seen_at)
                    if f_dt and (existing_f is None or f_dt < existing_f):
                        pub_obj.first_seen_at = f_dt

            db.commit()
            stats["publishers_total"] = db.query(Publisher).count()
            logger.info(
                f"✅ Publisher schema ready: backfilled_jobs={stats['jobs_backfilled']}, "
                f"publishers_total={stats['publishers_total']}"
            )
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
    except Exception as exc:
        logger.warning(f"⚠️ Could not verify/backfill publisher schema: {exc}")

    return stats


def ensure_cradle_metadata_cache_table(db: Session) -> None:
    """Create cradle_metadata_cache table idempotently if missing."""
    db.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS cradle_metadata_cache (
                cradle_id TEXT PRIMARY KEY,
                pub_name TEXT,
                dimensions TEXT,
                asset_type TEXT,
                lang TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )
    )


def upsert_cradle_metadata_cache(
    db: Session,
    items: list[Dict[str, Any]],
    *,
    commit: bool = True,
) -> int:
    """Upsert My Team Tasks metadata entries into cradle_metadata_cache."""
    ensure_cradle_metadata_cache_table(db)
    now_iso = datetime.now(timezone.utc).isoformat()
    saved = 0
    for item in items:
        if not isinstance(item, dict):
            continue
        cid = str(item.get("cradle_id") or "").strip()
        if not cid:
            continue
        pub_name = clean_publisher_value(item.get("pub_name"))
        dims = str(item.get("dimensions") or "").strip() or None
        asset_type = str(item.get("asset_type") or "").strip() or None
        lang = str(item.get("lang") or "").strip() or None
        if not any((pub_name, dims, asset_type, lang)):
            continue
        db.execute(
            text(
                """
                INSERT INTO cradle_metadata_cache (cradle_id, pub_name, dimensions, asset_type, lang, updated_at)
                VALUES (:cradle_id, :pub_name, :dimensions, :asset_type, :lang, :updated_at)
                ON CONFLICT(cradle_id) DO UPDATE SET
                    pub_name = COALESCE(excluded.pub_name, cradle_metadata_cache.pub_name),
                    dimensions = COALESCE(excluded.dimensions, cradle_metadata_cache.dimensions),
                    asset_type = COALESCE(excluded.asset_type, cradle_metadata_cache.asset_type),
                    lang = COALESCE(excluded.lang, cradle_metadata_cache.lang),
                    updated_at = excluded.updated_at
                """
            ),
            {
                "cradle_id": cid,
                "pub_name": pub_name,
                "dimensions": dims,
                "asset_type": asset_type,
                "lang": lang,
                "updated_at": now_iso,
            },
        )
        saved += 1
    if commit:
        db.commit()
    return saved


def get_cradle_metadata_cache(db: Session, cradle_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """Fetch cached My Team Tasks metadata for a cradle_id, or None."""
    cid = str(cradle_id or "").strip()
    if not cid:
        return None
    try:
        ensure_cradle_metadata_cache_table(db)
        row = db.execute(
            text(
                "SELECT cradle_id, pub_name, dimensions, asset_type, lang, updated_at "
                "FROM cradle_metadata_cache WHERE cradle_id = :cid"
            ),
            {"cid": cid},
        ).mappings().first()
        if not row:
            return None
        res = dict(row)
        res["pub_name"] = clean_publisher_value(res.get("pub_name"))
        return res
    except Exception as exc:
        logger.debug(f"Could not read cradle_metadata_cache for {cid}: {exc}")
        return None
