import numpy as np
import cv2

from services.video_processor import analyze_frame_pair_tiled
from services.audio_service import _align_audio_aac_offset, compare_transcripts


def test_letterbox_compression_noise_and_border_ringing_ignored():
    """
    1280x720 pair with black letterbox bars, subtle compression noise across the
    active frame (SSIM ~ 0.89), and a 1px ringing line at the letterbox border
    must produce 0 detected differences.
    """
    rng = np.random.default_rng(42)
    acc = np.zeros((720, 1280, 3), dtype=np.uint8)
    # Active area: y in [90, 630) with smooth gradient (realistic video luma variance)
    grad_x = np.linspace(60, 180, 1280, dtype=np.uint8)[None, :, None]
    acc[90:630, :, :] = np.broadcast_to(grad_x, (540, 1280, 3)).copy()

    # Subtle H.264-like compression noise (+-8 luma, below absdiff 35/40) -> SSIM ~ 0.89
    noise = rng.integers(-8, 9, size=(540, 1280, 3), dtype=np.int16)
    em = acc.copy()
    em[90:630, :, :] = np.clip(acc[90:630, :, :].astype(np.int16) + noise, 0, 255).astype(np.uint8)

    # 1px ringing line right on the letterbox borders (y=90 and y=629)
    em[90, :, :] = 220
    em[629, :, :] = 220

    res = analyze_frame_pair_tiled(acc, em)
    assert 0.82 <= res["global_ssim"] <= 0.92
    assert res["is_different"] is False, f"Unexpected diff reasons: {res['reasons']}"


def test_fine_print_legal_4_char_change_detected():
    """
    Identical 1280x720 pair except 4 characters of 1-2px stroke fine-print text
    changed in the bottom legal bar (y ~ 85% of active frame): '9,99%' -> '11,49%'
    must be detected as a difference.
    """
    acc = np.full((720, 1280, 3), 30, dtype=np.uint8)
    # Letterbox bars (90px top/bottom -> active y in [90, 630), 85% active = 90 + 459 = 549)
    acc[:90, :, :] = 0
    acc[630:, :, :] = 0
    em = acc.copy()

    # Draw 1-2px stroke fine print at y ~ 555 (inside bottom 22% legal zone of active frame)
    cv2.putText(
        acc,
        "Oferta wazna z RRSO 9,99% do 31.12",
        (220, 555),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (235, 235, 235),
        1,
        cv2.LINE_AA,
    )
    cv2.putText(
        em,
        "Oferta wazna z RRSO 11,49% do 31.12",
        (220, 555),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (235, 235, 235),
        1,
        cv2.LINE_AA,
    )

    res = analyze_frame_pair_tiled(acc, em)
    assert res["is_different"] is True
    assert res["max_legal_tile_diff_ratio"] > 0.025


def test_aac_offset_alignment_and_transcript_punctuation_normalization():
    sr = 22050
    t = np.linspace(0, 2.0, sr * 2, endpoint=False)
    sig = 0.5 * np.sin(2 * np.pi * 440.0 * t) * np.exp(-((t - 1.0) ** 2) / 0.05)

    # Simulate ~40ms AAC priming delay (882 samples)
    delay = 882
    sig_delayed = np.concatenate([np.zeros(delay), sig[:-delay]])

    acc_aligned, emi_aligned, offset = _align_audio_aac_offset(sig, sig_delayed, sr=sr, max_offset_ms=100.0)
    assert abs(abs(offset) - delay) <= 2
    assert np.corrcoef(acc_aligned, emi_aligned)[0, 1] > 0.999

    t_a = {"text": "Just normal, always… 100%!", "segments": [{"start": 0.0, "end": 2.0, "text": "Just normal, always… 100%!"}]}
    t_b = {"text": "just   normal always 100", "segments": [{"start": 0.0, "end": 2.0, "text": "just   normal always 100"}]}
    cmp_res = compare_transcripts(t_a, t_b)
    assert cmp_res["is_text_match"] is True
    assert cmp_res["word_differences"] == []
    assert cmp_res["segment_differences"] == []


def test_dark_smooth_background_grain_smoothing_ignored():
    """
    1280x720 frame with normal scene content and a dark smooth background region
    (luma ~ 40) where one file has compression grain (std ~ 7) and the other is
    smoothed (std ~ 2), yielding low local tile_ssim (~0.55) but 0 pixels above
    absdiff > 35, must return is_different=False.
    """
    rng = np.random.default_rng(123)
    # Normal scene content (identical in both frames) so global_ssim >= 0.82
    grad = np.linspace(50, 210, 1280, dtype=np.uint8)[None, :, None]
    acc = np.broadcast_to(grad, (720, 1280, 3)).copy()
    em = acc.copy()

    # Dark smooth background patch (luma ~ 40) in top-left 240x400 with grain std ~7 vs std ~2
    base_patch = np.full((240, 400, 3), 40, dtype=np.int16)
    grain_acc = np.clip(rng.normal(0.0, 7.0, size=(240, 400, 3)), -16, 16).astype(np.int16)
    grain_em = np.clip(rng.normal(0.0, 2.0, size=(240, 400, 3)), -8, 8).astype(np.int16)

    acc[:240, :400, :] = np.clip(base_patch + grain_acc, 0, 255).astype(np.uint8)
    em[:240, :400, :] = np.clip(base_patch + grain_em, 0, 255).astype(np.uint8)

    res = analyze_frame_pair_tiled(acc, em)
    assert res["global_ssim"] >= 0.82
    assert res["min_main_tile_ssim"] < 0.78
    assert res["max_main_tile_diff_ratio"] == 0.0
    assert res["max_legal_tile_diff_ratio"] == 0.0
    assert res["is_different"] is False, f"Unexpected diff reasons: {res['reasons']}"

