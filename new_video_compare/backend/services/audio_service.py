"""
Audio Service for Audio Comparison
Provides loudness measurement (LUFS), source separation, and voiceover comparison
"""

import os
import sys
import re
import math
import shutil
import logging
import subprocess
import tempfile
import threading
import fcntl
from pathlib import Path
from typing import Dict, Any, Optional, Tuple, Mapping
import numpy as np

logger = logging.getLogger(__name__)

from contextlib import contextmanager
import hashlib

# Global threading lock and system-wide file lock for heavy MPS/MLX processes (Demucs and MLX Whisper)
_heavy_model_lock = threading.Lock()
_whisper_lock = _heavy_model_lock  # Backwards compatibility alias

class HeavyModelLockError(Exception):
    """Raised when system-wide hardware lock for heavy MPS models (Demucs/Whisper) fails to acquire."""
    pass

@contextmanager
def heavy_mps_model_lock(lock_path: str = "/tmp/nvc_heavy_model_mps.lock"):
    """
    Unified cross-thread and cross-process lock for heavy MPS models (Demucs & MLX Whisper).
    Ensures that at most one heavy model runs on GPU/Neural Engine at any given time.
    FAIL-CLOSED: If system-wide file lock cannot be acquired, execution is blocked
    and HeavyModelLockError is raised to prevent concurrency breaches and OOM crashes.
    """
    _heavy_model_lock.acquire()
    lock_file = None
    acquired_flock = False
    try:
        try:
            lock_file = open(lock_path, "w")
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            acquired_flock = True
        except Exception as lock_err:
            logger.error(f"🛑 System-wide heavy model lock failed ({lock_path}): {lock_err}")
            if lock_file is not None:
                try:
                    lock_file.close()
                except Exception:
                    pass
                lock_file = None
            raise HeavyModelLockError(f"Failed to acquire system-wide heavy model lock {lock_path}: {lock_err}")
        yield
    finally:
        if lock_file is not None:
            try:
                if acquired_flock:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                lock_file.close()
            except Exception as close_err:
                logger.warning(f"⚠️ Error releasing heavy model file lock: {close_err}")
        _heavy_model_lock.release()

def compute_file_sha256(file_path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Compute full streaming SHA256 of file without loading entire content into memory."""
    hasher = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()

def detect_raw_audio_speech(
    audio_path: str,
    threshold: float = 0.5,
    min_silence_duration_ms: int = 400,
    speech_pad_ms: int = 200
) -> Dict[str, Any]:
    """
    Inspect raw, unseparated mixed audio for speech activity using Silero VAD.
    Returns:
        Dict with status ('speech_detected', 'no_speech', 'error', 'uncertain'),
        speech_timestamps, and total_speech_duration_s.
    """
    try:
        _, utils = get_silero_vad()
        (_, _, read_audio, _, _) = utils
        wav = read_audio(audio_path, sampling_rate=16000)
        timestamps = _run_silero_get_speech_timestamps(
            wav,
            threshold=threshold,
            min_silence_duration_ms=min_silence_duration_ms,
            speech_pad_ms=speech_pad_ms,
        )
        if not timestamps:
            return {
                "status": "no_speech",
                "has_speech": False,
                "speech_duration_s": 0.0,
                "segments_count": 0,
                "error": None
            }
        
        total_samples = sum(ts["end"] - ts["start"] for ts in timestamps)
        speech_dur = round(total_samples / 16000.0, 2)
        return {
            "status": "speech_detected",
            "has_speech": True,
            "speech_duration_s": speech_dur,
            "segments_count": len(timestamps),
            "error": None
        }
    except Exception as e:
        logger.warning(f"⚠️ Raw audio VAD check failed on {Path(audio_path).name}: {e}")
        return {
            "status": "error",
            "has_speech": None,
            "speech_duration_s": 0.0,
            "segments_count": 0,
            "error": str(e)
        }

# Lazy load expensive libraries
_pyloudnorm = None
_librosa = None
_soundfile = None
_whisper = None
_mlx_whisper = None
_silero_vad_model = None
_silero_vad_utils = None
_silero_vad_lock = threading.RLock()


def get_pyloudnorm():
    """Lazy load pyloudnorm"""
    global _pyloudnorm
    if _pyloudnorm is None:
        import pyloudnorm as pyln
        _pyloudnorm = pyln
        logger.info("✅ pyloudnorm loaded")
    return _pyloudnorm


def get_librosa():
    """Lazy load librosa"""
    global _librosa
    if _librosa is None:
        import librosa
        _librosa = librosa
        logger.info("✅ librosa loaded")
    return _librosa


def get_soundfile():
    """Lazy load soundfile"""
    global _soundfile
    if _soundfile is None:
        import soundfile as sf
        _soundfile = sf
        logger.info("✅ soundfile loaded")
    return _soundfile

def get_silero_vad():
    """Lazy load Silero VAD model (thread-safe via _silero_vad_lock)."""
    global _silero_vad_model, _silero_vad_utils
    with _silero_vad_lock:
        if _silero_vad_model is None:
            import torch
            logger.info("⏳ Downloading/Loading Silero VAD model from torch hub...")
            model, utils = torch.hub.load(
                repo_or_dir='snakers4/silero-vad',
                model='silero_vad',
                force_reload=False,
                trust_repo=True
            )
            _silero_vad_model = model
            _silero_vad_utils = utils
            logger.info("✅ Silero VAD loaded")
        return _silero_vad_model, _silero_vad_utils


def _run_silero_get_speech_timestamps(
    wav: Any,
    threshold: float = 0.5,
    min_silence_duration_ms: int = 400,
    speech_pad_ms: int = 200,
):
    """
    Serialize Silero VAD inference across threads and reset RNN state before
    each call because the TorchScript model mutates internal _state/_context.
    """
    with _silero_vad_lock:
        model, utils = get_silero_vad()
        (get_speech_timestamps, _, _, _, _) = utils
        if hasattr(model, "reset_states"):
            model.reset_states()
        return get_speech_timestamps(
            wav,
            model,
            sampling_rate=16000,
            threshold=threshold,
            min_silence_duration_ms=min_silence_duration_ms,
            speech_pad_ms=speech_pad_ms,
        )

def get_mlx_whisper():
    """Lazy load mlx_whisper"""
    global _mlx_whisper
    if _mlx_whisper is None:
        import mlx_whisper
        _mlx_whisper = mlx_whisper
        logger.info("✅ mlx_whisper loaded")
    return _mlx_whisper


def get_audio_stream_count(video_path: Path) -> int:
    """
    Count number of audio streams in a video file using ffprobe
    """
    import json
    cmd = [
        'ffprobe', 
        '-v', 'error', 
        '-select_streams', 'a', 
        '-show_entries', 'stream=index', 
        '-of', 'json', 
        str(video_path)
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            data = json.loads(result.stdout)
            return len(data.get('streams', []))
    except Exception as e:
        logger.warning(f"⚠️ Could not count audio streams for {video_path.name}: {e}")
    return 1  # Default to 1 if probe fails
def extract_audio_from_video(
    video_path: str,
    output_path: Optional[str] = None,
    sample_rate: int = 44100,  # Default to 44.1kHz for AI compatibility (Demucs/Whisper)
    start_time: Optional[float] = None,
    duration: Optional[float] = None
) -> str:
    """
    Extract audio track from video file using FFmpeg
    
    Args:
        video_path: Path to video file
        output_path: Optional path for output WAV file
        sample_rate: Target sample rate (default 48kHz for broadcast)
        start_time: Optional start offset in seconds
        duration: Optional duration in seconds
    
    Returns:
        Path to extracted WAV file
    """
    video_path = Path(video_path)
    if not video_path.exists():
        raise FileNotFoundError(f"Video file not found: {video_path}")
    
    # Generate output path if not provided
    if output_path is None:
        output_path = str(video_path.with_suffix('.wav'))
    
    logger.info(f"🎵 Extracting audio from: {video_path.name} (SS: {start_time}s, T: {duration}s)")
    
    # Count audio streams (crucial for MXF files which often have multiple mono tracks)
    audio_stream_count = get_audio_stream_count(video_path)
    
    if audio_stream_count == 0:
        logger.warning(f"🔇 No audio streams found in {video_path.name}")
        raise RuntimeError(f"No audio streams found in {video_path.name}")

    # ── FFmpeg Command Construction ──
    # We always:
    # 1. Mix all audio streams if multiple exist (MXF support)
    # 2. Use dynaudnorm for loudness leveling
    # 3. Use apad to add 2 seconds of silence at the end (prevents Whisper from truncating the last sentence)
    
    base_filters = "dynaudnorm,apad=pad_dur=2.0"
    
    if audio_stream_count > 1:
        logger.info(f"🎚️ Mixing {audio_stream_count} audio streams for {video_path.name}")
        # Build filter_complex to mix all audio streams
        # [0:a:0][0:a:1]...amix=inputs=X
        inputs_labels = "".join([f"[0:a:{i}]" for i in range(audio_stream_count)])
        filter_complex = f"{inputs_labels}amix=inputs={audio_stream_count}[mixed];[mixed]{base_filters}[aout]"
        
        cmd = [
            'ffmpeg',
            '-hwaccel', 'auto',
            '-nostdin',
            '-y',
        ]
        if start_time is not None:
            cmd.extend(['-ss', str(start_time)])
        cmd.extend(['-i', str(video_path)])
        if duration is not None:
            cmd.extend(['-t', str(duration)])
        cmd.extend([
            '-filter_complex', filter_complex,
            '-map', '[aout]',
            '-acodec', 'pcm_s16le',
            '-ar', str(sample_rate),
            '-ac', '2',
            output_path
        ])
    else:
        # Simple single-stream path
        cmd = [
            'ffmpeg',
            '-hwaccel', 'auto',
            '-nostdin',
            '-y',
        ]
        if start_time is not None:
            cmd.extend(['-ss', str(start_time)])
        cmd.extend(['-i', str(video_path)])
        if duration is not None:
            cmd.extend(['-t', str(duration)])
        cmd.extend([
            '-vn',
            '-acodec', 'pcm_s16le',
            '-ar', str(sample_rate),
            '-ac', '2',
            '-af', base_filters,
            output_path
        ])
    
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=120
        )
        
        if result.returncode != 0:
            logger.error(f"FFmpeg error: {result.stderr}")
            raise RuntimeError(f"FFmpeg failed: {result.stderr[:500]}")
        
        logger.info(f"✅ Audio extracted to: {output_path} (Streams: {audio_stream_count}, Padded: +2s)")
        return output_path
        
    except subprocess.TimeoutExpired:
        raise RuntimeError("FFmpeg timeout - audio extraction took too long")


_EBUR128_HEADER_RE = re.compile(r"\[Parsed_ebur128[^\]]*\]\s*Summary:")
_EBUR128_FLOAT_TOKEN = r"([+-]?(?:\d+(?:\.\d+)?|\.\d+|inf|infinity|nan))"
_EBUR128_INTEGRATED_RE = re.compile(
    r"(?:^|\s)I:\s*" + _EBUR128_FLOAT_TOKEN + r"\s*LUFS\b",
    re.IGNORECASE,
)
_EBUR128_LRA_RE = re.compile(
    r"(?:^|\s)LRA:\s*" + _EBUR128_FLOAT_TOKEN + r"\s*LU\b",
    re.IGNORECASE,
)
_EBUR128_TRUE_PEAK_RE = re.compile(
    r"(?:^|\s)Peak:\s*" + _EBUR128_FLOAT_TOKEN + r"\s*dB(?:FS|TP)?\b",
    re.IGNORECASE,
)


def _parse_optional_finite_metric(raw_value: str) -> Optional[float]:
    try:
        val = float(raw_value)
    except (TypeError, ValueError):
        return None
    return val if math.isfinite(val) else None


def _is_no_audio_stream_stderr(stderr_text: str) -> bool:
    has_opened_input = "Input #0" in stderr_text
    has_no_stream_match = (
        "matches no streams" in stderr_text
        or "Stream specifier ':a:0' in filtergraph description" in stderr_text
        or "does not contain any stream" in stderr_text
        or "Output file does not contain any stream" in stderr_text
    )
    return has_opened_input and has_no_stream_match


def _parse_ebur128_summary(stderr_text: str) -> Optional[Dict[str, Optional[float]]]:
    header_matches = list(_EBUR128_HEADER_RE.finditer(stderr_text))
    if not header_matches:
        return None
    summary_block = stderr_text[header_matches[-1].start() :]

    i_match = _EBUR128_INTEGRATED_RE.search(summary_block)
    lra_match = _EBUR128_LRA_RE.search(summary_block)
    peak_match = _EBUR128_TRUE_PEAK_RE.search(summary_block)

    if i_match is None:
        return None
    if "Loudness range" in summary_block and lra_match is None:
        return None
    if "True peak" in summary_block and peak_match is None:
        return None

    return {
        "integrated_lufs": _parse_optional_finite_metric(i_match.group(1)),
        "loudness_range_lu": (
            _parse_optional_finite_metric(lra_match.group(1))
            if lra_match is not None
            else None
        ),
        "true_peak_db": (
            _parse_optional_finite_metric(peak_match.group(1))
            if peak_match is not None
            else None
        ),
    }


def measure_loudness(
    audio_path: str,
    start_time: Optional[float] = None,
    duration: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Measure loudness of audio/video file according to ITU-R BS.1770-4 / EBU R128
    using ffmpeg's ebur128=peak=true filter directly on the original audio stream
    so Audio Comparison matches spec-qa-engine exactly.

    Args:
        audio_path: Path to audio or video file
        start_time: Optional start offset in seconds
        duration: Optional duration in seconds

    Returns:
        Dict with loudness metrics:
        - integrated_lufs: Overall integrated loudness (LUFS) or None on silence/no audio
        - true_peak_db: True Peak (dBTP/dBFS) or None on silence/no audio
        - loudness_range_lu: Dynamic range (LRA) when available
    """
    logger.info(f"📊 Measuring loudness (EBU R128): {Path(audio_path).name}")

    file_duration: Optional[float] = None
    sample_rate: Optional[int] = None
    try:
        sf = get_soundfile()
        info = sf.info(audio_path)
        file_duration = round(float(info.duration), 2)
        sample_rate = int(info.samplerate)
    except Exception:
        pass

    ffmpeg_bin = shutil.which("ffmpeg") or "ffmpeg"
    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-hide_banner",
        "-nostats",
    ]
    if start_time is not None:
        cmd.extend(["-ss", str(start_time)])
    if duration is not None:
        cmd.extend(["-t", str(duration)])
    cmd.extend([
        "-i",
        str(audio_path),
        "-vn",
        "-sn",
        "-dn",
        "-filter_complex",
        "[0:a:0]ebur128=peak=true[out]",
        "-map",
        "[out]",
        "-map_metadata",
        "-1",
        "-f",
        "null",
        "-",
    ])

    proc = subprocess.run(
        cmd,
        shell=False,
        timeout=60,
        capture_output=True,
        check=False,
    )
    stderr_text = proc.stderr.decode("utf-8", errors="replace")

    if proc.returncode != 0:
        if _is_no_audio_stream_stderr(stderr_text):
            logger.warning(f"🔇 No audio stream found in {Path(audio_path).name}; returning silent loudness fallback")
            return {
                "integrated_lufs": None,
                "true_peak_db": None,
                "duration_seconds": file_duration,
                "sample_rate": sample_rate,
            }
        raise RuntimeError(f"ffmpeg ebur128 loudness analysis failed (rc={proc.returncode}): {stderr_text[-300:]}")

    parsed = _parse_ebur128_summary(stderr_text)
    if parsed is None:
        raise RuntimeError("ebur128 summary block missing from ffmpeg output")

    integrated_lufs = parsed["integrated_lufs"]
    true_peak_db = parsed["true_peak_db"]
    lra_lu = parsed["loudness_range_lu"]

    result: Dict[str, Any] = {
        "integrated_lufs": round(float(integrated_lufs), 2) if integrated_lufs is not None else None,
        "true_peak_db": round(float(true_peak_db), 2) if true_peak_db is not None else None,
        "duration_seconds": file_duration,
        "sample_rate": sample_rate,
    }
    if lra_lu is not None:
        result["loudness_range_lu"] = round(float(lra_lu), 2)

    lufs_str = f"{result['integrated_lufs']:.1f} LUFS" if result["integrated_lufs"] is not None else "N/A (silent)"
    peak_str = f"{result['true_peak_db']:.1f} dBTP" if result["true_peak_db"] is not None else "N/A"
    logger.info(f"✅ Loudness: {lufs_str}, Peak: {peak_str}")

    return result


