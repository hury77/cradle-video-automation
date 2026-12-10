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


def infer_spec_params(
    original_name: str,
    width: Optional[int],
    height: Optional[int],
    file_format: Optional[str],
    codec: Optional[str],
) -> Tuple[Optional[str], Optional[float]]:
    """
    Deterministically infer (spec_profile_id, expected_duration_s) from emission metadata
    and filename conventions. Fail-closed (returns None for profile on ambiguity).
    """
    name = original_name or ""
    name_lower = name.lower()
    expected_duration_s = _extract_duration_from_name(name)

    ext = Path(name).suffix.lower()
    fmt_norm = (file_format.value if hasattr(file_format, "value") else str(file_format or "")).strip().lower()
    if not ext and fmt_norm:
        ext = f".{fmt_norm.lstrip('.')}"

    codec_norm = (codec or "").strip().lower()
    has_dims = isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0

    # 1. Broadcast MOV / MXF / ProRes / MPEG-2
    if ext in {".mov", ".mxf"} or fmt_norm in {"mov", "mxf", "prores"} or codec_norm in {"prores", "mpeg2video"}:
        if has_dims:
            if width == 1920 and height == 1080:
                return "broadcast.hd.1080p25", expected_duration_s
            return None, expected_duration_s
        if any(tok in name_lower for tok in ("_tv_", "skysports", "broadcast")):
            return "broadcast.hd.1080p25", expected_duration_s
        return None, expected_duration_s

    # 2. MP4 Digital / Social profiles
    is_mp4 = ext == ".mp4" or fmt_norm == "mp4"
    if not is_mp4:
        return None, expected_duration_s

    if has_dims:
        if (width, height) in {(1920, 1080), (1280, 720)} or (width * 9 == height * 16):
            if "_tv_" not in name_lower:
                return "digital.olv.16x9", expected_duration_s
            return None, expected_duration_s
        if (width, height) in {(1080, 1920), (1440, 2560), (720, 1280)} or (width * 16 == height * 9):
            return "social.vertical.1080p", expected_duration_s
        if (width, height) in {(1080, 1080), (1440, 1440)} or (width == height):
            return "social.square.1x1", expected_duration_s
        if (width, height) in {(1080, 1350), (1440, 1800)} or (width * 5 == height * 4):
            return "social.portrait.4x5", expected_duration_s
        return None, expected_duration_s

    # Fallback when ffprobe dimensions are unavailable
    if "16x9" in name_lower and "_tv_" not in name_lower:
        return "digital.olv.16x9", expected_duration_s
    if any(tok in name_lower for tok in ("9x16", "reels", "stories", "tiktok", "snapchat", "pinterest")):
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
