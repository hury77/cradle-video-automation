"""
New Video Compare - Spec QA Service
Integrates offline spec-qa-engine for technical specification validation of emission assets.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import sys
import tempfile
import threading
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml
from pydantic import ValidationError

from config import settings

logger = logging.getLogger(__name__)

_REGISTRY_LOCK = threading.Lock()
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


def _aspect_matches(aspect_str: str, width: int, height: int) -> bool:
    """Check whether width x height matches an aspect ratio string like '16:9' or '9:16'."""
    m = re.match(r"^\s*(\d+)\s*[:x×/]\s*(\d+)\s*$", aspect_str)
    if not m:
        return False
    aw, ah = int(m.group(1)), int(m.group(2))
    return aw > 0 and ah > 0 and width * ah == height * aw


def _match_dedicated_publisher_profile(
    registry: Any,
    cradle_meta: Dict[str, Any],
    eff_width: Optional[int],
    eff_height: Optional[int],
) -> Tuple[Optional[str], bool]:
    """
    Match a dedicated publisher profile from registry using profile.metadata.
    Returns (profile_id, is_ambiguous). Fail-closed when multiple profiles tie.
    """
    if registry is None or not cradle_meta:
        return None, False

    pub_title = str(cradle_meta.get("publisher_title") or "").strip().lower()
    if not pub_title:
        return None, False

    pub_format = str(cradle_meta.get("publisher_format_name") or "").strip().lower()
    cradle_dims = str(cradle_meta.get("dimensions") or "").strip().lower()
    res_str = f"{eff_width}x{eff_height}" if eff_width and eff_height else None

    pub_meta_map = _load_publisher_metadata_map()

    best_score = -1
    winners: List[str] = []

    for profile_id in registry.list_ids():
        try:
            loaded = registry.get(profile_id)
            meta = getattr(loaded.profile, "metadata", None)
            if meta is None:
                meta = pub_meta_map.get(profile_id)
        except Exception:
            continue
        if not isinstance(meta, dict):
            continue

        meta_titles = _norm_meta_values(meta.get("publisher_title"))
        if not meta_titles or pub_title not in meta_titles:
            continue

        score = 1
        meta_formats = _norm_meta_values(meta.get("publisher_format_name"))
        if meta_formats:
            if not pub_format or pub_format not in meta_formats:
                continue
            score += 2

        meta_dims = _norm_meta_values(meta.get("dimensions"))
        if meta_dims:
            dim_candidates = {d for d in (cradle_dims, res_str) if d}
            if not (dim_candidates & set(meta_dims)):
                continue
            score += 1

        meta_aspects = _norm_meta_values(meta.get("aspect_ratio"))
        if meta_aspects:
            if not (eff_width and eff_height) or not any(
                _aspect_matches(a, eff_width, eff_height) for a in meta_aspects
            ):
                continue
            score += 1

        if score > best_score:
            best_score = score
            winners = [profile_id]
        elif score == best_score:
            winners.append(profile_id)

    if len(winners) == 1:
        return winners[0], False
    if len(winners) > 1:
        return None, True
    return None, False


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


def list_profile_options(profiles_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """Return UI-ready ProfileOption dictionaries for all available spec profiles."""
    registry = _load_registry(profiles_dir=profiles_dir)
    if registry is None:
        return []

    from engine.presenter import present_profile

    options: List[Dict[str, Any]] = []
    for profile_id in registry.list_ids():
        try:
            loaded = registry.get(profile_id)
            option = present_profile(loaded.profile)
            options.append(option.model_dump(mode="json"))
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

    return {
        **option,
        "source_url": (dumped.get("source") or {}).get("url") or "",
        "review_by": (dumped.get("review") or {}).get("reviewed_on") or "",
        "metadata": pub_meta if isinstance(pub_meta, dict) else {},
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


def create_custom_profile(payload: Dict[str, Any], profiles_dir: Optional[Path] = None) -> Dict[str, Any]:
    """
    Clone a base spec profile, apply custom overrides, validate against Profile schema,
    write atomically to disk, reload registry, and return the new ProfileOption dict.
    """
    if not isinstance(payload, dict):
        raise SpecProfileValidationError("Payload musi być obiektem JSON.")

    raw_profile_id = payload.get("profile_id")
    if not isinstance(raw_profile_id, str) or not raw_profile_id.strip():
        raise SpecProfileValidationError("Pole 'profile_id' jest wymagane.")

    profile_id = raw_profile_id.strip()
    if "/" in profile_id or "\\" in profile_id or ".." in profile_id:
        raise SpecProfileValidationError("Niedozwolone znaki ścieżki w 'profile_id'.")
    if not _PROFILE_ID_RE.fullmatch(profile_id):
        raise SpecProfileValidationError(
            "Nieprawidłowy format 'profile_id' (dozwolone: małe litery, cyfry, '.', '_', '-', długość 3-64, np. 'google.pmax.vertical')."
        )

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

    meta_dict: Dict[str, str] = {}
    if isinstance(pub_title, str) and pub_title.strip():
        meta_dict["publisher_title"] = pub_title.strip()
    if isinstance(pub_format, str) and pub_format.strip():
        meta_dict["publisher_format_name"] = pub_format.strip()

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


def evaluate_emission_file(
    file_path: str,
    profile_id: str,
    expected_duration_s: Optional[float] = None,
    *,
    profiles_dir: Optional[Path] = None,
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
        engine = QAEngine(registry, {Domain.VIDEO: extractor})

        verdict = engine.evaluate_file(
            file_path,
            profile_id,
            evaluation_date=date.today(),
            order_context=order_context,
        )

        loaded_profile = registry.get(profile_id).profile if registry.contains(profile_id) else None
        report = present_verdict(verdict, profile=loaded_profile).model_dump(mode="json")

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