def compare_loudness(
    acceptance_path: str,
    emission_path: str,
    start_time_acc: Optional[float] = None,
    start_time_emi: Optional[float] = None,
    duration: Optional[float] = None
) -> Dict[str, Any]:
    """
    Compare loudness between acceptance and emission audio
    
    Args:
        acceptance_path: Path to acceptance video/audio
        emission_path: Path to emission video/audio
        start_time_acc: Optional start offset in seconds for acceptance
        start_time_emi: Optional start offset in seconds for emission
        duration: Optional duration in seconds
    
    Returns:
        Comparison results with metrics for both files
    """
    logger.info("🔊 Starting loudness comparison...")
    
    # Extract audio if video files provided
    temp_files = []
    
    try:
        # Measure loudness directly on the original audio/video stream (no dynaudnorm/amix)
        acceptance_loudness = measure_loudness(
            acceptance_path, start_time=start_time_acc, duration=duration
        )
        emission_loudness = measure_loudness(
            emission_path, start_time=start_time_emi, duration=duration
        )
        
        # Calculate differences safely (handle None values)
        acc_lufs = acceptance_loudness.get("integrated_lufs")
        emi_lufs = emission_loudness.get("integrated_lufs")
        acc_peak = acceptance_loudness.get("true_peak_db")
        emi_peak = emission_loudness.get("true_peak_db")

        def _is_silent_lufs(val: Any) -> bool:
            if val is None:
                return True
            try:
                return bool(np.isinf(val) or np.isnan(val))
            except TypeError:
                return False

        acc_silent = _is_silent_lufs(acc_lufs)
        emi_silent = _is_silent_lufs(emi_lufs)
        both_silent = acc_silent and emi_silent
        one_side_silent = acc_silent != emi_silent

        lufs_diff = None
        if both_silent:
            lufs_diff = 0.0
        elif not one_side_silent:
            lufs_diff = emi_lufs - acc_lufs

        peak_diff = None
        if (
            acc_peak is not None
            and emi_peak is not None
            and not np.isinf(acc_peak)
            and not np.isinf(emi_peak)
        ):
            peak_diff = emi_peak - acc_peak
        
        # Determine if within broadcast tolerances
        # EBU R128: Target -23 LUFS ±1 LU
        # US: -24 LUFS ±2 LU
        lufs_tolerance = 1.0  # ±1 LU tolerance
        if both_silent:
            is_lufs_match = True
        elif one_side_silent:
            is_lufs_match = False
        else:
            is_lufs_match = abs(lufs_diff) <= lufs_tolerance if lufs_diff is not None else False
        
        peak_tolerance = 1.0  # ±1 dB tolerance
        if both_silent:
            is_peak_match = True
        else:
            is_peak_match = abs(peak_diff) <= peak_tolerance if peak_diff is not None else False
        
        result = {
            "acceptance": acceptance_loudness,
            "emission": emission_loudness,
            "comparison": {
                "lufs_difference": 0.0 if both_silent else (None if (lufs_diff is None or np.isinf(lufs_diff) or np.isnan(lufs_diff)) else round(lufs_diff, 2)),
                "peak_difference_db": round(peak_diff, 2) if (peak_diff is not None and not np.isinf(peak_diff) and not np.isnan(peak_diff)) else None,
                "is_lufs_match": is_lufs_match,
                "is_peak_match": is_peak_match,
                "loudness_tolerance": lufs_tolerance,
                "both_silent": both_silent,
                "one_side_silent": one_side_silent,
            },
            "has_loudness_differences": not (is_lufs_match and is_peak_match),
        }
        
        if is_lufs_match and is_peak_match:
            logger.info("✅ Loudness levels match within tolerance")
        else:
            lufs_str = f"{lufs_diff:+.1f} LU" if lufs_diff is not None else "N/A (silent)"
            peak_str = f"{peak_diff:+.1f} dB" if peak_diff is not None else "N/A"
            logger.warning(f"⚠️ Loudness difference: {lufs_str}, Peak diff: {peak_str}")
        
        return result
        
    finally:
        # Cleanup temp files
        import os
        for temp_file in temp_files:
            if os.path.exists(temp_file):
                try:
                    os.remove(temp_file)
                except:
                    pass


def _align_audio_aac_offset(
    y_acc: np.ndarray,
    y_emi: np.ndarray,
    sr: int = 22050,
    max_offset_ms: float = 100.0,
) -> tuple[np.ndarray, np.ndarray, int]:
    """
    Align two 1D audio arrays within +-max_offset_ms using FFT cross-correlation
    to compensate for AAC encoder priming delay (typically 1-2 frames / 21-43 ms).
    Returns (aligned_acc, aligned_emi, offset_samples).
    """
    max_lag = int(round(sr * (max_offset_ms / 1000.0)))
    min_len = min(len(y_acc), len(y_emi))
    if max_lag <= 0 or min_len <= max_lag * 2:
        return y_acc, y_emi, 0

    acc_norm = y_acc[:min_len] - np.mean(y_acc[:min_len])
    emi_norm = y_emi[:min_len] - np.mean(y_emi[:min_len])
    if np.std(acc_norm) < 1e-8 or np.std(emi_norm) < 1e-8:
        return y_acc, y_emi, 0

    from scipy.signal import correlate, correlation_lags

    corr = correlate(acc_norm, emi_norm, mode="full", method="fft")
    lags = correlation_lags(len(acc_norm), len(emi_norm), mode="full")
    mask = (lags >= -max_lag) & (lags <= max_lag)
    if not np.any(mask):
        return y_acc, y_emi, 0

    valid_corr = corr[mask]
    valid_lags = lags[mask]
    best_lag = int(valid_lags[int(np.argmax(valid_corr))])

    if best_lag > 0:
        y_acc_aligned = y_acc[best_lag:]
        y_emi_aligned = y_emi[: len(y_acc_aligned)]
    elif best_lag < 0:
        y_emi_aligned = y_emi[-best_lag:]
        y_acc_aligned = y_acc[: len(y_emi_aligned)]
    else:
        return y_acc, y_emi, 0

    common = min(len(y_acc_aligned), len(y_emi_aligned))
    if common <= 0:
        return y_acc, y_emi, 0
    return y_acc_aligned[:common], y_emi_aligned[:common], best_lag


