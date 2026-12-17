"""
New Video Compare - Video Processor
Main video processing and comparison engine
"""

import os
import logging
import tempfile
import shutil
import cv2
import numpy as np
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from skimage.metrics import structural_similarity as ssim

from .utils.ffmpeg_utils import FFmpegUtils, VideoMetadata
from .utils.video_utils import VideoUtils, VideoInfo
from .utils.frame_utils import FrameUtils
from .exceptions import (
    VideoProcessingError,
    VideoFileNotFoundError,
    VideoResolutionMismatchError,
    ProcessingTimeoutError,
    InsufficientVideoDataError,
)


logger = logging.getLogger(__name__)


@dataclass
class ProcessingJob:
    """Video processing job configuration"""

    job_id: int
    acceptance_file_path: str
    emission_file_path: str
    output_dir: str
    processing_config: Dict[str, Any]
    created_at: datetime


@dataclass
class ProcessingResult:
    """Video processing results"""

    job_id: int
    processing_time: float
    total_frames_analyzed: int
    frames_with_differences: int
    overall_similarity: float
    frame_analysis_complete: bool
    # Detailed Analysis Results
    difference_timestamps: List[float] = None
    frame_similarities: List[float] = None
    diff_image_paths: Dict[str, str] = None
    
    # Technical metrics
    acceptance_metadata: Optional[VideoMetadata] = None
    emission_metadata: Optional[VideoMetadata] = None

    is_arpp_slate: bool = False
    duration_difference: float = 0.0

    # Error status
    error_message: Optional[str] = None


def _is_head_slate_10s(short_video_path: str, long_video_path: str) -> bool:
    """
    Distinguish a 10s head ARPP/Clearcast slate (commercial starts at 10.0s in
    the longer file) from a 10s trailing hold/freeze (commercial starts at 0.0s).
    Returns True if the 10s-shifted segment matches better than 0.0s.
    """
    try:
        def _grab_gray(path: str, t_sec: float) -> Optional[np.ndarray]:
            cap = cv2.VideoCapture(path)
            if not cap.isOpened():
                return None
            fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(round(t_sec * fps)))
            ok, frame = cap.read()
            cap.release()
            if not ok or frame is None:
                return None
            small = cv2.resize(frame, (320, 180))
            return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

        g_short = _grab_gray(short_video_path, 0.5)
        g_long_head = _grab_gray(long_video_path, 0.5)
        g_long_shifted = _grab_gray(long_video_path, 10.5)
        if g_short is None or g_long_head is None or g_long_shifted is None:
            return True
        ssim_head = float(ssim(g_short, g_long_head))
        ssim_shifted = float(ssim(g_short, g_long_shifted))
        if ssim_head > ssim_shifted + 0.15:
            logger.info(
                f"ℹ️ Detected 10s trailing hold/pad instead of head slate "
                f"(ssim@0.5s={ssim_head:.3f} vs ssim@10.5s={ssim_shifted:.3f}) -> offset=0.0s"
            )
            return False
        return True
    except Exception as exc:
        logger.debug(f"Head slate check failed ({exc}), assuming head slate")
        return True


def _count_leading_true(mask_1d: np.ndarray) -> int:
    """Count contiguous True elements from index 0."""
    if mask_1d.size == 0 or not bool(mask_1d[0]):
        return 0
    false_indices = np.flatnonzero(~mask_1d)
    return int(false_indices[0]) if false_indices.size > 0 else int(mask_1d.size)


def _detect_letterbox_bounds(
    acc_y: np.ndarray, em_y: np.ndarray, luma_thresh: int = 18
) -> tuple[int, int, int, int]:
    """
    Detect shared black letterbox/pillarbox bars (luma < 18 in both frames)
    and return active region (y_start, y_end, x_start, x_end).
    """
    h, w = acc_y.shape
    both_dark = (acc_y < luma_thresh) & (em_y < luma_thresh)
    row_black = np.all(both_dark, axis=1)
    col_black = np.all(both_dark, axis=0)

    top_bar = _count_leading_true(row_black)
    bottom_bar = _count_leading_true(row_black[::-1])
    left_bar = _count_leading_true(col_black)
    right_bar = _count_leading_true(col_black[::-1])

    y_start = top_bar
    y_end = h - bottom_bar
    x_start = left_bar
    x_end = w - right_bar

    if y_end - y_start < 40 or x_end - x_start < 40:
        return 0, h, 0, w
    return y_start, y_end, x_start, x_end


