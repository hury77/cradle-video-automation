"""
New Video Compare - Spec QA Service
Integrates offline spec-qa-engine for technical specification validation of emission assets.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import threading
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml
from pydantic import ValidationError

from config import settings

logger = logging.getLogger(__name__)

_REGISTRY_LOCK = threading.Lock()
_OBSERVED_META_LOCK = threading.Lock()
_REGISTRY_CACHE: Dict[str, Any] = {
    "dir": None,
    "signature": None,
    "registry": None,
}

_RE_SZ_DURATION = re.compile(r"SZ(\d+(?:\.\d+)?)s", re.IGNORECASE)
_RE_TOKEN_DURATION = re.compile(r"(?:^|[_\-\s])0*(\d{1,3})s(?:[_\-\s.]|$)", re.IGNORECASE)
_RE_P2P_VIDEO_DURATION = re.compile(r"_Video_0*(\d{1,3})_", re.IGNORECASE)
_RE_CRADLE_DIM_DURATION = re.compile(r"(?:^|[_\-\s])0*(\d+(?:\.\d+)?)s(?:[_\-\s]|$)", re.IGNORECASE)
_RE_CRADLE_DIM_RES = re.compile(r"(\d{3,4})\s*[x×]\s*(\d{3,4})", re.IGNORECASE)
_PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
_PUBLISHER_META_FILENAME = "publisher_metadata.json"
_OBSERVED_PUBLISHERS_FILENAME = "observed_cradle_publishers.json"
_LOGOS_SUBDIR = "logos"
_ALLOWED_LOGO_EXTENSIONS = (".png", ".jpg", ".jpeg", ".svg")
_MAX_LOGO_SIZE_BYTES = 2 * 1024 * 1024  # 2 MB


class SpecProfileError(Exception):
    """Base error for spec profile management."""


class SpecProfileValidationError(SpecProfileError):
    """Raised when profile input or schema validation fails (HTTP 422)."""


class SpecProfileConflictError(SpecProfileError):
    """Raised when a profile already exists and overwrite is not set (HTTP 409)."""


class SpecProfileNotFoundError(SpecProfileError):
    """Raised when a requested base or target profile is not found (HTTP 404)."""


def _load_publisher_metadata_map(profiles_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    target_dir = Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)
    meta_path = target_dir / _PUBLISHER_META_FILENAME
    if not meta_path.is_file():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_publisher_metadata_entry(
    profile_id: str,
    metadata: Dict[str, Any],
    profiles_dir: Optional[Path] = None,
) -> None:
    target_dir = (Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)).resolve()
    meta_path = target_dir / _PUBLISHER_META_FILENAME
    existing = _load_publisher_metadata_map(target_dir)
    if metadata:
        existing[profile_id] = metadata
    else:
        existing.pop(profile_id, None)

    fd, tmp_name = tempfile.mkstemp(dir=target_dir, prefix=".publisher_metadata.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(existing, fh, indent=2, ensure_ascii=False)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, meta_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _compute_dir_signature(target_dir: Path) -> Tuple[Tuple[str, float], ...]:
    """Compute a deterministic signature of YAML files and their mtimes in target_dir."""
    entries: List[Tuple[str, float]] = []
    for path in sorted(target_dir.rglob("*")):
        if path.is_file() and path.suffix.lower() in (".yaml", ".yml"):
            try:
                entries.append((str(path), path.stat().st_mtime))
            except OSError:
                continue
    return tuple(entries)


def reload_registry(profiles_dir: Optional[Path] = None):
    """Force-reload ProfileRegistry from disk and update cache."""
    if not getattr(settings, "spec_qa_enabled", True):
        return None

    target_dir = Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)
    if not target_dir.exists() or not target_dir.is_dir():
        logger.warning(f"⚠️ Spec QA profiles directory not found: {target_dir}")
        with _REGISTRY_LOCK:
            _REGISTRY_CACHE.update({"dir": str(target_dir), "signature": None, "registry": None})
        return None

    from engine.registry import ProfileLoadError, ProfileRegistry

    try:
        sig = _compute_dir_signature(target_dir)
        reg = ProfileRegistry.from_directories([target_dir])
        with _REGISTRY_LOCK:
            _REGISTRY_CACHE.update({"dir": str(target_dir), "signature": sig, "registry": reg})
        return reg
    except ProfileLoadError as exc:
        logger.warning(f"⚠️ Failed to load Spec QA profiles from {target_dir}: {exc}")
        return None
    except Exception as exc:
        logger.warning(f"⚠️ Unexpected error loading Spec QA profiles: {type(exc).__name__}")
        return None


def _load_registry(profiles_dir: Optional[Path] = None):
    """Load ProfileRegistry from configured directory, auto-reloading if YAML mtimes changed."""
    if not getattr(settings, "spec_qa_enabled", True):
        return None

    target_dir = Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)
    if not target_dir.exists() or not target_dir.is_dir():
        logger.warning(f"⚠️ Spec QA profiles directory not found: {target_dir}")
        return None

    sig = _compute_dir_signature(target_dir)
    with _REGISTRY_LOCK:
        if (
            _REGISTRY_CACHE["registry"] is not None
            and _REGISTRY_CACHE["dir"] == str(target_dir)
            and _REGISTRY_CACHE["signature"] == sig
        ):
            return _REGISTRY_CACHE["registry"]

    return reload_registry(profiles_dir=target_dir)


def _extract_duration_from_name(original_name: str) -> Optional[float]:
    """Deterministically extract expected duration in seconds from emission filename."""
    if not original_name:
        return None

    for pattern in (_RE_SZ_DURATION, _RE_TOKEN_DURATION, _RE_P2P_VIDEO_DURATION):
        match = pattern.search(original_name)
        if match:
            try:
                val = float(match.group(1))
                if val > 0.0:
                    return val
            except ValueError:
                continue
    return None


def _extract_duration_from_cradle_dimensions(dimensions: Optional[str]) -> Optional[float]:
    """Extract expected duration in seconds from Cradle Dimensions string (e.g. '15s_1080x1920')."""
    if not dimensions or not isinstance(dimensions, str):
        return None
    match = _RE_CRADLE_DIM_DURATION.search(dimensions.strip())
    if not match:
        return None
    try:
        val = float(match.group(1))
        return val if val > 0.0 else None
    except ValueError:
        return None


def _extract_res_from_cradle_dimensions(dimensions: Optional[str]) -> Tuple[Optional[int], Optional[int]]:
    """Extract (width, height) from Cradle Dimensions string if present."""
    if not dimensions or not isinstance(dimensions, str):
        return None, None
    match = _RE_CRADLE_DIM_RES.search(dimensions.strip())
    if not match:
        return None, None
    try:
        w, h = int(match.group(1)), int(match.group(2))
        if w > 0 and h > 0:
            return w, h
    except ValueError:
        pass
    return None, None


def _norm_meta_values(val: Any) -> List[str]:
    """Normalize a metadata string or list of strings into lowercase stripped tokens."""
    if isinstance(val, str):
        s = val.strip().lower()
        return [s] if s else []
    if isinstance(val, (list, tuple, set)):
        out: List[str] = []
        for item in val:
            if isinstance(item, str) and item.strip():
                out.append(item.strip().lower())
        return out
    return []


def _aspect_matches(aspect_str: str, width: int, height: int, rel_tol: float = 0.02) -> bool:
    """Check whether width x height matches an aspect ratio string like '16:9' or '9:16' within relative tolerance."""
    if width <= 0 or height <= 0:
        return False
    m = re.match(r"^\s*(\d+)\s*[:x×/]\s*(\d+)\s*$", aspect_str)
    if not m:
        return False
    aw, ah = int(m.group(1)), int(m.group(2))
    if aw <= 0 or ah <= 0:
        return False
    actual_ratio = width / height
    target_ratio = aw / ah
    return abs(actual_ratio - target_ratio) / target_ratio <= rel_tol


def _extract_profile_aspect_and_res(
    loaded: Any, meta: Dict[str, Any]
) -> Tuple[List[str], List[str]]:
    """Extract normalized aspect ratios and resolutions from profile metadata or rules."""
    aspects = _norm_meta_values(meta.get("aspect_ratio"))
    resolutions = _norm_meta_values(meta.get("dimensions"))
    profile = getattr(loaded, "profile", None)
    if profile is not None and hasattr(profile, "model_dump"):
        try:
            dumped = profile.model_dump(mode="json")
            if isinstance(dumped, dict):
                rules = dumped.get("rules") or {}
                if not aspects:
                    ar_vals = [
                        a.strip().lower()
                        for a in _extract_rule_values(rules.get("video.aspect_ratio"))
                        if isinstance(a, str) and a.strip()
                    ]
                    if ar_vals:
                        aspects = ar_vals
                    else:
                        inferred = _infer_profile_aspect_ratio(rules)
                        if inferred:
                            aspects = [inferred.strip().lower()]
                if not resolutions:
                    resolutions = [
                        r.strip().lower()
                        for r in _extract_rule_values(rules.get("video.resolution"))
                        if isinstance(r, str) and r.strip()
                    ]
        except Exception:
            pass
    return aspects, resolutions


def _record_observed_cradle_metadata(
    cradle_meta: Optional[Dict[str, Any]],
    profiles_dir: Optional[Path] = None,
    db_session_factory=None,
) -> None:
    """
    Passively record unique non-empty (publisher_title, publisher_format_name, dimensions)
    combinations observed in Cradle metadata into observed_cradle_publishers.json
    and persist non-empty publisher names into SQLite `publishers`.
    """
    if not isinstance(cradle_meta, dict) or not cradle_meta:
        return

    pub_title = str(cradle_meta.get("publisher_title") or "").strip()
    pub_format = str(cradle_meta.get("publisher_format_name") or "").strip()
    dimensions = str(cradle_meta.get("dimensions") or "").strip()
    if not (pub_title or pub_format or dimensions):
        return

    if pub_title:
        try:
            from services.publisher_service import record_observed_publisher_to_sqlite

            record_observed_publisher_to_sqlite(
                pub_title,
                source="cradle",
                db_session_factory=db_session_factory,
            )
        except Exception as db_exc:
            logger.debug(f"Could not sync observed Cradle publisher to SQLite: {db_exc}")

    try:
        target_dir = (
            Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)
        ).resolve()
        if not target_dir.is_dir():
            return

        obs_path = target_dir / _OBSERVED_PUBLISHERS_FILENAME
        combo_key = f"{pub_title}||{pub_format}||{dimensions}"
        now_iso = datetime.now(timezone.utc).isoformat()

        with _OBSERVED_META_LOCK:
            existing: Dict[str, Any] = {}
            if obs_path.is_file():
                try:
                    loaded = json.loads(obs_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        existing = loaded
                except Exception:
                    existing = {}

            entry = existing.get(combo_key)
            if not isinstance(entry, dict):
                entry = {
                    "publisher_title": pub_title,
                    "publisher_format_name": pub_format,
                    "dimensions": dimensions,
                    "count": 0,
                    "last_seen": now_iso,
                }
            entry["count"] = int(entry.get("count") or 0) + 1
            entry["last_seen"] = now_iso
            existing[combo_key] = entry

            fd, tmp_name = tempfile.mkstemp(
                dir=target_dir, prefix=".observed_cradle_publishers.", suffix=".tmp"
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(existing, fh, indent=2, ensure_ascii=False)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp_path, obs_path)
            except Exception:
                tmp_path.unlink(missing_ok=True)
                raise
    except Exception as exc:
        logger.debug(f"Could not record observed Cradle metadata: {exc}")


_FORMAT_KEYWORDS = (
    "performance max",
    "pmax",
    "demand gen",
    "in-stream",
    "instream",
    "shorts",
    "reels",
    "stories",
    "feed",
    "bumper",
    "non-skippable",
    "skippable",
    "connected tv",
    "ctv",
)


def _format_keyword_score(pub_format: str, meta: Dict[str, Any]) -> Tuple[int, bool]:
    """
    Score how well a Cradle publisher_format_name matches profile metadata.
    Returns (score_delta, has_explicit_format_conflict).
    """
    meta_formats = _norm_meta_values(meta.get("publisher_format_name"))
    meta_list_formats = _norm_meta_values(meta.get("formats"))
    meta_aliases = _norm_meta_values(meta.get("publisher_aliases"))

    if meta_formats:
        if not pub_format:
            return 0, False
        if pub_format in meta_formats:
            return 4, False
        if pub_format in meta_list_formats:
            return 3, False
        # Check shared format keywords (e.g. "in-stream", "shorts", "reels", "performance max")
        norm_pub = pub_format.replace("-", " ")
        for kw in _FORMAT_KEYWORDS:
            kw_norm = kw.replace("-", " ")
            if kw_norm in norm_pub and any(kw_norm in mf.replace("-", " ") for mf in meta_formats):
                return 2, False
        return 0, True

    if not pub_format:
        return 0, False

    if pub_format in meta_list_formats:
        return 3, False

    norm_pub = pub_format.replace("-", " ")
    searchable = meta_list_formats + meta_aliases
    for kw in _FORMAT_KEYWORDS:
        kw_norm = kw.replace("-", " ")
        if kw_norm in norm_pub and any(kw_norm in item.replace("-", " ") for item in searchable):
            return 2, False

    return 0, False


_PLACEHOLDER_SPEC_HOSTS = {
    "example.com",
    "example.org",
    "example.net",
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
}


def is_valid_public_spec_url(raw_url: Any) -> bool:
    """Return True only for real http(s) spec URLs (rejects example.*, localhost, TODO)."""
    if not isinstance(raw_url, str):
        return False
    candidate = raw_url.strip()
    if not candidate or not re.match(r"^https?://", candidate, re.IGNORECASE):
        return False
    if "todo" in candidate.lower():
        return False
    try:
        from urllib.parse import urlparse

        host = (urlparse(candidate).hostname or "").strip().lower()
    except Exception:
        return False
    if not host or host in _PLACEHOLDER_SPEC_HOSTS:
        return False
    if host.endswith((".example.com", ".example.org", ".example.net", ".localhost", ".local")):
        return False
    return True


def _match_dedicated_publisher_profile(
    registry: Any,
    cradle_meta: Dict[str, Any],
    eff_width: Optional[int],
    eff_height: Optional[int],
) -> Tuple[Optional[str], bool]:
    """
    Match a dedicated publisher profile from registry using profile.metadata
    and publisher_metadata.json (including publisher_aliases, format keywords,
    and aspect/dimension filtering and tie-breaking).
    Returns (profile_id, is_ambiguous). Fail-closed when multiple profiles still tie.
    """
    if registry is None or not cradle_meta:
        return None, False

    from services.publisher_service import clean_publisher_value

    cleaned_title = clean_publisher_value(cradle_meta.get("publisher_title"))
    if not cleaned_title:
        return None, False
    pub_title = cleaned_title.lower()

    pub_format = str(cradle_meta.get("publisher_format_name") or "").strip().lower()
    cradle_dims = str(cradle_meta.get("dimensions") or "").strip().lower()
    res_str = f"{eff_width}x{eff_height}" if eff_width and eff_height else None

    pub_meta_map = _load_publisher_metadata_map()

    best_score = -1
    winners: List[Tuple[str, Any, Dict[str, Any]]] = []

    for profile_id in registry.list_ids():
        try:
            loaded = registry.get(profile_id)
            raw_meta = getattr(loaded.profile, "metadata", None)
            file_meta = pub_meta_map.get(profile_id)
            if isinstance(file_meta, dict) and isinstance(raw_meta, dict):
                meta = {**file_meta, **raw_meta}
            elif isinstance(raw_meta, dict):
                meta = raw_meta
            else:
                meta = file_meta
        except Exception:
            continue
        if not isinstance(meta, dict):
            continue

        meta_titles = _norm_meta_values(meta.get("publisher_title"))
        meta_aliases = _norm_meta_values(meta.get("publisher_aliases"))
        meta_canonical = _norm_meta_values(meta.get("canonical_publishers"))
        if (
            pub_format
            and pub_title in meta_canonical
            and (pub_format in meta_aliases or f"{pub_title} {pub_format}" in meta_aliases)
        ):
            score = 220
        elif pub_title in meta_titles:
            score = 200
        elif pub_title in meta_aliases:
            score = 150
        else:
            # Word-boundary / prefix match for compound names (e.g. "YouTube Non-skippable" -> "YouTube")
            best_partial_len = 0
            for cand in meta_titles + meta_aliases:
                if len(cand) < 3:
                    continue
                if re.search(rf"(?<![a-z0-9]){re.escape(cand)}(?![a-z0-9])", pub_title):
                    if len(cand) > best_partial_len:
                        best_partial_len = len(cand)
            if best_partial_len == 0:
                continue
            score = 100 + min(best_partial_len, 40)

        fmt_score, fmt_conflict = _format_keyword_score(pub_format, meta)
        if fmt_conflict:
            continue
        score += fmt_score

        meta_dims = _norm_meta_values(meta.get("dimensions"))
        if meta_dims:
            dim_candidates = {d for d in (cradle_dims, res_str) if d}
            if not (dim_candidates & set(meta_dims)):
                continue
            score += 1

        prof_aspects, prof_res = _extract_profile_aspect_and_res(loaded, meta)
        if eff_width and eff_height:
            if prof_aspects:
                if not any(_aspect_matches(a, eff_width, eff_height) for a in prof_aspects):
                    continue
                score += 2
            dim_candidates = {d for d in (cradle_dims, res_str) if d}
            if prof_res and (dim_candidates & set(prof_res)):
                score += 1
        else:
            meta_aspects = _norm_meta_values(meta.get("aspect_ratio"))
            if meta_aspects:
                continue

        if score > best_score:
            best_score = score
            winners = [(profile_id, loaded, meta)]
        elif score == best_score:
            winners.append((profile_id, loaded, meta))

    if len(winners) == 1:
        return winners[0][0], False

    if len(winners) > 1:
        if eff_width and eff_height:
            aspect_winners: List[Tuple[str, Any, Dict[str, Any], List[str]]] = []
            for pid, loaded, meta in winners:
                prof_aspects, prof_res = _extract_profile_aspect_and_res(loaded, meta)
                if prof_aspects and any(_aspect_matches(a, eff_width, eff_height) for a in prof_aspects):
                    aspect_winners.append((pid, loaded, meta, prof_res))

            if not aspect_winners:
                return None, False
            if len(aspect_winners) == 1:
                return aspect_winners[0][0], False

            dim_candidates = {d for d in (cradle_dims, res_str) if d}
            res_winners: List[str] = []
            if dim_candidates:
                res_winners = [
                    pid
                    for pid, _, _, prof_res in aspect_winners
                    if prof_res and (dim_candidates & set(prof_res))
                ]
                if len(res_winners) == 1:
                    return res_winners[0], False

            # Prefer a single default publisher profile (without publisher_format_name)
            # when multiple candidates tie on aspect ratio / resolution.
            tie_pool = (
                [item for item in aspect_winners if item[0] in res_winners]
                if res_winners
                else aspect_winners
            )
            default_candidates = [
                pid
                for pid, _, meta, _ in tie_pool
                if not _norm_meta_values(meta.get("publisher_format_name"))
            ]
            if len(default_candidates) == 1 and len(default_candidates) < len(tie_pool):
                return default_candidates[0], False

        default_winners = [
            pid
            for pid, _, meta in winners
            if not _norm_meta_values(meta.get("publisher_format_name"))
        ]
        if len(default_winners) == 1 and len(default_winners) < len(winners):
            return default_winners[0], False

        return None, True

    return None, False


def _infer_publisher_hint_from_filename(
    name_lower: str, eff_w: Optional[int], eff_h: Optional[int]
) -> Optional[str]:
    """
    Cautious, unambiguous filename-based publisher hint when Cradle metadata
    is missing or returned a placeholder like 'n/a'.
    """
    is_meta_code = "soc_me_vid" in name_lower or any(
        tok in name_lower for tok in ("meta_feed", "fb_feed", "ig_feed", "meta_reels", "meta_stories")
    )
    if not is_meta_code:
        return None
    if (eff_w and eff_h and eff_w == eff_h) or "1x1" in name_lower:
        return "Meta Feed"
    if (eff_w and eff_h and eff_w * 5 == eff_h * 4) or "4x5" in name_lower:
        return "Meta Feed"
    if (eff_w and eff_h and eff_w * 16 == eff_h * 9) or any(
        tok in name_lower for tok in ("9x16", "reels", "stories")
    ):
        return "Meta Stories"
    return None


def infer_spec_params(
    original_name: str,
    width: Optional[int],
    height: Optional[int],
    file_format: Optional[str],
    codec: Optional[str],
    cradle_meta: Optional[Dict[str, Any]] = None,
) -> Tuple[Optional[str], Optional[float]]:
    """
    Deterministically infer (spec_profile_id, expected_duration_s) from Cradle technical
    metadata, ffprobe emission metadata, and filename conventions.
    Fail-closed (returns None for profile on ambiguity).
    """
    name = original_name or ""
    name_lower = name.lower()
    meta = cradle_meta if isinstance(cradle_meta, dict) else {}
    _record_observed_cradle_metadata(meta)

    # 1. Duration cascade: Cradle Dimensions first (ignoring 0), then filename fallback
    cradle_dims_raw = meta.get("dimensions")
    expected_duration_s = _extract_duration_from_cradle_dimensions(cradle_dims_raw)
    if expected_duration_s is None:
        expected_duration_s = _extract_duration_from_name(name)

    # 2. Resolve effective dimensions (ffprobe + Cradle Dimensions, fail-closed on aspect conflict)
    ffprobe_has_dims = isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0
    cradle_w, cradle_h = _extract_res_from_cradle_dimensions(cradle_dims_raw)
    if ffprobe_has_dims and cradle_w and cradle_h:
        if width * cradle_h != height * cradle_w:
            return None, expected_duration_s
        eff_w, eff_h = width, height
        has_dims = True
    elif ffprobe_has_dims:
        eff_w, eff_h = width, height
        has_dims = True
    elif cradle_w and cradle_h:
        eff_w, eff_h = cradle_w, cradle_h
        has_dims = True
    else:
        eff_w, eff_h = None, None
        has_dims = False

    # 3. Dedicated publisher profile lookup from YAML registry metadata
    from services.publisher_service import clean_publisher_value

    if isinstance(cradle_meta, dict):
        cleaned_pub = clean_publisher_value(meta.get("publisher_title"))
        if cleaned_pub:
            meta["publisher_title"] = cleaned_pub
        else:
            meta.pop("publisher_title", None)
            cached_pub = clean_publisher_value(meta.get("cached_pub_name"))
            if cached_pub:
                meta["publisher_title"] = cached_pub
                meta["publisher_source"] = "my_team_tasks"
            else:
                hint_pub = _infer_publisher_hint_from_filename(name_lower, eff_w, eff_h)
                if hint_pub:
                    meta["publisher_title"] = hint_pub
                    meta["publisher_source"] = "filename_hint"

    registry = _load_registry()
    dedicated_profile, is_ambiguous = _match_dedicated_publisher_profile(
        registry, meta, eff_w, eff_h
    )
    if is_ambiguous:
        return None, expected_duration_s
    if dedicated_profile:
        return dedicated_profile, expected_duration_s

    # 4. Base 5 profiles inference combining Cradle metadata, ffprobe, and filename
    ext = Path(name).suffix.lower()
    fmt_norm = (file_format.value if hasattr(file_format, "value") else str(file_format or "")).strip().lower()
    if not ext and fmt_norm:
        ext = f".{fmt_norm.lstrip('.')}"

    codec_norm = (codec or "").strip().lower()
    pub_file_type = str(meta.get("publisher_file_type") or "").strip().lower()
    pub_title = str(meta.get("publisher_title") or "").strip().lower()

    # 4a. Broadcast MOV / MXF / ProRes / MPEG-2
    if (
        ext in {".mov", ".mxf"}
        or fmt_norm in {"mov", "mxf", "prores"}
        or codec_norm in {"prores", "mpeg2video"}
        or pub_file_type in {"mov", "mxf", "prores"}
    ):
        if has_dims:
            if eff_w == 1920 and eff_h == 1080:
                return "broadcast.hd.1080p25", expected_duration_s
            return None, expected_duration_s
        if any(tok in name_lower for tok in ("_tv_", "skysports", "broadcast")) or any(
            tok in pub_title for tok in ("tv", "broadcast", "sky")
        ):
            return "broadcast.hd.1080p25", expected_duration_s
        return None, expected_duration_s

    # 4b. MP4 Digital / Social profiles
    is_mp4 = ext == ".mp4" or fmt_norm == "mp4" or pub_file_type == "mp4"
    if not is_mp4:
        return None, expected_duration_s

    if has_dims:
        if (eff_w, eff_h) in {(1920, 1080), (1280, 720)} or (eff_w * 9 == eff_h * 16):
            if "_tv_" not in name_lower:
                return "digital.olv.16x9", expected_duration_s
            return None, expected_duration_s
        if (eff_w, eff_h) in {(1080, 1920), (1440, 2560), (720, 1280)} or (eff_w * 16 == eff_h * 9):
            return "social.vertical.1080p", expected_duration_s
        if (eff_w, eff_h) in {(1080, 1080), (1440, 1440)} or (eff_w == eff_h):
            return "social.square.1x1", expected_duration_s
        if (eff_w, eff_h) in {(1080, 1350), (1440, 1800)} or (eff_w * 5 == eff_h * 4):
            return "social.portrait.4x5", expected_duration_s
        return None, expected_duration_s

    # Fallback when dimensions are unavailable
    if "16x9" in name_lower and "_tv_" not in name_lower:
        return "digital.olv.16x9", expected_duration_s
    if any(tok in name_lower for tok in ("9x16", "reels", "stories", "tiktok", "snapchat", "pinterest")) or any(
        tok in pub_title for tok in ("tiktok", "snapchat")
    ):
        return "social.vertical.1080p", expected_duration_s
    if "1x1" in name_lower:
        return "social.square.1x1", expected_duration_s
    if "4x5" in name_lower:
        return "social.portrait.4x5", expected_duration_s

    return None, expected_duration_s


def explain_spec_skip_reason(
    original_name: str,
    width: Optional[int],
    height: Optional[int],
    file_format: Optional[str],
    codec: Optional[str],
    cradle_meta: Optional[Dict[str, Any]] = None,
    lang: str = "pl",
) -> str:
    """
    Build a concise human-readable diagnostic reason when infer_spec_params returns None.
    Supports 'pl' (default) and 'en'.
    """
    is_en = str(lang or "pl").strip().lower() == "en"
    meta = cradle_meta if isinstance(cradle_meta, dict) else {}
    pub_title = str(meta.get("publisher_title") or "").strip()
    pub_format = str(meta.get("publisher_format_name") or "").strip()
    cradle_dims_raw = meta.get("dimensions")
    ffprobe_has_dims = isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0
    cradle_w, cradle_h = _extract_res_from_cradle_dimensions(cradle_dims_raw)

    if ffprobe_has_dims and cradle_w and cradle_h:
        if width * cradle_h != height * cradle_w:
            if is_en:
                pub_part = f" for publisher '{pub_title}'" if pub_title else ""
                return (
                    f"Aspect ratio conflict{pub_part}: file dimensions ({width}x{height}) "
                    f"do not match Cradle metadata ({cradle_w}x{cradle_h})."
                )
            pub_part = f" dla wydawcy '{pub_title}'" if pub_title else ""
            return (
                f"Konflikt proporcji{pub_part}: wymiary pliku ({width}x{height}) "
                f"nie zgadzają się z metadanymi Cradle ({cradle_w}x{cradle_h})."
            )
        eff_w, eff_h = width, height
    elif ffprobe_has_dims:
        eff_w, eff_h = width, height
    elif cradle_w and cradle_h:
        eff_w, eff_h = cradle_w, cradle_h
    else:
        eff_w, eff_h = None, None

    dims_str = (
        f"{eff_w}x{eff_h}"
        if eff_w and eff_h
        else ("no dimensions" if is_en else "brak wymiarów")
    )
    fmt_norm = (file_format.value if hasattr(file_format, "value") else str(file_format or "")).strip().lower()
    ext = Path(original_name or "").suffix.lstrip(".").lower()
    fmt_str = fmt_norm or ext or ("unknown format" if is_en else "nieznany format")

    registry = _load_registry()
    _, is_ambiguous = _match_dedicated_publisher_profile(registry, meta, eff_w, eff_h)
    if is_ambiguous:
        unknown_pub = "unknown" if is_en else "nieznany"
        pub_label = f"{pub_title} ({pub_format})" if pub_format else (pub_title or unknown_pub)
        if is_en:
            return (
                f"Ambiguous profile match for publisher '{pub_label}' "
                f"(dimensions: {dims_str}, format: {fmt_str}) — skipped (fail-closed)."
            )
        return (
            f"Niejednoznaczne dopasowanie profilu dla wydawcy '{pub_label}' "
            f"(wymiary: {dims_str}, format: {fmt_str}) — pominięto (fail-closed)."
        )

    if pub_title:
        pub_label = f"{pub_title} ({pub_format})" if pub_format else pub_title
        if is_en:
            return (
                f"No matching specification profile for publisher '{pub_label}' "
                f"(dimensions: {dims_str}, format: {fmt_str})."
            )
        return (
            f"Brak pasującego profilu specyfikacji dla wydawcy '{pub_label}' "
            f"(wymiary: {dims_str}, format: {fmt_str})."
        )

    if is_en:
        return (
            f"No specification profile automatically matched "
            f"(publisher: none, dimensions: {dims_str}, format: {fmt_str})."
        )
    return (
        f"Nie dopasowano automatycznie profilu specyfikacji "
        f"(wydawca: brak, wymiary: {dims_str}, format: {fmt_str})."
    )


def _validate_profile_id(raw_profile_id: Any) -> str:
    """Validate and normalize a spec profile_id against path traversal and allowed characters."""
    if not isinstance(raw_profile_id, str) or not raw_profile_id.strip():
        raise SpecProfileValidationError("Pole 'profile_id' jest wymagane.")

    profile_id = raw_profile_id.strip()
    if "/" in profile_id or "\\" in profile_id or ".." in profile_id:
        raise SpecProfileValidationError("Niedozwolone znaki ścieżki w 'profile_id'.")
    if not _PROFILE_ID_RE.fullmatch(profile_id):
        raise SpecProfileValidationError(
            "Nieprawidłowy format 'profile_id' (dozwolone: małe litery, cyfry, '.', '_', '-', długość 3-64, np. 'google.pmax.vertical')."
        )
    return profile_id


def _get_logos_dir(profiles_dir: Optional[Path] = None) -> Path:
    base_dir = (Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)).resolve()
    return (base_dir / _LOGOS_SUBDIR).resolve()


def get_profile_logo_path(profile_id: str, profiles_dir: Optional[Path] = None) -> Optional[Path]:
    """Return the resolved path to a profile's publisher logo file if it exists, else None."""
    pid = _validate_profile_id(profile_id)
    logos_dir = _get_logos_dir(profiles_dir=profiles_dir)
    if not logos_dir.is_dir():
        return None
    for ext in _ALLOWED_LOGO_EXTENSIONS:
        candidate = (logos_dir / f"{pid}{ext}").resolve()
        if candidate.parent == logos_dir and candidate.is_relative_to(logos_dir) and candidate.is_file():
            return candidate
    return None