def compare_audio_similarity(
    acceptance_path: str,
    emission_path: str,
    start_time_acc: Optional[float] = None,
    start_time_emi: Optional[float] = None,
    duration: Optional[float] = None
) -> Dict[str, Any]:
    """
    Compare overall audio similarity using MFCC features
    
    This provides a general audio similarity score without
    source separation - useful for quick comparison.
    """
    librosa = get_librosa()
    sf = get_soundfile()
    
    logger.info("🎼 Computing audio similarity...")
    
    temp_files = []
    
    try:
        # Extract audio if needed
        acceptance_ext = Path(acceptance_path).suffix.lower()
        emission_ext = Path(emission_path).suffix.lower()
        video_extensions = {'.mp4', '.mov', '.avi', '.mkv', '.webm', '.mxf', '.prores'}
        
        if acceptance_ext in video_extensions:
            acceptance_audio = tempfile.mktemp(suffix='_acceptance.wav')
            temp_files.append(acceptance_audio)
            extract_audio_from_video(acceptance_path, acceptance_audio, start_time=start_time_acc, duration=duration)
        else:
            acceptance_audio = acceptance_path
            
        if emission_ext in video_extensions:
            emission_audio = tempfile.mktemp(suffix='_emission.wav')
            temp_files.append(emission_audio)
            extract_audio_from_video(emission_path, emission_audio, start_time=start_time_emi, duration=duration)
        else:
            emission_audio = emission_path
        
        # Load audio files
        y_acc, sr_acc = librosa.load(acceptance_audio, sr=22050, mono=True)
        y_emi, sr_emi = librosa.load(emission_audio, sr=22050, mono=True)

        # Compensate for AAC encoder priming delay (+-100ms) before STFT/MFCC
        y_acc, y_emi, aac_offset_samples = _align_audio_aac_offset(
            y_acc, y_emi, sr=sr_acc, max_offset_ms=100.0
        )
        if aac_offset_samples != 0:
            logger.info(
                f"⏱️ AAC sync compensation applied: {aac_offset_samples} samples "
                f"({aac_offset_samples * 1000.0 / sr_acc:+.1f} ms)"
            )
        
        # Extract MFCC features
        mfcc_acc = librosa.feature.mfcc(y=y_acc, sr=sr_acc, n_mfcc=13)
        mfcc_emi = librosa.feature.mfcc(y=y_emi, sr=sr_emi, n_mfcc=13)
        
        # Normalize to same length (use shorter)
        min_frames = min(mfcc_acc.shape[1], mfcc_emi.shape[1])
        mfcc_acc = mfcc_acc[:, :min_frames]
        mfcc_emi = mfcc_emi[:, :min_frames]
        
        # Compute cosine similarity per frame
        from numpy.linalg import norm
        
        similarities = []
        for i in range(min_frames):
            a = mfcc_acc[:, i]
            b = mfcc_emi[:, i]
            sim = np.dot(a, b) / (norm(a) * norm(b) + 1e-10)
            similarities.append(sim)
        
        overall_similarity = float(np.mean(similarities))
        
        # Also compute spectral similarity
        spec_acc = np.abs(librosa.stft(y_acc))
        spec_emi = np.abs(librosa.stft(y_emi))
        
        # Normalize to same size
        min_t = min(spec_acc.shape[1], spec_emi.shape[1])
        spec_acc = spec_acc[:, :min_t]
        spec_emi = spec_emi[:, :min_t]
        
        # Spectral correlation
        flat_acc = spec_acc.flatten()
        flat_emi = spec_emi.flatten()
        
        if np.var(flat_acc) < 1e-10 and np.var(flat_emi) < 1e-10:
            # Both are silent/constant, perfect match
            spectral_corr = 1.0
        else:
            spectral_corr = float(np.corrcoef(flat_acc, flat_emi)[0, 1])
            if np.isnan(spectral_corr) or np.isinf(spectral_corr):
                spectral_corr = 0.0
        
        
        result = {
            "mfcc_similarity": round(overall_similarity, 4),
            "spectral_similarity": round(spectral_corr, 4),
            "overall_audio_similarity": round((overall_similarity + spectral_corr) / 2, 4),
            "frames_compared": min_frames,
        }
        
        logger.info(f"✅ Audio similarity: {result['overall_audio_similarity']:.1%}")
        
        return result
        
    finally:
        # Cleanup
        import os
        for temp_file in temp_files:
            if os.path.exists(temp_file):
                try:
                    os.remove(temp_file)
                except:
                    pass


# ==============================================================================
# Phase 2: Source Separation (Demucs)
# ==============================================================================

def separate_sources(
    audio_path: str,
    output_dir: Optional[str] = None
) -> Dict[str, Any]:
    """
    Separate audio into vocals, drums, bass, and other using Demucs CLI
    
    Args:
        audio_path: Path to audio file (WAV)
        output_dir: Optional output directory for separated files
    
    Returns:
        Dict with paths to separated sources and metadata
    """
    import os
    import shutil
    import glob
    
    logger.info(f"🎭 Separating audio sources (CLI): {Path(audio_path).name}")
    
    try:
        if output_dir is None:
            output_dir = tempfile.mkdtemp(prefix="demucs_")
        os.makedirs(output_dir, exist_ok=True)
        
        # Construct Demucs command
        # We use -n htdemucs (fast, high quality)
        # --two-stems=vocals limits output to vocals + other (faster, less disk) -> Actually we want full separation for stats, but 'vocals' is critical.
        # --int24 is better quality? Default output is float32 or int16.
        # -d cpu forces CPU usage.
        
        # Resolve 'demucs' executable path relative to current python interpreter
        # Resolve 'demucs' executable path
        import sys
        import site
        
        possible_paths = [
            Path(sys.executable).parent / "demucs",  # venv/bin/demucs
            Path(site.getuserbase()) / "bin" / "demucs",  # User site bin
            Path.home() / ".local" / "bin" / "demucs",  # Common Linux user bin
            Path.home() / "Library/Python/3.9/bin/demucs", # Common macOS user bin (hardcoded fallback)
        ]
        
        cmd_exec = "demucs" # Default fallback to PATH
        
        for p in possible_paths:
            if p.exists() and os.access(p, os.X_OK):
                cmd_exec = str(p)
                logger.info(f"✅ Found Demucs at: {cmd_exec}")
                break
        
        # Create a python wrapper to disable SSL verification before running Demucs CLI
        # This is required because the corporate proxy intercepts torchhub downloads.
        python_exec = sys.executable
        ssl_bypass_script = (
            "import ssl; "
            "ssl._create_default_https_context = ssl._create_unverified_context; "
            "import sys; "
            "from demucs.separate import main; "
            "sys.argv=['demucs'] + sys.argv[1:]; "
            "sys.exit(main())"
        )
        
        cmd = [
            python_exec,
            "-c", ssl_bypass_script,
            "-n", "htdemucs",
            "-d", "mps",  # Metal Performance Shaders (Mac GPU)
            "-o", str(output_dir),
            "--filename", "{track}/{stem}.{ext}", # Organize by track/stem
            str(audio_path)
        ]
        
        # Prepare environment to disable TQDM progress bars
        env = os.environ.copy()
        env["TQDM_DISABLE"] = "1"

        logger.info(f"🚀 Running Demucs: {' '.join(cmd)}")
        
        with heavy_mps_model_lock():
            process = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                stdin=subprocess.DEVNULL, # Prevent TTY read
                env=env, # Disable progress bars
                timeout=600 # 10 minutes max
            )
        
        if process.returncode != 0:
            logger.error(f"Demucs CLI failed: {process.stderr}")
            return {"error": f"Demucs execution failed: {process.stderr}"}
            
        logger.info("✅ Demucs CLI completed successfully")
        
        # Output structure: <output_dir>/htdemucs/<filename>/...
        # We need to find where it saved.
        # The --filename format above puts it in output_dir/htdemucs/<stem>.wav? or output_dir/htdemucs/filename/stem.wav?
        # Default demucs behavior is output_dir / model_name / track_name / stem.wav
        
        # Let's find the files.
        track_name = Path(audio_path).stem
        model_name = "htdemucs"
        result_dir = Path(output_dir) / model_name / track_name
        
        # Handle case where track name might be truncated or normalized by Demucs
        if not result_dir.exists():
            # Try to find any directory inside output_dir/htdemucs
            possible_dirs = list((Path(output_dir) / model_name).glob("*"))
            if possible_dirs:
                result_dir = possible_dirs[0]
            else:
                 return {"error": f"Could not find Demucs output in {Path(output_dir) / model_name}"}
        
        result = {
            "source_dir": str(output_dir),
            "sources": {},
            "model": "htdemucs",
            "sample_rate": 44100, # htdemucs default
        }
        
        stems = ["vocals", "drums", "bass", "other"]
        total_energy = 0.0
        
        import librosa
        
        for stem in stems:
            stem_path = result_dir / f"{stem}.wav"
            
            if stem_path.exists():
                # Measure energy for stats
                try:
                    y, sr = librosa.load(str(stem_path), sr=None, mono=True)
                    energy = float(np.mean(y ** 2))
                except Exception:
                    energy = 0.0
                    
                total_energy += energy
                
                result["sources"][stem] = {
                    "path": str(stem_path),
                    "energy": round(energy, 6),
                    "present": energy > 1e-6
                }
            else:
                result["sources"][stem] = {
                    "path": None,
                    "energy": 0.0,
                    "present": False
                }

        # Calculate proportions
        for stem in result["sources"]:
            if total_energy > 0:
                result["sources"][stem]["proportion"] = round(result["sources"][stem]["energy"] / total_energy, 4)
            else:
                result["sources"][stem]["proportion"] = 0.0
                
        # Extract key info
        vocals = result["sources"].get("vocals", {})
        result["summary"] = {
            "vocals_proportion": float(vocals.get("proportion", 0)),
            "music_proportion": round(float(1 - vocals.get("proportion", 0)), 4),
            "has_vocals": bool(vocals.get("present", False)),
        }
        
        logger.info(f"✅ Source separation stats: vocals={result['summary']['vocals_proportion']:.1%}")
        
        return result

    except Exception as e:
        logger.error(f"❌ Source separation failed: {e}")
        return {"error": str(e)}


def compare_voiceovers(
    vocals_path_a: str,
    vocals_path_b: str
) -> Dict[str, Any]:
    """
    Compare two vocal tracks using MFCC features and DTW
    
    Args:
        vocals_path_a: Path to first vocal track (acceptance)
        vocals_path_b: Path to second vocal track (emission)
    
    Returns:
        Comparison metrics including similarity score and timing differences
    """
    librosa = get_librosa()
    
    logger.info("🎤 Comparing voiceovers...")
    
    try:
        # Load vocal tracks
        y_a, sr_a = librosa.load(vocals_path_a, sr=22050, mono=True)
        y_b, sr_b = librosa.load(vocals_path_b, sr=22050, mono=True)
        
        # Extract MFCC features (voice characteristics)
        mfcc_a = librosa.feature.mfcc(y=y_a, sr=sr_a, n_mfcc=13)
        mfcc_b = librosa.feature.mfcc(y=y_b, sr=sr_b, n_mfcc=13)
        
        # Dynamic Time Warping for flexible comparison
        D, wp = librosa.sequence.dtw(mfcc_a, mfcc_b, subseq=True)
        
        # DTW cost (lower = more similar)
        dtw_cost = D[-1, -1]
        
        # Normalize DTW cost to similarity score
        max_cost = np.sqrt(np.sum(mfcc_a**2) + np.sum(mfcc_b**2))
        similarity = 1.0 - min(dtw_cost / (max_cost + 1e-10), 1.0)
        
        # Compute timing offset from warping path
        # Analyze the warping path to find average offset
        path_indices = np.array(wp)
        if len(path_indices) > 0:
            # Average difference between aligned frames
            time_per_frame = 512 / 22050  # hop_length / sr
            frame_offsets = path_indices[:, 0] - path_indices[:, 1]
            avg_offset = np.mean(frame_offsets) * time_per_frame
            max_offset = np.max(np.abs(frame_offsets)) * time_per_frame
        else:
            avg_offset = 0.0
            max_offset = 0.0
        
        # Speech rate comparison (zero crossing rate as proxy)
        zcr_a = float(np.mean(librosa.feature.zero_crossing_rate(y_a)))
        zcr_b = float(np.mean(librosa.feature.zero_crossing_rate(y_b)))
        zcr_diff = abs(zcr_a - zcr_b)
        
        # Spectral centroid (brightness/tone)
        centroid_a = float(np.mean(librosa.feature.spectral_centroid(y=y_a, sr=sr_a)))
        centroid_b = float(np.mean(librosa.feature.spectral_centroid(y=y_b, sr=sr_b)))
        
        result = {
            "voice_similarity": round(float(similarity), 4),
            "dtw_cost": round(float(dtw_cost), 4),
            "timing": {
                "average_offset_seconds": round(float(avg_offset), 3),
                "max_offset_seconds": round(float(max_offset), 3),
                "is_synced": bool(abs(avg_offset) < 0.1),  # Within 100ms
            },
            "characteristics": {
                "acceptance_zcr": round(float(zcr_a), 4),
                "emission_zcr": round(float(zcr_b), 4),
                "acceptance_centroid": round(float(centroid_a), 2),
                "emission_centroid": round(float(centroid_b), 2),
            },
            "is_same_voice": bool(similarity > 0.7),  # Threshold for same speaker
        }
        
        logger.info(f"✅ Voiceover similarity: {similarity:.1%}, offset: {avg_offset:+.2f}s")
        
        return result
        
    except Exception as e:
        logger.error(f"❌ Voiceover comparison failed: {e}")
        return {"error": str(e), "voice_similarity": 0.0}



