"""
New Video Compare - Spec QA Service
Integrates offline spec-qa-engine for technical specification validation of emission assets.
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import sys
import threading
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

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

    best_score = -1
    winners: List[str] = []

    for profile_id in registry.list_ids():
        try:
            loaded = registry.get(profile_id)
            meta = getattr(loaded.profile, "metadata", None)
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