def get_profile_logo_url(profile_id: str, profiles_dir: Optional[Path] = None) -> Optional[str]:
    """Return the API URL for a profile's publisher logo if uploaded, else None."""
    if get_profile_logo_path(profile_id, profiles_dir=profiles_dir) is not None:
        return f"/api/v1/spec-profiles/{profile_id}/logo"
    return None


def save_profile_logo(
    profile_id: str,
    filename: str,
    content: bytes,
    profiles_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """Validate and atomically store a publisher logo (.png/.jpg/.jpeg/.svg, <= 2 MB) for a profile."""
    pid = _validate_profile_id(profile_id)
    base_dir = (Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)).resolve()

    registry = _load_registry(profiles_dir=base_dir)
    if registry is None or not registry.contains(pid):
        raise SpecProfileNotFoundError(f"Profil '{pid}' nie został znaleziony.")

    ext = Path(filename or "").suffix.lower()
    if ext not in _ALLOWED_LOGO_EXTENSIONS:
        raise SpecProfileValidationError(
            f"Nieobsługiwany format logo '{ext or 'brak'}'. Dozwolone rozszerzenia: {', '.join(_ALLOWED_LOGO_EXTENSIONS)}."
        )

    if not content:
        raise SpecProfileValidationError("Przesłany plik logo jest pusty.")
    if len(content) > _MAX_LOGO_SIZE_BYTES:
        raise SpecProfileValidationError("Plik logo przekracza maksymalny rozmiar 2 MB.")

    logos_dir = _get_logos_dir(profiles_dir=base_dir)
    logos_dir.mkdir(parents=True, exist_ok=True)
    target_path = (logos_dir / f"{pid}{ext}").resolve()
    if target_path.parent != logos_dir or not target_path.is_relative_to(logos_dir):
        raise SpecProfileValidationError("Docelowa ścieżka logo wykracza poza katalog logotypów.")

    # Remove any previous logo with a different extension
    for old_ext in _ALLOWED_LOGO_EXTENSIONS:
        if old_ext != ext:
            old_path = (logos_dir / f"{pid}{old_ext}").resolve()
            if old_path.parent == logos_dir and old_path.is_file():
                old_path.unlink(missing_ok=True)

    fd, tmp_name = tempfile.mkstemp(dir=logos_dir, prefix=f".{pid}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    return {
        "profile_id": pid,
        "logo_url": f"/api/v1/spec-profiles/{pid}/logo",
        "filename": target_path.name,
        "size_bytes": len(content),
    }