def apply_vad_filter(
    audio_path: str, 
    output_path: str,
    threshold: float = 0.5,
    min_silence_duration_ms: int = 400,
    speech_pad_ms: int = 200
) -> bool:
    """
    Applies Silero VAD to mute non-speech segments to zero.
    Preserves exact timeline (timestamps) for correct downstream processing.
    """
    import os
    import numpy as np
    
    sf = get_soundfile()
    
    try:
        _, utils = get_silero_vad()
        (_, _, read_audio, _, _) = utils
        
        logger.info(f"🎙️ Applying VAD filter on: {Path(audio_path).name}")
        
        # Silero requires 16000 Hz, read_audio handles it natively
        wav = read_audio(audio_path, sampling_rate=16000)
        
        # Get speech timestamps (in samples at 16kHz) under lock with state reset
        speech_timestamps = _run_silero_get_speech_timestamps(
            wav,
            threshold=threshold,
            min_silence_duration_ms=min_silence_duration_ms,
            speech_pad_ms=speech_pad_ms,
        )
        
        # Load original audio at original sample rate to preserve full quality
        original_wav, orig_sr = sf.read(audio_path)
        
        # Create a boolean mask of False (will become zero/muted)
        mask = np.zeros(len(original_wav), dtype=bool)
        
        # Convert 16kHz sample indices to original sample rate indices
        ratio = orig_sr / 16000.0
        
        if not speech_timestamps:
            logger.warning("🎙️ VAD detected NO speech! Muting entire file.")
        else:
            for ts in speech_timestamps:
                start_idx = int(ts['start'] * ratio)
                end_idx = int(ts['end'] * ratio)
                mask[start_idx:end_idx] = True
                
        # Apply mask: anything outside speech segments becomes 0
        muted_wav = original_wav.copy()
        
        # Whisper (especially mlx-community/whisper-small-mlx) is notoriously unstable when given perfect zeroed-out 
        # digital silence (Attention Drift). It tries to attend to nothing, and its attention weights hallucinate ghost words 
        # like "che che" or repetitive phrases at the end of the transcription!
        # Fix: Inject very low amplitude noise (dither / room tone) around -60dB (0.001 scale) instead of absolute 0.0.
        noise_scale = 1e-3
        
        # Handle multi-channel audio if present
        if len(muted_wav.shape) > 1:
            noise = np.random.normal(0, noise_scale, muted_wav[~mask, :].shape)
            muted_wav[~mask, :] = noise
        else:
            noise = np.random.normal(0, noise_scale, muted_wav[~mask].shape)
            muted_wav[~mask] = noise
            
        # Save output
        sf.write(output_path, muted_wav, orig_sr)
        logger.info(f"✅ VAD filtering complete. Saved to: {Path(output_path).name}")
        return True
        
    except Exception as e:
        from .exceptions import AudioVADError
        logger.warning(f"⚠️ VAD filter encountered an error: {e}")
        raise AudioVADError(f"Failed to apply VAD filter: {e}")


def filter_song_vocals(vocals_path: str, other_stems: Dict[str, str], output_path: str) -> bool:
    """
    Filter out vocals where music energy is significantly higher (likely singing).
    
    Args:
        vocals_path: Path to vocals wav
        other_stems: Dict with paths to 'drums', 'bass', 'other'
        output_path: Path to save filtered vocals
        
    Returns:
        True if filtering was applied/successful
    """
    import logging
    import os
    import numpy as np
    import soundfile as sf
    import librosa
    
    logger = logging.getLogger(__name__)
    logger.info(f"🎻 Filtering song vocals from: {Path(vocals_path).name}")
    
    try:
        # Load vocals
        y_vocals, sr = librosa.load(vocals_path, sr=None, mono=True)
        
        # Load and sum accompaniment
        y_music = np.zeros_like(y_vocals)
        
        for name, path in other_stems.items():
            if path and os.path.exists(path):
                y_stem, _ = librosa.load(path, sr=sr, mono=True)
                # Ensure length matches (padding/trimming might be needed if slight mismatch)
                min_len = min(len(y_music), len(y_stem))
                y_music[:min_len] += y_stem[:min_len]
        
        # Calculate RMS Energy over windows (0.5s)
        frame_length = int(sr * 0.5)
        hop_length = int(sr * 0.25) # 50% overlap for smoother mask
        
        rms_vocals = librosa.feature.rms(y=y_vocals, frame_length=frame_length, hop_length=hop_length)[0]
        rms_music = librosa.feature.rms(y=y_music, frame_length=frame_length, hop_length=hop_length)[0]
        
        # Create mask
        # If Music / Vocals > 2.0 -> Silence it (it's likely a song)
        # We add epsilon to vocal energy to avoid div by zero
        ratio = rms_music / (rms_vocals + 1e-6)
        
        # Threshold: 2.0 (Reverted to aggressive, but protected by Music Dominance Gate)
        mask_frames = ratio < 2.0 
        
        # Interpolate mask to audio sample rate
        mask_samples = np.repeat(mask_frames, hop_length)
        # Pad mask to match audio length
        if len(mask_samples) < len(y_vocals):
            mask_samples = np.pad(mask_samples, (0, len(y_vocals) - len(mask_samples)), 'edge')
        else:
            mask_samples = mask_samples[:len(y_vocals)]
            
        # Apply mask (hard mute)
        # We could do soft attenuation, but for VO recognition, silence is better than noise.
        y_filtered = y_vocals * mask_samples
        
        # Save filtered audio
        sf.write(output_path, y_filtered, sr)
        
        logger.info(f"✅ Saved filtered vocals (Song Removed) to: {output_path}")
        return True
        
    except Exception as e:
        logger.error(f"❌ Song filtering failed: {e}")
        return False


def compare_audio_full(
    acceptance_path: str,
    emission_path: str,
    do_source_separation: bool = True
) -> Dict[str, Any]:
    """
    Full audio comparison including source separation and voiceover comparison
    
    This is the main function for comprehensive audio analysis.
    """
    import os
    
    logger.info("🔊 Starting full audio comparison...")
    
    temp_dirs = []
    temp_files = []
    
    try:
        # Step 1: Extract audio from videos
        video_extensions = {'.mp4', '.mov', '.avi', '.mkv', '.webm', '.mxf', '.prores'}
        
        acceptance_ext = Path(acceptance_path).suffix.lower()
        emission_ext = Path(emission_path).suffix.lower()
        
        if acceptance_ext in video_extensions:
            acceptance_audio = tempfile.mktemp(suffix='_a.wav')
            temp_files.append(acceptance_audio)
            extract_audio_from_video(acceptance_path, acceptance_audio)
        else:
            acceptance_audio = acceptance_path
            
        if emission_ext in video_extensions:
            emission_audio = tempfile.mktemp(suffix='_e.wav')
            temp_files.append(emission_audio)
            extract_audio_from_video(emission_path, emission_audio)
        else:
            emission_audio = emission_path
        
        result = {}
        
        # Step 2: Loudness comparison
        result["loudness"] = compare_loudness(acceptance_audio, emission_audio)
        
        # Step 3: Audio similarity
        result["similarity"] = compare_audio_similarity(acceptance_audio, emission_audio)
        
        # Step 4: Source separation (optional, expensive)
        if do_source_separation:
            # Separate acceptance
            sep_dir_a = tempfile.mkdtemp(prefix="sep_a_")
            temp_dirs.append(sep_dir_a)
            sep_a = separate_sources(acceptance_audio, sep_dir_a)
            
            # Separate emission
            sep_dir_e = tempfile.mkdtemp(prefix="sep_e_")
            temp_dirs.append(sep_dir_e)
            sep_e = separate_sources(emission_audio, sep_dir_e)
            
            result["source_separation"] = {
                "acceptance": sep_a.get("summary"),
                "emission": sep_e.get("summary"),
            }
            
            # Step 5: Voiceover comparison (if both have vocals)
            if (sep_a.get("sources", {}).get("vocals", {}).get("present") and
                sep_e.get("sources", {}).get("vocals", {}).get("present")):
                
                vocals_a = sep_a["sources"]["vocals"]["path"]
                vocals_e = sep_e["sources"]["vocals"]["path"]
                
                result["voiceover"] = compare_voiceovers(vocals_a, vocals_e)
        
        # Compute overall score
        scores = []
        
        if result.get("similarity", {}).get("overall_audio_similarity"):
            scores.append(result["similarity"]["overall_audio_similarity"])
        
        if result.get("voiceover", {}).get("voice_similarity"):
            scores.append(result["voiceover"]["voice_similarity"])
        
        if not result.get("loudness", {}).get("has_loudness_differences"):
            scores.append(1.0)
        else:
            scores.append(0.8)  # Penalty for loudness mismatch
        
        result["overall_score"] = round(float(np.mean(scores)) if scores else 0.0, 4)
        
        logger.info(f"✅ Full audio comparison complete: {result['overall_score']:.1%}")
        
        return result
        
    finally:
        # Cleanup
        import shutil
        for d in temp_dirs:
            if os.path.exists(d):
                try:
                    shutil.rmtree(d)
                except:
                    pass
        for f in temp_files:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except:
                    pass


# ==============================================================================
# Phase 5: Speech-to-Text (Whisper)
# ==============================================================================

def get_whisper():
    """Lazy load Whisper model"""
    global _whisper
    if _whisper is None:
        import whisper
        _whisper = whisper
        logger.info("✅ Whisper loaded")
    return _whisper


def _strip_consecutive_repetitions(text: str) -> str:
    """
    Strips consecutive word repetitions to prevent loop hallucinations from triggering detectors.
    Allows up to 2 consecutive repetitions (e.g. 'AEG AEG' is kept, 3+ is stripped).
    """
    words = text.split()
    if not words:
        return ""
    cleaned_words = []
    last_word_clean = None
    consecutive_count = 0
    for w in words:
        w_clean = w.lower().strip('.!?,:;"\'()[]{}*~`-_=+')
        if last_word_clean and w_clean == last_word_clean:
            consecutive_count += 1
            if consecutive_count < 2:  # Allow up to 2 consecutive repetitions
                cleaned_words.append(w)
        else:
            last_word_clean = w_clean
            consecutive_count = 0
            cleaned_words.append(w)
    return " ".join(cleaned_words)