def analyze_frame_pair_tiled(
    acc_frame: np.ndarray,
    em_frame: np.ndarray,
    tile_size: int = 40,
    max_diff_width: int = 1280,
) -> Dict[str, Any]:
    """
    Compare two BGR frames using:
    1. Letterbox/pillarbox border detection (luma < 18) with +-3px border masking.
    2. Dual-threshold absdiff mask (>35 in bottom 22% legal zone, >40 elsewhere).
    3. Connected-components noise filter (keeps area >= 6px; preserves 1-2px text).
    4. 40x40px tiled diff ratio and local SSIM evaluation.
    """
    if acc_frame.shape != em_frame.shape:
        em_frame = cv2.resize(em_frame, (acc_frame.shape[1], acc_frame.shape[0]))

    h_orig, w_orig = acc_frame.shape[:2]
    scale_diff = min(1.0, max_diff_width / float(w_orig))
    new_w = max(1, int(w_orig * scale_diff))
    new_h = max(1, int(h_orig * scale_diff))

    if scale_diff < 1.0:
        acc_small = cv2.resize(acc_frame, (new_w, new_h))
        em_small = cv2.resize(em_frame, (new_w, new_h))
    else:
        acc_small = acc_frame
        em_small = em_frame

    acc_y = cv2.cvtColor(acc_small, cv2.COLOR_BGR2GRAY)
    em_y = cv2.cvtColor(em_small, cv2.COLOR_BGR2GRAY)

    ssim_value, ssim_map = ssim(acc_y, em_y, full=True)
    global_ssim = float(max(0.0, min(1.0, ssim_value)))

    y_start, y_end, x_start, x_end = _detect_letterbox_bounds(acc_y, em_y, luma_thresh=18)
    active_h = y_end - y_start
    legal_y_start = y_start + int(round(active_h * 0.78))

    diff = cv2.absdiff(acc_small, em_small)
    diff_gray = cv2.cvtColor(diff, cv2.COLOR_BGR2GRAY)

    diff_thresh = (diff_gray > 40).astype(np.uint8) * 255
    if legal_y_start < y_end and x_start < x_end:
        diff_thresh[legal_y_start:y_end, x_start:x_end] = (
            diff_gray[legal_y_start:y_end, x_start:x_end] > 35
        ).astype(np.uint8) * 255

    # Zero out +-3px around detected letterbox/pillarbox borders to ignore H.264 ringing
    # (ssim_map uses an 11x11 window, so mask +-5px around borders for tile_ssim)
    if y_start > 0:
        diff_thresh[max(0, y_start - 3) : min(new_h, y_start + 4), :] = 0
        ssim_map[max(0, y_start - 5) : min(new_h, y_start + 6), :] = 1.0
    if y_end < new_h:
        diff_thresh[max(0, y_end - 3) : min(new_h, y_end + 4), :] = 0
        ssim_map[max(0, y_end - 5) : min(new_h, y_end + 6), :] = 1.0
    if x_start > 0:
        diff_thresh[:, max(0, x_start - 3) : min(new_w, x_start + 4)] = 0
        ssim_map[:, max(0, x_start - 5) : min(new_w, x_start + 6)] = 1.0
    if x_end < new_w:
        diff_thresh[:, max(0, x_end - 3) : min(new_w, x_end + 4)] = 0
        ssim_map[:, max(0, x_end - 5) : min(new_w, x_end + 6)] = 1.0

    # Filter isolated 1-5px noise via connectedComponentsWithStats (keep area >= 6px)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(diff_thresh, connectivity=8)
    areas = stats[:, cv2.CC_STAT_AREA]
    keep = areas >= 6
    keep[0] = False
    diff_clean = np.where(keep[labels], np.uint8(255), np.uint8(0))

    max_legal_tile_diff_ratio = 0.0
    max_main_tile_diff_ratio = 0.0
    min_legal_tile_ssim = 1.0
    min_main_tile_ssim = 1.0
    legal_ssim_triggered = False
    main_ssim_triggered = False

    for ty in range(y_start, y_end, tile_size):
        ty_end = min(y_end, ty + tile_size)
        is_legal_tile = ty_end > legal_y_start
        for tx in range(x_start, x_end, tile_size):
            tx_end = min(x_end, tx + tile_size)
            tile_area = float((ty_end - ty) * (tx_end - tx))
            if tile_area <= 0:
                continue
            tile_diff_ratio = float(np.count_nonzero(diff_clean[ty:ty_end, tx:tx_end])) / tile_area
            tile_ssim = float(np.mean(ssim_map[ty:ty_end, tx:tx_end]))

            if is_legal_tile:
                if tile_diff_ratio > max_legal_tile_diff_ratio:
                    max_legal_tile_diff_ratio = tile_diff_ratio
                if tile_ssim < min_legal_tile_ssim:
                    min_legal_tile_ssim = tile_ssim
                if tile_diff_ratio > 0.015 and tile_ssim < 0.82:
                    legal_ssim_triggered = True
            else:
                if tile_diff_ratio > max_main_tile_diff_ratio:
                    max_main_tile_diff_ratio = tile_diff_ratio
                if tile_ssim < min_main_tile_ssim:
                    min_main_tile_ssim = tile_ssim
                if tile_diff_ratio > 0.015 and tile_ssim < 0.78:
                    main_ssim_triggered = True

    reasons: List[str] = []
    if max_legal_tile_diff_ratio > 0.025:
        reasons.append(f"legal_tile_diff={max_legal_tile_diff_ratio:.3f}>0.025")
    if legal_ssim_triggered:
        reasons.append(f"legal_tile_ssim={min_legal_tile_ssim:.3f}<0.82")
    if max_main_tile_diff_ratio > 0.06:
        reasons.append(f"main_tile_diff={max_main_tile_diff_ratio:.3f}>0.060")
    if main_ssim_triggered:
        reasons.append(f"main_tile_ssim={min_main_tile_ssim:.3f}<0.78")
    if global_ssim < 0.82:
        reasons.append(f"global_ssim={global_ssim:.3f}<0.82")

    return {
        "is_different": len(reasons) > 0,
        "global_ssim": global_ssim,
        "max_legal_tile_diff_ratio": max_legal_tile_diff_ratio,
        "min_legal_tile_ssim": min_legal_tile_ssim,
        "max_main_tile_diff_ratio": max_main_tile_diff_ratio,
        "min_main_tile_ssim": min_main_tile_ssim,
        "reasons": reasons,
        "diff_mask": diff_clean,
        "active_bounds": (y_start, y_end, x_start, x_end),
    }