def _infer_profile_aspect_ratio(rules: Dict[str, Any]) -> str:
    """Extract or infer aspect ratio string (e.g. '16:9', '9:16', '1:1', '4:5') from profile rules."""
    ar_vals = _extract_rule_values(rules.get("video.aspect_ratio"))
    if ar_vals:
        return ar_vals[0]
    res_vals = _extract_rule_values(rules.get("video.resolution"))
    for r in res_vals:
        m = re.match(r"^\s*(\d+)\s*[x×]\s*(\d+)\s*$", r)
        if m:
            w, h = int(m.group(1)), int(m.group(2))
            if w > 0 and h > 0:
                from math import gcd

                g = gcd(w, h)
                return f"{w // g}:{h // g}"
    return "16:9"


def list_profile_options(profiles_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Return UI-ready ProfileOption dictionaries for all available spec profiles."""
    registry = _load_registry(profiles_dir=profiles_dir)
    if registry is None:
        return []

    from engine.presenter import present_profile

    base_dir = (Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)).resolve()
    pub_meta_map = _load_publisher_metadata_map(profiles_dir=base_dir)

    options: List[Dict[str, Any]] = []
    for profile_id in registry.list_ids():
        try:
            loaded = registry.get(profile_id)
            profile = loaded.profile
            option_dict = present_profile(profile).model_dump(mode="json")
            dumped = profile.model_dump(mode="json")
            rules = dumped.get("rules") or {}
            pub_meta = getattr(profile, "metadata", None)
            if pub_meta is None:
                pub_meta = pub_meta_map.get(profile_id) or {}
            option_dict["logo_url"] = get_profile_logo_url(profile_id, profiles_dir=base_dir)
            option_dict["is_custom"] = (base_dir / f"{profile_id}.yaml").is_file()
            option_dict["metadata"] = pub_meta if isinstance(pub_meta, dict) else {}
            option_dict["aspect_ratio"] = _infer_profile_aspect_ratio(rules)
            options.append(option_dict)
        except Exception as exc:
            logger.warning(f"⚠️ Skipping invalid profile '{profile_id}': {type(exc).__name__}")
    return options


def _extract_rule_values(rule_dict: Optional[Dict[str, Any]]) -> List[str]:
    if not isinstance(rule_dict, dict):
        return []
    if rule_dict.get("allowed") is not None:
        return [str(v) for v in rule_dict["allowed"]]
    if rule_dict.get("equals") is not None:
        return [str(rule_dict["equals"])]
    return []


def get_profile_details(profile_id: str, profiles_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Return UI-ready profile details including technical rule defaults for the wizard."""
    registry = _load_registry(profiles_dir=profiles_dir)
    if registry is None or not registry.contains(profile_id):
        raise SpecProfileNotFoundError(f"Profil '{profile_id}' nie został znaleziony.")

    from engine.presenter import present_profile

    loaded = registry.get(profile_id)
    profile = loaded.profile
    dumped = profile.model_dump(mode="json")
    option = present_profile(profile).model_dump(mode="json")
    rules = dumped.get("rules", {})

    loudness_rule = rules.get("audio.loudness.integrated") or {}
    peak_rule = rules.get("audio.true_peak_db") or {}
    pub_meta = getattr(profile, "metadata", None)
    if pub_meta is None:
        pub_meta = _load_publisher_metadata_map(profiles_dir=profiles_dir).get(profile_id) or {}

    base_dir = (Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)).resolve()
    return {
        **option,
        "source_url": (dumped.get("source") or {}).get("url") or "",
        "review_by": (dumped.get("review") or {}).get("reviewed_on") or "",
        "metadata": pub_meta if isinstance(pub_meta, dict) else {},
        "logo_url": get_profile_logo_url(profile_id, profiles_dir=base_dir),
        "is_custom": (base_dir / f"{profile_id}.yaml").is_file(),
        "aspect_ratio": _infer_profile_aspect_ratio(rules),
        "technical": {
            "resolutions": _extract_rule_values(rules.get("video.resolution")),
            "fps": _extract_rule_values(rules.get("video.fps")),
            "container_formats": _extract_rule_values(rules.get("container.format")),
            "video_codecs": _extract_rule_values(rules.get("video.codec")),
            "audio_codecs": _extract_rule_values(rules.get("audio.codec")),
            "loudness_target": loudness_rule.get("target", -14.0),
            "loudness_tol": loudness_rule.get("tol", 1.0),
            "true_peak_max": peak_rule.get("max", -1.0),
        },
    }