def _detect_and_strip_loop_hallucination(text: str, ngram_size: int = 3, max_repeats: int = 4) -> Tuple[str, bool]:
    """
    Detects Whisper loop hallucinations: repetitive n-gram patterns and Unicode garbage.
    Returns:
        Tuple[str, bool]: (cleaned_text, is_uncertain_or_stripped)
    """
    if not text or len(text) < 10:
        return text, False

    text_lower = text.lower()
    words = text_lower.split()
    orig_words = text.split()

    # ── DETECTOR 0: Unicode garbage (egzotyczne znaki) ─────────────────────
    if len(words) >= 3:
        non_latin_tokens = 0
        for word in words:
            total_chars = sum(1 for c in word if not c.isspace())
            non_latin_chars = sum(
                1 for c in word
                if ord(c) > 0x024F and not c.isdigit() and not c.isspace()
            )
            if total_chars > 0 and non_latin_chars / total_chars > 0.6:
                non_latin_tokens += 1

        non_latin_ratio = non_latin_tokens / len(words)
        if non_latin_ratio > 0.7:
            logger.warning(
                f"⚠️ [DETECTOR 0] Unicode garbage hallucination! "
                f"{non_latin_ratio:.1%} tokenów to znaki niełacińskie. "
                f"Próbka: '{text[:80]}'. Discarding."
            )
            return "", True

    # ── DETECTOR 1: Token loop (krótkie tokeny w pętli) ────────────────────
    if len(words) >= 8:
        from collections import Counter
        token_counts = Counter(words)
        top_token, top_count = token_counts.most_common(1)[0]
        top_ratio = top_count / len(words)

        if len(top_token) <= 9 and top_ratio > 0.5:
            first_idx = next((i for i, w in enumerate(words) if w == top_token), 0)
            if first_idx >= 3:
                logger.warning(
                    f"⚠️ [DETECTOR 1] Short-token suffix loop! Token '{top_token}' to {top_ratio:.1%} tekstu. "
                    f"Preserving valid prefix ({first_idx} words), stripping suffix loop."
                )
                return " ".join(orig_words[:first_idx]), True
            else:
                logger.warning(
                    f"⚠️ [DETECTOR 1] Short-token loop hallucination! "
                    f"Token '{top_token}' to {top_ratio:.1%} tekstu ({top_count}/{len(words)} wystąpień). "
                    f"Discarding."
                )
                return "", True

    # ── DETECTOR 2: Intra-word syllable loops (e.g. te-te-te-te) ──────────
    import re
    for word in words:
        if len(word) >= 6:
            if word.count('-') > 4:
                 logger.warning(f"⚠️ [DETECTOR 2] Syllable loop detected in word: '{word[:50]}...'. Discarding.")
                 return "", True

            if re.search(r'(.{2,6})\1{2,}', word):
                 logger.warning(f"⚠️ [DETECTOR 2] Character loop detected in word: '{word[:50]}...'. Discarding.")
                 return "", True

    # ── DETECTOR 3: N-gram and Single-word loops ───────────────────────────
    from collections import Counter

    if len(words) >= 3:
        one_grams = Counter(words)
        if one_grams:
            mc_word, count = one_grams.most_common(1)[0]
            if len(words) <= 5 and count == len(words):
                logger.warning(
                    f"⚠️ [DETECTOR 3] Single-word absolute loop! '{mc_word}' repeated {count}x. Discarding."
                )
                return "", True
            elif len(words) > 5 and count > len(words) * 0.6:
                first_idx = next((i for i, w in enumerate(words) if w == mc_word), 0)
                if first_idx >= 3:
                    logger.warning(
                        f"⚠️ [DETECTOR 3] Single-word suffix loop! '{mc_word}' to {count/len(words):.1%} tekstu. "
                        f"Preserving valid prefix ({first_idx} words), stripping suffix loop."
                    )
                    return " ".join(orig_words[:first_idx]), True
                else:
                    logger.warning(
                        f"⚠️ [DETECTOR 3] Single-word loop! '{mc_word}' to {count/len(words):.1%} tekstu without valid prefix. Discarding."
                    )
                    return "", True

    if len(words) < 5:
        return text, False

    for n_size, threshold in [(ngram_size, max_repeats), (2, 2), (5, 2)]:
        if len(words) >= n_size * (threshold + 1):
            ngrams = [
                " ".join(words[i:i + n_size])
                for i in range(len(words) - n_size + 1)
            ]
            counts = Counter(ngrams)
            if not counts:
                continue
            most_common_ngram, most_common_count = counts.most_common(1)[0]

            if most_common_count > threshold:
                ngram_tokens = most_common_ngram.split()
                occ = [i for i in range(len(words) - n_size + 1) if words[i:i + n_size] == ngram_tokens]
                
                # Check for contiguous repetitions forming a loop at the end of the text
                # We require at least 2 consecutive repetitions reaching the end of the text
                is_suffix_loop = False
                loop_start_token = None
                
                if len(occ) >= 2:
                    # Check contiguous occurrences back-to-back from the end
                    contiguous_chain = [occ[-1]]
                    for prev_idx in reversed(occ[:-1]):
                        # Interval between occurrences should be approximately n_size (+- 1 token)
                        if contiguous_chain[-1] - prev_idx <= n_size + 1:
                            contiguous_chain.append(prev_idx)
                        else:
                            break
                    
                    # Does the chain end near the very end of the text?
                    ends_at_tail = (len(words) - (contiguous_chain[0] + n_size)) <= 3
                    
                    if len(contiguous_chain) >= 2 and ends_at_tail:
                        is_suffix_loop = True
                        # The start of the repetitive suffix loop is the start of the second occurrence in chain
                        # Or earliest occurrence of the contiguous tail loop
                        loop_start_token = contiguous_chain[-1]
                
                if is_suffix_loop and loop_start_token is not None:
                    if loop_start_token >= 3:
                        logger.warning(
                            f"⚠️ [DETECTOR 3] N-gram ({n_size}-gram) contiguous suffix loop! '{most_common_ngram}' "
                            f"repeated at tail. Preserving valid prefix ({loop_start_token} words), stripping suffix loop."
                        )
                        return " ".join(orig_words[:loop_start_token]), True
                    else:
                        logger.warning(
                            f"⚠️ [DETECTOR 3] N-gram ({n_size}-gram) full loop! '{most_common_ngram}' "
                            f"without valid prefix. Discarding."
                        )
                        return "", True
                else:
                    # Non-contiguous repetitions: do not destroy text; preserve all and mark uncertain
                    logger.warning(
                        f"⚠️ [DETECTOR 3] Repetitive n-gram '{most_common_ngram}' ({most_common_count}x) detected "
                        f"but not a contiguous tail suffix. Preserving text and marking uncertain."
                    )
                    return text, True

    return text, False


def build_mlx_worker_env(executable: str, base_env: Optional[Mapping[str, str]] = None) -> Dict[str, str]:
    """
    Builds a deterministic environment dictionary for the MLX Whisper worker subprocess.
    Ensures Path(executable).parent is strictly the first entry in PATH so that tools like ffmpeg
    located in the Python environment's bin/ directory always take precedence over system tools.
    - exec_bin_dir appears exactly once, strictly at the beginning of PATH.
    - Preserves existing order of other PATH elements without duplication.
    - Does not mutate base_env or os.environ.
    """
    if base_env is None:
        base_env = os.environ
    env = dict(base_env)

    exec_bin_dir = str(Path(executable).resolve().parent)
    current_path = env.get("PATH", "")
    other_parts = [p for p in current_path.split(os.pathsep) if p and p != exec_bin_dir]
    env["PATH"] = os.pathsep.join([exec_bin_dir] + other_parts)

    return env


