// frontend/src/components/VideoComparison.tsx
import React, { useState, useEffect, useRef, useMemo, useCallback } from "react";
import WaveSurfer from 'wavesurfer.js';
import { ComparisonJob, HumanVerdictReport } from "../types";
import {
  PlayIcon,
  PauseIcon,
  EyeIcon,
  EyeSlashIcon,
  SpeakerWaveIcon,
  SpeakerXMarkIcon,
  ChartBarSquareIcon,
  DocumentChartBarIcon,
  ChevronRightIcon,
  ClockIcon,
} from "@heroicons/react/24/outline";
import DifferenceInspector from "./DifferenceInspector";
import QAVerdictPanel from "./QAVerdictPanel";
import SpecReportCard from "./SpecReportCard";
import SafeZonesOverlay from "./SafeZonesOverlay";
import VideoLoupeOverlay, {
  LOUPE_ZOOM_LEVELS,
  LoupeSnapshotCapture,
  LoupeZoomLevel,
  NormalizedPoint,
  VideoLoupeOverlayHandle,
} from "./VideoLoupeOverlay";

import { translations, Language } from "../utils/translations";
import { calculateWaveformTransforms } from "../utils/waveformAlignment";

export function parseFpsValue(raw: unknown): number | null {
  if (typeof raw === "number") {
    return Number.isFinite(raw) && raw > 0 && raw <= 1000 ? raw : null;
  }
  if (typeof raw !== "string") {
    return null;
  }
  const text = raw.trim();
  if (!text) return null;

  // Prefer explicit "zmierzono: X" / "measured: X" segment if present in description
  const measuredMatch = text.match(/(?:zmierzono|measured)\s*:\s*([0-9]+(?:\.[0-9]+)?(?:\s*\/\s*[0-9]+(?:\.[0-9]+)?)?)/i);
  const candidate = measuredMatch ? measuredMatch[1] : text;

  const fractionMatch = candidate.match(/([0-9]+(?:\.[0-9]+)?)\s*\/\s*([0-9]+(?:\.[0-9]+)?)/);
  if (fractionMatch) {
    const num = parseFloat(fractionMatch[1]);
    const den = parseFloat(fractionMatch[2]);
    if (Number.isFinite(num) && Number.isFinite(den) && num > 0 && den > 0) {
      const val = num / den;
      return val > 0 && val <= 1000 ? val : null;
    }
  }

  const numberMatch = candidate.match(/([0-9]+(?:\.[0-9]+)?)/);
  if (numberMatch) {
    const val = parseFloat(numberMatch[1]);
    if (Number.isFinite(val) && val > 0 && val <= 1000) {
      return val;
    }
  }

  return null;
}

export function extractFpsFromSpecReport(report?: HumanVerdictReport | null): number | null {
  if (!report) return null;
  const allItems = [
    ...(report.passed_items || []),
    ...(report.failed_items || []),
    ...(report.review_items || []),
    ...(report.info_items || []),
  ];

  const fpsItem = allItems.find((item) => {
    const label = (item.label || "").trim();
    const ruleId = (item.rule_id || "").trim();
    return (
      /Frame Rate\s*\(FPS\)|Klatkaż\s*\(FPS\)/i.test(label) ||
      /(^|[._-])(fps|frame_rate)($|[._-])/i.test(ruleId)
    );
  });

  if (!fpsItem) return null;
  return parseFpsValue(fpsItem.measured) ?? parseFpsValue(fpsItem.description);
}