_PDF_FONTS_REGISTERED = False
_PDF_FONT_REGULAR = "Helvetica"
_PDF_FONT_BOLD = "Helvetica-Bold"


def _ensure_pdf_fonts() -> Tuple[str, str]:
    """Register UTF-8 TTF fonts with Polish diacritic support once for ReportLab."""
    global _PDF_FONTS_REGISTERED, _PDF_FONT_REGULAR, _PDF_FONT_BOLD
    if _PDF_FONTS_REGISTERED:
        return _PDF_FONT_REGULAR, _PDF_FONT_BOLD

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    regular_candidates = [
        Path("/System/Library/Fonts/Supplemental/Arial.ttf"),
        Path("/Library/Fonts/Arial Unicode.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    ]
    bold_candidates = [
        Path("/System/Library/Fonts/Supplemental/Arial Bold.ttf"),
        Path("/Library/Fonts/Arial Unicode.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
        Path("/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf"),
    ]

    reg_path = next((p for p in regular_candidates if p.is_file()), None)
    bold_path = next((p for p in bold_candidates if p.is_file()), None)

    if reg_path is not None:
        try:
            pdfmetrics.registerFont(TTFont("SpecSans", str(reg_path)))
            _PDF_FONT_REGULAR = "SpecSans"
            if bold_path is not None:
                pdfmetrics.registerFont(TTFont("SpecSans-Bold", str(bold_path)))
                _PDF_FONT_BOLD = "SpecSans-Bold"
            else:
                _PDF_FONT_BOLD = "SpecSans"
        except Exception as exc:
            logger.warning(f"⚠️ Could not register UTF-8 TTF font for PDF: {exc}")

    _PDF_FONTS_REGISTERED = True
    return _PDF_FONT_REGULAR, _PDF_FONT_BOLD


def _publisher_brand_style(publisher_name: str, profile_id: str) -> Tuple[str, str]:
    """Return (hex_color, monogram) for a publisher or profile_id."""
    key = (publisher_name or profile_id or "SP").strip().lower()
    if "youtube" in key or "yt" in key:
        return "#DC2626", "YT"
    if "google" in key or "pmax" in key or "dv360" in key:
        return "#2563EB", "GG"
    if "meta" in key or "facebook" in key or "instagram" in key or "reels" in key:
        return "#1D4ED8", "MT"
    if "tiktok" in key:
        return "#0F172A", "TT"
    if "broadcast" in key or "tv" in key or "sky" in key:
        return "#0F766E", "TV"
    cleaned = re.sub(r"[^a-zA-Z0-9]", "", publisher_name or profile_id)
    monogram = (cleaned[:2] or "SP").upper()
    return "#4F46E5", monogram


def _parse_reference_dimensions(rules: Dict[str, Any], aspect_ratio: str) -> Tuple[int, int]:
    """Resolve reference pixel width x height for safe-zone px calculations."""
    res_vals = _extract_rule_values(rules.get("video.resolution"))
    for r in res_vals:
        m = re.match(r"^\s*(\d+)\s*[x×]\s*(\d+)\s*$", r)
        if m:
            w, h = int(m.group(1)), int(m.group(2))
            if w > 0 and h > 0:
                return w, h
    defaults = {
        "9:16": (1080, 1920),
        "1:1": (1080, 1080),
        "4:5": (1080, 1350),
        "16:9": (1920, 1080),
    }
    return defaults.get(aspect_ratio, (1920, 1080))


def _format_container_names(raw_containers: List[str]) -> str:
    if not raw_containers:
        return "Nieokreślony"
    pretty: List[str] = []
    for item in raw_containers:
        low = item.lower()
        if "mp4" in low and "mov" in low:
            pretty.append("MP4 / MOV")
        elif low == "mxf":
            pretty.append("MXF")
        else:
            pretty.append(item.upper())
    return ", ".join(dict.fromkeys(pretty))


def _format_fps_list(raw_fps: List[str]) -> str:
    if not raw_fps:
        return "Nieokreślony"
    pretty: List[str] = []
    for item in raw_fps:
        if item.endswith("/1"):
            pretty.append(f"{item[:-2]} fps")
        elif item == "30000/1001":
            pretty.append("29.97 fps")
        elif item == "24000/1001":
            pretty.append("23.976 fps")
        else:
            pretty.append(item)
    return ", ".join(pretty)


def generate_profile_pdf(profile_id: str, profiles_dir: Optional[Path] = None) -> bytes:
    """Generate a modern 1-page A4 technical specification PDF card for a spec profile."""
    pid = _validate_profile_id(profile_id)
    base_dir = (Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)).resolve()
    registry = _load_registry(profiles_dir=base_dir)
    if registry is None or not registry.contains(pid):
        raise SpecProfileNotFoundError(f"Profil '{pid}' nie został znaleziony.")

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader, simpleSplit
    from reportlab.pdfgen import canvas

    loaded = registry.get(pid)
    profile = loaded.profile
    dumped = profile.model_dump(mode="json")
    rules = dumped.get("rules") or {}
    pub_meta = getattr(profile, "metadata", None)
    if pub_meta is None:
        pub_meta = _load_publisher_metadata_map(profiles_dir=base_dir).get(pid) or {}
    if not isinstance(pub_meta, dict):
        pub_meta = {}

    font_reg, font_bold = _ensure_pdf_fonts()
    page_w, page_h = A4  # 595.27 x 841.89 pt
    margin = 36.0
    content_w = page_w - 2 * margin

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(f"Specyfikacja techniczna - {pid}")
    c.setAuthor("Cradle Video Automation")

    # Colors
    c_slate_900 = colors.HexColor("#0F172A")
    c_slate_700 = colors.HexColor("#334155")
    c_slate_500 = colors.HexColor("#64748B")
    c_slate_200 = colors.HexColor("#E2E8F0")
    c_slate_100 = colors.HexColor("#F1F5F9")
    c_slate_50 = colors.HexColor("#F8FAFC")
    c_indigo = colors.HexColor("#4F46E5")
    c_emerald = colors.HexColor("#10B981")
    c_amber = colors.HexColor("#F59E0B")
    c_sky = colors.HexColor("#0284C7")

    pub_title = str(pub_meta.get("publisher_title") or "").strip()
    pub_format = str(pub_meta.get("publisher_format_name") or "").strip()
    brand_hex, monogram = _publisher_brand_style(pub_title, pid)
    c_brand = colors.HexColor(brand_hex)

    # ── 1. HEADER CARD ───────────────────────────────────────────────────────
    header_h = 104.0
    header_y = page_h - margin - header_h

    c.setFillColor(c_slate_900)
    c.roundRect(margin, header_y, content_w, header_h, 10, stroke=0, fill=1)
    # Top accent stripe
    c.setFillColor(c_brand)
    c.roundRect(margin, header_y + header_h - 6, content_w, 6, 3, stroke=0, fill=1)

    # Logo box (left inside header)
    logo_box_size = 64.0
    logo_x = margin + 16.0
    logo_y = header_y + (header_h - logo_box_size) / 2.0 - 2.0
    logo_path = get_profile_logo_path(pid, profiles_dir=base_dir)
    logo_drawn = False

    if logo_path is not None and logo_path.suffix.lower() in (".png", ".jpg", ".jpeg"):
        try:
            c.setFillColor(colors.white)
            c.roundRect(logo_x, logo_y, logo_box_size, logo_box_size, 8, stroke=0, fill=1)
            img_reader = ImageReader(str(logo_path))
            iw, ih = img_reader.getSize()
            pad = 6.0
            avail = logo_box_size - 2 * pad
            scale = min(avail / max(iw, 1), avail / max(ih, 1))
            dw, dh = iw * scale, ih * scale
            c.drawImage(
                img_reader,
                logo_x + (logo_box_size - dw) / 2.0,
                logo_y + (logo_box_size - dh) / 2.0,
                width=dw,
                height=dh,
                mask="auto",
            )
            logo_drawn = True
        except Exception as exc:
            logger.warning(f"⚠️ Could not embed logo image in PDF for '{pid}': {exc}")

    if not logo_drawn:
        c.setFillColor(c_brand)
        c.roundRect(logo_x, logo_y, logo_box_size, logo_box_size, 10, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont(font_bold, 22)
        c.drawCentredString(logo_x + logo_box_size / 2.0, logo_y + 23.0, monogram)

    # Header text
    text_x = logo_x + logo_box_size + 16.0
    text_max_w = content_w - (text_x - margin) - 16.0

    eyebrow = pub_title.upper() if pub_title else "BAZOWA SPECYFIKACJA TECHNICZNA"
    if pub_format:
        eyebrow = f"{eyebrow}  •  {pub_format.upper()}"
    c.setFillColor(colors.HexColor("#94A3B8"))
    c.setFont(font_bold, 8.5)
    c.drawString(text_x, header_y + header_h - 24.0, eyebrow[:85])

    desc_text = str(dumped.get("description") or pid)
    desc_lines = simpleSplit(desc_text, font_bold, 13, text_max_w)[:2]
    c.setFillColor(colors.white)
    c.setFont(font_bold, 13)
    cur_y = header_y + header_h - 42.0
    for line in desc_lines:
        c.drawString(text_x, cur_y, line)
        cur_y -= 16.0

    # Metadata pills row at bottom of header
    source_url = str((dumped.get("source") or {}).get("url") or "—")
    review_by = str((dumped.get("review") or {}).get("reviewed_on") or "—")
    version_str = str(dumped.get("version") or "1.0.0")
    meta_line = f"ID: {pid}   |   Wersja: {version_str}   |   Przegląd: {review_by}"
    c.setFillColor(colors.HexColor("#CBD5E1"))
    c.setFont(font_reg, 8.5)
    c.drawString(text_x, header_y + 22.0, meta_line[:95])

    if source_url and source_url != "—":
        c.setFillColor(colors.HexColor("#38BDF8"))
        c.setFont(font_reg, 7.8)
        url_display = f"Źródło: {source_url}"
        if len(url_display) > 85:
            url_display = url_display[:82] + "..."
        c.drawString(text_x, header_y + 10.0, url_display)

    # ── 2. TWO-COLUMN TECHNICAL PARAMETERS ───────────────────────────────────
    col_gap = 14.0
    col_w = (content_w - col_gap) / 2.0
    tech_top_y = header_y - 16.0
    tech_h = 212.0
    tech_y = tech_top_y - tech_h

    aspect_ratio = _infer_profile_aspect_ratio(rules)
    ref_w, ref_h = _parse_reference_dimensions(rules, aspect_ratio)

    dur_rule = rules.get("video.duration_s") or {}
    if dur_rule.get("from_order"):
        tol_f = dur_rule.get("tol_frames", 0)
        dur_str = f"Z zamówienia (±{tol_f} kl.)"
    elif dur_rule.get("equals") is not None:
        dur_str = f"{dur_rule['equals']} s"
    elif dur_rule.get("allowed"):
        dur_str = ", ".join(f"{v} s" for v in dur_rule["allowed"])
    else:
        dur_str = "Dowolny"

    vcodec_vals = _extract_rule_values(rules.get("video.codec"))
    pix_vals = _extract_rule_values(rules.get("video.pix_fmt"))
    vcodec_str = ", ".join(v.upper() for v in vcodec_vals) if vcodec_vals else "Nieokreślony"
    if pix_vals:
        vcodec_str += f" ({', '.join(pix_vals)})"

    video_rows = [
        ("Kontener", _format_container_names(_extract_rule_values(rules.get("container.format")))),
        ("Kodek wideo", vcodec_str),
        ("Rozdzielczości", ", ".join(_extract_rule_values(rules.get("video.resolution"))) or "Nieokreślona"),
        ("Proporcje", aspect_ratio),
        ("Klatkaż (FPS)", _format_fps_list(_extract_rule_values(rules.get("video.fps")))),
        ("Czas trwania", dur_str),
    ]

    sr_vals = _extract_rule_values(rules.get("audio.sample_rate_hz"))
    ch_vals = _extract_rule_values(rules.get("audio.channels"))
    lufs_rule = rules.get("audio.loudness.integrated") or {}
    peak_rule = rules.get("audio.true_peak_db") or {}

    lufs_target = lufs_rule.get("target")
    lufs_tol = lufs_rule.get("tol")
    lufs_str = f"{lufs_target} LUFS (±{lufs_tol} LU)" if lufs_target is not None else "Nieokreślona"
    peak_max = peak_rule.get("max")
    peak_str = f"max {peak_max} dBTP" if peak_max is not None else "Nieokreślony"

    audio_present_rule = rules.get("audio.present") or {}
    audio_present_str = "Wymagane" if audio_present_rule.get("equals") is True else "Opcjonalne"

    audio_rows = [
        ("Ścieżka audio", audio_present_str),
        ("Kodek audio", ", ".join(v.upper() for v in _extract_rule_values(rules.get("audio.codec"))) or "Nieokreślony"),
        ("Częstotliwość", ", ".join(f"{v} Hz" for v in sr_vals) or "48000 Hz"),
        ("Kanały", ", ".join(f"{v} (Stereo)" if str(v) == "2" else str(v) for v in ch_vals) or "2 (Stereo)"),
        ("Głośność (R128)", lufs_str),
        ("True Peak", peak_str),
    ]

    def _draw_param_card(x: float, title: str, accent: Any, rows: List[Tuple[str, str]]) -> None:
        c.setFillColor(c_slate_50)
        c.setStrokeColor(c_slate_200)
        c.setLineWidth(1)
        c.roundRect(x, tech_y, col_w, tech_h, 8, stroke=1, fill=1)

        # Card header bar
        c.setFillColor(colors.white)
        c.roundRect(x + 1, tech_y + tech_h - 32, col_w - 2, 31, 7, stroke=0, fill=1)
        c.setStrokeColor(c_slate_200)
        c.line(x, tech_y + tech_h - 32, x + col_w, tech_y + tech_h - 32)

        c.setFillColor(accent)
        c.circle(x + 14, tech_y + tech_h - 16, 4, stroke=0, fill=1)
        c.setFillColor(c_slate_900)
        c.setFont(font_bold, 10.5)
        c.drawString(x + 24, tech_y + tech_h - 20, title)

        row_y = tech_y + tech_h - 54
        row_step = 28.0
        for idx, (label, val) in enumerate(rows):
            if idx > 0:
                c.setStrokeColor(c_slate_200)
                c.setLineWidth(0.5)
                c.line(x + 12, row_y + 18, x + col_w - 12, row_y + 18)
            c.setFillColor(c_slate_500)
            c.setFont(font_reg, 8.5)
            c.drawString(x + 12, row_y + 4, label)

            c.setFillColor(c_slate_900)
            c.setFont(font_bold, 8.8)
            val_lines = simpleSplit(val, font_bold, 8.8, col_w - 115)
            c.drawRightString(x + col_w - 12, row_y + 4, val_lines[0] if val_lines else val)
            if len(val_lines) > 1:
                c.setFont(font_reg, 7.5)
                c.drawRightString(x + col_w - 12, row_y - 6, val_lines[1])
            row_y -= row_step

    _draw_param_card(margin, "Obraz i Kontener", c_indigo, video_rows)
    _draw_param_card(margin + col_w + col_gap, "Audio i Głośność", c_emerald, audio_rows)

    # ── 3. SAFE ZONES VECTOR DIAGRAM + TABLE ─────────────────────────────────
    sz_top_y = tech_y - 16.0
    footer_h = 28.0
    sz_y = margin + footer_h + 10.0
    sz_h = sz_top_y - sz_y

    c.setFillColor(colors.white)
    c.setStrokeColor(c_slate_200)
    c.setLineWidth(1)
    c.roundRect(margin, sz_y, content_w, sz_h, 8, stroke=1, fill=1)

    c.setFillColor(c_slate_900)
    c.setFont(font_bold, 11)
    c.drawString(margin + 14, sz_top_y - 22, f"Safe Zones i Kadrowanie ({aspect_ratio} — {ref_w}×{ref_h} px)")
    c.setStrokeColor(c_slate_200)
    c.line(margin, sz_top_y - 32, margin + content_w, sz_top_y - 32)

    # Left: Aspect-ratio vector canvas
    diag_area_x = margin + 16.0
    diag_area_y = sz_y + 26.0
    diag_area_w = 210.0
    diag_area_h = sz_h - 72.0

    ratio_val = ref_w / max(ref_h, 1)
    if diag_area_w / max(diag_area_h, 1) > ratio_val:
        frame_h = diag_area_h
        frame_w = frame_h * ratio_val
    else:
        frame_w = diag_area_w
        frame_h = frame_w / ratio_val

    frame_x = diag_area_x + (diag_area_w - frame_w) / 2.0
    frame_y = diag_area_y + (diag_area_h - frame_h) / 2.0

    # Outer video frame
    c.setFillColor(c_slate_900)
    c.setStrokeColor(c_slate_700)
    c.setLineWidth(1.2)
    c.rect(frame_x, frame_y, frame_w, frame_h, stroke=1, fill=1)

    # Subtle center crosshair
    c.saveState()
    c.setStrokeColor(colors.HexColor("#334155"))
    c.setLineWidth(0.5)
    c.setDash(2, 3)
    c.line(frame_x + frame_w / 2.0, frame_y, frame_x + frame_w / 2.0, frame_y + frame_h)
    c.line(frame_x, frame_y + frame_h / 2.0, frame_x + frame_w, frame_y + frame_h / 2.0)
    c.restoreState()

    safe_zones = dumped.get("safe_zones") or []
    for idx, zone in enumerate(safe_zones):
        if not isinstance(zone, dict):
            continue
        z_name = str(zone.get("name") or f"zone_{idx + 1}")
        is_margin = "top_pct" in zone

        if is_margin:
            top_p = float(zone.get("top_pct", 0.0))
            bot_p = float(zone.get("bottom_pct", 0.0))
            left_p = float(zone.get("left_pct", 0.0))
            right_p = float(zone.get("right_pct", 0.0))

            zx = frame_x + (left_p / 100.0) * frame_w
            zw = max(0.0, frame_w * (1.0 - (left_p + right_p) / 100.0))
            zy = frame_y + (bot_p / 100.0) * frame_h
            zh = max(0.0, frame_h * (1.0 - (top_p + bot_p) / 100.0))

            stroke_col = c_emerald if "title" in z_name.lower() else c_sky
            c.saveState()
            c.setStrokeColor(stroke_col)
            c.setLineWidth(1.4)
            c.setDash(4, 3)
            c.rect(zx, zy, zw, zh, stroke=1, fill=0)
            c.setFillColor(stroke_col)
            c.setFont(font_bold, 6.8)
            c.drawString(zx + 3, zy + zh - 9, z_name)
            c.restoreState()
        else:
            xp = float(zone.get("x_pct", 0.0))
            yp = float(zone.get("y_pct", 0.0))
            wp = float(zone.get("w_pct", 0.0))
            hp = float(zone.get("h_pct", 0.0))

            zx = frame_x + (xp / 100.0) * frame_w
            zw = (wp / 100.0) * frame_w
            zh = (hp / 100.0) * frame_h
            # ReportLab Y=0 is bottom; spec y_pct=0 is top
            zy = frame_y + frame_h - ((yp + hp) / 100.0) * frame_h

            c.saveState()
            c.setFillColor(c_amber)
            c.setFillAlpha(0.24)
            c.setStrokeColor(c_amber)
            c.setLineWidth(1.0)
            c.rect(zx, zy, zw, zh, stroke=1, fill=1)
            c.setFillAlpha(1.0)
            c.setFillColor(colors.HexColor("#FDE68A"))
            c.setFont(font_bold, 6.8)
            c.drawString(zx + 4, zy + 4, z_name)
            c.restoreState()

    # Legend under diagram
    c.setFont(font_reg, 7.5)
    c.setFillColor(c_slate_500)
    c.drawCentredString(
        diag_area_x + diag_area_w / 2.0,
        sz_y + 10.0,
        "Przerywana: strefa bezpieczna  |  Wypełnienie: nakładka UI/CTA",
    )

    # Right: Coordinates table (% and px)
    tbl_x = diag_area_x + diag_area_w + 18.0
    tbl_w = (margin + content_w - 14.0) - tbl_x
    tbl_top = sz_top_y - 44.0

    # Table header
    c.setFillColor(c_slate_100)
    c.roundRect(tbl_x, tbl_top - 20, tbl_w, 20, 4, stroke=0, fill=1)
    c.setFillColor(c_slate_700)
    c.setFont(font_bold, 8)
    c.drawString(tbl_x + 6, tbl_top - 13, "Strefa")
    c.drawString(tbl_x + 86, tbl_top - 13, "Współrzędne (%)")
    c.drawString(tbl_x + 182, tbl_top - 13, f"Piksele ({ref_w}×{ref_h})")

    row_y = tbl_top - 36.0
    if not safe_zones:
        c.setFillColor(c_slate_500)
        c.setFont(font_reg, 8.5)
        c.drawString(tbl_x + 6, row_y, "Brak zdefiniowanych stref safe zones dla tego profilu.")
    else:
        for zone in safe_zones[:7]:
            if not isinstance(zone, dict):
                continue
            z_name = str(zone.get("name") or "zone")
            if "top_pct" in zone:
                tp = float(zone.get("top_pct", 0.0))
                bp = float(zone.get("bottom_pct", 0.0))
                lp = float(zone.get("left_pct", 0.0))
                rp = float(zone.get("right_pct", 0.0))
                pct_str = f"T:{tp:g}% B:{bp:g}% L:{lp:g}% R:{rp:g}%"
                px_str = (
                    f"T:{round(tp / 100 * ref_h)} B:{round(bp / 100 * ref_h)} "
                    f"L:{round(lp / 100 * ref_w)} R:{round(rp / 100 * ref_w)}"
                )
            else:
                xp = float(zone.get("x_pct", 0.0))
                yp = float(zone.get("y_pct", 0.0))
                wp = float(zone.get("w_pct", 0.0))
                hp = float(zone.get("h_pct", 0.0))
                pct_str = f"X:{xp:g}% Y:{yp:g}% {wp:g}×{hp:g}%"
                px_str = (
                    f"X:{round(xp / 100 * ref_w)} Y:{round(yp / 100 * ref_h)} "
                    f"{round(wp / 100 * ref_w)}×{round(hp / 100 * ref_h)}"
                )

            c.setFillColor(c_slate_900)
            c.setFont(font_bold, 8)
            c.drawString(tbl_x + 6, row_y, z_name[:16])

            c.setFillColor(c_slate_700)
            c.setFont(font_reg, 7.6)
            c.drawString(tbl_x + 86, row_y, pct_str)
            c.drawString(tbl_x + 182, row_y, px_str)

            c.setStrokeColor(c_slate_200)
            c.setLineWidth(0.5)
            c.line(tbl_x, row_y - 7, tbl_x + tbl_w, row_y - 7)
            row_y -= 24.0

    # ── 4. FOOTER ────────────────────────────────────────────────────────────
    sha_short = (getattr(loaded, "sha256", "") or "")[:12]
    gen_ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    c.setFillColor(c_slate_500)
    c.setFont(font_reg, 7.5)
    c.drawString(margin, margin + 8, f"Cradle Video Automation  •  Karta specyfikacji technicznej  •  Wygenerowano: {gen_ts}")
    if sha_short:
        c.drawRightString(margin + content_w, margin + 8, f"SHA-256: {sha_short}")

    c.showPage()
    c.save()
    return buf.getvalue()


def _apply_list_rule_override(
    rules: Dict[str, Any],
    rule_key: str,
    values: Any,
    default_on_missing: str = "fail",
) -> None:
    if values is None:
        return
    if not isinstance(values, list):
        raise SpecProfileValidationError(f"Reguła '{rule_key}' musi być listą wartości.")
    cleaned = [str(v).strip() for v in values if str(v).strip()]
    if not cleaned:
        raise SpecProfileValidationError(f"Reguła '{rule_key}' wymaga co najmniej jednej wartości.")

    rule = dict(rules.get(rule_key) or {"strength": "required", "on_missing": default_on_missing})
    rule.pop("equals", None)
    rule.pop("allowed", None)
    if len(cleaned) == 1:
        rule["equals"] = cleaned[0]
    else:
        rule["allowed"] = cleaned
    rules[rule_key] = rule


def create_custom_profile(
    payload: Dict[str, Any],
    profiles_dir: Optional[Path] = None,
    publisher_aliases: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Clone a base spec profile, apply custom overrides, validate against Profile schema,
    write atomically to disk, reload registry, and return the new ProfileOption dict.
    """
    if not isinstance(payload, dict):
        raise SpecProfileValidationError("Payload musi być obiektem JSON.")

    profile_id = _validate_profile_id(payload.get("profile_id"))

    base_dir = (
        Path(profiles_dir) if profiles_dir is not None else Path(settings.spec_profiles_dir)
    ).resolve()
    base_dir.mkdir(parents=True, exist_ok=True)

    target_path = (base_dir / f"{profile_id}.yaml").resolve()
    if target_path.parent != base_dir or not target_path.is_relative_to(base_dir):
        raise SpecProfileValidationError("Docelowa ścieżka pliku wykracza poza katalog profili.")

    overwrite = bool(payload.get("overwrite", False))
    registry = _load_registry(profiles_dir=base_dir)

    if target_path.exists() and not overwrite:
        raise SpecProfileConflictError(f"Profil '{profile_id}' już istnieje.")
    if registry is not None and registry.contains(profile_id) and not overwrite and not target_path.exists():
        raise SpecProfileConflictError(f"Profil '{profile_id}' już istnieje w rejestrze.")

    base_profile_id = str(payload.get("base_profile_id") or "digital.olv.16x9").strip()
    if registry is None or not registry.contains(base_profile_id):
        raise SpecProfileNotFoundError(f"Profil bazowy '{base_profile_id}' nie został znaleziony.")

    from engine.presenter import present_profile
    from engine.schema import Profile

    base_loaded = registry.get(base_profile_id)
    cloned: Dict[str, Any] = base_loaded.profile.model_dump(mode="json")

    cloned["profile_id"] = profile_id

    desc_val = payload.get("description") if payload.get("description") is not None else payload.get("name")
    if desc_val is not None:
        cloned["description"] = str(desc_val).strip()

    if "source_url" in payload:
        raw_url = payload.get("source_url")
        cleaned_url = str(raw_url).strip() if raw_url is not None else ""
        cloned["source"] = {"url": cleaned_url or None, "files": []}
    else:
        cloned.setdefault("source", {"url": None, "files": []})["files"] = []

    review_section = dict(cloned.get("review") or {})
    raw_review_by = payload.get("review_by")
    if raw_review_by is not None and str(raw_review_by).strip():
        review_section["reviewed_on"] = str(raw_review_by).strip()
    else:
        review_section["reviewed_on"] = date.today().isoformat()
    cloned["review"] = review_section

    # Publisher metadata (Cradle matching)
    raw_meta = payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}
    pub_title = raw_meta.get("publisher_title") if raw_meta.get("publisher_title") is not None else payload.get("publisher_title")
    pub_format = raw_meta.get("publisher_format_name") if raw_meta.get("publisher_format_name") is not None else payload.get("publisher_format_name")
    raw_aliases = (
        publisher_aliases
        if publisher_aliases is not None
        else (
            raw_meta.get("publisher_aliases")
            if raw_meta.get("publisher_aliases") is not None
            else payload.get("publisher_aliases")
        )
    )

    meta_dict: Dict[str, Any] = {}
    if isinstance(pub_title, str) and pub_title.strip():
        meta_dict["publisher_title"] = pub_title.strip()
    if isinstance(pub_format, str) and pub_format.strip():
        meta_dict["publisher_format_name"] = pub_format.strip()
    if raw_aliases is not None:
        if not isinstance(raw_aliases, (list, tuple)):
            raise SpecProfileValidationError("Pole 'publisher_aliases' musi być listą tekstów.")
        cleaned_aliases: List[str] = []
        seen_aliases = set()
        for item in raw_aliases:
            if isinstance(item, str) and item.strip():
                alias = item.strip()
                if alias.lower() not in seen_aliases:
                    seen_aliases.add(alias.lower())
                    cleaned_aliases.append(alias)
        if cleaned_aliases:
            meta_dict["publisher_aliases"] = cleaned_aliases

    if meta_dict and "metadata" in Profile.model_fields:
        cloned["metadata"] = meta_dict

    # Technical rule overrides
    rules = dict(cloned.get("rules") or {})
    payload_rules = payload.get("rules") if isinstance(payload.get("rules"), dict) else {}

    res_override = payload.get("resolutions")
    if res_override is None and isinstance(payload_rules.get("video.resolution"), dict):
        res_override = _extract_rule_values(payload_rules.get("video.resolution"))
    _apply_list_rule_override(rules, "video.resolution", res_override)

    fps_override = payload.get("fps")
    if fps_override is None and isinstance(payload_rules.get("video.fps"), dict):
        fps_override = _extract_rule_values(payload_rules.get("video.fps"))
    _apply_list_rule_override(rules, "video.fps", fps_override)

    container_override = payload.get("container_formats")
    if container_override is None and isinstance(payload_rules.get("container.format"), dict):
        container_override = _extract_rule_values(payload_rules.get("container.format"))
    _apply_list_rule_override(rules, "container.format", container_override)

    vcodec_override = payload.get("video_codecs")
    if vcodec_override is None and isinstance(payload_rules.get("video.codec"), dict):
        vcodec_override = _extract_rule_values(payload_rules.get("video.codec"))
    _apply_list_rule_override(rules, "video.codec", vcodec_override)

    acodec_override = payload.get("audio_codecs")
    if acodec_override is None and isinstance(payload_rules.get("audio.codec"), dict):
        acodec_override = _extract_rule_values(payload_rules.get("audio.codec"))
    _apply_list_rule_override(rules, "audio.codec", acodec_override, default_on_missing="review")

    loudness_rule_in = payload_rules.get("audio.loudness.integrated") if isinstance(payload_rules.get("audio.loudness.integrated"), dict) else {}
    lufs_target = payload.get("loudness_target") if payload.get("loudness_target") is not None else loudness_rule_in.get("target")
    lufs_tol = payload.get("loudness_tol") if payload.get("loudness_tol") is not None else loudness_rule_in.get("tol")
    if lufs_target is not None or lufs_tol is not None:
        l_rule = dict(rules.get("audio.loudness.integrated") or {"measure": "ebu_r128", "measurement_margin": 0.5, "strength": "required", "on_missing": "review"})
        try:
            if lufs_target is not None:
                l_rule["target"] = float(lufs_target)
            if lufs_tol is not None:
                l_rule["tol"] = float(lufs_tol)
            if "measurement_margin" in l_rule and l_rule["measurement_margin"] is not None:
                l_rule["measurement_margin"] = float(l_rule["measurement_margin"])
        except (TypeError, ValueError) as exc:
            raise SpecProfileValidationError(f"Nieprawidłowa wartość głośności LUFS: {exc}") from exc
        rules["audio.loudness.integrated"] = l_rule

    peak_rule_in = payload_rules.get("audio.true_peak_db") if isinstance(payload_rules.get("audio.true_peak_db"), dict) else {}
    peak_max = payload.get("true_peak_max") if payload.get("true_peak_max") is not None else peak_rule_in.get("max")
    if peak_max is not None:
        p_rule = dict(rules.get("audio.true_peak_db") or {"measure": "ebu_r128", "measurement_margin": 0.3, "strength": "required", "on_missing": "review"})
        try:
            p_rule["max"] = float(peak_max)
            if "measurement_margin" in p_rule and p_rule["measurement_margin"] is not None:
                p_rule["measurement_margin"] = float(p_rule["measurement_margin"])
        except (TypeError, ValueError) as exc:
            raise SpecProfileValidationError(f"Nieprawidłowa wartość True Peak: {exc}") from exc
        rules["audio.true_peak_db"] = p_rule

    cloned["rules"] = rules

    # Safe zones override (strict float percentages 0..100)
    if "safe_zones" in payload and payload["safe_zones"] is not None:
        raw_zones = payload["safe_zones"]
        if not isinstance(raw_zones, list):
            raise SpecProfileValidationError("Pole 'safe_zones' musi być listą.")
        converted_zones: List[Dict[str, Any]] = []
        for idx, z in enumerate(raw_zones):
            if not isinstance(z, dict):
                raise SpecProfileValidationError(f"Strefa safe_zones[{idx}] musi być obiektem.")
            zone_out: Dict[str, Any] = {"name": str(z.get("name") or "").strip()}
            margin_keys = ("top_pct", "bottom_pct", "left_pct", "right_pct")
            rect_keys = ("x_pct", "y_pct", "w_pct", "h_pct")
            has_margin = any(k in z and z[k] is not None for k in margin_keys)
            has_rect = any(k in z and z[k] is not None for k in rect_keys)
            try:
                if has_margin:
                    for k in margin_keys:
                        if k in z and z[k] is not None:
                            zone_out[k] = float(z[k])
                if has_rect:
                    for k in rect_keys:
                        if k in z and z[k] is not None:
                            zone_out[k] = float(z[k])
            except (TypeError, ValueError) as exc:
                raise SpecProfileValidationError(f"Nieprawidłowa wartość liczbowana w safe_zones[{idx}]: {exc}") from exc
            converted_zones.append(zone_out)
        cloned["safe_zones"] = converted_zones

    try:
        validated = Profile.model_validate(cloned)
    except ValidationError as exc:
        raise SpecProfileValidationError(f"Walidacja schematu profilu nie powiodła się: {exc}") from exc

    serialized = validated.model_dump(mode="json")
    yaml_body = yaml.safe_dump(serialized, sort_keys=False, allow_unicode=True)

    header_comments: List[str] = []
    if meta_dict and "metadata" not in Profile.model_fields:
        if "publisher_title" in meta_dict:
            header_comments.append(f"# publisher_title: {meta_dict['publisher_title']}")
        if "publisher_format_name" in meta_dict:
            header_comments.append(f"# publisher_format_name: {meta_dict['publisher_format_name']}")
        if "publisher_aliases" in meta_dict:
            header_comments.append(f"# publisher_aliases: {', '.join(meta_dict['publisher_aliases'])}")

    yaml_text = ("\n".join(header_comments) + "\n" + yaml_body) if header_comments else yaml_body

    fd, tmp_name = tempfile.mkstemp(dir=base_dir, prefix=f".{profile_id}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(yaml_text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    if meta_dict or overwrite:
        _save_publisher_metadata_entry(profile_id, meta_dict, profiles_dir=base_dir)

    if meta_dict.get("publisher_title"):
        try:
            from services.publisher_service import record_observed_publisher_to_sqlite

            record_observed_publisher_to_sqlite(
                meta_dict["publisher_title"],
                source="spec_profile",
                default_profile_id=profile_id,
            )
        except Exception as db_exc:
            logger.debug(f"Could not sync custom profile publisher to SQLite: {db_exc}")

    reload_registry(profiles_dir=base_dir)
    return present_profile(validated).model_dump(mode="json")


def _resolve_media_binary(configured_path: Optional[str], default_name: str) -> Optional[Path]:
    """Resolve ffprobe/ffmpeg to an executable absolute Path (avoiding bare-name stat failures)."""
    candidates: List[Path] = []
    if configured_path and isinstance(configured_path, str) and configured_path.strip():
        raw = configured_path.strip()
        p = Path(raw)
        if p.is_absolute():
            candidates.append(p)
        which_hit = shutil.which(raw)
        if which_hit:
            candidates.append(Path(which_hit))

    which_default = shutil.which(default_name)
    if which_default:
        candidates.append(Path(which_default))

    exe_sibling = Path(sys.executable).parent / default_name
    candidates.append(exe_sibling)

    for cand in candidates:
        try:
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
        except OSError:
            continue
    return None


def _sanitize_error_reason(raw_reason: str) -> str:
    """Strip filesystem paths so error details are safe to display in UI."""
    cleaned = re.sub(r"(?:/[^\s:;,'\")]+)+", "[ścieżka]", raw_reason)
    cleaned = re.sub(r"[A-Za-z]:\\[^\s:;,'\")]+", "[ścieżka]", cleaned)
    return cleaned.strip()


def _build_error_report(profile_id: Optional[str], reason: Optional[str] = None) -> Dict[str, Any]:
    """Construct a valid Polish HumanVerdictReport with ERROR status."""
    from engine.presenter import present_verdict
    from engine.schema import Verdict, VerdictStatus

    safe_pid = profile_id.strip() if isinstance(profile_id, str) and profile_id.strip() else None
    verdict = Verdict(
        verdict=VerdictStatus.ERROR,
        flags=[],
        profile_id=safe_pid,
        profile_sha256=None,
        checks=[],
    )
    report = present_verdict(verdict, profile=None).model_dump(mode="json")
    if reason:
        safe_reason = _sanitize_error_reason(reason)
        if safe_reason:
            report["summary"] = f"{report['summary']} (Szczegóły: {safe_reason})"
    return report


def _normalize_container_format_fact(
    fact_set: Any,
    file_path: str,
    allowed_containers: Optional[List[str]] = None,
) -> Any:
    """
    Normalize comma-separated ffprobe container format names (e.g. 'mov,mp4,m4a,3gp,3g2,mj2')
    to a single canonical container token matching the file extension or profile's allowed list.
    """
    facts = getattr(fact_set, "facts", None)
    if not isinstance(facts, dict):
        return fact_set

    raw_fmt = facts.get("container.format")
    if not isinstance(raw_fmt, str) or "," not in raw_fmt:
        return fact_set

    tokens = [tok.strip().lower() for tok in raw_fmt.split(",") if tok.strip()]
    if not tokens:
        return fact_set

    ext_tok = Path(file_path).suffix.lstrip(".").lower()
    allowed_norm = {c.strip().lower() for c in (allowed_containers or []) if isinstance(c, str) and c.strip()}

    # Base profiles (e.g. digital.olv.16x9) expect the raw ffprobe string directly
    if raw_fmt.strip().lower() in allowed_norm:
        return fact_set

    chosen: Optional[str] = None
    if ext_tok and ext_tok in tokens:
        chosen = ext_tok
    elif allowed_norm:
        for tok in tokens:
            if tok in allowed_norm:
                chosen = tok
                break
    if chosen is None:
        chosen = tokens[0]

    updated_facts = dict(facts)
    updated_facts["container.format"] = chosen
    if hasattr(fact_set, "model_copy"):
        return fact_set.model_copy(update={"facts": updated_facts})
    fact_set.facts = updated_facts
    return fact_set


_VERBOSE_CHECK_PREFIXES = (
    "Parametr spełnia wymóg specyfikacji profilu (",
    "Wartość parametru przekracza limit lub nie spełnia wymogu specyfikacji profilu (",
    "Parametr spełnia wymóg ze zlecenia produkcyjnego (",
    "Wartość parametru nie spełnia wymogu ze zlecenia produkcyjnego (",
)


def _clean_check_item_description(text: str) -> str:
    """Strip repetitive Polish boilerplate prefix and outer parentheses from check item descriptions."""
    cleaned = (text or "").strip()
    for prefix in _VERBOSE_CHECK_PREFIXES:
        if cleaned.startswith(prefix):
            inner = cleaned[len(prefix) :]
            if inner.endswith(")."):
                return inner[:-2].strip()
            if inner.endswith(")"):
                return inner[:-1].strip()
    return text


def sync_job_publisher_from_profile(
    job: Any,
    profile_id: Optional[str],
    *,
    db: Any = None,
    profiles_dir: Optional[Path] = None,
    commit: bool = False,
) -> Optional[str]:
    """
    If `job.publisher` is empty and `profile_id` maps to a known publisher (from
    emea_catalog.yaml, publisher_metadata.json, or custom YAML), populate `job.publisher`
    (and `job.publisher_format` if empty) and register the publisher in SQLite `publishers`.
    """
    if job is None or not isinstance(profile_id, str) or not profile_id.strip():
        return None
    try:
        from services.publisher_service import (
            clean_publisher_value,
            resolve_profile_publisher,
            upsert_publisher_in_db,
        )

        p_pub, p_fmt = resolve_profile_publisher(profile_id.strip(), profiles_dir=profiles_dir)
        if not p_pub:
            return None

        existing_pub = clean_publisher_value(getattr(job, "publisher", None))
        existing_fmt = clean_publisher_value(getattr(job, "publisher_format", None))
        was_empty = existing_pub is None

        if was_empty:
            job.publisher = p_pub
        if existing_fmt is None and p_fmt:
            job.publisher_format = p_fmt

        if db is not None:
            upsert_publisher_in_db(
                db,
                existing_pub or p_pub,
                source="spec_profile",
                default_profile_id=profile_id.strip(),
                increment_jobs=1 if was_empty else 0,
                commit=commit,
            )
        return job.publisher
    except Exception as exc:
        logger.debug(f"Could not sync job publisher from profile '{profile_id}': {exc}")
        return None


_BROADCAST_OR_STRICT_CTV_MARKERS = (
    ".tv.",
    ".hd.",
    "broadcast",
    "bvod",
    "clearcast",
    "netflix",
    "disney_plus",
    "amazon_prime",
    "hbo_max",
    "ctv_disney",
    "alphonso",
)

_DIGITAL_SOCIAL_PREFIXES = (
    "google.youtube.",
    "google.performance_max",
    "google.pmax.",
    "meta.",
    "tiktok.",
    "linkedin.",
    "pinterest.",
    "snapchat.",
    "x.",
    "digital.",
    "social.",
    "custom.",
)


def _is_digital_social_audio_advisory_profile(
    profile_id: str,
    dumped_prof: Dict[str, Any],
) -> bool:
    """
    Return True for Digital/Social/OLV profiles where LUFS and non-clipping True Peak
    (<= 0.0 dBTP) are advisory recommendations rather than hard Broadcast/CALM specs.
    """
    pid = (profile_id or "").strip().lower()
    if not pid:
        return False
    if any(marker in pid for marker in _BROADCAST_OR_STRICT_CTV_MARKERS):
        return False
    if not any(pid.startswith(prefix) for prefix in _DIGITAL_SOCIAL_PREFIXES):
        return False

    rules = dumped_prof.get("rules") or {}
    lufs_rule = rules.get("audio.loudness.integrated") or {}
    target = lufs_rule.get("target")
    if isinstance(target, (int, float)) and not isinstance(target, bool) and float(target) <= -20.0:
        # EBU R128 (-23 LUFS) / CALM (-24 LKFS) remain strict
        return False
    return True


def _recompute_report_summary(report: Dict[str, Any]) -> None:
    """Recompute verdict, status_label, and summary from failed_items and review_items."""
    failed_items = report.get("failed_items") or []
    review_items = report.get("review_items") or []
    if failed_items:
        report["verdict"] = "FAIL"
        report["status_label"] = "Niezgodny ze specyfikacją"
        err_word = _baseline_pl_noun(len(failed_items), "błąd", "błędy", "błędów")
        if review_items:
            rev_word = _baseline_pl_noun(len(review_items), "uwagę", "uwagi", "uwag")
            report["summary"] = (
                f"Plik nie spełnia wymagań specyfikacji: wykryto {len(failed_items)} {err_word} "
                f"oraz {len(review_items)} {rev_word} do weryfikacji."
            )
        else:
            report["summary"] = (
                f"Plik nie spełnia wymagań specyfikacji: wykryto {len(failed_items)} {err_word}."
            )
    elif review_items:
        report["verdict"] = "REVIEW"
        report["status_label"] = "Wymaga weryfikacji"
        rev_word = _baseline_pl_noun(len(review_items), "uwaga", "uwagi", "uwag")
        report["summary"] = (
            f"Plik wymaga ręcznej weryfikacji: {len(review_items)} {rev_word} do weryfikacji."
        )


def _apply_digital_social_audio_policy(report: Dict[str, Any]) -> None:
    """
    For Digital/Social/OLV profiles:
    - audio.loudness.integrated failure -> REVIEW (advisory normalization target)
    - audio.true_peak_db in (-1.0, +1.0] dBTP -> REVIEW (inter-sample peaks, usually non-blocking)
    - audio.true_peak_db > +1.0 dBTP -> remains FAIL (severe digital clipping > +1.0 dBTP)
    """
    failed_items = report.get("failed_items")
    if not isinstance(failed_items, list) or not failed_items:
        return

    review_items = list(report.get("review_items") or [])
    remaining_failed: List[Dict[str, Any]] = []
    changed = False

    for item in failed_items:
        if not isinstance(item, dict):
            remaining_failed.append(item)
            continue
        rule_id = item.get("rule_id")
        measured = item.get("measured")
        if rule_id == "audio.loudness.integrated":
            changed = True
            updated = dict(item)
            updated["status"] = "REVIEW"
            updated["status_label"] = "Do weryfikacji"
            updated["strength"] = "review"
            desc = str(updated.get("description") or "").strip()
            note = "Zalecany cel normalizacji platformy digital/social — zazwyczaj nie blokuje emisji (zweryfikuj ze specyfikacją w Cradle)"
            updated["description"] = f"{desc} — {note}" if desc else note
            review_items.append(updated)
        elif (
            rule_id == "audio.true_peak_db"
            and isinstance(measured, (int, float))
            and not isinstance(measured, bool)
        ):
            if float(measured) <= 1.0:
                changed = True
                updated = dict(item)
                updated["status"] = "REVIEW"
                updated["status_label"] = "Do weryfikacji"
                updated["strength"] = "review"
                desc = str(updated.get("description") or "").strip()
                note = "Przekroczony zalecany zapas True Peak (możliwe szczyty międzypróbkowe) — zazwyczaj nie blokuje emisji digital/YouTube; zalecany odsłuch"
                updated["description"] = f"{desc} — {note}" if desc else note
                review_items.append(updated)
            else:
                changed = True
                updated = dict(item)
                desc = str(updated.get("description") or "").strip()
                note = "Silny przester cyfrowy powyżej +1.0 dBTP"
                updated["description"] = f"{desc} — {note}" if desc else note
                remaining_failed.append(updated)
        else:
            remaining_failed.append(item)

    if not changed:
        return

    report["failed_items"] = remaining_failed
    report["review_items"] = review_items
    if report.get("verdict") == "FAIL":
        _recompute_report_summary(report)


def _apply_non_skippable_ctv_duration_review(report: Dict[str, Any], profile_id: str) -> None:
    """
    For google.youtube.non_skippable.16x9, 16-30s spots are allowed only for CTV
    in 16:9 landscape orientation, so promote passing duration_s > 15.0 to REVIEW.
    """
    if profile_id != "google.youtube.non_skippable.16x9":
        return
    passed_items = report.get("passed_items")
    if not isinstance(passed_items, list) or not passed_items:
        return

    review_items = list(report.get("review_items") or [])
    remaining_passed: List[Dict[str, Any]] = []
    changed = False
    note = "Długość 16–30 s dozwolona wyłącznie dla emisji CTV w orientacji poziomej 16:9 — potwierdź zakup mediowy"

    for item in passed_items:
        if (
            isinstance(item, dict)
            and item.get("rule_id") == "video.duration_s"
            and isinstance(item.get("measured"), (int, float))
            and not isinstance(item.get("measured"), bool)
            and 15.0 < float(item["measured"]) <= 30.0
        ):
            changed = True
            updated = dict(item)
            updated["status"] = "REVIEW"
            updated["status_label"] = "Do weryfikacji"
            updated["strength"] = "review"
            desc = str(updated.get("description") or "").strip()
            updated["description"] = f"{desc} — {note}" if desc else note
            review_items.append(updated)
        else:
            remaining_passed.append(item)

    if not changed:
        return

    report["passed_items"] = remaining_passed
    report["review_items"] = review_items
    if report.get("verdict") in ("PASS", "FAIL", "REVIEW"):
        _recompute_report_summary(report)


def annotate_acceptance_audio_origin(
    report: Dict[str, Any],
    acceptance_lufs: Optional[float] = None,
    acceptance_true_peak_db: Optional[float] = None,
) -> None:
    """
    Annotate REVIEW/FAIL audio items when the same loudness or true peak level
    was already present in the Acceptance file (difference <= 0.1 dB/LU).
    """
    if not isinstance(report, dict):
        return
    if acceptance_lufs is None and acceptance_true_peak_db is None:
        return

    origin_note = "taki sam poziom występował już w pliku Acceptance (kwestia mastera, nie eksportu Emission)"
    for section in ("failed_items", "review_items"):
        items = report.get(section)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            rule_id = item.get("rule_id")
            measured = item.get("measured")
            if not isinstance(measured, (int, float)) or isinstance(measured, bool):
                continue
            ref_val: Optional[float] = None
            if rule_id == "audio.loudness.integrated" and acceptance_lufs is not None:
                ref_val = float(acceptance_lufs)
            elif rule_id == "audio.true_peak_db" and acceptance_true_peak_db is not None:
                ref_val = float(acceptance_true_peak_db)
            if ref_val is not None and abs(float(measured) - ref_val) <= 0.1:
                desc = str(item.get("description") or "").strip()
                if origin_note not in desc:
                    item["description"] = f"{desc} — {origin_note}" if desc else origin_note


def _baseline_pl_noun(count: int, singular: str, plural_few: str, plural_many: str) -> str:
    if count == 1:
        return singular
    if 2 <= count % 10 <= 4 and not (12 <= count % 100 <= 14):
        return plural_few
    return plural_many


def _apply_baseline_audio_review_fallback(report: Dict[str, Any]) -> None:
    """
    For inferred_campaign_baseline profiles without an official spec_url,
    downgrade LUFS and non-clipping True Peak (<= 0.0 dBTP) failures to REVIEW
    with a note that the threshold comes from the default Digital/TV template.
    """
    failed_items = report.get("failed_items")
    if not isinstance(failed_items, list) or not failed_items:
        return

    review_items = list(report.get("review_items") or [])
    remaining_failed: List[Dict[str, Any]] = []
    moved_any = False
    note = "Próg pochodzi z domyślnego szablonu Digital/TV i wymaga weryfikacji ze specyfikacją w Cradle."

    for item in failed_items:
        if not isinstance(item, dict):
            remaining_failed.append(item)
            continue
        rule_id = item.get("rule_id")
        measured = item.get("measured")
        is_lufs = rule_id == "audio.loudness.integrated"
        is_non_clipping_tp = (
            rule_id == "audio.true_peak_db"
            and isinstance(measured, (int, float))
            and not isinstance(measured, bool)
            and float(measured) <= 0.0
        )
        if is_lufs or is_non_clipping_tp:
            moved_any = True
            updated = dict(item)
            updated["status"] = "REVIEW"
            updated["status_label"] = "Do weryfikacji"
            updated["strength"] = "review"
            desc = str(updated.get("description") or "").strip()
            updated["description"] = f"{desc} — {note}" if desc else note
            review_items.append(updated)
        else:
            remaining_failed.append(item)

    if not moved_any:
        return

    report["failed_items"] = remaining_failed
    report["review_items"] = review_items
    if not remaining_failed and review_items and report.get("verdict") == "FAIL":
        report["verdict"] = "REVIEW"
        report["status_label"] = "Wymaga weryfikacji"
        rev_word = _baseline_pl_noun(len(review_items), "uwaga", "uwagi", "uwag")
        report["summary"] = (
            f"Plik wymaga ręcznej weryfikacji: {len(review_items)} {rev_word} do weryfikacji."
        )
    elif remaining_failed and report.get("verdict") == "FAIL":
        err_word = _baseline_pl_noun(len(remaining_failed), "błąd", "błędy", "błędów")
        rev_word = _baseline_pl_noun(len(review_items), "uwagę", "uwagi", "uwag")
        report["summary"] = (
            f"Plik nie spełnia wymagań specyfikacji: wykryto {len(remaining_failed)} {err_word} "
            f"oraz {len(review_items)} {rev_word} do weryfikacji."
        )


def evaluate_emission_file(
    file_path: str,
    profile_id: str,
    expected_duration_s: Optional[float] = None,
    *,
    profiles_dir: Optional[Path] = None,
    job: Any = None,
    db: Any = None,
    acceptance_lufs: Optional[float] = None,
    acceptance_true_peak_db: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Evaluate an emission video file against a spec-qa-engine profile and return
    a serialized HumanVerdictReport dictionary.
    """
    try:
        from domains.video.extractor import VideoExtractor, VideoExtractorConfig
        from engine.presenter import present_verdict
        from engine.runner import QAEngine
        from engine.schema import Domain, OrderContext, VerdictStatus

        registry = _load_registry(profiles_dir=profiles_dir)
        if registry is None:
            logger.error(f"❌ Spec QA ERROR for profile '{profile_id}': ProfileRegistry unavailable.")
            return _build_error_report(profile_id, reason="Katalog profili specyfikacji jest niedostępny.")

        loaded_profile = registry.get(profile_id).profile if registry.contains(profile_id) else None
        allowed_containers: List[str] = []
        dumped_prof: Dict[str, Any] = {}
        if loaded_profile is not None and hasattr(loaded_profile, "model_dump"):
            dumped_prof = loaded_profile.model_dump(mode="json")
            allowed_containers = _extract_rule_values(
                (dumped_prof.get("rules") or {}).get("container.format")
            )

        if loaded_profile is not None or profile_id:
            sync_job_publisher_from_profile(
                job,
                profile_id,
                db=db,
                profiles_dir=profiles_dir,
                commit=False,
            )

        order_context: Optional[OrderContext] = None
        if expected_duration_s is not None and not isinstance(expected_duration_s, bool):
            dur_val = float(expected_duration_s)
            if dur_val > 0.0:
                order_context = OrderContext(values={"video.duration_s": dur_val})

        ffprobe_bin = _resolve_media_binary(getattr(settings, "ffprobe_path", None), "ffprobe")
        ffmpeg_bin = _resolve_media_binary(getattr(settings, "ffmpeg_path", None), "ffmpeg")

        extractor = VideoExtractor(
            VideoExtractorConfig(
                ffprobe_bin=ffprobe_bin,
                ffmpeg_bin=ffmpeg_bin,
            )
        )
        orig_extract = extractor.extract

        def _extract_normalized(target_path: str) -> Any:
            fact_set = orig_extract(target_path)
            return _normalize_container_format_fact(
                fact_set, target_path, allowed_containers=allowed_containers
            )

        extractor.extract = _extract_normalized  # type: ignore[method-assign]
        engine = QAEngine(registry, {Domain.VIDEO: extractor})

        verdict = engine.evaluate_file(
            file_path,
            profile_id,
            evaluation_date=date.today(),
            order_context=order_context,
        )

        report = present_verdict(verdict, profile=loaded_profile).model_dump(mode="json")

        for section in ("failed_items", "review_items", "passed_items", "info_items"):
            items = report.get(section)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and isinstance(item.get("description"), str):
                        item["description"] = _clean_check_item_description(item["description"])

        pub_meta = _load_publisher_metadata_map(profiles_dir=profiles_dir).get(profile_id) or {}
        if not isinstance(pub_meta, dict):
            pub_meta = {}
        raw_source_url = (
            (dumped_prof.get("source") or {}).get("url")
            or pub_meta.get("source_url")
            or ""
        )
        candidate_url = str(raw_source_url).strip()
        source_url = candidate_url if is_valid_public_spec_url(candidate_url) else ""
        report["source_url"] = source_url or None
        report["source_verified"] = bool(source_url)

        profile_source_type = (
            str(
                (dumped_prof.get("metadata") or {}).get("source_type")
                or pub_meta.get("source_type")
                or (
                    "inferred_campaign_baseline"
                    if (dumped_prof.get("review") or {}).get("reviewed_by")
                    == "inferred_campaign_baseline"
                    else ""
                )
            ).strip()
            or None
        )
        report["profile_source_type"] = profile_source_type
        if profile_source_type == "inferred_campaign_baseline" and not source_url:
            _apply_baseline_audio_review_fallback(report)
        elif _is_digital_social_audio_advisory_profile(profile_id, dumped_prof):
            _apply_digital_social_audio_policy(report)
        _apply_non_skippable_ctv_duration_review(report, profile_id)
        annotate_acceptance_audio_origin(
            report,
            acceptance_lufs=acceptance_lufs,
            acceptance_true_peak_db=acceptance_true_peak_db,
        )
        if source_url and isinstance(report.get("flags"), list):
            report["flags"] = [
                flag
                for flag in report["flags"]
                if not (isinstance(flag, dict) and flag.get("code") == "SPEC_HASH_UNVERIFIED")
            ]

        if report.get("verdict") == VerdictStatus.ERROR.value:
            err_detail = getattr(verdict, "error_message", None)
            if not err_detail:
                try:
                    diag_facts = extractor.extract(file_path)
                    if diag_facts.extraction_errors:
                        err_detail = "; ".join(diag_facts.extraction_errors)
                except Exception as diag_exc:
                    err_detail = type(diag_exc).__name__

            safe_detail = _sanitize_error_reason(str(err_detail or "Nieznany błąd ekstrakcji/profilu"))
            logger.error(
                f"❌ Spec QA ERROR for profile '{profile_id}': {safe_detail}"
            )
            report["summary"] = f"{report['summary']} (Szczegóły: {safe_detail})"

        return report
    except Exception as exc:
        logger.error(f"❌ Spec QA evaluation failed for profile '{profile_id}': {exc}", exc_info=True)
        return _build_error_report(profile_id, reason=type(exc).__name__)