def transcribe_audio(
    audio_path: str,
    language: Optional[str] = None,
    model_name: str = "base",
    initial_prompt: Optional[str] = None
) -> Dict[str, Any]:
    """
    Transcribe audio to text using MLX-optimized Whisper (Neural Engine)
    
    Args:
        audio_path: Path to audio file (WAV, MP3, etc.)
        language: Optional language code (e.g., 'pl', 'en'). Auto-detect if None.
        model_name: Whisper model size: 'tiny', 'base', 'small', 'medium', 'large'
    
    Returns:
        Dict with transcription text, segments with timestamps, and metadata
    """
    # 1. Get raw result from transcription engine
    import os
    import subprocess
    import tempfile
    import json
    import sys
    try:
        with heavy_mps_model_lock():
            try:
                model_map = {
                    "tiny": "mlx-community/whisper-tiny-mlx",
                    "base": "mlx-community/whisper-base-mlx",
                    "small": "mlx-community/whisper-small-mlx",
                    "medium": "mlx-community/whisper-medium-mlx",
                    "large": "mlx-community/whisper-large-v3-mlx"
                }
                config_model = os.getenv("WHISPER_MODEL_SIZE", "small")
                target_model_key = config_model if model_name == "base" else model_name
                target_model = model_map.get(target_model_key, "mlx-community/whisper-small-mlx")

                logger.info(f"📝 MLX Transcribing (M4 via Subprocess): {Path(audio_path).name} using {target_model}")

                options = {
                    "word_timestamps": True,
                    "condition_on_previous_text": False,
                    "no_speech_threshold": 0.6,
                }
                if language:
                    options["language"] = language
                if initial_prompt:
                    options["initial_prompt"] = initial_prompt

                with tempfile.NamedTemporaryFile(delete=False, suffix="_whisper_out.json") as tmp_out:
                    tmp_out_path = tmp_out.name
                with tempfile.NamedTemporaryFile(delete=False, suffix="_whisper_cfg.json", mode="w") as tmp_cfg:
                    tmp_cfg_path = tmp_cfg.name
                    json.dump({
                        "audio_path": str(audio_path),
                        "model": target_model,
                        "options": options,
                        "output_path": tmp_out_path
                    }, tmp_cfg)
                with tempfile.NamedTemporaryFile(delete=False, suffix="_whisper_stderr.log") as tmp_stderr:
                    tmp_stderr_path = tmp_stderr.name

                worker_script = (
                    "import sys, json, mlx_whisper\n"
                    "with open(sys.argv[1], 'r') as f:\n"
                    "    cfg = json.load(f)\n"
                    "result = mlx_whisper.transcribe(\n"
                    "    cfg['audio_path'],\n"
                    "    path_or_hf_repo=cfg['model'],\n"
                    "    **cfg.get('options', {})\n"
                    ")\n"
                    "with open(cfg['output_path'], 'w') as f:\n"
                    "    json.dump(result, f)\n"
                )

                def _read_stderr_tail(path: str, max_bytes: int = 4096) -> str:
                    try:
                        if not os.path.exists(path):
                            return "No stderr file"
                        size = os.path.getsize(path)
                        with open(path, "rb") as f:
                            if size > max_bytes:
                                f.seek(size - max_bytes)
                            return f.read().decode("utf-8", errors="replace")
                    except Exception as err:
                        return f"Error reading stderr: {err}"

                try:
                    worker_env = build_mlx_worker_env(sys.executable, os.environ)
                    with open(tmp_stderr_path, "wb") as stderr_f:
                        proc = subprocess.run(
                            [sys.executable, "-c", worker_script, tmp_cfg_path],
                            stdout=subprocess.DEVNULL,
                            stderr=stderr_f,
                            timeout=300,
                            env=worker_env
                        )

                    err_tail = _read_stderr_tail(tmp_stderr_path)
                    if proc.returncode == -9 or proc.returncode == 137:
                        raise Exception(f"Process killed by OS (OOM/SIGKILL). stderr tail: {err_tail}")
                    elif proc.returncode != 0:
                        raise Exception(f"Subprocess failed with code {proc.returncode}. stderr tail: {err_tail}")

                    if not os.path.exists(tmp_out_path) or os.path.getsize(tmp_out_path) == 0:
                        raise Exception(f"Missing or empty output file from Whisper subprocess. stderr tail: {err_tail}")

                    with open(tmp_out_path, 'r') as f:
                        result = json.load(f)

                except subprocess.TimeoutExpired:
                    err_tail = _read_stderr_tail(tmp_stderr_path)
                    raise Exception(f"TimeoutExpired: Subprocess exceeded 300s limit. stderr tail: {err_tail}")
                except subprocess.CalledProcessError as e:
                    err_tail = _read_stderr_tail(tmp_stderr_path)
                    if e.returncode == -9 or e.returncode == 137:
                        raise Exception(f"Process killed by OS (OOM/SIGKILL). stderr tail: {err_tail}")
                    raise Exception(f"Subprocess failed with code {e.returncode}. stderr tail: {err_tail}")
                except json.JSONDecodeError:
                    err_tail = _read_stderr_tail(tmp_stderr_path)
                    raise Exception(f"JSONDecodeError: Could not parse subprocess output file. stderr tail: {err_tail}")
                finally:
                    for p in (tmp_cfg_path, tmp_out_path, tmp_stderr_path):
                        if p and os.path.exists(p):
                            try:
                                os.unlink(p)
                            except Exception:
                                pass
            except Exception as mlx_err:
                logger.error(f"❌ MLX Transcribe (Subprocess) failed: {mlx_err}")
                return {"error": str(mlx_err), "text": "", "segments": []}


        # 2. Process engine results (Common Logic)
        segments = []
        db_hallucinations = []
        
        # Fetch active hallucinations from database
        try:
            from models.database import SessionLocal
            from models.models import WhisperHallucination
            with SessionLocal() as db_session:
                db_hallucinations = db_session.query(WhisperHallucination).filter(WhisperHallucination.is_active == True).all()
        except Exception as db_e:
            logger.error(f"Failed to fetch hallucinations from DB: {db_e}")
            
        import re
        filtered_text = []
        for seg in result.get("segments", []):
            text = seg["text"].strip()
            text = _strip_consecutive_repetitions(text)
            text_lower = text.lower()
            text_clean = text_lower.strip('.!?, ')
            
            # Skip segments that are ONLY punctuation (e.g. '!', '...', '🎶')
            if not text_clean:
                logger.warning(f"⚠️ Filtered punctuation-only segment: '{text}'")
                continue
                
            # Database hallucination filter
            is_hallucination = False
            for h in db_hallucinations:
                if h.language and language and h.language != language:
                    continue
                phrase = h.phrase.lower()
                if h.match_type.value == "exact":
                    if text_clean == phrase or text_lower == phrase:
                        is_hallucination = True
                        break
                else: # CONTAINS
                    if phrase in text_lower:
                        is_hallucination = True
                        break
            
            if is_hallucination:
                logger.warning(f"⚠️ Filtered hallucination (DB): '{text}'")
                continue

            # CJK character filter for non-CJK languages (anti-hallucination)
            has_cjk = re.search(r'[\u4e00-\u9fff\u3040-\u309f\u30a0-\u30ff\uff00-\uffef]', text)
            if has_cjk and language not in ('ja', 'zh', 'ko'):
                logger.warning(f"⚠️ Filtered CJK script hallucination: '{text}'")
                continue
                
            # Segment-level loop hallucination filter
            clean_seg, _ = _detect_and_strip_loop_hallucination(text)
            if not clean_seg:
                logger.warning(f"⚠️ Filtered loop/hallucination segment: '{text}'")
                continue
                
            # Filter out low-confidence segments
            # Tolerating up to 0.85 for commercials
            no_speech_prob = seg.get("no_speech_prob", 0.0)
            if no_speech_prob > 0.85:
                logger.warning(f"⚠️ Filtered low-confidence segment (no_speech_prob={no_speech_prob:.2f}): '{text}'")
                continue
                
            segments.append({
                "start": round(float(seg["start"]), 2),
                "end": round(float(seg["end"]), 2),
                "text": text,
            })
            filtered_text.append(text)
            
        full_text = " ".join(filtered_text)

        # ── Loop hallucination detector ───────────────────────────────────────
        # Even with condition_on_previous_text=False, Whisper can still produce
        # subtle repetition loops. Detect: if any 3-word n-gram repeats > 4x
        # in the full transcript, the entire text is likely a hallucination.
        full_text_before = full_text
        full_text, loop_detected = _detect_and_strip_loop_hallucination(full_text)
        is_uncertain = loop_detected
        uncertainty_reason = "Detector 3 loop detected (repetitive suffix stripped or flagged)" if loop_detected else None
        
        if loop_detected:
            if full_text == "":
                segments = []
            else:
                cleaned_lower = full_text.lower()
                segments = [s for s in segments if s.get("text", "").strip().lower() in cleaned_lower]
            
        # ── Single-word brand hallucination filter ────────────────────────────
        if len(full_text.split()) == 1:
            logger.warning(f"🧹 Single-word hallucination detected ('{full_text.strip()}'). Clearing transcript.")
            full_text = ""
            segments = []
            is_uncertain = True
            uncertainty_reason = "Single-word brand hallucination cleared"

        transcription = {
            "text": full_text,
            "language": result.get("language", "unknown"),
            "segments": segments,
            "word_count": len(full_text.split()),
            "is_uncertain": is_uncertain,
            "uncertainty_reason": uncertainty_reason,
        }
        
        logger.info(f"✅ Transcribed: {len(segments)} segments, {transcription['word_count']} words")
        return transcription

    except Exception as e:
        logger.error(f"❌ Transcription failed (Engine/Processing): {e}")
        return {"error": str(e), "text": "", "segments": []}
    finally:
        pass


def normalize_text(text: str) -> str:
    """
    Aggressive text normalization for comparison:
    - Lowercase
    - Strip ASCII and Unicode punctuation (commas, quotes, ellipses, dashes, etc.)
    - Collapse multiple whitespace characters
    """
    import string
    import unicodedata

    text = (text or "").lower()
    text = "".join(
        " " if (ch in string.punctuation or unicodedata.category(ch).startswith("P")) else ch
        for ch in text
    )
    return " ".join(text.split())