export function formatPreciseTimelineClock(seconds: number): string {
  const safe = Math.max(0, Number.isFinite(seconds) ? seconds : 0);
  const totalCentis = Math.round(safe * 100);
  const mins = Math.floor(totalCentis / 6000);
  const secs = Math.floor((totalCentis % 6000) / 100);
  const centis = totalCentis % 100;
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}.${String(centis).padStart(2, "0")}`;
}

export function formatFpsDisplay(fps: number): string {
  if (!Number.isFinite(fps) || fps <= 0) return "25";
  if (Math.abs(fps - Math.round(fps)) < 0.001) {
    return String(Math.round(fps));
  }
  return Number(fps.toFixed(2)).toString();
}

interface VideoComparisonProps {
  job: ComparisonJob;
  onJobReanalyzed?: () => void;
  onBackToDashboard?: () => void;
  lang?: Language;
  theme?: "dark" | "light";
}

interface ApiResults {
  job_id: number;
  job_name: string;
  job_mode?: "pair" | "single";
  comparison_type?: string | null;
  status: string;
  publisher?: string | null;
  publisher_format?: string | null;
  overall_result: {
    overall_similarity: number | null;
    is_match: boolean | null;
    video_similarity: number | null;
    audio_similarity: number | null;
    video_differences_count: number | null;
    audio_differences_count: number | null;
    report_data?: {
      job_mode?: "pair" | "single";
      video?: {
        diff_frames?: Record<string, string>;
        is_arpp_slate?: boolean;
        duration_difference?: number;
      };
      ocr?: {
        text_similarity: number | null;
        has_differences: boolean;
        timeline?: Array<{
          timestamp: number;
          text: string;
          source: string;
          confidence: number;
          is_difference: boolean;
        }>;
        differences: Array<{
          type: string;
          text: string;
          timestamp: number;
          source: string;
          confidence: number;
        }>;
        only_in_acceptance: string[];
        only_in_emission: string[];
        common_texts: string[];
      };
      audio?: {
        has_audio?: boolean;
        no_audio_tracks?: boolean;
        emission_lufs?: number | null;
        emission_true_peak?: number | null;
        loudness?: {
          acceptance?: {
            integrated_lufs: number | null;
            true_peak_db: number | null;
            duration_seconds?: number | null;
          } | null;
          emission?: {
            integrated_lufs: number | null;
            true_peak_db: number | null;
            duration_seconds?: number | null;
          } | null;
          comparison?: {
            lufs_difference: number | null;
            peak_difference_db: number | null;
            is_lufs_match: boolean | null;
            is_peak_match: boolean | null;
          } | null;
          has_loudness_differences: boolean;
        };
        similarity?: {
          mfcc_similarity: number;
          spectral_similarity: number;
          overall_audio_similarity: number;
        };
        source_separation?: {
          acceptance?: {
            vocals_proportion: number;
            music_proportion: number;
            has_vocals: boolean;
          };
          emission?: {
            vocals_proportion: number;
            music_proportion: number;
            has_vocals: boolean;
          };
        };
        voiceover?: {
          voice_similarity: number;
          is_same_voice: boolean;
          timing?: {
            average_offset_seconds: number;
            is_synced: boolean;
          };
        };
        speech_to_text?: {
          text_similarity: number;
          is_text_match: boolean;
          acceptance_text: string;
          emission_text: string;
          detected_language?: string;
          comparison?: {
            word_differences: Array<{
              type: string;
              acceptance: string;
              emission: string;
            }>;
            segment_differences?: Array<{
                segment_idx: number;
                time_a: string;
                time_b: string;
                text_a: string;
                text_b: string;
            }>;
            total_differences: number;
          };
          timeline_data?: {
            acceptance_segments: Array<{ start: number; end: number; text: string }>;
            emission_segments: Array<{ start: number; end: number; text: string }>;
            aligned_dialog_timeline?: Array<{
              timestamp: number;
              acceptance: string;
              emission: string;
              has_mismatch: boolean;
            }>;
          };
        };
        has_loudness_differences: boolean;
      };
    };
  } | null;
  video_result: {
    similarity_score: number | null;
    total_frames: number | null;
    different_frames: number | null;
    ssim_score: number | null;
    histogram_similarity: number | null;
  } | null;
  audio_result: {
    similarity_score: number | null;
    spectral_similarity: number | null;
    mfcc_similarity: number | null;
    audio_analysis_data?: {
      audio_comparison_skipped: boolean;
      audio_mismatch: boolean;
    };
  } | null;
  differences: Array<{
    timestamp_seconds: number;
    duration_seconds: number;
    difference_type: string;
    severity: string;
    confidence: number;
    description: string | null;
  }>;
  spec_qa_report?: HumanVerdictReport | null;
  spec_qa_skip_reason?: string | null;
}

export interface ArppAlignmentInput {
  isSingleVideoJob: boolean;
  isArppSlate: boolean;
  durAcc: number;
  durEmi: number;
  loadedDuration: number;
}

export function computeArppAlignment({
  isSingleVideoJob,
  isArppSlate,
  durAcc,
  durEmi,
  loadedDuration,
}: ArppAlignmentInput): {
  acceptanceOffset: number;
  emissionOffset: number;
  displayDuration: number;
} {
  if (isSingleVideoJob) {
    return {
      acceptanceOffset: 0,
      emissionOffset: 0,
      displayDuration: loadedDuration || durEmi,
    };
  }

  const durationDiff = Math.abs(durAcc - durEmi);
  const fallbackIsArpp = durationDiff >= 10.5 && durationDiff <= 11.5;
  const arppActive = isArppSlate || fallbackIsArpp;

  let accOffset = 0;
  let emiOffset = 0;
  if (arppActive) {
    if (durAcc > durEmi) {
      accOffset = 10.0;
    } else {
      emiOffset = 10.0;
    }
  }

  const maxMetaDur = Math.max(durAcc, durEmi);
  const minMetaDur = durAcc > 0 && durEmi > 0 ? Math.min(durAcc, durEmi) : maxMetaDur;
  const commercialDuration = arppActive
    ? Math.max(0, (maxMetaDur > 0 ? maxMetaDur : loadedDuration) - Math.max(accOffset, emiOffset)) ||
      minMetaDur
    : loadedDuration || maxMetaDur;

  return {
    acceptanceOffset: accOffset,
    emissionOffset: emiOffset,
    displayDuration: commercialDuration,
  };
}

const VideoComparison: React.FC<VideoComparisonProps> = ({ job, onJobReanalyzed, onBackToDashboard, lang = "PL", theme = "dark" }) => {
  const t = translations[lang];
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [acceptanceVolume, setAcceptanceVolume] = useState(1);
  const [emissionVolume, setEmissionVolume] = useState(1);
  const [prevAcceptanceVol, setPrevAcceptanceVol] = useState(1);
  const [prevEmissionVol, setPrevEmissionVol] = useState(1);
  const [isMuted, setIsMuted] = useState(false);
  const [showHeatmap, setShowHeatmap] = useState(false);
  const [showSafeZones, setShowSafeZones] = useState(false);

  const initialIsSingle =
    job?.job_mode === "single" || job?.comparison_type === "single_qa";

  // Single Mode & Inspection Loupe States
  const [viewMode, setViewMode] = useState<"split" | "acceptance" | "emission">(
    initialIsSingle ? "emission" : "split"
  );
  const [arrowStepMode, setArrowStepMode] = useState<"1f" | "5f" | "1s">("1f");
  const [isLoupeActive, setIsLoupeActive] = useState(false);
  const [loupeZoom, setLoupeZoom] = useState<LoupeZoomLevel>(4);
  const [loupePosition, setLoupePosition] = useState<NormalizedPoint>({ nx: 0.5, ny: 0.5 });
  const [isLoupePinned, setIsLoupePinned] = useState(false);
  const [cropCopied, setCropCopied] = useState(false);
  const [loupeError, setLoupeError] = useState<string | null>(null);
  const [loupeSnapshots, setLoupeSnapshots] = useState<LoupeSnapshotCapture[]>([]);
  const [isDownloadingAllSnapshots, setIsDownloadingAllSnapshots] = useState(false);
  const loupeRef = useRef<VideoLoupeOverlayHandle | null>(null);
  const copyFeedbackTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const currentTimeRef = useRef<number>(0);
  const isPlayingRef = useRef<boolean>(false);

  // Build video URLs from job data
  // Use http://localhost:800X in dev to bypass webpack dev proxy for large media streams, relative in prod
  const baseUrl = (() => {
    if (window.location.hostname === 'localhost' || window.location.hostname === '127.0.0.1') {
      const port = window.location.port;
      if (port === '3000' || port === '3001') {
        const backendPort = parseInt(port) + 5001;
        return `http://localhost:${backendPort}`;
      }
      return 'http://localhost:8001';
    }
    return '';
  })();
  const acceptanceVideoUrl = `${baseUrl}/api/v1/files/stream/${job.acceptance_file_id}`;
  const emissionVideoUrl = `${baseUrl}/api/v1/files/stream/${job.emission_file_id}`;

  // Sync heatmap with playback
  const [currentDiffImage, setCurrentDiffImage] = useState<string | null>(null);

  const [showResults, setShowResults] = useState<boolean>(initialIsSingle);
  const [loading, setLoading] = useState(true);
  const [results, setResults] = useState<ApiResults | null>(null);
  // Inspector Modal State
  const [reanalyzing, setReanalyzing] = useState(false);

  const isSingleVideoJob =
    job?.job_mode === "single" ||
    job?.comparison_type === "single_qa" ||
    results?.job_mode === "single" ||
    results?.comparison_type === "single_qa" ||
    results?.overall_result?.report_data?.job_mode === "single";

  const singleResultsOpenedRef = useRef<boolean>(initialIsSingle);
  useEffect(() => {
    if (isSingleVideoJob) {
      if (viewMode !== "emission") {
        setViewMode("emission");
      }
      if (!singleResultsOpenedRef.current) {
        singleResultsOpenedRef.current = true;
        setShowResults(true);
      }
    }
  }, [isSingleVideoJob, viewMode]);

  // Calculate ARPP offsets
  const { acceptanceOffset, emissionOffset, displayDuration } = useMemo(() => {
    const reportData = results?.overall_result?.report_data;
    return computeArppAlignment({
      isSingleVideoJob,
      isArppSlate: Boolean(reportData?.video?.is_arpp_slate),
      durAcc: job.acceptance_file?.duration || 0,
      durEmi: job.emission_file?.duration || 0,
      loadedDuration: duration,
    });
  }, [results, job, duration, isSingleVideoJob]);

  // Visual waveform alignment transforms for Clock/slate compensation
  const waveformTransforms = useMemo(() => {
    return calculateWaveformTransforms(
      { acceptanceOffset, emissionOffset, displayDuration },
      job.acceptance_file?.duration || 0,
      job.emission_file?.duration || 0
    );
  }, [acceptanceOffset, emissionOffset, displayDuration, job.acceptance_file?.duration, job.emission_file?.duration]);

  // Audio Visualization Refs
  const waveformRef = useRef<HTMLDivElement>(null);
  const emissionWaveformRef = useRef<HTMLDivElement>(null);
  const wavesurferRef = useRef<WaveSurfer | null>(null);
  const emissionWavesurferRef = useRef<WaveSurfer | null>(null);

  const acceptanceVideoRef = useRef<HTMLVideoElement>(null);
  const emissionVideoRef = useRef<HTMLVideoElement>(null);
  const acceptanceContainerRef = useRef<HTMLDivElement>(null);
  const emissionContainerRef = useRef<HTMLDivElement>(null);

  // Waveform Error States

  // Waveform Error States
  const [waveformError, setWaveformError] = useState<string | null>(null);
  const [emissionWaveformError, setEmissionWaveformError] = useState<string | null>(null);

  // Extract Audio Segments for Timeline
  const audioDiffSegments = results?.overall_result?.report_data?.audio?.speech_to_text?.comparison?.segment_differences || [];
  const detectedLanguage = results?.overall_result?.report_data?.audio?.speech_to_text?.detected_language;

  // Initialize WaveSurfer
  useEffect(() => {
      // Helper: Create WaveSurfer with pre-fetched blob URL for reliable audio decoding.
      // WaveSurfer internally fetches the media element's `src` URL to decode audio.
      // For large files (37MB+), this internal fetch can fail/timeout.
      // Solution: pre-fetch as blob, create blob URL → WaveSurfer.load(blobUrl).
      const blobUrlsToCleanup: string[] = [];

      const initWaveSurfer = async (
          container: HTMLDivElement,
          mediaEl: HTMLVideoElement,
          videoUrl: string,
          colors: { wave: string; progress: string },
          label: string,
          setError: (err: string) => void,
      ) => {
          try {
              const ws = WaveSurfer.create({
                  container,
                  media: mediaEl,        // Sync playback with video element
                  waveColor: colors.wave,
                  progressColor: colors.progress,
                  cursorColor: 'transparent',
                  barWidth: 2,
                  barGap: 1,
                  height: 60,
                  normalize: true,
                  interact: false,
              });

              ws.on('error', (err: any) => {
                  console.error(`${label} WaveSurfer Error:`, err);
                  if (err.toString().includes('AbortError')) return;
                  if (err.toString().includes('Unable to decode')) {
                      setError("No audio track");
                  } else {
                      setError(err.toString());
                  }
              });

              // Pre-fetch audio as blob to bypass internal fetch issues
              try {
                  const response = await fetch(videoUrl);
                  if (!response.ok) throw new Error(`HTTP ${response.status}`);
                  const blob = await response.blob();
                  const blobUrl = URL.createObjectURL(blob);
                  blobUrlsToCleanup.push(blobUrl);
                  await ws.load(blobUrl);
                  console.log(`✅ ${label} waveform loaded via blob (${(blob.size / 1024 / 1024).toFixed(1)}MB)`);
              } catch (fetchErr: any) {
                  console.warn(`${label} blob fetch failed:`, fetchErr);
                  // Fallback: let WaveSurfer try to decode from the media element
                  // This may work for smaller files
              }

              return ws;
          } catch (e: any) {
              console.error(`${label} WaveSurfer Init Error:`, e);
              if (e.message && e.message.includes('Unable to decode')) {
                  setError("No audio track");
              } else {
                  setError(e.message || "Init Error");
              }
              return null;
          }
      };

      // Initialize waveforms (emission-only in Single Video QA mode)
      if (!isSingleVideoJob && waveformRef.current && acceptanceVideoRef.current && acceptanceVideoUrl) {
          initWaveSurfer(
              waveformRef.current, acceptanceVideoRef.current, acceptanceVideoUrl,
              { wave: '#93c5fd', progress: '#2563eb' },
              'Acceptance', setWaveformError
          ).then(ws => { wavesurferRef.current = ws; });
      }

      let emissionTimer: ReturnType<typeof setTimeout> | null = null;
      if (emissionWaveformRef.current && emissionVideoRef.current && emissionVideoUrl) {
          const initEmissionWs = () => {
              if (emissionWaveformRef.current && emissionVideoRef.current && emissionVideoUrl) {
                  initWaveSurfer(
                      emissionWaveformRef.current, emissionVideoRef.current, emissionVideoUrl,
                      { wave: '#fca5a5', progress: '#dc2626' },
                      'Emission', setEmissionWaveformError
                  ).then(ws => { emissionWavesurferRef.current = ws; });
              }
          };
          if (isSingleVideoJob) {
              initEmissionWs();
          } else {
              // DELAY: Wait 500ms before starting second fetch to reduce concurrent pressure on single-threaded backend
              emissionTimer = setTimeout(initEmissionWs, 500);
          }
      }

      return () => {
          if (emissionTimer) {
              clearTimeout(emissionTimer);
          }
          if (wavesurferRef.current) {
              wavesurferRef.current.destroy();
              wavesurferRef.current = null;
          }
          if (emissionWavesurferRef.current) {
              emissionWavesurferRef.current.destroy();
              emissionWavesurferRef.current = null;
          }
          // Cleanup blob URLs to free memory
          blobUrlsToCleanup.forEach(url => URL.revokeObjectURL(url));
      };
  }, [acceptanceVideoUrl, emissionVideoUrl, showResults, isSingleVideoJob]);

  // Re-render WaveSurfer instances when waveform transforms/offsets change (without reloading blobs)
  useEffect(() => {
    // WaveSurfer internal ResizeObserver handles container width changes automatically via debounced reRender().
    // For immediate synchronization when offsets change, trigger setOptions({}) if instance exists.
    if (wavesurferRef.current) {
      try {
        wavesurferRef.current.setOptions({});
      } catch (e) {
        console.warn("Acceptance WaveSurfer re-render warning:", e);
      }
    }
    if (emissionWavesurferRef.current) {
      try {
        emissionWavesurferRef.current.setOptions({});
      } catch (e) {
        console.warn("Emission WaveSurfer re-render warning:", e);
      }
    }
  }, [waveformTransforms]);

  const [showInspector, setShowInspector] = useState(false);
  const [inspectorInitialTimestamp, setInspectorInitialTimestamp] = useState<number | null>(null);


  // Video loading states
  const [acceptanceLoading, setAcceptanceLoading] = useState(true);
  const [emissionLoading, setEmissionLoading] = useState(true);
  const [acceptanceError, setAcceptanceError] = useState(false);
  const [emissionError, setEmissionError] = useState(false);
  const [acceptanceArchived, setAcceptanceArchived] = useState(false);
  const [emissionArchived, setEmissionArchived] = useState(false);

  const handleMediaError = async (
    url: string,
    setLoadingFlag: (v: boolean) => void,
    setErrorFlag: (v: boolean) => void,
    setArchivedFlag: (v: boolean) => void
  ) => {
    setLoadingFlag(false);
    setErrorFlag(true);
    try {
      const resp = await fetch(url, { method: "HEAD" });
      if (resp.status === 404 || resp.status === 410) {
        setArchivedFlag(true);
      }
    } catch {
      // Network error — keep generic error state
    }
  };



  // Load results from API
  useEffect(() => {
    const loadResults = async () => {
      if (job.status !== "completed") {
        setLoading(false);
        return;
      }

      try {
        const response = await fetch(
          `/api/v1/compare/${job.id}/results`
        );
        if (response.ok) {
          const data = await response.json();
          setResults(data);
        }
      } catch (err) {
        console.warn("Error loading results:", err);
      } finally {
        setLoading(false);
      }
    };

    loadResults();
  }, [job.id, job.status]);

  // Sync heatmap with playback
  useEffect(() => {
    if (!showHeatmap || !results?.overall_result?.report_data?.video?.diff_frames) {
      setCurrentDiffImage(null);
      return;
    }

    const diffFrames = results.overall_result.report_data.video.diff_frames;
    // Find closest frame (timeline is float seconds)
    // We check if current time is close to any diff timestamp (within 0.5s)
    const time = Math.floor(currentTime); // 1fps, so integer part is enough usually

    // Check key directly first
    let foundImage = diffFrames[time.toString()] || diffFrames[time.toFixed(1)];

    if (!foundImage) {
        // Fallback: search keys
        const keys = Object.keys(diffFrames).map(Number);
        const closest = keys.reduce((prev, curr) =>
            Math.abs(curr - currentTime) < Math.abs(prev - currentTime) ? curr : prev
        , keys[0]);

        if (Math.abs(closest - currentTime) < 0.6) {
           foundImage = diffFrames[closest.toString()];
        }
    }

    setCurrentDiffImage(foundImage || null);
  }, [currentTime, showHeatmap, results]);

  // Get values from API results with fallbacks
  const overallScore = results?.overall_result?.overall_similarity ?? 0;
  const videoSimilarity = results?.video_result?.similarity_score ?? 0;
  const audioSimilarity = results?.audio_result?.similarity_score ?? 0;
  const videoDifferences = results?.video_result?.different_frames ?? 0;
  const totalFrames = results?.video_result?.total_frames ?? 0;
  const differences = results?.differences ?? [];
  const videoDiffs = differences.filter(d => d.difference_type.toLowerCase() === 'video_frame');
  const videoDifferencesFound = videoDiffs.length > 0 || videoDifferences > 0;

  useEffect(() => {
    currentTimeRef.current = currentTime;
  }, [currentTime]);

  useEffect(() => {
    isPlayingRef.current = isPlaying;
  }, [isPlaying]);

  const specReportFps = useMemo(
    () => extractFpsFromSpecReport(results?.spec_qa_report ?? job.spec_qa_report),
    [results?.spec_qa_report, job.spec_qa_report]
  );

  const effectiveFps = useMemo(() => {
    const accFileFps = parseFpsValue(job.acceptance_file?.fps);
    const emiFileFps = parseFpsValue(job.emission_file?.fps);
    if (viewMode === "acceptance") {
      return accFileFps ?? specReportFps ?? emiFileFps ?? 25;
    }
    return specReportFps ?? emiFileFps ?? accFileFps ?? 25;
  }, [viewMode, specReportFps, job.acceptance_file?.fps, job.emission_file?.fps]);

  const currentFrameNumber = useMemo(
    () => Math.max(0, Math.round(currentTime * effectiveFps)),
    [currentTime, effectiveFps]
  );

  // Setup video event listeners
  useEffect(() => {
    const videos = isSingleVideoJob
      ? [emissionVideoRef.current]
      : [acceptanceVideoRef.current, emissionVideoRef.current];

    const handleLoadedMetadata = () => {
      if (isSingleVideoJob) {
        if (emissionVideoRef.current && Number.isFinite(emissionVideoRef.current.duration)) {
          setDuration(emissionVideoRef.current.duration);
        }
      } else if (acceptanceVideoRef.current && Number.isFinite(acceptanceVideoRef.current.duration)) {
        setDuration(acceptanceVideoRef.current.duration);
      }
    };

    const handleTimeUpdate = () => {
      if (isSingleVideoJob) {
        if (emissionVideoRef.current) {
          const rawTime = Math.max(0, emissionVideoRef.current.currentTime);
          currentTimeRef.current = rawTime;
          setCurrentTime(rawTime);
        }
        return;
      }

      if (acceptanceVideoRef.current) {
        const rawTime = acceptanceVideoRef.current.currentTime;
        const baseTime = Math.max(0, rawTime - acceptanceOffset);
        currentTimeRef.current = baseTime;
        setCurrentTime(baseTime);

        // Sync Emission player only when playing to prevent fighting seekers
        if (emissionVideoRef.current && isPlaying) {
          const expectedEmiTime = baseTime + emissionOffset;
          if (Math.abs(emissionVideoRef.current.currentTime - expectedEmiTime) > 0.15) {
            emissionVideoRef.current.currentTime = expectedEmiTime;
          }
        }
      }
    };

    const handleEnded = () => {
      isPlayingRef.current = false;
      setIsPlaying(false);
    };

    videos.forEach((video) => {
      if (video) {
        video.addEventListener("loadedmetadata", handleLoadedMetadata);
        video.addEventListener("timeupdate", handleTimeUpdate);
        video.addEventListener("ended", handleEnded);
      }
    });

    return () => {
      videos.forEach((video) => {
        if (video) {
          video.removeEventListener("loadedmetadata", handleLoadedMetadata);
          video.removeEventListener("timeupdate", handleTimeUpdate);
          video.removeEventListener("ended", handleEnded);
        }
      });
    };
  }, [acceptanceOffset, emissionOffset, isPlaying, isSingleVideoJob]);

  // Synchronized play/pause
  const togglePlayPause = () => {
    if (isSingleVideoJob) {
      const emiVideo = emissionVideoRef.current;
      if (!emiVideo) return;
      if (isPlaying) {
        emiVideo.pause();
        isPlayingRef.current = false;
        setIsPlaying(false);
      } else {
        setIsLoupeActive(false);
        setLoupeError(null);
        const playPromise = emiVideo.play();
        if (playPromise !== undefined) {
          playPromise.catch((err: any) => {
            if (err?.name !== "AbortError") console.error("Play error:", err);
          });
        }
        isPlayingRef.current = true;
        setIsPlaying(true);
      }
      return;
    }

    console.log("Toggle Play/Pause clicked! Is Playing:", isPlaying);
    const videos = [acceptanceVideoRef.current, emissionVideoRef.current];

    if (isPlaying) {
      videos.forEach((video) => video?.pause());
      isPlayingRef.current = false;
      setIsPlaying(false);
    } else {
      setIsLoupeActive(false);
      setLoupeError(null);
      let readyCount = 0;
      const activeVideos: Array<{video: HTMLVideoElement, target: number}> = [];

      if (acceptanceVideoRef.current) {
         const target = currentTime + acceptanceOffset;
         if (Math.abs(acceptanceVideoRef.current.currentTime - target) > 0.1) {
            activeVideos.push({ video: acceptanceVideoRef.current, target });
         } else {
            readyCount++;
         }
      } else { readyCount++; }

      if (emissionVideoRef.current) {
         const target = currentTime + emissionOffset;
         if (Math.abs(emissionVideoRef.current.currentTime - target) > 0.1) {
            activeVideos.push({ video: emissionVideoRef.current, target });
         } else {
            readyCount++;
         }
      } else { readyCount++; }

      const startPlaying = () => {
        videos.forEach((video) => {
          if (video) {
            const playPromise = video.play();
            if (playPromise !== undefined) {
              playPromise.catch((err: any) => {
                if (err?.name !== 'AbortError') console.error('Play error:', err);
              });
            }
          }
        });
        isPlayingRef.current = true;
        setIsPlaying(true);
      };

      if (activeVideos.length > 0) {
        activeVideos.forEach(({ video, target }) => {
          const onSeeked = () => {
            video.removeEventListener('seeked', onSeeked);
            readyCount++;
            if (readyCount === 2) {
              startPlaying();
            }
          };
          video.addEventListener('seeked', onSeeked);
          video.currentTime = target;
        });
      } else {
        startPlaying();
      }
    }
  };

  const handleSeek = (time: number) => {
    if (acceptanceVideoRef.current) {
      acceptanceVideoRef.current.currentTime = time + acceptanceOffset;
    }
    if (emissionVideoRef.current) {
      emissionVideoRef.current.currentTime = time + emissionOffset;
    }
    currentTimeRef.current = time;
    setCurrentTime(time);
  };

  const jumpToDifference = (timestamp: number) => {
    handleSeek(timestamp);
    if (acceptanceVideoRef.current) acceptanceVideoRef.current.pause();
    if (emissionVideoRef.current) emissionVideoRef.current.pause();
    isPlayingRef.current = false;
    setIsPlaying(false);
  };

  const pauseBothVideos = useCallback(() => {
    acceptanceVideoRef.current?.pause();
    emissionVideoRef.current?.pause();
    isPlayingRef.current = false;
    setIsPlaying(false);
  }, []);

  const stepTimelineBySeconds = useCallback(
    (deltaSeconds: number) => {
      if (isPlaying || isPlayingRef.current) {
        pauseBothVideos();
      }
      const baseTime = currentTimeRef.current;
      const unclamped = baseTime + deltaSeconds;
      const clamped =
        displayDuration > 0
          ? Math.min(displayDuration, Math.max(0, unclamped))
          : Math.max(0, unclamped);
      const targetTime = Number(clamped.toFixed(6));

      if (acceptanceVideoRef.current) {
        acceptanceVideoRef.current.currentTime = targetTime + acceptanceOffset;
      }
      if (emissionVideoRef.current) {
        emissionVideoRef.current.currentTime = targetTime + emissionOffset;
      }
      currentTimeRef.current = targetTime;
      setCurrentTime(targetTime);
    },
    [isPlaying, pauseBothVideos, displayDuration, acceptanceOffset, emissionOffset]
  );

  const stepTimelineByFrames = useCallback(
    (deltaFrames: number) => {
      const safeFps = effectiveFps > 0 ? effectiveFps : 25;
      stepTimelineBySeconds(deltaFrames / safeFps);
    },
    [effectiveFps, stepTimelineBySeconds]
  );

  const handleViewModeChange = useCallback(
    (nextMode: "split" | "acceptance" | "emission") => {
      if (isSingleVideoJob) {
        setViewMode("emission");
        return;
      }
      setViewMode(nextMode);
      setLoupeError(null);
      if (nextMode === "split") {
        setIsLoupeActive(false);
      }
    },
    [isSingleVideoJob]
  );

  const toggleLoupe = useCallback(() => {
    setLoupeError(null);
    setIsLoupeActive((prev) => {
      const next = !prev;
      if (next) {
        pauseBothVideos();
      }
      return next;
    });
  }, [pauseBothVideos]);

  const handleCaptureCrop = useCallback(async () => {
    if (!isLoupeActive) return;
    setLoupeError(null);
    await loupeRef.current?.captureZoomedScreenshot();
  }, [isLoupeActive]);

  const handleCopyCrop = useCallback(async () => {
    if (!isLoupeActive) return;
    setLoupeError(null);
    const result = await loupeRef.current?.copyZoomedToClipboard();
    if (result?.ok) {
      setCropCopied(true);
      if (copyFeedbackTimerRef.current) {
        clearTimeout(copyFeedbackTimerRef.current);
      }
      copyFeedbackTimerRef.current = setTimeout(() => {
        setCropCopied(false);
      }, 2000);
    }
  }, [isLoupeActive]);

  const handleAddSnapshot = useCallback(async () => {
    if (!isLoupeActive) return;
    setLoupeError(null);
    const snapshot = await loupeRef.current?.captureZoomedDataUrl();
    if (snapshot) {
      setLoupeSnapshots((prev) => [...prev, snapshot]);
    }
  }, [isLoupeActive]);

  const triggerSnapshotDownload = useCallback(
    (snapshot: LoupeSnapshotCapture, customFilename?: string) => {
      const downloadName = customFilename || snapshot.filename;
      const href =
        snapshot.blob &&
        typeof URL !== "undefined" &&
        typeof URL.createObjectURL === "function"
          ? URL.createObjectURL(snapshot.blob)
          : snapshot.dataUrl;
      const isObjectUrl = href.startsWith("blob:");

      const link = document.createElement("a");
      link.href = href;
      link.download = downloadName;
      link.style.display = "none";
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);

      if (isObjectUrl && typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
        setTimeout(() => {
          URL.revokeObjectURL(href);
        }, 500);
      }
    },
    []
  );

  const handleRemoveSnapshot = useCallback((id: string) => {
    setLoupeSnapshots((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const handleClearSnapshots = useCallback(() => {
    setLoupeSnapshots([]);
  }, []);

  const handleDownloadAllSnapshots = useCallback(async () => {
    if (loupeSnapshots.length === 0 || isDownloadingAllSnapshots) return;
    setIsDownloadingAllSnapshots(true);
    try {
      const usedNames = new Map<string, number>();
      const queue = loupeSnapshots.map((snap) => {
        const count = usedNames.get(snap.filename) ?? 0;
        usedNames.set(snap.filename, count + 1);
        if (count === 0) return { snap, filename: snap.filename };
        const dotIdx = snap.filename.lastIndexOf(".");
        const deduplicated =
          dotIdx > 0
            ? `${snap.filename.slice(0, dotIdx)}_${count + 1}${snap.filename.slice(dotIdx)}`
            : `${snap.filename}_${count + 1}`;
        return { snap, filename: deduplicated };
      });

      for (let i = 0; i < queue.length; i++) {
        if (i > 0) {
          await new Promise((resolve) => setTimeout(resolve, 120));
        }
        triggerSnapshotDownload(queue[i].snap, queue[i].filename);
      }
    } finally {
      setIsDownloadingAllSnapshots(false);
    }
  }, [loupeSnapshots, isDownloadingAllSnapshots, triggerSnapshotDownload]);

  useEffect(() => {
    return () => {
      if (copyFeedbackTimerRef.current) {
        clearTimeout(copyFeedbackTimerRef.current);
      }
    };
  }, []);

  // Keyboard shortcuts for Single Mode, Frame Stepping, Loupe & Zoomed Crop Export
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (showInspector) return;
      if (e.ctrlKey || e.metaKey) return;

      const target = (e.target as HTMLElement | null) || (document.activeElement as HTMLElement | null);
      if (target) {
        const tag = target.tagName;
        const isNonRangeInput =
          tag === "INPUT" && (target as HTMLInputElement).type !== "range";
        if (
          isNonRangeInput ||
          tag === "TEXTAREA" ||
          tag === "SELECT" ||
          target.isContentEditable
        ) {
          return;
        }
      }

      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        e.preventDefault();
        const direction = e.key === "ArrowRight" ? 1 : -1;
        if (e.altKey) {
          stepTimelineBySeconds(direction * 1.0);
        } else if (e.shiftKey) {
          stepTimelineByFrames(direction * 5);
        } else if (arrowStepMode === "1s") {
          stepTimelineBySeconds(direction * 1.0);
        } else if (arrowStepMode === "5f") {
          stepTimelineByFrames(direction * 5);
        } else {
          stepTimelineByFrames(direction * 1);
        }
        return;
      }

      if (e.altKey) return;

      if (e.key === "1" && !isSingleVideoJob) {
        e.preventDefault();
        handleViewModeChange("acceptance");
      } else if (e.key === "2" && !isSingleVideoJob) {
        e.preventDefault();
        handleViewModeChange("emission");
      } else if (e.key === "0" && !isSingleVideoJob) {
        e.preventDefault();
        handleViewModeChange("split");
      } else if ((e.key === "l" || e.key === "L") && (isSingleVideoJob || viewMode !== "split")) {
        e.preventDefault();
        toggleLoupe();
      } else if ((e.key === "s" || e.key === "S") && (isSingleVideoJob || viewMode !== "split") && isLoupeActive) {
        e.preventDefault();
        void handleCaptureCrop();
      } else if (e.key === "Escape") {
        if (isLoupeActive) {
          e.preventDefault();
          setIsLoupeActive(false);
          setLoupeError(null);
        } else if (!isSingleVideoJob && viewMode !== "split") {
          e.preventDefault();
          handleViewModeChange("split");
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [
    showInspector,
    viewMode,
    arrowStepMode,
    isLoupeActive,
    isSingleVideoJob,
    handleViewModeChange,
    toggleLoupe,
    handleCaptureCrop,
    stepTimelineByFrames,
    stepTimelineBySeconds,
  ]);

  // Sync volume
  useEffect(() => {
    if (acceptanceVideoRef.current) {
      acceptanceVideoRef.current.volume = isMuted ? 0 : acceptanceVolume;
    }
  }, [acceptanceVolume, isMuted]);

  useEffect(() => {
    if (emissionVideoRef.current) {
      emissionVideoRef.current.volume = isMuted ? 0 : emissionVolume;
    }
  }, [emissionVolume, isMuted]);

  const handleAcceptanceVolumeChange = (newVolume: number) => {
    setAcceptanceVolume(newVolume);
    if (newVolume > 0) setPrevAcceptanceVol(newVolume);
    if (isMuted && newVolume > 0) setIsMuted(false);
  };

  const handleEmissionVolumeChange = (newVolume: number) => {
    setEmissionVolume(newVolume);
    if (newVolume > 0) setPrevEmissionVol(newVolume);
    if (isMuted && newVolume > 0) setIsMuted(false);
  };

  const toggleAcceptanceMute = () => {
    if (isMuted || acceptanceVolume === 0) {
      const restored = prevAcceptanceVol > 0 ? prevAcceptanceVol : 1;
      setAcceptanceVolume(restored);
      setIsMuted(false);
    } else {
      setPrevAcceptanceVol(acceptanceVolume);
      setAcceptanceVolume(0);
    }
  };

  const toggleEmissionMute = () => {
    if (isMuted || emissionVolume === 0) {
      const restored = prevEmissionVol > 0 ? prevEmissionVol : 1;
      setEmissionVolume(restored);
      setIsMuted(false);
    } else {
      setPrevEmissionVol(emissionVolume);
      setEmissionVolume(0);
    }
  };

  const toggleMute = () => {
    const newMuted = !isMuted;
    const videos = [acceptanceVideoRef.current, emissionVideoRef.current];
    videos.forEach((video) => {
      if (video) {
        video.muted = newMuted;
      }
    });
    setIsMuted(newMuted);
  };

  const formatTime = (time: number) => {
    const minutes = Math.floor(time / 60);
    const seconds = Math.floor(time % 60);
    return `${minutes}:${seconds.toString().padStart(2, "0")}`;
  };

  const toggleShowResults = () => {
    setShowResults(!showResults);
  };

  // Process Dialog Timeline from backend
  const backendTimeline = results?.overall_result?.report_data?.audio?.speech_to_text?.timeline_data?.aligned_dialog_timeline;
  const hasBackendAlignment = backendTimeline !== undefined && backendTimeline.length > 0;

  // Process Dialog Timeline (Legacy Fallback)
  const legacyTimeline = useMemo(() => {
    const timelineData = results?.overall_result?.report_data?.audio?.speech_to_text?.timeline_data;
    if (!timelineData) return [];

    const segmentsA = timelineData.acceptance_segments || [];
    const segmentsB = timelineData.emission_segments || [];

    // Sort both by start time
    const sortedA = [...segmentsA].sort((a: any, b: any) => a.start - b.start);
    const sortedB = [...segmentsB].sort((a: any, b: any) => a.start - b.start);

    // Reconstruct full emission text words
    const allEmiWords: string[] = [];
    sortedB.forEach((seg: any) => {
       const words = seg.text.trim().split(/\s+/);
       words.forEach((w: string) => {
           if (w.length > 0) allEmiWords.push(w);
       });
    });

    const events: Array<{ timestamp: number; acceptance?: string; emission?: string }> = [];

    if (sortedA.length === 0 && sortedB.length > 0) {
        sortedB.forEach((seg: any) => {
            events.push({ timestamp: seg.start, emission: seg.text });
        });
        return events;
    }

    let emiWordIdx = 0;

    sortedA.forEach((segA: any, index: number) => {
        const accWords = segA.text.trim().split(/\s+/).filter((w: string) => w.length > 0);
        let takeCount = accWords.length;

        // For the last segment, take all remaining emission words to not lose any text
        if (index === sortedA.length - 1) {
            takeCount = allEmiWords.length - emiWordIdx;
        }

        const segEmiWords = [];
        for (let i = 0; i < takeCount; i++) {
            if (emiWordIdx < allEmiWords.length) {
                segEmiWords.push(allEmiWords[emiWordIdx]);
                emiWordIdx++;
            }
        }

        events.push({
            timestamp: segA.start,
            acceptance: segA.text,
            emission: segEmiWords.length > 0 ? segEmiWords.join(" ") : "-"
        });
    });

    return events;
  }, [results]);

  const activeTimeline = hasBackendAlignment ? backendTimeline : legacyTimeline;

  const exportTimelineToXLSX = async () => {
    if (!activeTimeline || activeTimeline.length === 0) return;

    // Dynamic import to avoid bloating the main bundle
    const XLSX = await import('xlsx');

    // Prepare data
    const data = activeTimeline.map((item: any) => ({
      'Time': formatTime(item.timestamp),
      'Acceptance': item.acceptance || "",
      'Emission': item.emission || ""
    }));

    const worksheet = XLSX.utils.json_to_sheet(data);

    // Set auto-width for columns
    const colWidths = [
      { wch: 12 }, // Time
      { wch: 60 }, // Acceptance
      { wch: 60 }  // Emission
    ];
    worksheet['!cols'] = colWidths;

    const workbook = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(workbook, worksheet, 'Dialog Timeline');

    const id = job.cradle_id || job.id || 'unknown';
    XLSX.writeFile(workbook, `dialog_timeline_${id}.xlsx`);
  };

  const getOverallStatus = (similarity: number) => {
    if (isSingleVideoJob) {
      const specVerdict = (results?.spec_qa_report ?? job.spec_qa_report)?.verdict;
      if (job.status !== "completed") {
        return { label: t.statusProcessingBadge, color: "text-gray-600", bg: "bg-gray-100", animate: true };
      }
      if (specVerdict === "PASS") {
        return { label: `${t.singleQaBadge} · SPEC PASS`, color: "text-emerald-700", bg: "bg-emerald-100", animate: false };
      }
      if (specVerdict === "FAIL") {
        return { label: `${t.singleQaBadge} · SPEC FAIL`, color: "text-rose-700", bg: "bg-rose-100", animate: false };
      }
      if (specVerdict === "REVIEW") {
        return { label: `${t.singleQaBadge} · SPEC REVIEW`, color: "text-amber-700", bg: "bg-amber-100", animate: false };
      }
      return { label: t.singleQaBadge, color: "text-cyan-700", bg: "bg-cyan-100", animate: false };
    }
    if (similarity >= 0.95)
      return { label: t.statusExcellentMatch, color: "text-green-600", bg: "bg-green-100", animate: false };
    if (similarity >= 0.9)
      return { label: t.statusGoodMatch, color: "text-blue-600", bg: "bg-blue-100", animate: false };
    if (similarity >= 0.8)
      return { label: t.statusFairMatch, color: "text-yellow-600", bg: "bg-yellow-100", animate: false };
    if (similarity > 0)
      return { label: t.statusPoorMatch, color: "text-red-600", bg: "bg-red-100", animate: false };
    // similarity === 0: check job.status to distinguish "still running" vs "completed with no score"
    if (job.status === "completed")
      return { label: t.statusCompletedBadge, color: "text-green-700", bg: "bg-green-100", animate: false };
    return { label: t.statusProcessingBadge, color: "text-gray-600", bg: "bg-gray-100", animate: true };
  };



  const isAcceptanceGif = useMemo(() => {
    const name = (job.acceptance_file?.original_name || job.acceptance_file?.filename || "").toLowerCase();
    return name.endsWith('.gif');
  }, [job.acceptance_file]);

  const isEmissionGif = useMemo(() => {
    const name = (job.emission_file?.original_name || job.emission_file?.filename || "").toLowerCase();
    return name.endsWith('.gif');
  }, [job.emission_file]);

  const status = getOverallStatus(overallScore);

  const loupePrintSection =
    loupeSnapshots.length > 0 ? (
      <div
        data-testid="loupe-print-section"
        className="hidden print:block mt-8 pt-6 border-t border-slate-200 dark:border-white/10 print:border-slate-300 break-inside-avoid page-break-inside-avoid"
      >
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center space-x-2">
            <span className="text-base" aria-hidden="true">
              🔍
            </span>
            <h3
              data-testid="loupe-print-section-title"
              className="text-lg font-black text-slate-900 dark:text-white"
            >
              {t.loupePrintSectionTitle}
            </h3>
            <span
              data-testid="loupe-print-section-count"
              className="px-2.5 py-0.5 rounded-full text-xs font-bold bg-indigo-100 dark:bg-indigo-950/60 text-indigo-700 dark:text-cyan-300 border border-indigo-200 dark:border-indigo-800/40 print:border-indigo-300"
            >
              {loupeSnapshots.length}
            </span>
          </div>
        </div>

        <div
          data-testid="loupe-print-grid"
          className="grid grid-cols-2 gap-4"
        >
          {loupeSnapshots.map((snap, idx) => (
            <div
              key={`loupe-print-${snap.id}`}
              data-testid={`loupe-print-card-${idx}`}
              className="bg-slate-50 dark:bg-[#12131c] rounded-xl p-3 border border-slate-200 dark:border-white/10 print:border-slate-300 flex flex-col justify-between break-inside-avoid page-break-inside-avoid shadow-sm print:shadow-none"
            >
              <div className="flex items-center justify-between gap-2 mb-2">
                <div className="flex items-center gap-1.5">
                  <span
                    className={`px-2 py-0.5 rounded-md text-[10px] font-black uppercase border ${
                      snap.side === "ACCEPT"
                        ? "bg-indigo-100 dark:bg-indigo-950/80 text-indigo-700 dark:text-indigo-300 border-indigo-200 dark:border-indigo-800/40 print:border-indigo-300"
                        : "bg-cyan-100 dark:bg-cyan-950/80 text-cyan-700 dark:text-cyan-300 border-cyan-200 dark:border-cyan-800/40 print:border-cyan-300"
                    }`}
                  >
                    {snap.side}
                  </span>
                  <span className="px-2 py-0.5 rounded-md text-[11px] font-black font-mono bg-slate-200/80 dark:bg-slate-800 text-slate-800 dark:text-slate-200 border border-slate-300 dark:border-white/10 print:border-slate-300">
                    {snap.zoom}×
                  </span>
                </div>
                <span className="text-xs font-mono font-bold text-slate-700 dark:text-slate-200">
                  {`${formatPreciseTimelineClock(snap.timestamp)} · ${t.frameAbbrev} ${snap.frameNumber}`}
                </span>
              </div>

              <div className="bg-black rounded-lg overflow-hidden border border-slate-200 dark:border-white/10 print:border-slate-300 flex items-center justify-center">
                <img
                  src={snap.dataUrl}
                  alt={snap.filename}
                  className="w-full max-h-64 object-contain"
                />
              </div>
            </div>
          ))}
        </div>
      </div>
    ) : null;

  return (
    <div className="min-h-screen print:min-h-0 print:h-auto print:p-0 bg-slate-50 dark:bg-[#0d0e15] text-slate-900 dark:text-slate-100 p-6 transition-colors duration-200">
      <div className="max-w-7xl mx-auto">
        {/* Metryczka Raportu QA / Professional Report Summary Header */}
        <div className="mb-6 bg-white dark:bg-[#161824] rounded-2xl p-5 border border-slate-200 dark:border-white/10 shadow-md break-inside-avoid page-break-inside-avoid transition-colors">
          <div className="flex items-center justify-between border-b border-slate-100 dark:border-white/5 pb-3 mb-4 flex-wrap gap-2">
            <div className="flex items-center space-x-3">
              <div className="w-10 h-10 bg-indigo-50 dark:bg-indigo-950/60 text-indigo-600 dark:text-cyan-400 rounded-xl flex items-center justify-center font-black text-lg border border-indigo-100 dark:border-indigo-900/40">
                📋
              </div>
              <div>
                <h1 className="text-lg font-black text-slate-900 dark:text-white uppercase tracking-wider">
                  {t.reportMetryczkaTitle || "METRYCZKA RAPORTU QA"}
                </h1>
                <p className="text-xs font-bold text-slate-500 dark:text-slate-400">
                  {job.job_name}
                </p>
              </div>
            </div>

            <div className="flex items-center space-x-3 flex-wrap gap-2 print:hidden">
              <div
                className={`inline-flex items-center px-3.5 py-1.5 rounded-full text-xs font-black shadow-xs ${status.bg} ${status.color}`}
              >
                <div className={`w-2 h-2 bg-current rounded-full mr-2 ${status.animate ? "animate-pulse" : ""}`}></div>
                {status.label}
              </div>

              <button
                data-testid="toggle-results-btn"
                onClick={() => setShowResults(!showResults)}
                className="inline-flex items-center px-4 py-2 border border-slate-200 dark:border-white/10 rounded-xl text-xs font-bold text-slate-700 dark:text-slate-200 bg-white dark:bg-slate-800 hover:bg-slate-100 dark:hover:bg-slate-700 focus:outline-none transition-colors shadow-sm"
              >
                <ChartBarSquareIcon className="w-4 h-4 mr-2 text-indigo-600 dark:text-cyan-400" />
                {showResults ? t.hideResultsBtn : t.showResultsBtn}
              </button>

              {/* Inspect Button */}
              {!isSingleVideoJob && videoDifferencesFound && (
                <button
                    onClick={() => {
                        setShowInspector(true);
                        setIsPlaying(false);
                    }}
                    className="inline-flex items-center px-4 py-2 border border-transparent rounded-xl text-xs font-black text-white bg-gradient-to-r from-[#350F9C] to-[#4960E6] hover:opacity-90 shadow-md transition-all"
                >
                    <EyeIcon className="w-4 h-4 mr-2" />
                    {t.openInspector || "Inspect Differences"}
                </button>
              )}
            </div>
          </div>

          {/* Grid Metryczki */}
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3 text-xs">
            {/* Cradle ID */}
            <div className="bg-slate-50 dark:bg-[#12131c] p-3 rounded-xl border border-slate-200/60 dark:border-white/5">
              <span className="text-[10px] font-extrabold text-brand-cobalt uppercase block mb-0.5">{t.cradleId}</span>
              <span className="font-bold text-slate-900 dark:text-white font-mono text-sm">{job.cradle_id || "N/A"}</span>
            </div>

            {/* Client */}
            <div className="bg-slate-50 dark:bg-[#12131c] p-3 rounded-xl border border-slate-200/60 dark:border-white/5">
              <span className="text-[10px] font-extrabold text-brand-cobalt uppercase block mb-0.5">{t.client}</span>
              <span className="font-bold text-slate-900 dark:text-white text-sm truncate block">{job.client_name || "-"}</span>
            </div>

            {/* Publisher */}
            {(() => {
              const rawPub = (results?.publisher || job.publisher || "").trim();
              const isPlaceholder =
                !rawPub || ["n/a", "na", "none", "null", "-", "--"].includes(rawPub.toLowerCase());
              const displayPub = isPlaceholder
                ? lang === "EN"
                  ? "No data"
                  : "Brak danych"
                : rawPub;
              const pubSource =
                (job as any)?.processing_config?.cradle_spec_metadata?.publisher_source ||
                (results as any)?.processing_config?.cradle_spec_metadata?.publisher_source ||
                null;
              const sourceHint =
                !isPlaceholder && pubSource === "my_team_tasks"
                  ? lang === "EN"
                    ? "from task list"
                    : "z listy zadań"
                  : !isPlaceholder && pubSource === "filename_hint"
                  ? lang === "EN"
                    ? "from filename"
                    : "z nazwy pliku"
                  : null;
              return (
                <div className="bg-slate-50 dark:bg-[#12131c] p-3 rounded-xl border border-slate-200/60 dark:border-white/5 print:border-slate-300">
                  <span className="text-[10px] font-extrabold text-brand-cobalt uppercase block mb-0.5">{t.publisherLabel}</span>
                  <span className={`font-bold text-sm truncate block ${isPlaceholder ? "text-slate-400 dark:text-slate-500" : "text-slate-900 dark:text-white"}`}>
                    {displayPub}
                    {sourceHint && (
                      <span className="ml-1.5 text-[10px] font-medium text-slate-400 dark:text-slate-500">
                        ({sourceHint})
                      </span>
                    )}
                  </span>
                  {(results?.publisher_format || job.publisher_format) && (
                    <span className="text-[11px] text-slate-500 dark:text-slate-400 truncate block mt-0.5">
                      {results?.publisher_format || job.publisher_format}
                    </span>
                  )}
                </div>
              );
            })()}

            {/* Analysis Date */}
            <div className="bg-slate-50 dark:bg-[#12131c] p-3 rounded-xl border border-slate-200/60 dark:border-white/5">
              <span className="text-[10px] font-extrabold text-brand-cobalt uppercase block mb-0.5">{t.dateCreated}</span>
              <span className="font-bold text-slate-900 dark:text-white text-xs">
                {new Date(job.created_at.endsWith('Z') ? job.created_at : job.created_at + 'Z').toLocaleString(lang === "PL" ? "pl-PL" : "en-US", { dateStyle: "medium", timeStyle: "short" })}
              </span>
            </div>

            {/* Commercial Duration */}
            <div className="bg-slate-50 dark:bg-[#12131c] p-3 rounded-xl border border-slate-200/60 dark:border-white/5">
              <span className="text-[10px] font-extrabold text-brand-cobalt uppercase block mb-0.5">{t.durationLabel}</span>
              <span className="font-bold text-slate-900 dark:text-white font-mono text-sm">{formatTime(displayDuration)}</span>
            </div>
          </div>
        </div>

        {/* Difference Inspector Modal (Pair Comparison Only) */}
        {!isSingleVideoJob && (
          <DifferenceInspector
              isOpen={showInspector}
              onClose={() => setShowInspector(false)}
              differences={videoDiffs}
              diffFrames={results?.overall_result?.report_data?.video?.diff_frames || {}}
              videoUrls={{
                  acceptance: acceptanceVideoUrl,
                  emission: emissionVideoUrl
              }}
              metadata={{
                  acceptanceName: job.acceptance_file?.original_name || job.acceptance_file?.filename || 'Acceptance',
                  emissionName: job.emission_file?.original_name || job.emission_file?.filename || 'Emission',
                  acceptanceDims: { width: job.acceptance_file?.width || 0, height: job.acceptance_file?.height || 0 },
                  emissionDims: { width: job.emission_file?.width || 0, height: job.emission_file?.height || 0 },
                  acceptanceOffset,
                  emissionOffset
              }}
              initialTimestamp={inspectorInitialTimestamp}
              lang={lang}
          />
        )}

        {/* View Mode & Single Inspection Toolbar */}
        <div
          data-testid="player-view-toolbar"
          className="mb-3 bg-white dark:bg-[#161824] rounded-2xl px-4 py-2.5 border border-slate-200 dark:border-white/10 shadow-sm flex flex-wrap items-center justify-between gap-2 print:hidden transition-colors"
        >
          <div className="flex items-center flex-wrap gap-2">
            {isSingleVideoJob ? (
              <div className="flex items-center gap-2">
                <span
                  data-testid="single-qa-toolbar-badge"
                  className="inline-flex items-center px-2.5 py-1 rounded-lg text-xs font-black uppercase tracking-wider bg-cyan-50 dark:bg-cyan-500/15 text-cyan-700 dark:text-cyan-300 border border-cyan-200 dark:border-cyan-500/30"
                >
                  {t.singleQaBadge}
                </span>
                <span className="text-xs font-bold text-slate-600 dark:text-slate-300">
                  {t.modeSingleVideoQa}
                </span>
              </div>
            ) : (
              <>
                <span className="text-[11px] font-extrabold text-slate-500 dark:text-slate-400 uppercase tracking-wider mr-1">
                  {t.viewModeLabel}:
                </span>
                <div className="inline-flex rounded-xl bg-slate-100 dark:bg-[#12131c] p-1 border border-slate-200 dark:border-white/10">
                  <button
                    type="button"
                    data-testid="view-mode-split"
                    onClick={() => handleViewModeChange("split")}
                    title={t.switchToSplitView}
                    className={`px-3 py-1 rounded-lg text-xs font-black transition-all ${
                      viewMode === "split"
                        ? "bg-indigo-600 text-white shadow-sm"
                        : "text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white"
                    }`}
                  >
                    {t.viewModeSplit}
                  </button>
                  <button
                    type="button"
                    data-testid="view-mode-acceptance"
                    onClick={() => handleViewModeChange("acceptance")}
                    title={t.switchToSingleAcceptance}
                    className={`px-3 py-1 rounded-lg text-xs font-black transition-all ${
                      viewMode === "acceptance"
                        ? "bg-indigo-600 text-white shadow-sm"
                        : "text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white"
                    }`}
                  >
                    {t.viewModeAcceptance}
                  </button>
                  <button
                    type="button"
                    data-testid="view-mode-emission"
                    onClick={() => handleViewModeChange("emission")}
                    title={t.switchToSingleEmission}
                    className={`px-3 py-1 rounded-lg text-xs font-black transition-all ${
                      viewMode === "emission"
                        ? "bg-indigo-600 text-white shadow-sm"
                        : "text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white"
                    }`}
                  >
                    {t.viewModeEmission}
                  </button>
                </div>
              </>
            )}
          </div>

          {isSingleVideoJob || viewMode !== "split" ? (
            <div className="flex items-center flex-wrap gap-2">
              {/* Safe Zones quick toggle in Single Inspection Toolbar */}
              {((results?.spec_qa_report ?? job.spec_qa_report)?.safe_zones?.length ?? 0) > 0 && (
                <button
                  type="button"
                  data-testid="toolbar-safe-zones-btn"
                  onClick={() => setShowSafeZones(!showSafeZones)}
                  className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-black border transition-all ${
                    showSafeZones
                      ? "bg-cyan-600 text-white border-cyan-500 shadow-md"
                      : "bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 border-slate-200 dark:border-white/10 hover:bg-slate-200 dark:hover:bg-slate-700"
                  }`}
                  title="Pokaż/ukryj strefy bezpieczne (Safe Zones)"
                >
                  {showSafeZones ? <EyeIcon className="w-3.5 h-3.5" /> : <EyeSlashIcon className="w-3.5 h-3.5" />}
                  <span>Safe Zones</span>
                </button>
              )}

              {/* Loupe Toggle */}
              <button
                type="button"
                data-testid="loupe-toggle-btn"
                onClick={toggleLoupe}
                title={t.loupeToggleTitle}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-black border transition-all ${
                  isLoupeActive
                    ? "bg-cyan-600 text-white border-cyan-500 shadow-md"
                    : "bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 border-slate-200 dark:border-white/10 hover:bg-slate-200 dark:hover:bg-slate-700"
                }`}
              >
                <span aria-hidden="true">🔍</span>
                <span>{t.loupeButton}</span>
              </button>

              {/* Zoom Selector (2x / 3x / 4x / 6x) */}
              {isLoupeActive && (
                <div
                  data-testid="loupe-zoom-selector"
                  className="inline-flex items-center rounded-xl bg-slate-100 dark:bg-[#12131c] p-1 border border-slate-200 dark:border-white/10"
                >
                  {LOUPE_ZOOM_LEVELS.map((z) => (
                    <button
                      key={z}
                      type="button"
                      data-testid={`loupe-zoom-${z}x`}
                      onClick={() => setLoupeZoom(z)}
                      title={`${t.loupeZoomLabel}: ${z}×`}
                      className={`px-2 py-0.5 rounded-lg text-xs font-black font-mono transition-all ${
                        loupeZoom === z
                          ? "bg-cyan-600 text-white shadow-xs"
                          : "text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white"
                      }`}
                    >
                      {z}×
                    </button>
                  ))}
                </div>
              )}

              {/* Add Zoomed Crop to Snapshot Tray */}
              <button
                type="button"
                data-testid="loupe-add-snapshot-btn"
                disabled={!isLoupeActive}
                onClick={handleAddSnapshot}
                title={isLoupeActive ? t.addSnapshotTitle : t.addSnapshotDisabledTitle}
                className={`inline-flex items-center gap-1 px-3 py-1.5 rounded-xl text-xs font-black border transition-all ${
                  isLoupeActive
                    ? "bg-indigo-600 hover:bg-indigo-700 text-white border-indigo-500 shadow-sm"
                    : "bg-slate-100 dark:bg-slate-800/60 text-slate-400 dark:text-slate-500 border-slate-200 dark:border-white/5 cursor-not-allowed"
                }`}
              >
                <span>{t.addSnapshotBtn}</span>
              </button>

              {/* Capture Zoomed Crop PNG */}
              <button
                type="button"
                data-testid="loupe-capture-btn"
                disabled={!isLoupeActive}
                onClick={handleCaptureCrop}
                title={isLoupeActive ? t.captureCropTitle : t.captureCropDisabledTitle}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-black border transition-all ${
                  isLoupeActive
                    ? "bg-emerald-600 hover:bg-emerald-700 text-white border-emerald-500 shadow-sm"
                    : "bg-slate-100 dark:bg-slate-800/60 text-slate-400 dark:text-slate-500 border-slate-200 dark:border-white/5 cursor-not-allowed"
                }`}
              >
                <span aria-hidden="true">📸</span>
                <span>{t.captureCropBtn}</span>
              </button>

              {/* Copy Zoomed Crop PNG to Clipboard */}
              <button
                type="button"
                data-testid="loupe-copy-btn"
                disabled={!isLoupeActive}
                onClick={handleCopyCrop}
                title={isLoupeActive ? t.copyCropTitle : t.copyCropDisabledTitle}
                className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-black border transition-all ${
                  !isLoupeActive
                    ? "bg-slate-100 dark:bg-slate-800/60 text-slate-400 dark:text-slate-500 border-slate-200 dark:border-white/5 cursor-not-allowed"
                    : cropCopied
                    ? "bg-amber-500 text-slate-950 border-amber-400 shadow-sm"
                    : "bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 border-slate-200 dark:border-white/10 hover:bg-slate-200 dark:hover:bg-slate-700"
                }`}
              >
                <span aria-hidden="true">{cropCopied ? "✓" : "📋"}</span>
                <span>{cropCopied ? t.cropCopied : t.copyCropBtn}</span>
              </button>

              {loupeError && (
                <span
                  data-testid="loupe-error-msg"
                  className="text-[11px] font-bold text-rose-600 dark:text-rose-400 bg-rose-50 dark:bg-rose-950/50 px-2.5 py-1 rounded-lg border border-rose-200 dark:border-rose-800/50"
                >
                  {loupeError}
                </span>
              )}
            </div>
          ) : (
            <span className="hidden md:inline text-[11px] font-semibold text-slate-400 dark:text-slate-500">
              {t.loupeShortcutsHint}
            </span>
          )}
        </div>

        {/* Loupe Snapshot Tray */}
        {loupeSnapshots.length > 0 && (
          <div
            data-testid="loupe-snapshot-tray"
            className="mb-3 bg-white dark:bg-[#161824] rounded-2xl px-4 py-2.5 border border-slate-200 dark:border-white/10 shadow-sm print:hidden transition-colors"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
              <span
                data-testid="loupe-snapshot-tray-title"
                className="text-[11px] font-extrabold text-slate-600 dark:text-slate-300 uppercase tracking-wider"
              >
                {`${t.snapshotTrayLabel} (${loupeSnapshots.length})`}
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  data-testid="loupe-download-all-btn"
                  disabled={isDownloadingAllSnapshots}
                  onClick={handleDownloadAllSnapshots}
                  className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-black bg-emerald-600 hover:bg-emerald-700 disabled:opacity-50 text-white shadow-xs transition-colors"
                >
                  <span aria-hidden="true">⬇</span>
                  <span>{`${t.downloadAllSnapshotsBtn} (${loupeSnapshots.length})`}</span>
                </button>
                <button
                  type="button"
                  data-testid="loupe-clear-snapshots-btn"
                  onClick={handleClearSnapshots}
                  className="inline-flex items-center px-2.5 py-1 rounded-lg text-xs font-bold bg-slate-100 dark:bg-slate-800 hover:bg-rose-50 dark:hover:bg-rose-950/40 text-slate-600 dark:text-slate-300 hover:text-rose-600 dark:hover:text-rose-300 border border-slate-200 dark:border-white/10 transition-colors"
                >
                  {t.clearSnapshotsBtn}
                </button>
              </div>
            </div>

            <div className="flex items-center gap-2 overflow-x-auto pb-1">
              {loupeSnapshots.map((snap, idx) => (
                <div
                  key={snap.id}
                  data-testid={`loupe-snapshot-item-${idx}`}
                  className="relative flex-shrink-0 flex items-center gap-2 p-1.5 pr-6 rounded-xl bg-slate-50 dark:bg-[#12131c] border border-slate-200 dark:border-white/10 hover:border-indigo-400 dark:hover:border-cyan-500/60 transition-colors"
                >
                  <button
                    type="button"
                    data-testid={`loupe-snapshot-download-${idx}`}
                    onClick={() => triggerSnapshotDownload(snap)}
                    title={`${t.downloadSingleSnapshotTitle} (${snap.filename})`}
                    className="flex items-center gap-2 text-left focus:outline-none"
                  >
                    <img
                      src={snap.dataUrl}
                      alt={snap.filename}
                      className="w-11 h-11 rounded-lg object-cover bg-black border border-slate-200 dark:border-white/10 flex-shrink-0"
                    />
                    <div className="min-w-0">
                      <div className="flex items-center gap-1">
                        <span
                          className={`px-1.5 py-0.5 rounded text-[9px] font-black uppercase ${
                            snap.side === "ACCEPT"
                              ? "bg-indigo-100 dark:bg-indigo-950/80 text-indigo-700 dark:text-indigo-300"
                              : "bg-cyan-100 dark:bg-cyan-950/80 text-cyan-700 dark:text-cyan-300"
                          }`}
                        >
                          {snap.side}
                        </span>
                        <span className="text-[10px] font-black font-mono text-slate-600 dark:text-slate-300">
                          {snap.zoom}×
                        </span>
                      </div>
                      <div className="text-[10px] font-mono font-bold text-slate-700 dark:text-slate-200 mt-0.5 whitespace-nowrap">
                        {`${formatPreciseTimelineClock(snap.timestamp)} · ${t.frameAbbrev} ${snap.frameNumber}`}
                      </div>
                    </div>
                  </button>
                  <button
                    type="button"
                    data-testid={`loupe-snapshot-remove-${idx}`}
                    onClick={() => handleRemoveSnapshot(snap.id)}
                    title={t.removeSnapshotTitle}
                    aria-label={t.removeSnapshotTitle}
                    className="absolute top-1 right-1 w-4 h-4 rounded-full flex items-center justify-center text-[11px] font-black text-slate-400 hover:text-rose-600 dark:hover:text-rose-400 hover:bg-rose-100 dark:hover:bg-rose-950/60 transition-colors"
                  >
                    ×
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Video Players - Side by Side or Single Mode */}
        <div
          id="video-player-section"
          className={`grid grid-cols-1 ${!isSingleVideoJob && viewMode === "split" ? "lg:grid-cols-2" : ""} gap-0 mb-4`}
        >
          {/* Acceptance Video (Pair Mode Only) */}
          {!isSingleVideoJob && (
          <div
            data-testid="acceptance-player-card"
            className={`${
              viewMode === "emission" ? "hidden " : ""
            }bg-white dark:bg-[#161824] rounded-2xl ${
              viewMode === "split" ? "lg:rounded-r-none lg:border-r-0" : ""
            } shadow-xl border border-slate-200 dark:border-white/10 overflow-hidden transition-colors`}
          >
            <div className="px-4 py-2.5 border-b border-slate-200 dark:border-white/10 bg-slate-100 dark:bg-[#12131c] min-h-[68px] flex flex-col justify-between">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center space-x-2 min-w-0">
                  <span className="w-2 h-2 rounded-full bg-indigo-500 shrink-0"></span>
                  <h3 className="text-xs font-black text-brand-cobalt dark:text-white uppercase tracking-wider truncate">
                    {t.acceptanceVideo}
                  </h3>
                </div>
                <div className="flex items-center space-x-1.5 shrink-0">
                  <button
                    type="button"
                    data-testid="card-toggle-single-acceptance"
                    onClick={() =>
                      handleViewModeChange(viewMode === "acceptance" ? "split" : "acceptance")
                    }
                    title={
                      viewMode === "acceptance"
                        ? t.switchToSplitView
                        : t.switchToSingleAcceptance
                    }
                    className="whitespace-nowrap shrink-0 text-[10px] font-black text-indigo-700 dark:text-cyan-300 bg-indigo-50 dark:bg-indigo-950/60 hover:bg-indigo-100 dark:hover:bg-indigo-900/60 px-2 py-0.5 rounded-md border border-indigo-200 dark:border-indigo-800/50 transition-colors print:hidden"
                  >
                    {viewMode === "acceptance" ? `⇄ ${t.splitViewShort}` : `⤢ ${t.singleViewShort}`}
                  </button>
                  <span className="whitespace-nowrap shrink-0 text-[10px] font-bold text-slate-600 dark:text-slate-300 bg-slate-200 dark:bg-slate-800 px-2 py-0.5 rounded-md border border-slate-300 dark:border-white/10">
                    ID: {job.acceptance_file_id}
                  </span>
                </div>
              </div>
              <div className="flex items-center space-x-2 mt-1 min-h-[24px]">
                <div className="flex items-center space-x-2 flex-grow min-w-0">
                  <p className="text-[11px] text-slate-600 dark:text-slate-300 font-semibold truncate" title={job.acceptance_file?.original_name || job.acceptance_file?.filename || ''}>
                    {job.acceptance_file?.original_name || job.acceptance_file?.filename || 'Loading...'}
                  </p>
                  {job.acceptance_file?.width && job.acceptance_file?.height && (
                    <span className="flex-shrink-0 inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-bold bg-slate-200 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                      {job.acceptance_file.width}x{job.acceptance_file.height}
                    </span>
                  )}
                </div>
              </div>
            </div>
            <div className="p-2">
              <div
                ref={acceptanceContainerRef}
                data-testid="acceptance-video-container"
                className="aspect-video bg-black rounded-xl overflow-hidden relative border border-slate-200 dark:border-white/5"
              >
                {acceptanceLoading && (
                  <div className="absolute inset-0 flex flex-col items-center justify-center bg-slate-900/80 z-10 backdrop-blur-sm">
                    <div className="animate-spin rounded-full h-10 w-10 border-3 border-indigo-500 border-t-transparent mb-3"></div>
                    <p className="text-white text-xs font-bold">Loading media...</p>
                  </div>
                )}
                {acceptanceError && (
                  <div className="absolute inset-0 flex flex-col items-center justify-center bg-slate-900/85 z-10 backdrop-blur-sm px-6 text-center print:hidden">
                    {acceptanceArchived ? (
                      <div className="max-w-sm rounded-xl border border-amber-400/30 bg-amber-500/10 px-4 py-3">
                        <p className="text-amber-200 text-xs font-semibold leading-relaxed">
                          {t.videoArchivedNotice}
                        </p>
                      </div>
                    ) : (
                      <>
                        <p className="text-rose-400 text-xs font-bold">Failed to load media</p>
                        <button
                          onClick={() => {
                            setAcceptanceError(false);
                            setAcceptanceArchived(false);
                            setAcceptanceLoading(true);
                            if (acceptanceVideoRef.current) {
                              acceptanceVideoRef.current.load();
                            }
                          }}
                          className="mt-2 px-3 py-1 bg-indigo-600 text-white text-xs font-bold rounded-lg hover:bg-indigo-700 transition-colors"
                        >
                          Retry
                        </button>
                      </>
                    )}
                  </div>
                )}
                {isAcceptanceGif ? (
                  <img
                    src={acceptanceVideoUrl}
                    alt="Acceptance GIF"
                    className="w-full h-full object-contain"
                    onLoad={() => setAcceptanceLoading(false)}
                    onError={() =>
                      handleMediaError(
                        acceptanceVideoUrl,
                        setAcceptanceLoading,
                        setAcceptanceError,
                        setAcceptanceArchived
                      )
                    }
                  />
                ) : (
                  <video
                    ref={acceptanceVideoRef}
                    className="w-full h-full object-contain"
                    src={acceptanceVideoUrl}
                    crossOrigin="anonymous"
                    preload="auto"
                    onLoadedData={() => setAcceptanceLoading(false)}
                    onCanPlay={() => setAcceptanceLoading(false)}
                    onError={() =>
                      handleMediaError(
                        acceptanceVideoUrl,
                        setAcceptanceLoading,
                        setAcceptanceError,
                        setAcceptanceArchived
                      )
                    }
                  />
                )}

                {viewMode === "acceptance" && isLoupeActive && !isAcceptanceGif && (
                  <VideoLoupeOverlay
                    ref={loupeRef}
                    videoRef={acceptanceVideoRef}
                    containerRef={acceptanceContainerRef}
                    zoom={loupeZoom}
                    onZoomChange={setLoupeZoom}
                    position={loupePosition}
                    onPositionChange={setLoupePosition}
                    isPinned={isLoupePinned}
                    onPinnedChange={setIsLoupePinned}
                    baseId={job.cradle_id || job.id}
                    side="ACC"
                    timestampSeconds={currentTime}
                    fps={effectiveFps}
                    frameNumber={currentFrameNumber}
                    lang={lang}
                    onExportError={(msg) => setLoupeError(msg)}
                  />
                )}
              </div>
            </div>
            {/* Acceptance Volume Control */}
            <div className="px-3 py-1.5 bg-slate-50 dark:bg-[#12131c] border-t border-slate-200 dark:border-white/5 flex items-center space-x-2">
              <button
                type="button"
                onClick={toggleAcceptanceMute}
                className="p-1 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-800 transition-colors flex items-center justify-center text-slate-500 dark:text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
                title={isMuted || acceptanceVolume === 0 ? "Włącz dźwięk akceptu" : "Wycisz dźwięk akceptu"}
              >
                {isMuted || acceptanceVolume === 0 ? (
                  <SpeakerXMarkIcon className="w-4 h-4 text-rose-500" />
                ) : (
                  <SpeakerWaveIcon className="w-4 h-4" />
                )}
              </button>
              <input
                type="range"
                min="0"
                max="1"
                step="0.01"
                value={isMuted ? 0 : acceptanceVolume}
                onChange={(e) => handleAcceptanceVolumeChange(Number(e.target.value))}
                className="w-24 h-1.5 bg-slate-300 dark:bg-slate-700 rounded-lg appearance-none cursor-pointer accent-indigo-500"
              />
              <span className="text-[11px] text-slate-500 dark:text-slate-400 w-8 tabular-nums font-bold">
                {Math.round((isMuted ? 0 : acceptanceVolume) * 100)}%
              </span>
            </div>
          </div>
          )}

          {/* Emission Video */}
          <div
            data-testid="emission-player-card"
            className={`${
              !isSingleVideoJob && viewMode === "acceptance" ? "hidden " : ""
            }bg-white dark:bg-[#161824] rounded-2xl ${
              !isSingleVideoJob && viewMode === "split" ? "lg:rounded-l-none" : ""
            } shadow-xl border border-slate-200 dark:border-white/10 overflow-hidden transition-colors`}
          >
            <div className="px-4 py-2.5 border-b border-slate-200 dark:border-white/10 bg-slate-100 dark:bg-[#12131c] min-h-[68px] flex flex-col justify-between">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center space-x-2 min-w-0">
                  <span className="w-2 h-2 rounded-full bg-indigo-500 shrink-0"></span>
                  <h3 className="text-xs font-black text-brand-cobalt dark:text-white uppercase tracking-wider truncate">
                    {isSingleVideoJob ? t.videoFileToInspect : t.emissionVideo}
                  </h3>
                </div>
                <div className="flex items-center space-x-1.5 shrink-0">
                  {!isSingleVideoJob && (
                    <button
                      type="button"
                      data-testid="card-toggle-single-emission"
                      onClick={() =>
                        handleViewModeChange(viewMode === "emission" ? "split" : "emission")
                      }
                      title={
                        viewMode === "emission"
                          ? t.switchToSplitView
                          : t.switchToSingleEmission
                      }
                      className="whitespace-nowrap shrink-0 text-[10px] font-black text-indigo-700 dark:text-cyan-300 bg-indigo-50 dark:bg-indigo-950/60 hover:bg-indigo-100 dark:hover:bg-indigo-900/60 px-2 py-0.5 rounded-md border border-indigo-200 dark:border-indigo-800/50 transition-colors print:hidden"
                    >
                      {viewMode === "emission" ? `⇄ ${t.splitViewShort}` : `⤢ ${t.singleViewShort}`}
                    </button>
                  )}
                  <span className="whitespace-nowrap shrink-0 text-[10px] font-bold text-slate-600 dark:text-slate-300 bg-slate-200 dark:bg-slate-800 px-2 py-0.5 rounded-md border border-slate-300 dark:border-white/10">
                    ID: {job.emission_file_id}
                  </span>
                </div>
              </div>
              <div className="flex items-center space-x-2 mt-1 min-h-[24px]">
                  <div className="flex items-center space-x-2 flex-grow min-w-0">
                    <p className="text-[11px] text-slate-600 dark:text-slate-300 font-semibold truncate" title={job.emission_file?.original_name || job.emission_file?.filename || ''}>
                    {job.emission_file?.original_name || job.emission_file?.filename || 'Loading...'}
                    </p>
                    {job.emission_file?.width && job.emission_file?.height && (
                        <span className="flex-shrink-0 inline-flex items-center px-1.5 py-0.5 rounded text-[10px] font-bold bg-slate-200 dark:bg-slate-800 text-slate-700 dark:text-slate-300">
                        {job.emission_file.width}x{job.emission_file.height}
                        </span>
                    )}
                  </div>

                  {/* Safe Zones Toggle */}
                  {results?.spec_qa_report?.safe_zones && results.spec_qa_report.safe_zones.length > 0 && (
                      <button
                          type="button"
                          onClick={() => setShowSafeZones(!showSafeZones)}
                          className={`whitespace-nowrap shrink-0 flex items-center space-x-1 px-2.5 py-0.5 rounded-lg text-xs font-bold transition-all ${
                              showSafeZones
                              ? 'bg-cyan-600 text-white shadow-md'
                              : 'bg-slate-200 dark:bg-slate-800 text-slate-700 dark:text-slate-300 hover:bg-slate-300 dark:hover:bg-slate-700'
                          }`}
                          title="Pokaż/ukryj strefy bezpieczne (Safe Zones)"
                      >
                          {showSafeZones ? <EyeIcon className="w-3.5 h-3.5 shrink-0" /> : <EyeSlashIcon className="w-3.5 h-3.5 shrink-0" />}
                          <span>Safe Zones</span>
                      </button>
                  )}

                  {/* Heatmap Toggle */}
                  {results?.overall_result?.report_data?.video?.diff_frames && (
                      <button
                          onClick={() => setShowHeatmap(!showHeatmap)}
                          className={`whitespace-nowrap shrink-0 flex items-center space-x-1 px-2.5 py-0.5 rounded-lg text-xs font-bold transition-all ${
                              showHeatmap
                              ? 'bg-indigo-600 text-white shadow-md'
                              : 'bg-slate-200 dark:bg-slate-800 text-slate-700 dark:text-slate-300 hover:bg-slate-300 dark:hover:bg-slate-700'
                          }`}
                          title="Toggle Visual Difference Overlay (Heatmap)"
                      >
                          {showHeatmap ? <EyeIcon className="w-3.5 h-3.5 shrink-0" /> : <EyeSlashIcon className="w-3.5 h-3.5 shrink-0" />}
                          <span>Heatmap</span>
                      </button>
                  )}
              </div>
            </div>
            <div className="p-2">
              <div
                ref={emissionContainerRef}
                data-testid="emission-video-container"
                className="aspect-video bg-black rounded-xl overflow-hidden relative border border-slate-200 dark:border-white/5"
              >
                {emissionLoading && (
                  <div className="absolute inset-0 flex flex-col items-center justify-center bg-slate-900/80 z-10 backdrop-blur-sm">
                    <div className="animate-spin rounded-full h-10 w-10 border-3 border-indigo-500 border-t-transparent mb-3"></div>
                    <p className="text-white text-xs font-bold">Loading video...</p>
                  </div>
                )}
                {emissionError && (
                  <div className="absolute inset-0 flex flex-col items-center justify-center bg-slate-900/85 z-10 backdrop-blur-sm px-6 text-center print:hidden">
                    {emissionArchived ? (
                      <div className="max-w-sm rounded-xl border border-amber-400/30 bg-amber-500/10 px-4 py-3">
                        <p className="text-amber-200 text-xs font-semibold leading-relaxed">
                          {t.videoArchivedNotice}
                        </p>
                      </div>
                    ) : (
                      <>
                        <p className="text-rose-400 text-xs font-bold">Failed to load video</p>
                        <button
                          onClick={() => {
                            setEmissionError(false);
                            setEmissionArchived(false);
                            setEmissionLoading(true);
                            if (emissionVideoRef.current) {
                              emissionVideoRef.current.load();
                            }
                          }}
                          className="mt-2 px-3 py-1 bg-indigo-600 text-white text-xs font-bold rounded-lg hover:bg-indigo-700 transition-colors"
                        >
                          Retry
                        </button>
                      </>
                    )}
                  </div>
                )}
                {isEmissionGif ? (
                  <img
                    src={emissionVideoUrl}
                    alt="Emission GIF"
                    className="w-full h-full object-contain"
                    onLoad={() => setEmissionLoading(false)}
                    onError={() =>
                      handleMediaError(
                        emissionVideoUrl,
                        setEmissionLoading,
                        setEmissionError,
                        setEmissionArchived
                      )
                    }
                  />
                ) : (
                  <video
                    ref={emissionVideoRef}
                    className="w-full h-full object-contain"
                    src={emissionVideoUrl}
                    crossOrigin="anonymous"
                    preload="auto"
                    onLoadedData={() => setEmissionLoading(false)}
                    onCanPlay={() => setEmissionLoading(false)}
                    onError={() =>
                      handleMediaError(
                        emissionVideoUrl,
                        setEmissionLoading,
                        setEmissionError,
                        setEmissionArchived
                      )
                    }
                  />
                )}

                {viewMode === "emission" && isLoupeActive && !isEmissionGif && (
                  <VideoLoupeOverlay
                    ref={loupeRef}
                    videoRef={emissionVideoRef}
                    containerRef={emissionContainerRef}
                    zoom={loupeZoom}
                    onZoomChange={setLoupeZoom}
                    position={loupePosition}
                    onPositionChange={setLoupePosition}
                    isPinned={isLoupePinned}
                    onPinnedChange={setIsLoupePinned}
                    baseId={job.cradle_id || job.id}
                    side="EMIS"
                    timestampSeconds={currentTime}
                    fps={effectiveFps}
                    frameNumber={currentFrameNumber}
                    lang={lang}
                    onExportError={(msg) => setLoupeError(msg)}
                  />
                )}

                {/* Safe Zones Overlay */}
                {showSafeZones && (results?.spec_qa_report ?? job.spec_qa_report)?.safe_zones && (
                    <SafeZonesOverlay
                        safeZones={(results?.spec_qa_report ?? job.spec_qa_report)!.safe_zones}
                        videoRef={emissionVideoRef}
                        containerRef={emissionContainerRef}
                    />
                )}

                {/* Heatmap Overlay */}
                {showHeatmap && currentDiffImage && (
                    <div className="absolute inset-0 z-20 pointer-events-none opacity-80 mix-blend-screen">
                        <img
                            src={`${currentDiffImage}`}
                            alt="Difference Heatmap"
                            className="w-full h-full object-contain"
                        />
                        <div className="absolute top-2 right-2 bg-rose-600 text-white text-[10px] px-1.5 py-0.5 rounded shadow-sm opacity-90 font-black uppercase tracking-wider">
                            DIFF
                        </div>
                    </div>
                )}

              </div>
            </div>
            {/* Emission Volume Control */}
            <div className="px-3 py-1.5 bg-slate-50 dark:bg-[#12131c] border-t border-slate-200 dark:border-white/5 flex items-center space-x-2">
              <button
                type="button"
                onClick={toggleEmissionMute}
                className="p-1 rounded-lg hover:bg-slate-200 dark:hover:bg-slate-800 transition-colors flex items-center justify-center text-slate-500 dark:text-slate-400 hover:text-slate-700 dark:hover:text-slate-200"
                title={isMuted || emissionVolume === 0 ? "Włącz dźwięk emisji" : "Wycisz dźwięk emisji"}
              >
                {isMuted || emissionVolume === 0 ? (
                  <SpeakerXMarkIcon className="w-4 h-4 text-rose-500" />
                ) : (
                  <SpeakerWaveIcon className="w-4 h-4" />
                )}
              </button>
              <input
                type="range"
                min="0"
                max="1"
                step="0.01"
                value={isMuted ? 0 : emissionVolume}
                onChange={(e) => handleEmissionVolumeChange(Number(e.target.value))}
                className="w-24 h-1.5 bg-slate-300 dark:bg-slate-700 rounded-lg appearance-none cursor-pointer accent-indigo-500"
              />
              <span className="text-[11px] text-slate-500 dark:text-slate-400 w-8 tabular-nums font-bold">
                {Math.round((isMuted ? 0 : emissionVolume) * 100)}%
              </span>
            </div>
          </div>
        </div>

        {/* Synchronized Video Controls - Neutral Card Container without blue apla, with Blue Tracks */}
        <div
          data-testid="timeline-controls-section"
          className="bg-white dark:bg-[#161824] text-slate-900 dark:text-white rounded-2xl shadow-xl border border-slate-200 dark:border-white/10 p-4 mb-8 transition-colors"
        >
          <div className="flex items-center justify-between">
            <div className="flex items-start space-x-4 flex-grow">
              <button
                onClick={togglePlayPause}
                className="w-11 h-11 flex items-center justify-center bg-blue-600 dark:bg-indigo-600 text-white hover:scale-105 transition-transform rounded-full shadow-md flex-shrink-0 relative z-10 font-black"
              >
                {isPlaying ? (
                  <PauseIcon className="w-5 h-5" />
                ) : (
                  <PlayIcon className="w-6 h-6 ml-1" />
                )}
              </button>

              <div className="flex items-center space-x-2 flex-grow mx-4">
                <div className="flex-grow flex flex-col">
                  <div className="h-12 flex items-center space-x-3">
                    <span className="text-xs font-mono font-bold text-slate-700 dark:text-slate-300 w-12 text-right">
                      {formatTime(currentTime)}
                    </span>
                    <input
                      type="range"
                      min="0"
                      max={displayDuration || 100}
                      value={currentTime}
                      onChange={(e) => handleSeek(Number(e.target.value))}
                      className="flex-grow h-2 bg-slate-200 dark:bg-slate-800 rounded-lg appearance-none cursor-pointer accent-blue-600 dark:accent-cyan-400"
                    />
                    <span className="text-xs font-mono font-bold text-slate-700 dark:text-slate-300 w-12">
                      {formatTime(displayDuration)}
                    </span>
                  </div>

                  {/* Difference Tracks Container */}
                  <div className="mt-3 space-y-2.5 w-full">

                    {/* 1. VIDEO Differences Track (RED PASKI) */}
                    <div className="flex items-center space-x-3 w-full">
                      <span className="text-[10px] font-bold text-red-600 dark:text-rose-400 uppercase w-12 text-right flex-shrink-0">
                        {t.videoTrackLabel}
                      </span>
                      <div className="relative h-4 flex-grow bg-slate-100 dark:bg-[#12131c] rounded-lg border border-slate-200 dark:border-white/10 flex items-center overflow-hidden">
                        {displayDuration > 0 && videoDiffs.map((diff, index) => {
                          const position = (diff.timestamp_seconds / displayDuration) * 100;
                          return (
                            <div
                              key={`video-${index}`}
                              onClick={() => {
                                jumpToDifference(diff.timestamp_seconds);
                                setInspectorInitialTimestamp(diff.timestamp_seconds);
                                setShowInspector(true);
                              }}
                              className="absolute bg-red-600 dark:bg-rose-500 hover:opacity-80 cursor-pointer z-10"
                              style={{
                                  left: `${position}%`,
                                  width: '2.5px',
                                  height: '100%'
                              }}
                              title={`🎬 Video Diff: ${formatTime(diff.timestamp_seconds)}`}
                            />
                          );
                        })}
                      </div>
                      <span className="w-12 flex-shrink-0"></span>
                    </div>

                    {/* 2. AUDIO Differences Track (INDIGO PASKI) */}
                    <div className="flex items-center space-x-3 w-full">
                      <span className="text-[10px] font-bold text-indigo-600 dark:text-indigo-400 uppercase w-12 text-right flex-shrink-0">
                        {t.audioTrackLabel}
                      </span>
                      <div className="relative h-4 flex-grow bg-slate-100 dark:bg-[#12131c] rounded-lg border border-slate-200 dark:border-white/10 flex items-center overflow-hidden">
                        {audioDiffSegments.map((seg: any, index: number) => {
                           const timeStr = seg.time_a !== "(missing)" ? seg.time_a : seg.time_b;
                           const time = parseFloat(timeStr.replace('s', ''));

                           if (isNaN(time) || displayDuration <= 0) return null;

                           const position = (time / displayDuration) * 100;

                           return (
                             <div
                               key={`audio-${index}`}
                               onClick={() => {
                                 handleSeek(time);
                               }}
                               className="absolute bg-indigo-500 dark:bg-indigo-400 hover:opacity-80 cursor-pointer z-10 rounded-full"
                               style={{
                                   left: `${position}%`,
                                   width: '6px',
                                   height: '6px',
                                   transform: 'translateX(-50%)'
                               }}
                               title={`🎤 Audio Diff: ${seg.text_a || 'Missing'} vs ${seg.text_b || 'Missing'}`}
                             />
                           );
                        })}
                      </div>
                      <span className="w-12 flex-shrink-0"></span>
                    </div>
                  </div>
                </div>

              </div>
            </div>

            <div className="flex items-center space-x-2 ml-4 flex-shrink-0">
              <button
                onClick={toggleMute}
                className={`p-2.5 rounded-xl transition-all border ${isMuted ? 'bg-rose-500 text-white font-bold border-rose-600' : 'bg-slate-100 dark:bg-slate-800 text-slate-700 dark:text-slate-200 hover:bg-slate-200 dark:hover:bg-slate-700 border-slate-200 dark:border-white/10'}`}
                title="Global Mute"
              >
                {isMuted ? (
                  <SpeakerXMarkIcon className="w-5 h-5" />
                ) : (
                  <SpeakerWaveIcon className="w-5 h-5" />
                )}
              </button>
            </div>
          </div>

          {/* Arrow Step Selector & Frame Counter (Side-by-Side and Single Mode) */}
          <div
            data-testid="timeline-step-bar"
            className="flex items-center justify-center flex-wrap gap-2 mt-4 pt-3 border-t border-slate-100 dark:border-white/5"
          >
            <div
              data-testid="timeline-arrow-step-controls"
              className="inline-flex items-center rounded-xl bg-slate-100 dark:bg-[#12131c] p-1 border border-slate-200 dark:border-white/10 gap-0.5"
            >
              {(
                [
                  { mode: "1f", label: "1f", title: t.arrowStep1fTitle },
                  { mode: "5f", label: "5f", title: t.arrowStep5fTitle },
                  { mode: "1s", label: "1s", title: t.arrowStep1sTitle },
                ] as const
              ).map(({ mode, label, title }) => {
                const isActive = arrowStepMode === mode;
                return (
                  <button
                    key={mode}
                    type="button"
                    data-testid={`arrow-step-${mode}`}
                    aria-pressed={isActive}
                    onClick={() => setArrowStepMode(mode)}
                    title={title}
                    className={`px-2.5 py-0.5 rounded-lg text-[11px] font-black font-mono transition-colors ${
                      isActive
                        ? "bg-indigo-600 text-white shadow-sm dark:bg-cyan-500 dark:text-slate-950"
                        : "text-slate-700 dark:text-slate-300 hover:bg-white dark:hover:bg-slate-800"
                    }`}
                  >
                    {label}
                  </button>
                );
              })}
            </div>

            <span
              data-testid="single-frame-counter"
              title={t.frameCounterTitle}
              className="inline-flex items-center px-2.5 py-1 rounded-xl bg-slate-100 dark:bg-[#12131c] border border-slate-200 dark:border-white/10 text-[11px] font-mono font-bold text-indigo-700 dark:text-cyan-300 tabular-nums"
            >
              {`${formatPreciseTimelineClock(currentTime)} • ${t.frameAbbrev} ${currentFrameNumber} @ ${formatFpsDisplay(effectiveFps)} fps`}
            </span>
          </div>

          {/* Timeline Legend (Pair Mode Only) */}
          {!isSingleVideoJob && (
            <div className="flex items-center justify-center gap-6 text-xs text-slate-500 dark:text-slate-400 mt-4 pt-3 border-t border-slate-100 dark:border-white/5">
              <div className="flex items-center font-bold">
                <div className="w-2.5 h-2.5 bg-red-600 dark:bg-rose-500 rounded-full mr-2 shadow-sm"></div>
                {t.videoDifferences}
              </div>

              <div className="flex items-center font-bold">
                <div className="w-2.5 h-2.5 bg-indigo-500 dark:bg-indigo-400 rounded-full mr-2 shadow-sm"></div>
                {t.audioDifferences}
              </div>
            </div>
          )}
        </div>

        {/* Results Panel */}
        {showResults && (
          <div className="bg-white dark:bg-[#161824] rounded-2xl shadow-xl print:shadow-none border border-slate-200 dark:border-white/10 print:border-slate-300 p-6 transition-colors">
            <div className="flex flex-wrap items-center justify-between gap-4 mb-6">
              <div className="flex items-center">
                <DocumentChartBarIcon className="w-6 h-6 text-indigo-600 dark:text-cyan-400 mr-3" />
                <h2 className="text-xl font-black text-slate-900 dark:text-white">
                  {isSingleVideoJob ? t.singleQaResultsTitle : t.comparisonResultsTitle}
                </h2>
                {loading && <span className="ml-2 text-xs font-bold text-slate-400">{t.loadingParens}</span>}
              </div>

              <div className="flex items-center space-x-3">
                 {/* Print Button - visible on screen, hidden on print */}
                 <button
                    data-testid="export-pdf-btn"
                    onClick={() => {
                      const oldTitle = document.title;
                      document.title = job.cradle_id ? `${job.cradle_id}` : job.job_name || 'report';
                      setTimeout(() => {
                        window.print();
                        document.title = oldTitle;
                      }, 50);
                    }}
                    className="flex items-center space-x-1 px-3.5 py-1.5 bg-emerald-500 border border-transparent text-white rounded-xl hover:bg-emerald-600 text-xs font-bold print:hidden shadow-sm transition-colors"
                 >
                    <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M17 17h2a2 2 0 002-2v-4a2 2 0 00-2-2H5a2 2 0 00-2 2v4a2 2 0 002 2h2m2 4h6a2 2 0 002-2v-4a2 2 0 00-2-2H9a2 2 0 00-2 2v4a2 2 0 002 2zm8-12V5a2 2 0 00-2-2H9a2 2 0 00-2 2v4h10z" />
                    </svg>
                    <span>{t.exportPdf}</span>
                 </button>
              </div>

              {/* Re-analyze dropdown with current level indicator (Pair Mode Only) */}
              {!isSingleVideoJob && (
              <div className="flex items-center gap-2 print:hidden">
                <span className="text-xs font-bold text-slate-500 dark:text-slate-400">
                  {t.currentLevelLabel} <span className="font-black capitalize text-slate-800 dark:text-slate-200">{job.comparison_type === "automation" ? "Automation" : (job.sensitivity_level || "medium")}</span>
                </span>
                <span className="text-slate-300 dark:text-slate-700">|</span>
                <span className="text-xs font-bold text-slate-500 dark:text-slate-400">{t.reanalyze}:</span>

                {/* Manual Levels */}
                {(["high", "automation", "vo_transcript"] as const).map((level) => {
                  const levelStr = level as string;
                  const isCurrent = ((job.sensitivity_level as string) || "medium") === levelStr &&
                                   (levelStr === "automation" ? job.comparison_type === "automation" : levelStr === "vo_transcript" ? job.comparison_type === "vo_transcript" : job.comparison_type !== "automation" && job.comparison_type !== "vo_transcript");

                  return (
                    <button
                      key={levelStr}
                      disabled={reanalyzing || (isCurrent && levelStr !== "automation" && levelStr !== "vo_transcript")}
                      onClick={async () => {
                        setReanalyzing(true);
                        try {
                          if (levelStr === "automation") {
                              localStorage.setItem("cradle-auto-video-compare", "true");
                              console.log("[VideoComparison] 🤖 Arming Extension for Auto Hand-off...");
                          }

                          const formData = new FormData();
                          formData.append("sensitivity_level", levelStr === "vo_transcript" ? "automation" : levelStr);
                          formData.append("comparison_type", levelStr === "automation" ? "automation" : levelStr === "vo_transcript" ? "vo_transcript" : "full");

                          const response = await fetch(
                            `/api/v1/compare/${job.id}/reanalyze`,
                            { method: "POST", body: formData }
                          );

                          if (response.ok) {
                            const data = await response.json();
                            if (data.new_job_id) {
                                window.location.href = `/compare/${data.new_job_id}`;
                            } else {
                                window.location.reload();
                            }
                          } else {
                            const errText = await response.text();
                            alert("Failed: " + errText);
                            localStorage.removeItem("cradle-auto-video-compare");
                          }
                        } catch (err) {
                          console.error(err);
                          alert("Error starting re-analysis");
                          localStorage.removeItem("cradle-auto-video-compare");
                        } finally {
                          setReanalyzing(false);
                        }
                      }}
                      className={`px-3 py-1.5 text-xs rounded-xl transition-all font-black ${
                        levelStr === "high" ? "bg-rose-100 dark:bg-rose-950/40 text-rose-700 dark:text-rose-300 hover:bg-rose-200" :
                        levelStr === "vo_transcript" ? "bg-purple-600 text-white hover:bg-purple-700 shadow-md" :
                        "bg-gradient-to-r from-[#350F9C] to-[#4960E6] text-white hover:opacity-90 shadow-md"
                      } ${isCurrent && levelStr !== "automation" && levelStr !== "vo_transcript" ? "ring-2 ring-offset-1 ring-indigo-500" : ""} ${
                        reanalyzing || (isCurrent && levelStr !== "automation" && levelStr !== "vo_transcript") ? "opacity-50 cursor-not-allowed" : ""
                      }`}
                    >
                      {levelStr === "automation" ? "🤖 Run Auto-Compare" : levelStr === "vo_transcript" ? "🎙️ Run VO Transcript" : levelStr.charAt(0).toUpperCase() + levelStr.slice(1)}
                      {isCurrent && " ✓"}
                    </button>
                  );
                })}
              </div>
              )}
            </div>

            {results ? (
              <>
                {/* Similarity Scores - Minimalist & Unified (Pair Mode Only) */}
                {!isSingleVideoJob && (
                <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-8">
                  {/* Overall Similarity */}
                  <div className="text-center p-5 bg-slate-50 dark:bg-[#12131c] border border-slate-200 dark:border-white/10 print:border-slate-300 rounded-2xl break-inside-avoid page-break-inside-avoid">
                    <div className="text-3xl font-black text-slate-900 dark:text-white mb-1">
                      {Math.round((overallScore || 0) * 100)}%
                    </div>
                    <h3 className="text-xs font-black text-slate-700 dark:text-slate-300 uppercase tracking-wider">
                      {t.overallSimilarity}
                    </h3>
                    <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400 mt-0.5">{t.combinedAnalysis}</p>
                  </div>

                  {/* Video Similarity */}
                  <div className="text-center p-5 bg-slate-50 dark:bg-[#12131c] border border-slate-200 dark:border-white/10 print:border-slate-300 rounded-2xl break-inside-avoid page-break-inside-avoid">
                    <div className="text-3xl font-black text-slate-900 dark:text-white mb-1">
                      {Math.round((videoSimilarity || 0) * 100)}%
                    </div>
                    <h3 className="text-xs font-black text-slate-700 dark:text-slate-300 uppercase tracking-wider">
                      {t.videoSimilarity}
                    </h3>
                    <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400 mt-0.5">
                      {videoDifferences} / {totalFrames} {t.framesDiffer}
                    </p>
                  </div>

                  {/* Audio Similarity */}
                  <div className="text-center p-5 bg-slate-50 dark:bg-[#12131c] border border-slate-200 dark:border-white/10 print:border-slate-300 rounded-2xl break-inside-avoid page-break-inside-avoid">
                    <div className="text-3xl font-black text-slate-900 dark:text-white mb-1">
                      {results.audio_result?.audio_analysis_data?.audio_comparison_skipped ? "N/A" : (audioSimilarity != null ? `${Math.round(audioSimilarity * 100)}%` : "N/A")}
                    </div>
                    <h3 className="text-xs font-black text-slate-700 dark:text-slate-300 uppercase tracking-wider">
                      {t.audioSimilarity}
                    </h3>
                    <p className="text-[11px] font-medium text-slate-500 dark:text-slate-400 mt-0.5">
                      {results.audio_result?.audio_analysis_data?.audio_comparison_skipped
                        ? (results.audio_result?.audio_analysis_data?.audio_mismatch ? t.audioMismatchError : t.silentFileNoAudio)
                        : (audioSimilarity != null ? t.spectralAnalysis : t.noAudioTrack)}
                    </p>
                  </div>
                </div>
                )}

                {/* ======================== SPEC QA REPORT CARD ======================== */}
                {(results.spec_qa_report || job.spec_qa_report || job.status === "completed") && (
                  <div className="mb-8">
                    <SpecReportCard
                      report={results.spec_qa_report ?? job.spec_qa_report ?? null}
                      skipReason={results.spec_qa_skip_reason ?? job.spec_qa_skip_reason ?? null}
                      lang={lang}
                    />
                  </div>
                )}

                {/* Audio Results Section */}
                {results.overall_result?.report_data?.audio?.loudness && (() => {
                  const audio = results.overall_result.report_data.audio;
                  const loudness = audio.loudness;
                  const similarity = audio.similarity;

                  if (isSingleVideoJob) {
                    const emiLufs =
                      typeof loudness?.emission?.integrated_lufs === "number"
                        ? loudness.emission.integrated_lufs
                        : typeof audio.emission_lufs === "number"
                        ? audio.emission_lufs
                        : null;
                    const emiPeak =
                      typeof loudness?.emission?.true_peak_db === "number"
                        ? loudness.emission.true_peak_db
                        : typeof audio.emission_true_peak === "number"
                        ? audio.emission_true_peak
                        : null;
                    const isSilent = audio.has_audio === false || audio.no_audio_tracks === true;

                    return (
                      <div
                        id="audio-results-section"
                        data-testid="single-audio-results-section"
                        className="mb-8 border border-slate-200 dark:border-white/10 print:border-slate-300 rounded-2xl overflow-hidden"
                      >
                        <div className="flex items-center justify-between p-4 bg-slate-100 dark:bg-[#12131c] border-b border-slate-200 dark:border-white/10 print:border-slate-300">
                          <h3 className="text-xs font-black text-slate-900 dark:text-white flex items-center uppercase tracking-wider">
                            🔊 {t.singleAudioLoudnessTitle}
                            {isSilent && (
                              <span className="ml-2 px-2.5 py-0.5 bg-slate-200 dark:bg-slate-800 text-slate-700 dark:text-slate-300 text-[11px] rounded-md font-bold border border-slate-300 dark:border-white/10">
                                {t.silentFileNoAudio}
                              </span>
                            )}
                          </h3>
                        </div>

                        {/* Single Emission Loudness Card */}
                        <div className="border-b border-slate-200 dark:border-white/10 print:border-slate-300 break-inside-avoid page-break-inside-avoid">
                          <div className="bg-slate-200 dark:bg-slate-800 text-slate-900 dark:text-white px-4 py-2 font-black text-xs text-center uppercase tracking-wider">
                            {t.emissionLufs}
                          </div>
                          <div className="p-5 bg-slate-50 dark:bg-slate-900/60 max-w-md mx-auto">
                            {emiLufs !== null ? (
                              <>
                                <div className="text-center mb-3">
                                  <span
                                    data-testid="single-emission-lufs-value"
                                    className="text-3xl font-black text-slate-900 dark:text-white"
                                  >
                                    {emiLufs}
                                  </span>
                                  <span className="text-xs font-bold text-slate-500 dark:text-slate-400 ml-1">
                                    LUFS
                                  </span>
                                </div>
                                <div className="text-xs font-bold text-slate-600 dark:text-slate-300">
                                  <div className="flex justify-between">
                                    <span>{t.truePeakLabel}</span>
                                    <span data-testid="single-emission-peak-value" className="font-mono">
                                      {emiPeak !== null ? `${emiPeak} dBTP` : "N/A"}
                                    </span>
                                  </div>
                                </div>
                              </>
                            ) : (
                              <p className="text-slate-400 text-xs italic text-center">
                                {isSilent ? t.noAudioTrack : t.noData}
                              </p>
                            )}
                          </div>
                        </div>

                        {/* Single Emission Waveform */}
                        <div className="mt-5 mb-6 px-4 break-inside-avoid page-break-inside-avoid">
                          <h4 className="text-xs font-black text-slate-700 dark:text-slate-200 uppercase tracking-wider mb-3 flex items-center">
                            <span className="bg-slate-100 dark:bg-slate-800 p-1.5 rounded-lg mr-2">🌊</span>
                            {t.singleAudioWaveformTitle}
                          </h4>
                          <div className="bg-slate-50 dark:bg-slate-900/60 rounded-2xl border border-slate-200 dark:border-white/10 print:border-slate-300 p-4">
                            <div className="relative">
                              <div className="flex justify-between items-center mb-1">
                                <span className="text-[11px] font-black text-rose-600 dark:text-rose-400 uppercase tracking-wider">
                                  {t.emissionAudio}
                                </span>
                                {emissionWaveformError && (
                                  <span
                                    className={`text-[10px] font-bold px-2 rounded border ${
                                      emissionWaveformError === "No audio track"
                                        ? "text-slate-500 bg-slate-100 dark:bg-slate-800 border-slate-200 dark:border-white/10"
                                        : "text-rose-500 bg-white dark:bg-slate-900 border-rose-200"
                                    }`}
                                  >
                                    {emissionWaveformError === "No audio track"
                                      ? t.noAudioTrack
                                      : `${t.errorPrefix}: ${emissionWaveformError}`}
                                  </span>
                                )}
                              </div>
                              <div className="h-[60px] w-full bg-white dark:bg-[#12131c] rounded-xl border border-rose-100 dark:border-rose-900/40 relative overflow-hidden">
                                <div
                                  ref={emissionWaveformRef}
                                  className="absolute inset-0 h-full w-full"
                                />
                                <div className="absolute top-1/2 left-0 right-0 h-px bg-rose-100 dark:bg-rose-900/40 z-0"></div>
                              </div>
                            </div>
                          </div>
                        </div>
                      </div>
                    );
                  }

                  return (
                    <div id="audio-results-section" className="mb-8 border border-slate-200 dark:border-white/10 print:border-slate-300 rounded-2xl overflow-hidden">
                      {/* Header */}
                      <div className="flex items-center justify-between p-4 bg-slate-100 dark:bg-[#12131c] border-b border-slate-200 dark:border-white/10 print:border-slate-300">
                        <h3 className="text-xs font-black text-slate-900 dark:text-white flex items-center uppercase tracking-wider">
                          🔊 {t.audioComparisonTitle}
                          {detectedLanguage && (
                              <span className="ml-2 px-2 py-0.5 bg-slate-200 dark:bg-slate-800 text-slate-700 dark:text-slate-300 text-[10px] rounded border border-slate-300 dark:border-white/10 font-mono" title={t.detectedLanguageTitle}>
                                  {detectedLanguage}
                              </span>
                          )}
                          {audio.has_loudness_differences ? (
                            <span className="ml-2 px-2.5 py-0.5 bg-rose-100 dark:bg-rose-950/60 text-rose-700 dark:text-rose-300 text-[11px] rounded-md font-bold border border-rose-200 dark:border-rose-900/40">
                              {t.loudnessDifferencesBadge}
                            </span>
                          ) : (
                            <span className="ml-2 px-2.5 py-0.5 bg-emerald-100 dark:bg-emerald-950/60 text-emerald-700 dark:text-emerald-300 text-[11px] rounded-md font-bold border border-emerald-200 dark:border-emerald-900/40">
                              {t.loudnessMatchBadge}
                            </span>
                          )}
                        </h3>
                        {similarity && (
                          <span className="text-lg font-black text-indigo-600 dark:text-cyan-400">
                            {Math.round((similarity.overall_audio_similarity || 0) * 100)}% {t.matchSuffix}
                          </span>
                        )}
                      </div>

                      {/* Two Panel View - LUFS */}
                      <div className="grid grid-cols-2 gap-0 border-b border-slate-200 dark:border-white/10 print:border-slate-300 break-inside-avoid page-break-inside-avoid">
                        {/* Acceptance LUFS */}
                        <div className="border-r border-slate-200 dark:border-white/10 print:border-slate-300">
                          <div className="bg-slate-200 dark:bg-slate-800 text-slate-900 dark:text-white px-4 py-2 font-black text-xs text-center uppercase tracking-wider">
                            {t.acceptanceLufs}
                          </div>
                          <div className="p-4 bg-slate-50 dark:bg-slate-900/60">
                            {loudness?.acceptance ? (
                              <>
                                <div className="text-center mb-3">
                                  <span className="text-3xl font-black text-slate-900 dark:text-white">
                                    {typeof loudness.acceptance.integrated_lufs === 'number' ? loudness.acceptance.integrated_lufs : 'N/A'}
                                  </span>
                                  <span className="text-xs font-bold text-slate-500 dark:text-slate-400 ml-1">LUFS</span>
                                </div>
                                <div className="text-xs font-bold text-slate-600 dark:text-slate-300 space-y-1">
                                  <div className="flex justify-between">
                                    <span>{t.truePeakLabel}</span>
                                    <span className="font-mono">{loudness.acceptance.true_peak_db} dB</span>
                                  </div>
                                </div>
                              </>
                            ) : (
                              <p className="text-slate-400 text-xs italic">{t.noData}</p>
                            )}
                          </div>
                        </div>

                        {/* Emission LUFS */}
                        <div>
                          <div className="bg-slate-200 dark:bg-slate-800 text-slate-900 dark:text-white px-4 py-2 font-black text-xs text-center uppercase tracking-wider">
                            {t.emissionLufs}
                          </div>
                          <div className="p-4 bg-slate-50 dark:bg-slate-900/60">
                            {loudness?.emission ? (
                              <>
                                <div className="text-center mb-3">
                                  <span className="text-3xl font-black text-slate-900 dark:text-white">
                                    {typeof loudness.emission.integrated_lufs === 'number' ? loudness.emission.integrated_lufs : 'N/A'}
                                  </span>
                                  <span className="text-xs font-bold text-slate-500 dark:text-slate-400 ml-1">LUFS</span>
                                </div>
                                <div className="text-xs font-bold text-slate-600 dark:text-slate-300 space-y-1">
                                  <div className="flex justify-between">
                                    <span>{t.truePeakLabel}</span>
                                    <span className="font-mono">{loudness.emission.true_peak_db} dB</span>
                                  </div>
                                </div>
                              </>
                            ) : (
                              <p className="text-slate-400 text-xs italic">{t.noData}</p>
                            )}
                          </div>
                        </div>
                      </div>

                      {/* Comparison Summary */}
                      {loudness?.comparison && (
                        <div className="p-4 bg-slate-100 dark:bg-slate-800/60 break-inside-avoid page-break-inside-avoid">
                          <div className="grid grid-cols-2 gap-4 text-center">
                            <div className={`p-3 rounded-xl border ${loudness.comparison.is_lufs_match ? 'bg-emerald-100/60 dark:bg-emerald-950/40 border-emerald-300 dark:border-emerald-900/40 text-emerald-800 dark:text-emerald-300' : 'bg-rose-100/60 dark:bg-rose-950/40 border-rose-300 dark:border-rose-900/40 text-rose-800 dark:text-rose-300'}`}>
                              <div className="text-xs font-bold opacity-80">{t.lufsDifference}</div>
                              <div className="text-sm font-mono font-black mt-1">
                                {typeof loudness.comparison.lufs_difference === 'number' ? `${loudness.comparison.lufs_difference > 0 ? '+' : ''}${loudness.comparison.lufs_difference.toFixed(1)} LU` : 'N/A'}
                                <span className="ml-2 text-[10px] font-bold opacity-80">
                                  ({loudness.comparison.is_lufs_match ? t.withinTolerance1Lu : t.outOfTolerance})
                                </span>
                              </div>
                            </div>
                            <div className={`p-3 rounded-xl border ${loudness.comparison.is_peak_match ? 'bg-emerald-100/60 dark:bg-emerald-950/40 border-emerald-300 dark:border-emerald-900/40 text-emerald-800 dark:text-emerald-300' : 'bg-rose-100/60 dark:bg-rose-950/40 border-rose-300 dark:border-rose-900/40 text-rose-800 dark:text-rose-300'}`}>
                              <div className="text-xs font-bold opacity-80">{t.peakDifference}</div>
                              <div className="text-sm font-mono font-black mt-1">
                                {typeof loudness.comparison.peak_difference_db === 'number' ? `${loudness.comparison.peak_difference_db > 0 ? '+' : ''}${loudness.comparison.peak_difference_db.toFixed(1)} dB` : 'N/A'}
                                <span className="ml-2 text-[10px] font-bold opacity-80">
                                  ({loudness.comparison.is_peak_match ? t.withinTolerance1Db : t.outOfTolerance})
                                </span>
                              </div>
                            </div>
                          </div>
                        </div>
                      )}

                      {/* Audio Waveforms (Stacked) */}
                      <div className="mt-6 mb-8 px-4 break-inside-avoid page-break-inside-avoid">
                        <h4 className="text-xs font-black text-slate-700 dark:text-slate-200 uppercase tracking-wider mb-3 flex items-center">
                          <span className="bg-slate-100 dark:bg-slate-800 p-1.5 rounded-lg mr-2">🌊</span>
                          {t.audioWaveformComparison}
                        </h4>
                        <div className="bg-slate-50 dark:bg-slate-900/60 rounded-2xl border border-slate-200 dark:border-white/10 print:border-slate-300 p-4 space-y-4">

                          {/* Acceptance Waveform */}
                          <div className="relative">
                            <div className="flex justify-between items-center mb-1">
                              <div className="flex items-center space-x-1.5">
                                <span className="text-[11px] font-black text-indigo-600 dark:text-cyan-400 uppercase tracking-wider">{t.acceptanceAudio}</span>
                                {waveformTransforms.acceptance.isAligned && (
                                  <span
                                    className="inline-flex items-center justify-center p-0.5 rounded text-cyan-600 dark:text-cyan-400 bg-cyan-50 dark:bg-cyan-950/50 border border-cyan-200 dark:border-cyan-800/50 cursor-help"
                                    title={t.waveformClockAligned}
                                  >
                                    <ClockIcon className="w-3.5 h-3.5" />
                                  </span>
                                )}
                              </div>
                              {waveformError && (
                                <span className={`text-[10px] font-bold px-2 rounded border ${waveformError === 'No audio track' ? 'text-slate-500 bg-slate-100 dark:bg-slate-800 border-slate-200 dark:border-white/10' : 'text-rose-500 bg-white dark:bg-slate-900 border-rose-200'}`}>
                                  {waveformError === 'No audio track' ? t.noAudioTrack : `${t.errorPrefix}: ${waveformError}`}
                                </span>
                              )}
                            </div>
                            <div className="h-[60px] w-full bg-white dark:bg-[#12131c] rounded-xl border border-indigo-100 dark:border-indigo-900/40 relative overflow-hidden">
                              <div
                                ref={waveformRef}
                                className="absolute inset-y-0 h-full"
                                style={{
                                  left: `${waveformTransforms.acceptance.leftPercent}%`,
                                  width: `${waveformTransforms.acceptance.widthPercent}%`,
                                  paddingLeft: waveformTransforms.acceptance.paddingLeftPercent > 0 ? `${waveformTransforms.acceptance.paddingLeftPercent}%` : undefined
                                }}
                              />
                              {/* Central Line */}
                              <div className="absolute top-1/2 left-0 right-0 h-px bg-indigo-100 dark:bg-indigo-900/40 z-0"></div>
                            </div>
                          </div>

                          {/* Emission Waveform */}
                          <div className="relative">
                            <div className="flex justify-between items-center mb-1">
                              <div className="flex items-center space-x-1.5">
                                <span className="text-[11px] font-black text-rose-600 dark:text-rose-400 uppercase tracking-wider">{t.emissionAudio}</span>
                                {waveformTransforms.emission.isAligned && (
                                  <span
                                    className="inline-flex items-center justify-center p-0.5 rounded text-rose-600 dark:text-rose-400 bg-rose-50 dark:bg-rose-950/50 border border-rose-200 dark:border-rose-800/50 cursor-help"
                                    title={t.waveformClockAligned}
                                  >
                                    <ClockIcon className="w-3.5 h-3.5" />
                                  </span>
                                )}
                              </div>
                              {emissionWaveformError && (
                                <span className={`text-[10px] font-bold px-2 rounded border ${emissionWaveformError === 'No audio track' ? 'text-slate-500 bg-slate-100 dark:bg-slate-800 border-slate-200 dark:border-white/10' : 'text-rose-500 bg-white dark:bg-slate-900 border-rose-200'}`}>
                                  {emissionWaveformError === 'No audio track' ? t.noAudioTrack : `${t.errorPrefix}: ${emissionWaveformError}`}
                                </span>
                              )}
                            </div>
                            <div className="h-[60px] w-full bg-white dark:bg-[#12131c] rounded-xl border border-rose-100 dark:border-rose-900/40 relative overflow-hidden">
                              <div
                                ref={emissionWaveformRef}
                                className="absolute inset-y-0 h-full"
                                style={{
                                  left: `${waveformTransforms.emission.leftPercent}%`,
                                  width: `${waveformTransforms.emission.widthPercent}%`,
                                  paddingLeft: waveformTransforms.emission.paddingLeftPercent > 0 ? `${waveformTransforms.emission.paddingLeftPercent}%` : undefined
                                }}
                              />
                              {/* Central Line */}
                              <div className="absolute top-1/2 left-0 right-0 h-px bg-rose-100 dark:bg-rose-900/40 z-0"></div>
                            </div>
                          </div>

                        </div>
                      </div>

                      {/* Voiceover Comparison (if both have vocals) */}
                      {audio.voiceover && (
                        <div className={`mt-4 mx-4 mb-4 p-4 rounded-2xl border break-inside-avoid page-break-inside-avoid ${audio.voiceover.is_same_voice ? 'bg-emerald-50 dark:bg-emerald-950/40 border-emerald-200 dark:border-emerald-900/40 print:border-emerald-300' : 'bg-amber-50 dark:bg-amber-950/40 border-amber-200 dark:border-amber-900/40 print:border-amber-300'}`}>
                          <h4 className="text-xs font-black text-slate-800 dark:text-slate-200 uppercase tracking-wider mb-3">
                            🎤 {t.voiceoverComparison}
                          </h4>
                          <div className="grid grid-cols-3 gap-4 text-center">
                            <div>
                              <div className="text-[10px] font-bold text-slate-500 dark:text-slate-400 mb-1">{t.voiceSimilarity}</div>
                              <div className={`text-2xl font-black ${audio.voiceover.is_same_voice ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'}`}>
                                {Math.round(audio.voiceover.voice_similarity * 100)}%
                              </div>
                            </div>
                            <div>
                              <div className="text-[10px] font-bold text-slate-500 dark:text-slate-400 mb-1">{t.sameVoiceQuestion}</div>
                              <div className={`text-lg font-black ${audio.voiceover.is_same_voice ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'}`}>
                                {audio.voiceover.is_same_voice ? t.yesBadge : t.noBadge}
                              </div>
                            </div>
                            <div>
                              <div className="text-[10px] font-bold text-slate-500 dark:text-slate-400 mb-1">{t.syncStatus}</div>
                              <div className={`text-lg font-black ${audio.voiceover.timing?.is_synced ? 'text-emerald-600 dark:text-emerald-400' : 'text-amber-600 dark:text-amber-400'}`}>
                                {audio.voiceover.timing?.is_synced ? t.syncedBadge : `${audio.voiceover.timing?.average_offset_seconds?.toFixed(2)}${t.offsetSuffix}`}
                              </div>
                            </div>
                          </div>
                        </div>
                      )}

                      {/* Transcript Comparison (HIGH sensitivity only) */}
                      {audio.speech_to_text && (
                        <div className="mt-4 mx-4 mb-4 p-4 bg-slate-50 dark:bg-slate-900/60 rounded-2xl border border-slate-200 dark:border-white/10 print:border-slate-300">
                          <h4 className="flex items-center text-xs font-black text-slate-800 dark:text-slate-200 uppercase tracking-wider mb-3">
                            📝 {t.transcriptComparisonTitle}
                            {audio.speech_to_text.detected_language && (
                                <span className="ml-2 px-2 py-0.5 text-[10px] rounded-full bg-indigo-100 dark:bg-indigo-950/60 text-indigo-800 dark:text-indigo-300 uppercase border border-indigo-200 dark:border-indigo-900/40 font-mono" title={t.detectedLanguageTitle}>
                                    {audio.speech_to_text.detected_language}
                                </span>
                            )}
                            <span className={`ml-2 px-2 py-0.5 text-[10px] rounded-full font-black ${audio.speech_to_text.is_text_match ? 'bg-emerald-100 dark:bg-emerald-950/60 text-emerald-800 dark:text-emerald-300' : 'bg-amber-100 dark:bg-amber-950/60 text-amber-800 dark:text-amber-300'}`}>
                              {Math.round(audio.speech_to_text.text_similarity * 100)}% {t.matchSuffix}
                            </span>
                          </h4>

                          <div className="space-y-4">
                            {/* Dialog Timeline (Whisper) - Side by Side */}
                            {activeTimeline !== undefined ? (
                              activeTimeline.length > 0 ? (
                                <div className="mt-4">
                                  <div className="flex items-center justify-between mb-2">
                                    <h4 className="text-xs font-black text-slate-800 dark:text-slate-200 uppercase tracking-wider">{t.detectedDialogTimeline}</h4>
                                    <button
                                      onClick={exportTimelineToXLSX}
                                      className="flex items-center gap-1 px-2.5 py-1 text-[10px] font-bold text-emerald-700 dark:text-emerald-400 bg-emerald-50 dark:bg-emerald-950/30 border border-emerald-200 dark:border-emerald-800/50 rounded shadow-sm hover:bg-emerald-100 dark:hover:bg-emerald-900/40 transition-colors print:hidden"
                                      title={t.exportToXlsxTitle}
                                    >
                                      <svg xmlns="http://www.w3.org/2000/svg" className="w-3.5 h-3.5" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                        <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                                        <polyline points="14 2 14 8 20 8"></polyline>
                                        <path d="M8 13h2"></path>
                                        <path d="M8 17h2"></path>
                                        <path d="M14 13h2"></path>
                                        <path d="M14 17h2"></path>
                                      </svg>
                                      Excel
                                    </button>
                                  </div>
                                  <div
                                    data-testid="transcript-timeline-scroll"
                                    className="max-h-96 overflow-y-auto print:max-h-none print:overflow-visible border border-slate-200 dark:border-white/10 print:border-slate-300 rounded-xl"
                                  >
                                    <table className="min-w-full divide-y divide-slate-100 dark:divide-white/5 text-xs table-fixed">
                                      <thead className="bg-slate-100 dark:bg-slate-800/80 sticky print:static top-0 z-10 shadow-sm">
                                        <tr>
                                          <th scope="col" className="px-3 py-2 text-left font-black text-slate-500 dark:text-slate-400 uppercase tracking-wider w-24 text-[10px]">{t.tableTime}</th>
                                          <th scope="col" className="px-3 py-2 text-left font-black text-indigo-600 dark:text-cyan-400 uppercase tracking-wider w-1/2 text-[10px]">
                                            {t.viewModeAcceptance}
                                          </th>
                                          <th scope="col" className="px-3 py-2 text-left font-black text-indigo-600 dark:text-indigo-400 uppercase tracking-wider w-1/2 text-[10px]">
                                            {t.viewModeEmission}
                                          </th>
                                        </tr>
                                      </thead>
                                      <tbody className="bg-white dark:bg-[#161824] divide-y divide-slate-100 dark:divide-white/5">
                                        {(activeTimeline || []).map((item: any, idx: number) => {
                                          let isMismatch = false;
                                          if (hasBackendAlignment) {
                                            isMismatch = Boolean(item.has_mismatch);
                                          } else {
                                            const normA = (item.acceptance || "").toLowerCase().replace(/[.,?!:;\-"']/g, "").replace(/\s+/g, " ").trim();
                                            const normB = (item.emission || "").toLowerCase().replace(/[.,?!:;\-"']/g, "").replace(/\s+/g, " ").trim();
                                            isMismatch = Boolean(item.acceptance && item.emission && normA !== normB);
                                          }

                                          return (
                                            <tr
                                              key={idx}
                                              className={`hover:bg-slate-50 dark:hover:bg-slate-800/40 cursor-pointer transition-colors break-inside-avoid page-break-inside-avoid ${isMismatch ? 'bg-amber-50/60 dark:bg-amber-950/20' : ''}`}
                                              onClick={() => jumpToDifference(item.timestamp)}
                                            >
                                              <td className="px-3 py-2 whitespace-nowrap font-mono text-xs font-bold text-slate-500 dark:text-slate-400 align-top">
                                                {formatTime(item.timestamp)}
                                              </td>
                                              <td className="px-3 py-2 text-slate-900 dark:text-slate-200 break-words align-top border-r border-slate-100 dark:border-white/5">
                                                {item.acceptance ? (
                                                  <div className="bg-indigo-50/60 dark:bg-indigo-950/40 p-1.5 rounded-lg text-xs font-medium">
                                                    {item.acceptance}
                                                  </div>
                                                ) : (
                                                  <span className="text-slate-400 italic text-xs">-</span>
                                                )}
                                              </td>
                                              <td className="px-3 py-2 text-slate-900 dark:text-slate-200 break-words align-top">
                                                {item.emission ? (
                                                  <div className={`p-1.5 rounded-lg text-xs font-medium ${isMismatch ? 'bg-rose-100/80 dark:bg-rose-950/60 text-rose-900 dark:text-rose-200 border border-rose-300 dark:border-rose-900/50' : 'bg-indigo-50/60 dark:bg-indigo-950/40'}`}>
                                                    {item.emission}
                                                  </div>
                                                ) : (
                                                  <span className="text-slate-400 italic text-xs">-</span>
                                                )}
                                              </td>
                                            </tr>
                                          );
                                        })}
                                      </tbody>
                                    </table>
                                  </div>
                                  {!hasBackendAlignment && (
                                    <div className="mt-2 text-center text-[10px] text-slate-500 dark:text-slate-400 italic print:hidden">
                                      {t.legacyAlignmentWarning}
                                    </div>
                                  )}
                                </div>
                              ) : (
                                <div className="text-center p-4 bg-slate-50 dark:bg-slate-900/40 rounded-xl text-slate-400 text-xs font-bold italic">
                                  {t.noDialogTimeline}
                                </div>
                              )
                            ) : null}
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })()}

                {/* ======================== INSPECT DIFFERENCES REPORT SECTION ======================== */}
                {!isSingleVideoJob && videoDifferencesFound && (
                  <div
                    data-testid="inspect-differences-print-section"
                    className="hidden print:block mt-8 pt-6 border-t border-slate-200 dark:border-white/10 print:border-slate-300 break-inside-avoid page-break-inside-avoid"
                  >
                    <div className="flex items-center justify-between mb-4">
                      <div className="flex items-center space-x-2">
                        <EyeIcon className="w-5 h-5 text-red-500" />
                        <h3 className="text-lg font-black text-slate-900 dark:text-white">
                          {t.frameAnalysis}
                        </h3>
                        <span className="px-2.5 py-0.5 rounded-full text-xs font-bold bg-rose-100 dark:bg-rose-950/60 text-rose-700 dark:text-rose-300 border border-rose-200 dark:border-rose-800/40 print:border-rose-300">
                          {videoDiffs.length > 0 ? `${videoDiffs.length} ${t.diffsUnit}` : `${videoDifferences} ${t.framesUnit}`}
                        </span>
                      </div>

                      <button
                        onClick={() => setShowInspector(true)}
                        className="px-3.5 py-1.5 bg-gradient-to-r from-[#350F9C] to-[#4960E6] text-white rounded-xl text-xs font-bold hover:opacity-90 transition-all shadow-sm print:hidden flex items-center space-x-1.5"
                      >
                        <span>{t.openInspector}</span>
                        <ChevronRightIcon className="w-4 h-4" />
                      </button>
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-4">
                      {(() => {
                        const sortedDiffs = [...videoDiffs].sort((a, b) => a.timestamp_seconds - b.timestamp_seconds);
                        const diffFrames = results?.overall_result?.report_data?.video?.diff_frames || {};

                        return sortedDiffs.map((diff, index) => {
                          const time = diff.timestamp_seconds;
                          const timeKeyInt = Math.floor(time).toString();
                          const timeKeyFloat = time.toFixed(1);
                          let diffImg = diffFrames[timeKeyInt] || diffFrames[timeKeyFloat];

                          if (!diffImg && Object.keys(diffFrames).length > 0) {
                            const keys = Object.keys(diffFrames);
                            const closestKey = keys.reduce((prev, curr) =>
                              Math.abs(Number(curr) - time) < Math.abs(Number(prev) - time) ? curr : prev
                            );
                            if (Math.abs(Number(closestKey) - time) < 1.0) {
                              diffImg = diffFrames[closestKey];
                            }
                          }

                          const rawDiffType = (diff.difference_type || "").trim();
                          const diffTypeLabel =
                            !rawDiffType ||
                            rawDiffType.toLowerCase() === "video_frame" ||
                            rawDiffType === "Visual Difference"
                              ? t.visualDifference
                              : rawDiffType;

                          return (
                            <div
                              key={`diff-report-card-${index}`}
                              className="bg-slate-50 dark:bg-[#12131c] rounded-xl p-3 border border-slate-200 dark:border-white/10 print:border-slate-300 flex flex-col justify-between break-inside-avoid page-break-inside-avoid shadow-sm print:shadow-none"
                            >
                              <div>
                                <div className="flex items-center justify-between mb-2">
                                  <span className="px-2 py-0.5 bg-red-100 dark:bg-rose-950/60 text-red-700 dark:text-rose-300 font-mono font-bold text-xs rounded-md border border-red-200 dark:border-rose-800/30 print:border-red-300">
                                    ⏱ {formatTime(time)}
                                  </span>
                                  <span className="text-[10px] font-extrabold text-slate-500 dark:text-slate-400 uppercase tracking-wide">
                                    {diffTypeLabel}
                                  </span>
                                </div>

                                {diffImg ? (
                                  <div className="aspect-video bg-black rounded-lg overflow-hidden border border-slate-200 dark:border-white/10 print:border-slate-300 mb-2.5 relative">
                                    <img
                                      src={diffImg}
                                      alt={`${t.visualDifference} ${formatTime(time)}`}
                                      className="w-full h-full object-contain"
                                    />
                                    <div className="absolute bottom-1 right-1 bg-black/75 backdrop-blur-xs px-1.5 py-0.5 rounded text-[9px] font-bold text-white uppercase border border-white/10">
                                      {t.heatmapBadge}
                                    </div>
                                  </div>
                                ) : (
                                  <div className="aspect-video bg-slate-200/60 dark:bg-slate-800/60 rounded-lg flex items-center justify-center mb-2.5 text-slate-400 text-xs font-semibold italic border border-slate-300 dark:border-white/5 print:border-slate-300">
                                    {t.frameDiffDetected}
                                  </div>
                                )}
                              </div>

                              <div className="flex items-center justify-between text-[11px] font-bold text-slate-600 dark:text-slate-300 pt-1 border-t border-slate-200/60 dark:border-white/5 print:border-slate-200">
                                <span>{t.confidenceLabel} <strong className="text-slate-900 dark:text-white">{diff.confidence ? (diff.confidence > 1 ? `${diff.confidence}%` : `${(diff.confidence * 100).toFixed(1)}%`) : 'N/A'}</strong></span>
                                <button
                                  onClick={() => {
                                    jumpToDifference(time);
                                    setInspectorInitialTimestamp(time);
                                    setShowInspector(true);
                                  }}
                                  className="text-xs font-bold text-indigo-600 dark:text-cyan-400 hover:underline print:hidden flex items-center space-x-0.5"
                                >
                                  <span>{t.inspect}</span>
                                  <span>→</span>
                                </button>
                              </div>
                            </div>
                          );
                        });
                      })()}
                    </div>
                  </div>
                )}

                {/* ======================== LOUPE SNAPSHOTS REPORT SECTION ======================== */}
                {loupePrintSection}
              </>
            ) : !loading ? (
              <>
                <div className="text-center py-8 text-gray-500">
                  {job.status === "completed"
                    ? t.noDetailedResults
                    : `${t.jobStatusLabel} ${job.status}.`
                  }
                </div>
                {(job.spec_qa_report || job.status === "completed") && (
                  <div className="mb-4">
                    <SpecReportCard
                      report={job.spec_qa_report || null}
                      skipReason={job.spec_qa_skip_reason || null}
                      lang={lang}
                    />
                  </div>
                )}
                {loupePrintSection}
              </>
            ) : (
              loupePrintSection
            )}
          </div>
        )}

        {/* Fallback Spec QA Card & Loupe Print Section when showResults is collapsed */}
        {!showResults && (results?.spec_qa_report || job.spec_qa_report || job.status === "completed") && (
          <SpecReportCard
            report={results?.spec_qa_report ?? job.spec_qa_report ?? null}
            skipReason={results?.spec_qa_skip_reason ?? job.spec_qa_skip_reason ?? null}
            lang={lang}
          />
        )}
        {!showResults && loupePrintSection}
      </div>

      {/* ======================== QA VERDICT PANEL ======================== */}
      {job.status === "completed" && (
        <QAVerdictPanel
          jobId={job.id}
          clientName={(job as any).client_name || ""}
          lang={lang}
          specQaReport={results?.spec_qa_report ?? job.spec_qa_report ?? null}
          onSaveSuccess={onBackToDashboard}
        />
      )}
    </div>
  );
};

export default VideoComparison;