class VideoProcessor:
    """
    Main video processing engine
    Handles video comparison workflow from start to finish
    """

    def __init__(
        self,
        temp_dir: Optional[str] = None,
        ffmpeg_path: str = "ffmpeg",
        ffprobe_path: str = "ffprobe",
    ):
        """
        Initialize Video Processor

        Args:
            temp_dir: Temporary directory for processing files
            ffmpeg_path: Path to ffmpeg executable
            ffprobe_path: Path to ffprobe executable
        """
        self.temp_dir = (
            Path(temp_dir)
            if temp_dir
            else Path(tempfile.gettempdir()) / "new_video_compare"
        )
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        # Initialize utilities
        self.ffmpeg = FFmpegUtils(ffmpeg_path, ffprobe_path)
        self.video_utils = VideoUtils(self.ffmpeg)
        self.frame_utils = FrameUtils()

        # Processing state
        self.current_job: Optional[ProcessingJob] = None
        self.is_processing = False

        logger.info(f"🎬 VideoProcessor initialized")
        logger.info(f"📁 Temp directory: {self.temp_dir}")

    def process_comparison(
        self,
        job_id: int,
        acceptance_file: str,
        emission_file: str,
        processing_config: Optional[Dict[str, Any]] = None,
    ) -> ProcessingResult:
        """
        Main video comparison processing method

        Args:
            job_id: Unique job identifier
            acceptance_file: Path to acceptance video file
            emission_file: Path to emission video file
            processing_config: Processing configuration options

        Returns:
            ProcessingResult with comparison results

        Raises:
            VideoProcessingError: If processing fails
        """
        start_time = datetime.now(timezone.utc)
        processing_start = start_time.timestamp()

        logger.info(f"🚀 Starting video comparison job {job_id}")
        logger.info(f"📄 Acceptance: {Path(acceptance_file).name}")
        logger.info(f"📄 Emission: {Path(emission_file).name}")

        # Set processing state
        self.is_processing = True
        self.current_job = ProcessingJob(
            job_id=job_id,
            acceptance_file_path=acceptance_file,
            emission_file_path=emission_file,
            output_dir=str(self.temp_dir / f"job_{job_id}"),
            processing_config=processing_config or {},
            created_at=start_time,
        )

        try:
            # Step 1: Validate input files
            logger.info("📋 Step 1: Validating input files...")
            acceptance_info, emission_info = self._validate_input_files(
                acceptance_file, emission_file
            )

            # Step 2: Check compatibility
            logger.info("🔄 Step 2: Checking video compatibility...")
            compatibility = self._check_compatibility(acceptance_info, emission_info)

            # Step 3: Prepare processing environment
            logger.info("🛠️ Step 3: Preparing processing environment...")
            job_temp_dir = self._prepare_processing_environment(job_id)

            # Step 4: Extract frames for analysis
            logger.info("🎬 Step 4: Extracting frames...")
            extract_result = self._extract_frames_for_analysis(
                acceptance_file, emission_file, job_temp_dir, processing_config, acceptance_info, emission_info
            )
            acceptance_frames, emission_frames = extract_result["acceptance_frames"], extract_result["emission_frames"]
            is_arpp_slate = extract_result["is_arpp_slate"]
            duration_difference = extract_result["duration_difference"]

            # Step 5: Perform frame-by-frame comparison
            logger.info("🔍 Step 5: Performing frame comparison...")
            comparison_results = self._compare_frames(
                acceptance_frames, emission_frames
            )

            # Step 6: Generate final results
            logger.info("📊 Step 6: Generating results...")
            processing_time = datetime.now(timezone.utc).timestamp() - processing_start

            result = ProcessingResult(
                job_id=job_id,
                processing_time=processing_time,
                total_frames_analyzed=len(acceptance_frames),
                frames_with_differences=comparison_results["frames_with_differences"],
                overall_similarity=comparison_results["overall_similarity"],
                frame_analysis_complete=True,
                acceptance_metadata=acceptance_info,
                emission_metadata=emission_info,
                frame_similarities=comparison_results["frame_similarities"],
                difference_timestamps=comparison_results["difference_timestamps"],
                diff_image_paths=comparison_results["diff_image_paths"],
                is_arpp_slate=is_arpp_slate,
                duration_difference=duration_difference,
            )

            logger.info(f"✅ Processing complete: {processing_time:.2f}s")
            logger.info(f"📊 Overall similarity: {result.overall_similarity:.3f}")
            logger.info(f"🔍 Frames analyzed: {result.total_frames_analyzed}")
            logger.info(f"⚠️ Differences found: {result.frames_with_differences}")

            return result

        except Exception as e:
            processing_time = datetime.now(timezone.utc).timestamp() - processing_start
            error_message = f"Processing failed: {str(e)}"

            logger.error(f"❌ {error_message}")

            # Return error result
            return ProcessingResult(
                job_id=job_id,
                processing_time=processing_time,
                total_frames_analyzed=0,
                frames_with_differences=0,
                overall_similarity=0.0,
                frame_analysis_complete=False,
                error_message=error_message,
            )

        finally:
            # Cleanup
            self.is_processing = False
            self.current_job = None
            # self._cleanup_processing_files(job_id)  # DISABLED: We need to keep diff images for the UI!

    def _validate_input_files(
        self, acceptance_file: str, emission_file: str
    ) -> Tuple[VideoInfo, VideoInfo]:
        """Validate both input video files"""
        logger.debug("Validating acceptance file...")
        acceptance_info = self.video_utils.validate_video_file(acceptance_file)

        if not acceptance_info.is_valid:
            raise VideoProcessingError(
                f"Acceptance file validation failed: {', '.join(acceptance_info.validation_errors)}"
            )

        logger.debug("Validating emission file...")
        emission_info = self.video_utils.validate_video_file(emission_file)

        if not emission_info.is_valid:
            raise VideoProcessingError(
                f"Emission file validation failed: {', '.join(emission_info.validation_errors)}"
            )

        return acceptance_info, emission_info

    def _check_compatibility(
        self, acceptance_info: VideoInfo, emission_info: VideoInfo
    ) -> Dict[str, Any]:
        """Check if videos are compatible for comparison"""
        compatibility = self.video_utils.compare_video_compatibility(
            acceptance_info.file_path, emission_info.file_path
        )

        if not compatibility["compatible"]:
            error_msgs = compatibility.get("errors", [])
            raise VideoResolutionMismatchError(
                f"Videos are not compatible for comparison: {', '.join(error_msgs)}"
            )

        # Log warnings
        warnings = compatibility.get("warnings", [])
        for warning in warnings:
            logger.warning(f"⚠️ Compatibility warning: {warning}")

        return compatibility

    def _prepare_processing_environment(self, job_id: int) -> Path:
        """Prepare temporary directory for processing"""
        job_temp_dir = self.temp_dir / f"job_{job_id}"

        # Clean up if exists
        if job_temp_dir.exists():
            shutil.rmtree(job_temp_dir)

        # Create fresh directories
        job_temp_dir.mkdir(parents=True)
        (job_temp_dir / "acceptance_frames").mkdir()
        (job_temp_dir / "emission_frames").mkdir()
        (job_temp_dir / "results").mkdir()

        logger.debug(f"Created processing environment: {job_temp_dir}")
        return job_temp_dir

    def _extract_frames_for_analysis(
        self,
        acceptance_file: str,
        emission_file: str,
        job_temp_dir: Path,
        processing_config: Dict[str, Any],
        acceptance_info: VideoInfo,
        emission_info: VideoInfo,
    ) -> Dict[str, Any]:
        """Extract frames from both videos for analysis"""

        # Get processing configuration
        frame_rate = processing_config.get(
            "analysis_fps", 1.0
        )  # 1 frame per second default
        max_frames = processing_config.get("max_frames", 300)  # Max 5 minutes at 1fps
        
        # Determine ARPP/Clearcast slate logic based on duration diff
        dur_acc = acceptance_info.metadata.duration
        dur_emi = emission_info.metadata.duration
        duration_difference = abs(dur_acc - dur_emi)
        is_arpp_slate = False
        
        start_time_acc = processing_config.get("start_time", 0)
        start_time_emi = processing_config.get("start_time", 0)

        if 10.5 <= duration_difference <= 11.5:
            short_p = emission_file if dur_acc > dur_emi else acceptance_file
            long_p = acceptance_file if dur_acc > dur_emi else emission_file
            if _is_head_slate_10s(short_p, long_p):
                is_arpp_slate = True
                logger.info("⚠️ Detected ARPP/Clearcast slate (11s difference). Applying +10s offset to longer video...")
                if dur_acc > dur_emi:
                    start_time_acc += 10.0
                else:
                    start_time_emi += 10.0
        elif 9.5 <= duration_difference <= 10.5:
            short_p = emission_file if dur_acc > dur_emi else acceptance_file
            long_p = acceptance_file if dur_acc > dur_emi else emission_file
            if _is_head_slate_10s(short_p, long_p):
                is_arpp_slate = True
                logger.info("⚠️ Detected Clearcast slate (10s difference). Applying +10s offset to longer video...")
                if dur_acc > dur_emi:
                    start_time_acc += 10.0
                else:
                    start_time_emi += 10.0

        logger.info(
            f"🎬 Extraction config: {frame_rate}fps, max {max_frames} frames, "
            f"acc_start {start_time_acc}s, emi_start {start_time_emi}s"
        )

        # Extract acceptance frames
        logger.debug("Extracting acceptance frames...")
        acceptance_frame_dir = job_temp_dir / "acceptance_frames"
        acceptance_frames = self.ffmpeg.extract_frames(
            video_path=acceptance_file,
            output_dir=str(acceptance_frame_dir),
            frame_rate=frame_rate,
            start_time=start_time_acc if start_time_acc > 0 else None,
        )

        # Limit frames if needed
        if len(acceptance_frames) > max_frames:
            acceptance_frames = acceptance_frames[:max_frames]
            logger.info(f"⚠️ Limited acceptance frames to {max_frames}")

        # Extract emission frames (same number as acceptance)
        logger.debug("Extracting emission frames...")
        emission_frame_dir = job_temp_dir / "emission_frames"
        emission_frames = self.ffmpeg.extract_frames(
            video_path=emission_file,
            output_dir=str(emission_frame_dir),
            frame_rate=frame_rate,
            start_time=start_time_emi if start_time_emi > 0 else None,
        )

        # Match frame count
        min_frames = min(len(acceptance_frames), len(emission_frames), max_frames)
        acceptance_frames = acceptance_frames[:min_frames]
        emission_frames = emission_frames[:min_frames]

        logger.info(f"✅ Extracted {len(acceptance_frames)} frame pairs for analysis")

        return {
            "acceptance_frames": acceptance_frames,
            "emission_frames": emission_frames,
            "is_arpp_slate": is_arpp_slate,
            "duration_difference": duration_difference,
        }

    def _compare_frames(
        self, acceptance_frames: List[str], emission_frames: List[str]
    ) -> Dict[str, Any]:
        """
        Compare frames using basic MSE algorithm
        (This will be enhanced with advanced algorithms in later steps)
        """
        if len(acceptance_frames) != len(emission_frames):
            raise InsufficientVideoDataError("Frame count mismatch between videos")

        num_frames = len(acceptance_frames)
        start_time = datetime.now(timezone.utc)

        frame_similarities = []
        difference_timestamps = []
        frames_with_differences = 0

        similarity_threshold = 0.95  # 95% similarity threshold

        logger.info(f"🔍 Comparing {num_frames} frame pairs...")

        # Prepare diff frames directory
        diff_frames_dir = Path(acceptance_frames[0]).parent.parent / "diff_frames"
        diff_frames_dir.mkdir(exist_ok=True)
        diff_image_paths = {}

        for i, (acc_frame_path, em_frame_path) in enumerate(
            zip(acceptance_frames, emission_frames)
        ):
            try:
                # Load frames
                acc_frame = self.frame_utils.load_frame(acc_frame_path)
                em_frame = self.frame_utils.load_frame(em_frame_path)

                # Ensure dimensions match for diff
                if acc_frame.shape != em_frame.shape:
                    em_frame = self.frame_utils.resize_frame(em_frame, (acc_frame.shape[1], acc_frame.shape[0]))

                frame_rate = self.current_job.processing_config.get("analysis_fps", 1.0)
                tiled_res = analyze_frame_pair_tiled(acc_frame, em_frame)
                similarity = tiled_res["global_ssim"]
                frame_similarities.append(similarity)

                is_different = tiled_res["is_different"]
                diff_clean = tiled_res["diff_mask"]

                if is_different:
                    frames_with_differences += 1
                    timestamp = float(i) / float(frame_rate)
                    difference_timestamps.append(timestamp)

                    logger.debug(
                        f"Frame {i}: DIFFERENT at {timestamp:.1f}s — {', '.join(tiled_res['reasons'])}"
                    )

                    # HEATMAP GENERATION (reuses already-computed diff mask)
                    diff_overlay = np.zeros((*diff_clean.shape, 3), dtype=np.uint8)
                    mask_indices = diff_clean > 0
                    if np.any(mask_indices):
                        diff_overlay[mask_indices] = [0, 0, 255]

                    diff_filename = f"diff_{timestamp:.1f}.png"
                    diff_path = diff_frames_dir / diff_filename
                    cv2.imwrite(str(diff_path), diff_overlay)

                    diff_image_paths[str(timestamp)] = f"/uploads/temp/job_{self.current_job.job_id}/diff_frames/{diff_filename}"

                    del diff_overlay, mask_indices

                del diff_clean, tiled_res
            
                # Progress logging
                if (i + 1) % 50 == 0:
                    logger.info(f"  Processed {i + 1}/{num_frames} frames...")

                # MEMORY MANAGEMENT: Explicitly delete loaded large arrays
                del acc_frame
                del em_frame

                # Force GC collection periodically to clean up circular numpy references.
                # Every 10 frames keeps peak RAM ~150 MB instead of ~9 GB on 4K videos.
                # M4 CPU handles gc.collect() fast enough that it doesn't hang the loop.
                if i % 10 == 0:
                    import gc
                    gc.collect()

            except Exception as e:
                logger.warning(f"Frame comparison failed for frame {i}: {e}")
                frame_similarities.append(0.0)
                frames_with_differences += 1

        # Calculate results
        # User Requirement: Similarity should be based on Frame Count Match, NOT Average SSIM
        # 98% SSIM is misleading if 20/30 frames differ.
        # correct_metric = (total_frames - diff_frames) / total_frames
        
        valid_frames_count = len(frame_similarities)
        if valid_frames_count > 0:
            match_count = valid_frames_count - frames_with_differences
            overall_similarity = float(match_count) / float(valid_frames_count)
            # Log the change for debugging
            avg_ssim = sum(frame_similarities) / valid_frames_count
            logger.info(f"📊 Similarity Calculation: Match Ratio={overall_similarity:.2%} (Avg SSIM was {avg_ssim:.2%})")
        else:
            overall_similarity = 0.0

        processing_time = (datetime.now(timezone.utc) - start_time).total_seconds()
        
        logger.info("✅ Processing complete")
        logger.info(f"📊 Overall similarity (Match Rate): {overall_similarity:.3f}")

        return {
            "overall_similarity": overall_similarity,
            "frame_similarities": frame_similarities,
            "frames_with_differences": frames_with_differences,
            "difference_timestamps": difference_timestamps,
            "diff_image_paths": diff_image_paths,
            "num_frames": num_frames,
        }

    def _cleanup_processing_files(self, job_id: int) -> None:
        """Clean up temporary processing files"""
        job_temp_dir = self.temp_dir / f"job_{job_id}"

        if job_temp_dir.exists():
            try:
                shutil.rmtree(job_temp_dir)
                logger.debug(f"🧹 Cleaned up processing files for job {job_id}")
            except Exception as e:
                logger.warning(f"Cleanup failed for job {job_id}: {e}")

    def get_processing_status(self) -> Dict[str, Any]:
        """Get current processing status"""
        return {
            "is_processing": self.is_processing,
            "current_job_id": self.current_job.job_id if self.current_job else None,
            "temp_dir": str(self.temp_dir),
            "temp_dir_size_mb": self._get_directory_size(self.temp_dir),
        }

    def _get_directory_size(self, directory: Path) -> float:
        """Get directory size in MB"""
        try:
            total_size = sum(
                f.stat().st_size for f in directory.rglob("*") if f.is_file()
            )
            return round(total_size / 1024 / 1024, 2)
        except Exception:
            return 0.0

    def cleanup_all_temp_files(self) -> int:
        """Clean up all temporary files"""
        deleted_count = 0

        if self.temp_dir.exists():
            try:
                for item in self.temp_dir.iterdir():
                    if item.is_dir():
                        for sub_item in item.rglob("*"):
                            if sub_item.is_file() and sub_item.suffix.lower() not in [".png", ".jpg", ".jpeg"]:
                                sub_item.unlink()
                        try:
                            item.rmdir()
                            deleted_count += 1
                        except OSError:
                            pass
                    elif item.is_file():
                        if item.suffix.lower() not in [".png", ".jpg", ".jpeg"]:
                            item.unlink()
                            deleted_count += 1

                logger.info(f"🧹 Cleaned up {deleted_count} temporary items")

            except Exception as e:
                logger.error(f"Cleanup failed: {e}")

        return deleted_count