def generate_srt(segments: list, output_path: Optional[str] = None) -> str:
    """
    Generate SRT subtitle file from transcription segments
    
    Args:
        segments: List of segments with start, end, text
        output_path: Optional path to save SRT file
    
    Returns:
        SRT content as string
    """
    srt_lines = []
    
    for i, seg in enumerate(segments, 1):
        start = seg["start"]
        end = seg["end"]
        text = seg["text"]
        
        # Convert to SRT time format: HH:MM:SS,mmm
        def format_time(seconds):
            h = int(seconds // 3600)
            m = int((seconds % 3600) // 60)
            s = int(seconds % 60)
            ms = int((seconds % 1) * 1000)
            return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"
        
        srt_lines.append(str(i))
        srt_lines.append(f"{format_time(start)} --> {format_time(end)}")
        srt_lines.append(text)
        srt_lines.append("")
    
    srt_content = "\n".join(srt_lines)
    
    if output_path:
        with open(output_path, "w", encoding="utf-8") as f:
            f.write(srt_content)
        logger.info(f"✅ SRT saved to: {output_path}")
    
    return srt_content


def compare_transcripts(
    transcript_a: Dict[str, Any],
    transcript_b: Dict[str, Any]
) -> Dict[str, Any]:
    """
    Compare two transcriptions and find differences
    
    Args:
        transcript_a: Acceptance transcription
        transcript_b: Emission transcription
    
    Returns:
        Comparison results with text similarity and differences
    """
    import difflib
    
    logger.info("📊 Comparing transcripts...")
    
    raw_text_a = transcript_a.get("text", "")
    raw_text_b = transcript_b.get("text", "")
    
    # Normalize for comparison
    text_a = normalize_text(raw_text_a)
    text_b = normalize_text(raw_text_b)
    
    if text_a != raw_text_a:
        logger.info(f"Normalized A: {text_a[:100]}...")
    if text_b != raw_text_b:
        logger.info(f"Normalized B: {text_b[:100]}...")
    
    # Word-level comparison on NORMALIZED tokens
    words_a = text_a.split()
    words_b = text_b.split()
    
    # Compute similarity ratio
    matcher = difflib.SequenceMatcher(None, words_a, words_b)
    similarity = matcher.ratio()
    
    # Find differences
    differences = []
    
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            diff = {
                "type": tag,  # 'replace', 'delete', 'insert'
                "acceptance": " ".join(words_a[i1:i2]) if i1 < i2 else "",
                "emission": " ".join(words_b[j1:j2]) if j1 < j2 else "",
                "position": i1,
            }
            differences.append(diff)
    
    # Segment-level comparison for timing (Temporal Matching)
    segments_a = transcript_a.get("segments", [])
    segments_b = transcript_b.get("segments", [])
    
    segment_diffs = []
    used_b_indices = set()
    
    for idx_a, seg_a in enumerate(segments_a):
        start_a, end_a = float(seg_a.get("start", 0.0)), float(seg_a.get("end", 0.0))
        norm_a = normalize_text(seg_a["text"])
        
        best_b_idx = -1
        best_overlap = 0.0
        min_dist = 999.0
        
        for idx_b, seg_b in enumerate(segments_b):
            if idx_b in used_b_indices:
                continue
            start_b, end_b = float(seg_b.get("start", 0.0)), float(seg_b.get("end", 0.0))
            
            overlap_start = max(start_a, start_b)
            overlap_end = min(end_a, end_b)
            overlap = max(0.0, overlap_end - overlap_start)
            
            if overlap > best_overlap:
                best_overlap = overlap
                best_b_idx = idx_b
            elif overlap == 0.0 and best_overlap == 0.0:
                dist = abs(start_a - start_b)
                if dist < min_dist and dist < 2.0: # Max 2 seconds drift
                    min_dist = dist
                    best_b_idx = idx_b
                    
        if best_b_idx != -1:
            used_b_indices.add(best_b_idx)
            seg_b = segments_b[best_b_idx]
            norm_b = normalize_text(seg_b["text"])
            
            if norm_a != norm_b:
                segment_diffs.append({
                    "segment_idx": len(segment_diffs),
                    "time_a": f"{start_a:.1f}s",
                    "time_b": f"{float(seg_b.get('start', 0.0)):.1f}s",
                    "text_a": seg_a["text"],
                    "text_b": seg_b["text"],
                })
        else:
            # Segment A missing in B
            segment_diffs.append({
                "segment_idx": len(segment_diffs),
                "time_a": f"{start_a:.1f}s",
                "time_b": "(missing)",
                "text_a": seg_a["text"],
                "text_b": "",
            })
            
    # Add remaining B segments (Insertions)
    for idx_b, seg_b in enumerate(segments_b):
        if idx_b not in used_b_indices:
            segment_diffs.append({
                "segment_idx": len(segment_diffs),
                "time_a": "(missing)",
                "time_b": f"{float(seg_b.get('start', 0.0)):.1f}s",
                "text_a": "",
                "text_b": seg_b["text"],
            })
    
    # Clear segment differences if there are no actual word differences,
    # to avoid false markers in the UI caused purely by Whisper's arbitrary chunking.
    if len(differences) == 0:
        segment_diffs = []
        
    # --------------------------------------------------------------------------
    # ALIGNED DIALOG TIMELINE
    # Reconstruct perfectly aligned emission text for the UI based on word diff
    # --------------------------------------------------------------------------
    import re
    
    # 1. Map Acceptance words to Acceptance segments
    acc_seg_word_counts = []
    for seg in segments_a:
        norm = normalize_text(seg.get("text", ""))
        acc_seg_word_counts.append(len(norm.split()))

    def get_acc_segment_for_word(word_idx):
        current = 0
        for s_idx, count in enumerate(acc_seg_word_counts):
            if current <= word_idx < current + count:
                return s_idx
            current += count
        return max(0, len(segments_a) - 1)

    # 2. Map Emission words to Acceptance segments using difflib opcodes
    emi_word_to_acc_seg = {}
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == 'equal':
            for offset in range(j2 - j1):
                emi_word_to_acc_seg[j1 + offset] = get_acc_segment_for_word(i1 + offset)
        elif tag in ('replace', 'insert'):
            s_idx = get_acc_segment_for_word(i1)
            for j in range(j1, j2):
                emi_word_to_acc_seg[j] = s_idx

    # 3. Reconstruct Emission text mapped to segments, preserving punctuation
    aligned_emi_texts = ["" for _ in range(len(segments_a))]
    word_idx = 0
    # Use re.split to keep whitespace and punctuation exactly as is
    for tok in re.split(r'(\s+)', raw_text_b):
        if not tok: continue
        if tok.isspace():
            target_idx = max(0, word_idx - 1)
        else:
            norm = normalize_text(tok)
            if norm:
                target_idx = word_idx
                word_idx += 1
            else:
                target_idx = max(0, word_idx - 1)
        
        # Map this emission token to the correct acceptance segment
        s_idx = emi_word_to_acc_seg.get(target_idx, len(segments_a) - 1)
        if 0 <= s_idx < len(aligned_emi_texts):
            aligned_emi_texts[s_idx] += tok

    # 4. Build aligned timeline
    aligned_dialog_timeline = []
    for i, seg_a in enumerate(segments_a):
        acc_text = seg_a.get("text", "").strip()
        emi_text = aligned_emi_texts[i].strip()
        
        # Determine mismatch properly: Compare normalized strings
        has_mismatch = normalize_text(acc_text) != normalize_text(emi_text)
        
        # Edge case: If acceptance had text but emission is completely empty, it's a mismatch
        if acc_text and not emi_text:
            has_mismatch = True
            
        aligned_dialog_timeline.append({
            "timestamp": float(seg_a.get("start", 0.0)),
            "acceptance": acc_text,
            "emission": emi_text,
            "has_mismatch": has_mismatch
        })
        
    result = {
        "text_similarity": round(float(similarity), 4),
        "is_text_match": len(differences) == 0,  # Strict: Any word difference = no match
        "word_count_a": len(words_a),
        "word_count_b": len(words_b),
        "word_differences": differences,  # Return all differences
        "segment_differences": segment_diffs,  # Return all segment differences
        "total_differences": len(differences),
        "acceptance_text": text_a[:500],  # First 500 chars
        "emission_text": text_b[:500],
        "timeline_data": {
            "acceptance_segments": segments_a,
            "emission_segments": segments_b,
            "aligned_dialog_timeline": aligned_dialog_timeline
        }
    }
    
    
    if similarity > 0.95:
        logger.info(f"✅ Transcripts match: {similarity:.1%}")
    else:
        logger.warning(f"⚠️ Transcript differences: {similarity:.1%}, {len(differences)} word changes")
    
    return result

# ==============================================================================
# Phase 6: Independent File Transcription Pipeline
# ==============================================================================

def transcribe_single_file(
    file_path: str,
    language: Optional[str] = None,
    model_name: str = "base",
    use_source_separation: bool = True,
    filter_song: bool = False,
    label: str = "file",
    initial_prompt: Optional[str] = None,
    start_time: Optional[float] = None,
    duration: Optional[float] = None
) -> Dict[str, Any]:
    """
    Process a SINGLE file end-to-end:
    1. Extract audio from video (FFmpeg → WAV 44.1kHz stereo)
    2. Optionally run Demucs CLI → separate vocals
    3. Verify vocals.wav exists and has content
    4. OPTIONAL: Filter out "Song" parts (high music energy)
    5. Transcribe vocals (or mixed audio as fallback) with Whisper
    6. Return structured result
    
    Args:
        file_path: Path to video or audio file
        language: Optional language code for Whisper
        model_name: Whisper model size
        use_source_separation: If True, run Demucs before Whisper
        filter_song: If True, remove segments where music > vocals (remove singing)
        label: Human-readable label for logging
        start_time: Optional start offset in seconds
        duration: Optional duration in seconds
    
    Returns:
        Dict with transcription, segments, language, and separation stats
    """
    import os
    import shutil
    
    logger.info(f"🎬 [{label.upper()}] Starting independent transcription pipeline: {Path(file_path).name} (SS: {start_time}s, T: {duration}s)")
    
    temp_files = []
    temp_dirs = []
    
    try:
        # Step 1: Extract audio from video
        video_extensions = {'.mp4', '.mov', '.avi', '.mkv', '.webm', '.mxf', '.prores'}
        file_ext = Path(file_path).suffix.lower()
        
        if file_ext in video_extensions:
            extracted_path = tempfile.mktemp(suffix=f'_{label}.wav')
            temp_files.append(extracted_path)
            audio_path = extract_audio_from_video(file_path, extracted_path, start_time=start_time, duration=duration)
            logger.info(f"  [{label.upper()}] Audio extracted: {Path(audio_path).name}")
        else:
            audio_path = file_path
            
        # ── SILENCE CHECK: Skip if audio is too quiet (prevents prompt-based hallucinations) ──
        try:
            loudness_info = measure_loudness(audio_path)
            lufs = loudness_info.get("integrated_lufs")  # None when LUFS=-inf (absolute silence)
            if lufs is None or lufs < -60:
                logger.info(f"  [{label.upper()}] 🔇 Audio is silent ({lufs} LUFS). Skipping transcription to prevent hallucinations.")
                return {
                    "transcript": {"text": "", "segments": [], "word_count": 0},
                    "source_separation": {"status": "skipped", "reason": f"Silent audio ({lufs} LUFS)"},
                    "input_file": str(file_path),
                    "used_vocals": False
                }
        except Exception as e:
            logger.warning(f"  [{label.upper()}] Could not check loudness: {e}")

        # Step 2: Source separation (Demucs) — extract clean vocals
        vocals_path = audio_path  # fallback: use mixed audio
        separation_stats = None
        sep_result = None
        
        if use_source_separation:
            logger.info(f"  [{label.upper()}] Running Demucs source separation...")
            sep_dir = tempfile.mkdtemp(prefix=f"demucs_{label}_")
            temp_dirs.append(sep_dir)
            
            sep_result = separate_sources(audio_path, sep_dir)
            
            if "error" in sep_result:
                if "HeavyModelLockError" in sep_result["error"] or "Failed to acquire system-wide heavy model lock" in sep_result["error"]:
                    # Fail-closed: do not fallback to heavy whisper on hardware lock failure!
                    logger.error(f"🛑 [{label.upper()}] Hardware lock failed in Demucs. Aborting transcription to prevent concurrency breaches.")
                    return {
                        "transcript": {"error": f"Hardware lock failure: {sep_result['error']}", "text": "", "segments": []},
                        "source_separation": {"status": "failed", "error": sep_result["error"]},
                        "input_file": str(file_path),
                        "used_vocals": False
                    }
                logger.warning(f"  [{label.upper()}] Demucs failed: {sep_result['error']}. Using mixed audio.")
                separation_stats = {"status": "failed", "error": sep_result["error"]}
            else:
                # Step 3: Verify vocals exist and have content
                vocals_info = sep_result.get("sources", {}).get("vocals", {})
                
                if vocals_info.get("present") and vocals_info.get("path"):
                    vocals_file = vocals_info["path"]
                    
                    if os.path.exists(vocals_file) and os.path.getsize(vocals_file) > 1000:
                        vocals_path = vocals_file
                        logger.info(f"  [{label.upper()}] ✅ Using separated vocals: {Path(vocals_file).name} (energy={vocals_info.get('energy', 0):.6f})")
                        
                        # Apply Song Filter if requested AND Music is dominant
                        if filter_song:
                            # Calculate Music Dominance
                            # vocals_info comes from separate_sources -> stats
                            vocals_energy = vocals_info.get("energy", 0)
                            
                            # Sum other stems energy
                            others_energy = 0.0
                            other_stems = {}
                            for stem in ["drums", "bass", "other"]:
                                stem_info = sep_result.get("sources", {}).get(stem, {})
                                if stem_info.get("path"):
                                    other_stems[stem] = stem_info["path"]
                                    others_energy += stem_info.get("energy", 0)
                            
                            total_energy = vocals_energy + others_energy
                            music_proportion = others_energy / total_energy if total_energy > 0 else 0
                            
                            logger.info(f"  [{label.upper()}] 📊 Music Proportion: {music_proportion:.1%}")
                            
                            # GATE: Only filter if Music is dominant (> 55%)
                            if music_proportion > 0.55:
                                filtered_vocals = str(Path(sep_dir) / "vocals_filtered.wav")
                                if filter_song_vocals(vocals_path, other_stems, filtered_vocals):
                                    vocals_path = filtered_vocals
                                    logger.info(f"  [{label.upper()}] 🕵️‍♂️ Applied Song Filter (Music > 55%)")
                            else:
                                logger.info(f"  [{label.upper()}] 🛡️ Skipped Song Filter (Music < 55%, likely VO)")

                    else:
                        logger.warning(f"  [{label.upper()}] Vocals file missing or empty. Using mixed audio.")
                else:
                    logger.warning(f"  [{label.upper()}] No vocals detected. Using mixed audio.")
                
                separation_stats = {
                    "status": "success",
                    "used_vocals": vocals_path != audio_path,
                    "summary": sep_result.get("summary", {}),
                }
        
        # Step 4: VAD Filtering & Transcription
        is_using_vocals = vocals_path != audio_path
        
        # Apply VAD if enabled and we have valid audio
        enable_vad = os.getenv("ENABLE_VAD_FILTER", "True").lower() in ("true", "1", "yes")
        if enable_vad:
            vad_output_path = tempfile.mktemp(suffix=f'_vad_{label}.wav')
            temp_files.append(vad_output_path)
            try:
                # Parameters based on implementation plan for optimal VO keeping
                apply_vad_filter(
                    vocals_path, 
                    vad_output_path,
                    threshold=0.5,
                    min_silence_duration_ms=400,
                    speech_pad_ms=200
                )
                vocals_path = vad_output_path
            except Exception as e:
                logger.warning(f"  [{label.upper()}] ⚠️ VAD failed, falling back to unfiltered audio: {e}")
                
        logger.info(f"  [{label.upper()}] Transcribing with Whisper (input: {'vocals' if is_using_vocals else 'mixed'})...")
        transcript = transcribe_audio(vocals_path, language=language, model_name=model_name, initial_prompt=initial_prompt)
        
        # ── RETRY FALLBACK: If vocals yielded empty text, try original mixed audio ──
        # Only fallback if it's NOT extremely music-dominant.
        # If it is extremely music-dominant (>70% music), an empty transcript is expected (just music) and falling back would cause hallucinations.
        music_prop = sep_result.get("summary", {}).get("music_proportion", 0) if sep_result else 0
        is_music_dominant_for_fallback = music_prop > 0.70
        
        word_count = transcript.get("word_count", 0)
        if is_using_vocals and (not transcript.get("text") or word_count < 10) and not transcript.get("error"):
            if not is_music_dominant_for_fallback:
                logger.warning(f"  [{label.upper()}] ⚠️ Empty or short transcript ({word_count} words) from vocals. Retrying with MIXED audio...")
                transcript = transcribe_audio(audio_path, language=language, model_name=model_name, initial_prompt=initial_prompt)
                is_using_vocals = False # Mark that we ended up using mixed
            else:
                logger.info(f"  [{label.upper()}] 🛑 Empty or short transcript ({word_count} words) from vocals, but track is EXTREMELY music-dominant (Music: {music_prop:.1%}). Skipping fallback to prevent hallucinations.")
        
        if transcript.get("error"):
            logger.error(f"  [{label.upper()}] Whisper failed: {transcript['error']}")
        else:
            logger.info(f"  [{label.upper()}] ✅ Transcribed: {transcript.get('word_count', 0)} words, {len(transcript.get('segments', []))} segments")
        
        # Step 5: Return structured result
        return {
            "transcript": transcript,
            "source_separation": separation_stats,
            "input_file": str(file_path),
            "used_vocals": is_using_vocals,
        }
        
    except Exception as e:
        logger.error(f"  [{label.upper()}] Pipeline failed: {e}")
        return {
            "transcript": {"error": str(e), "text": "", "segments": []},
            "source_separation": {"status": "error", "error": str(e)},
            "input_file": str(file_path),
            "used_vocals": False,
        }
    finally:
        # Cleanup temp files (but keep Demucs dirs alive until we're done)
        for f in temp_files:
            if os.path.exists(f):
                try:
                    os.remove(f)
                except:
                    pass
        for d in temp_dirs:
            if os.path.exists(d):
                try:
                    shutil.rmtree(d)
                except:
                    pass


def compare_spoken_text(
    acceptance_path: str,
    emission_path: str,
    language: Optional[str] = None,
    model_name: str = "base",
    use_separated_vocals: bool = True,
    filter_song: bool = False,
    audio_similarity_score: Optional[float] = None,
    force_stt: bool = False,
    initial_prompt: Optional[str] = None,
    start_time_acc: Optional[float] = None,
    start_time_emi: Optional[float] = None,
    duration: Optional[float] = None
) -> Dict[str, Any]:
    """
    Full spoken text comparison pipeline:
    1. Process acceptance file independently (extract → Demucs → [Filter] → Whisper)
    2. Process emission file independently (extract → Demucs → [Filter] → Whisper)
    3. Compare transcriptions
    
    Each file is processed completely independently via transcribe_single_file(),
    eliminating duplicate Demucs runs and ensuring clean separation.
    
    Args:
        acceptance_path: Path to acceptance video/audio
        emission_path: Path to emission video/audio
        language: Optional language code
        model_name: Whisper model size
        use_separated_vocals: If True, use Demucs before Whisper
        start_time_acc: Optional start offset in seconds for acceptance
        start_time_emi: Optional start offset in seconds for emission
        duration: Optional duration in seconds
    
    Returns:
        Complete comparison results with both transcripts and diff
    """
    import gc
    
    # FAST PATH: Skip heavy Demucs+Whisper when audio is near-identical.
    # Demucs is non-deterministic — identical files can yield slightly different vocal
    # separation results, causing Whisper to transcribe a different audio subset → false VO positives.
    # Threshold 0.98 (not 1.0) ensures files with tiny differences still go through STT.
    # Logic: Skip ONLY IF similarity is high AND force_stt is False.
    if not force_stt and audio_similarity_score is not None and audio_similarity_score >= 0.98:
        logger.info(
            f"✅ FAST PATH: Audio similarity {audio_similarity_score:.4f} >= 0.98. "
            f"Skipping Demucs+Whisper to avoid false positives and save ~3 GB RAM."
        )
        return {
            "transcript_acceptance": {"text": "", "segments": [], "word_count": 0},
            "transcript_emission": {"text": "", "segments": [], "word_count": 0},
            "comparison": {
                "text_similarity": None,
                "is_text_match": None,
                "word_count_a": 0,
                "word_count_b": 0,
                "word_differences": [],
                "segment_differences": [],
                "total_differences": 0,
                "acceptance_text": "",
                "emission_text": "",
            },
            "status": "skipped",
            "text_similarity": None,
            "is_text_match": None,
            "skipped_reason": (
                f"Audio similarity {audio_similarity_score:.4f} >= 0.98. "
                "STT skipped to avoid false positives from source separation non-determinism."
            ),
            "pipeline_info": {"skipped": True},
            "detected_language": language or "unknown",
            "voiceover": None,
        }
    
    # ── AUDIO STREAM PROBE: Handle no-audio vs asymmetric audio ────────────────
    acc_streams = get_audio_stream_count(Path(acceptance_path))
    emi_streams = get_audio_stream_count(Path(emission_path))

    if acc_streams == 0 and emi_streams == 0:
        logger.info("🔇 NO-AUDIO GUARD: Neither file contains audio streams. Skipping STT.")
        return {
            "transcript_acceptance": {"text": "", "segments": [], "word_count": 0, "has_audio_stream": False},
            "transcript_emission": {"text": "", "segments": [], "word_count": 0, "has_audio_stream": False},
            "comparison": {
                "text_similarity": None,
                "is_text_match": None,
                "word_count_a": 0,
                "word_count_b": 0,
                "word_differences": [],
                "segment_differences": [],
                "total_differences": 0,
                "acceptance_text": "",
                "emission_text": "",
                "timeline_data": {"acceptance_segments": [], "emission_segments": []},
            },
            "status": "skipped",
            "text_similarity": None,
            "is_text_match": None,
            "skipped_reason": "NO_AUDIO_STREAMS: Both files lack audio streams.",
            "pipeline_info": {"skipped": True},
            "detected_language": language or "unknown",
            "voiceover": None,
        }

    # Handle asymmetric audio (one file has audio, the other is silent)
    if (acc_streams > 0 and emi_streams == 0) or (acc_streams == 0 and emi_streams > 0):
        logger.warning("⚠️ AUDIO MISMATCH: Asymmetric audio streams. Transcribing the audio-bearing file only.")
        if acc_streams > 0:
            result_a = transcribe_single_file(
                acceptance_path, language=language, model_name=model_name,
                use_source_separation=use_separated_vocals, filter_song=filter_song,
                label="acceptance", initial_prompt=initial_prompt,
                start_time=start_time_acc, duration=duration
            )
            transcript_a = result_a.get("transcript", {"text": "", "segments": []})
            transcript_b = {"text": "", "segments": [], "word_count": 0, "has_audio_stream": False, "stream_status": "NO_AUDIO_STREAM_IN_FILE"}
        else:
            result_b = transcribe_single_file(
                emission_path, language=language, model_name=model_name,
                use_source_separation=use_separated_vocals, filter_song=filter_song,
                label="emission", initial_prompt=initial_prompt,
                start_time=start_time_emi, duration=duration
            )
            transcript_a = {"text": "", "segments": [], "word_count": 0, "has_audio_stream": False, "stream_status": "NO_AUDIO_STREAM_IN_FILE"}
            transcript_b = result_b.get("transcript", {"text": "", "segments": []})

        return {
            "status": "completed",
            "transcript_acceptance": transcript_a,
            "transcript_emission": transcript_b,
            "comparison": {
                "text_similarity": 0.0,
                "is_text_match": False,
                "word_count_a": transcript_a.get("word_count", 0),
                "word_count_b": transcript_b.get("word_count", 0),
                "word_differences": [{"acceptance": transcript_a.get("text", ""), "emission": "(missing audio stream)"}],
                "segment_differences": [],
                "total_differences": 1,
                "acceptance_text": transcript_a.get("text", ""),
                "emission_text": transcript_b.get("text", ""),
            },
            "text_similarity": 0.0,
            "is_text_match": False,
            "is_uncertain": True,
            "uncertainty_reason": "AUDIO_MISMATCH: One file contains audio, the other has no audio streams.",
            "audio_mismatch": True,
            "pipeline_info": {"asymmetric_audio": True},
            "detected_language": transcript_a.get("language") or transcript_b.get("language"),
        }

    logger.info("🎙️ Starting full spoken text comparison (audio similarity below threshold)...")
    
    # Process acceptance file
    logger.info("=" * 60)
    logger.info("📗 ACCEPTANCE FILE")
    logger.info("=" * 60)
    result_a = transcribe_single_file(
        acceptance_path,
        language=language,
        model_name=model_name,
        use_source_separation=use_separated_vocals,
        filter_song=filter_song,
        label="acceptance",
        initial_prompt=initial_prompt,
        start_time=start_time_acc,
        duration=duration
    )
    
    # Free memory between heavy processing
    gc.collect()
    
    # Process emission file  
    logger.info("=" * 60)
    logger.info("📕 EMISSION FILE")
    logger.info("=" * 60)
    result_b = transcribe_single_file(
        emission_path,
        language=language,
        model_name=model_name,
        use_source_separation=use_separated_vocals,
        filter_song=filter_song,
        label="emission",
        initial_prompt=initial_prompt,
        start_time=start_time_emi,
        duration=duration
    )
    
    gc.collect()
    
    # Compare transcripts
    transcript_a = result_a.get("transcript", {"text": "", "segments": []})
    transcript_b = result_b.get("transcript", {"text": "", "segments": []})
    
    logger.info("📊 Comparing transcripts...")
    comparison = compare_transcripts(transcript_a, transcript_b)
    similarity = comparison.get("text_similarity", 0)
    
    # ── ANTI-HALLUCINATION FALLBACK ──
    # If the first transcription failed to match well, Whisper might have hallucinated 
    # background singing/music. We conditionally retry transcribing the emission file,
    # but this time we "force" Whisper to look for the Acceptance text by passing it as initial_prompt.
    if similarity < 0.95 and transcript_a.get("text"):
        logger.warning(f"⚠️ Initial similarity is {similarity:.1%}. Trying anti-hallucination fallback for Emission...")
        fallback_prompt = transcript_a.get("text", "")
        
        result_b_fallback = transcribe_single_file(
            emission_path,
            language=language,
            model_name=model_name,
            use_source_separation=use_separated_vocals,
            filter_song=filter_song,
            label="emission_fallback",
            initial_prompt=fallback_prompt,
            start_time=start_time_emi,
            duration=duration
        )
        
        transcript_b_fallback = result_b_fallback.get("transcript", {"text": "", "segments": []})
        comparison_fallback = compare_transcripts(transcript_a, transcript_b_fallback)
        similarity_fallback = comparison_fallback.get("text_similarity", 0)
        
        if similarity_fallback > similarity:
            logger.info(f"✅ Fallback improved similarity: {similarity:.1%} -> {similarity_fallback:.1%}. Using fallback results.")
            result_b = result_b_fallback
            transcript_b = transcript_b_fallback
            comparison = comparison_fallback
            similarity = similarity_fallback
        else:
            logger.info(f"❌ Fallback did not improve similarity ({similarity_fallback:.1%} <= {similarity:.1%}). Keeping original results.")

    
    err_a = transcript_a.get("error")
    err_b = transcript_b.get("error")
    if err_a or err_b:
        status = "failed"
        err_msg = err_a or err_b
        text_similarity = None
        is_text_match = None
    else:
        wc_a = transcript_a.get("word_count", 0)
        wc_b = transcript_b.get("word_count", 0)
        if wc_a == 0 and wc_b == 0:
            status = "completed_no_speech"
            text_similarity = None
            is_text_match = None
        else:
            status = "completed"
            text_similarity = comparison.get("text_similarity")
            is_text_match = comparison.get("is_text_match", False)

    is_uncertain = transcript_a.get("is_uncertain", False) or transcript_b.get("is_uncertain", False)
    uncertainty_reasons = []
    if transcript_a.get("is_uncertain"):
        uncertainty_reasons.append(f"acceptance: {transcript_a.get('uncertainty_reason', 'repetition loop stripped')}")
    if transcript_b.get("is_uncertain"):
        uncertainty_reasons.append(f"emission: {transcript_b.get('uncertainty_reason', 'repetition loop stripped')}")
    uncertainty_reason = "; ".join(uncertainty_reasons) if uncertainty_reasons else None

    if status in ("completed_no_speech", "failed"):
        comparison["text_similarity"] = None
        comparison["is_text_match"] = None

    result = {
        "status": status,
        "transcript_acceptance": transcript_a,
        "transcript_emission": transcript_b,
        "comparison": comparison,
        "text_similarity": text_similarity,
        "is_text_match": is_text_match,
        "is_uncertain": is_uncertain,
        "uncertainty_reason": uncertainty_reason,
        "error_message": (err_a or err_b) if (err_a or err_b) else None,
        "pipeline_info": {
            "acceptance_used_vocals": result_a.get("used_vocals", False),
            "emission_used_vocals": result_b.get("used_vocals", False),
            "acceptance_separation": result_a.get("source_separation"),
            "emission_separation": result_b.get("source_separation"),
        },
        "detected_language": transcript_a.get("language") or transcript_b.get("language"),
    }
    
    if similarity > 0.95:
        logger.info(f"✅ Transcripts match: {similarity:.1%}")
    else:
        logger.warning(f"⚠️ Transcript differences: {similarity:.1%}")
    
    return result

