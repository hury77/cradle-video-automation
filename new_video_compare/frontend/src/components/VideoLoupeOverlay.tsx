import React, {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
} from "react";
import { Language, translations } from "../utils/translations";

export type LoupeZoomLevel = 2 | 3 | 4 | 6;
export const LOUPE_ZOOM_LEVELS: readonly LoupeZoomLevel[] = [2, 3, 4, 6];

export type LoupeSide = "ACC" | "ACCEPT" | "EMIS";
export type LoupeSnapshotSide = "ACCEPT" | "EMIS";

export interface NormalizedPoint {
  nx: number;
  ny: number;
}

export interface RenderedVideoMetrics {
  cw: number;
  ch: number;
  vw: number;
  vh: number;
  scale: number;
  renderedW: number;
  renderedH: number;
  offsetX: number;
  offsetY: number;
}

export interface SourceCropRect {
  srcX: number;
  srcY: number;
  srcW: number;
  srcH: number;
  centerX: number;
  centerY: number;
}

export interface LoupeSnapshotCapture {
  id: string;
  side: LoupeSnapshotSide;
  timestamp: number;
  frameNumber: number;
  zoom: LoupeZoomLevel;
  filename: string;
  dataUrl: string;
  blob: Blob;
}

export interface VideoLoupeOverlayHandle {
  captureZoomedScreenshot: () => Promise<string | null>;
  copyZoomedToClipboard: () => Promise<{ ok: boolean; error?: string }>;
  captureZoomedDataUrl: () => Promise<LoupeSnapshotCapture | null>;
  captureZoomedBlob: () => Promise<LoupeSnapshotCapture | null>;
}

export type VideoLoupeHandle = VideoLoupeOverlayHandle;

export interface VideoLoupeOverlayProps {
  videoRef: React.RefObject<HTMLVideoElement | null>;
  containerRef: React.RefObject<HTMLDivElement | null>;
  zoom?: LoupeZoomLevel;
  onZoomChange?: (zoom: LoupeZoomLevel) => void;
  position?: NormalizedPoint;
  onPositionChange?: (pos: NormalizedPoint) => void;
  isPinned?: boolean;
  onPinnedChange?: (pinned: boolean) => void;
  baseId?: string | number;
  side?: LoupeSide;
  timestampSeconds?: number;
  fps?: number;
  frameNumber?: number;
  lensSize?: number;
  exportSize?: number;
  lang?: Language;
  onExportError?: (message: string) => void;
}

export function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0.5;
  return Math.min(1, Math.max(0, value));
}

/**
 * Computes the actual rendered rectangle of an `object-contain` video inside its container.
 * Works accurately for both landscape (16:9) and portrait (9:16) videos.
 */
export function computeObjectContainMetrics(
  cw: number,
  ch: number,
  vw: number,
  vh: number
): RenderedVideoMetrics | null {
  if (cw <= 0 || ch <= 0 || vw <= 0 || vh <= 0) {
    return null;
  }
  const scale = Math.min(cw / vw, ch / vh);
  const renderedW = vw * scale;
  const renderedH = vh * scale;
  const offsetX = (cw - renderedW) / 2;
  const offsetY = (ch - renderedH) / 2;
  return {
    cw,
    ch,
    vw,
    vh,
    scale,
    renderedW,
    renderedH,
    offsetX,
    offsetY,
  };
}

/**
 * Computes the sampled source rectangle in native video pixel coordinates.
 */
export function computeSourceCropRect(
  metrics: RenderedVideoMetrics,
  point: NormalizedPoint,
  lensSize: number,
  zoom: LoupeZoomLevel
): SourceCropRect {
  const { vw, vh, scale } = metrics;
  const nx = clamp01(point.nx);
  const ny = clamp01(point.ny);

  const rawSrcSize = lensSize / Math.max(scale, 0.0001) / zoom;
  const srcW = Math.min(vw, Math.max(1, rawSrcSize));
  const srcH = Math.min(vh, Math.max(1, rawSrcSize));

  const centerX = nx * vw;
  const centerY = ny * vh;

  const srcX = Math.min(Math.max(0, centerX - srcW / 2), Math.max(0, vw - srcW));
  const srcY = Math.min(Math.max(0, centerY - srcH / 2), Math.max(0, vh - srcH));

  return { srcX, srcY, srcW, srcH, centerX, centerY };
}

export function formatLoupeTimestamp(seconds: number): string {
  const safe = Math.max(0, Number.isFinite(seconds) ? seconds : 0);
  const totalMs = Math.round(safe * 1000);
  const mins = Math.floor(totalMs / 60000);
  const secs = Math.floor((totalMs % 60000) / 1000);
  const ms = totalMs % 1000;
  return `${String(mins).padStart(2, "0")}-${String(secs).padStart(2, "0")}-${String(ms).padStart(3, "0")}`;
}

export function buildLoupeFilename(
  baseId: string | number | undefined,
  side: LoupeSide,
  timestampSeconds: number,
  zoom: LoupeZoomLevel
): string {
  const rawBase = String(baseId ?? "video").trim() || "video";
  const sanitizedBase = rawBase.replace(/[^a-zA-Z0-9_-]/g, "_");
  const ts = formatLoupeTimestamp(timestampSeconds);
  return `${sanitizedBase}_${side}_${ts}_zoom${zoom}x.png`;
}

function canvasToPngBlob(canvas: HTMLCanvasElement): Promise<Blob> {
  return new Promise<Blob>((resolve, reject) => {
    try {
      if (typeof canvas.toBlob === "function") {
        canvas.toBlob((blob) => {
          if (blob) {
            resolve(blob);
            return;
          }
          try {
            const dataUrl = canvas.toDataURL("image/png");
            const base64 = dataUrl.split(",")[1] || "";
            const binary = typeof atob === "function" ? atob(base64) : "";
            const bytes = new Uint8Array(binary.length);
            for (let i = 0; i < binary.length; i++) {
              bytes[i] = binary.charCodeAt(i);
            }
            resolve(new Blob([bytes], { type: "image/png" }));
          } catch (err) {
            reject(err);
          }
        }, "image/png");
      } else {
        const dataUrl = canvas.toDataURL("image/png");
        const base64 = dataUrl.split(",")[1] || "";
        const binary = typeof atob === "function" ? atob(base64) : "";
        const bytes = new Uint8Array(binary.length);
        for (let i = 0; i < binary.length; i++) {
          bytes[i] = binary.charCodeAt(i);
        }
        resolve(new Blob([bytes], { type: "image/png" }));
      }
    } catch (err) {
      reject(err);
    }
  });
}

function blobToDataUrl(blob: Blob): Promise<string> {
  return new Promise<string>((resolve, reject) => {
    if (typeof FileReader === "undefined") {
      resolve("data:image/png;base64,");
      return;
    }
    const reader = new FileReader();
    reader.onloadend = () => {
      if (typeof reader.result === "string" && reader.result.startsWith("data:")) {
        resolve(reader.result);
      } else {
        resolve("data:image/png;base64,");
      }
    };
    reader.onerror = () => reject(reader.error || new Error("FileReader failed"));
    reader.readAsDataURL(blob);
  });
}

const VideoLoupeOverlay = forwardRef<VideoLoupeOverlayHandle, VideoLoupeOverlayProps>(
  (
    {
      videoRef,
      containerRef,
      zoom: controlledZoom,
      onZoomChange,
      position: controlledPosition,
      onPositionChange,
      isPinned: controlledPinned,
      onPinnedChange,
      baseId,
      side = "EMIS",
      timestampSeconds,
      fps = 25,
      frameNumber,
      lensSize = 280,
      exportSize = 560,
      lang = "PL",
      onExportError,
    },
    ref
  ) => {
    const t = translations[lang];
    const canvasRef = useRef<HTMLCanvasElement | null>(null);

    const [internalZoom, setInternalZoom] = useState<LoupeZoomLevel>(4);
    const [internalPosition, setInternalPosition] = useState<NormalizedPoint>({
      nx: 0.5,
      ny: 0.5,
    });
    const [internalPinned, setInternalPinned] = useState<boolean>(false);
    const [layoutTick, setLayoutTick] = useState<number>(0);

    const zoom = controlledZoom ?? internalZoom;
    const position = controlledPosition ?? internalPosition;
    const isPinned = controlledPinned ?? internalPinned;

    const setZoom = useCallback(
      (nextZoom: LoupeZoomLevel) => {
        if (controlledZoom === undefined) {
          setInternalZoom(nextZoom);
        }
        onZoomChange?.(nextZoom);
      },
      [controlledZoom, onZoomChange]
    );

    const setPosition = useCallback(
      (nextPos: NormalizedPoint) => {
        const clamped = { nx: clamp01(nextPos.nx), ny: clamp01(nextPos.ny) };
        if (controlledPosition === undefined) {
          setInternalPosition(clamped);
        }
        onPositionChange?.(clamped);
      },
      [controlledPosition, onPositionChange]
    );

    const setPinned = useCallback(
      (nextPinned: boolean) => {
        if (controlledPinned === undefined) {
          setInternalPinned(nextPinned);
        }
        onPinnedChange?.(nextPinned);
      },
      [controlledPinned, onPinnedChange]
    );

    const readMetrics = useCallback((): RenderedVideoMetrics | null => {
      const container = containerRef.current;
      const video = videoRef.current;
      if (!container || !video) return null;

      const rect = container.getBoundingClientRect();
      const cw = container.clientWidth || rect.width || 640;
      const ch = container.clientHeight || rect.height || 360;
      const vw = video.videoWidth || 0;
      const vh = video.videoHeight || 0;

      return computeObjectContainMetrics(cw, ch, vw, vh);
    }, [containerRef, videoRef]);

    // Observe container resize and video frame/metadata updates (plus initial post-mount tick)
    useEffect(() => {
      const bump = () => setLayoutTick((n) => n + 1);
      bump();
      const videoEl = videoRef.current;
      const containerEl = containerRef.current;

      if (videoEl) {
        videoEl.addEventListener("loadedmetadata", bump);
        videoEl.addEventListener("loadeddata", bump);
        videoEl.addEventListener("seeking", bump);
        videoEl.addEventListener("seeked", bump);
        videoEl.addEventListener("timeupdate", bump);
      }

      let observer: ResizeObserver | null = null;
      if (typeof ResizeObserver !== "undefined" && containerEl) {
        observer = new ResizeObserver(bump);
        observer.observe(containerEl);
      }

      return () => {
        if (videoEl) {
          videoEl.removeEventListener("loadedmetadata", bump);
          videoEl.removeEventListener("loadeddata", bump);
          videoEl.removeEventListener("seeking", bump);
          videoEl.removeEventListener("seeked", bump);
          videoEl.removeEventListener("timeupdate", bump);
        }
        if (observer) {
          observer.disconnect();
        }
      };
    }, [videoRef, containerRef, side]);

    const videoCurrentTime = videoRef.current?.currentTime ?? 0;

    // eslint-disable-next-line react-hooks/exhaustive-deps
    const metrics = useMemo(() => readMetrics(), [readMetrics, layoutTick, position, zoom, isPinned]);

    const crop = useMemo(() => {
      if (!metrics) return null;
      return computeSourceCropRect(metrics, position, lensSize, zoom);
    }, [metrics, position, lensSize, zoom]);

    // Draw zoomed crop and crosshair onto the live loupe 2D canvas
    useEffect(() => {
      const canvas = canvasRef.current;
      const video = videoRef.current;
      if (!canvas || !video || !metrics || !crop) return;

      let ctx: CanvasRenderingContext2D | null = null;
      try {
        ctx = canvas.getContext("2d");
      } catch {
        ctx = null;
      }
      if (!ctx) return;

      ctx.clearRect(0, 0, lensSize, lensSize);
      ctx.fillStyle = "#05070d";
      ctx.fillRect(0, 0, lensSize, lensSize);

      try {
        ctx.imageSmoothingEnabled = false;
        ctx.drawImage(
          video,
          crop.srcX,
          crop.srcY,
          crop.srcW,
          crop.srcH,
          0,
          0,
          lensSize,
          lensSize
        );
      } catch {
        // Video frame may not be decoded yet or cross-origin restricted during draw
      }

      // Draw subtle crosshair centered on the inspected source coordinate
      const crossX = ((crop.centerX - crop.srcX) / crop.srcW) * lensSize;
      const crossY = ((crop.centerY - crop.srcY) / crop.srcH) * lensSize;

      ctx.save();
      ctx.strokeStyle = isPinned ? "rgba(251, 191, 36, 0.85)" : "rgba(34, 211, 238, 0.75)";
      ctx.lineWidth = 1;

      ctx.beginPath();
      ctx.moveTo(crossX, 0);
      ctx.lineTo(crossX, lensSize);
      ctx.moveTo(0, crossY);
      ctx.lineTo(lensSize, crossY);
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(crossX, crossY, 4, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();
    }, [videoRef, metrics, crop, lensSize, isPinned, timestampSeconds, videoCurrentTime, layoutTick]);

    const pointFromClientCoords = useCallback(
      (clientX: number, clientY: number): NormalizedPoint | null => {
        const container = containerRef.current;
        const currentMetrics = readMetrics();
        if (!container || !currentMetrics) return null;

        const rect = container.getBoundingClientRect();
        const localX = clientX - rect.left;
        const localY = clientY - rect.top;

        const nx = clamp01(
          (localX - currentMetrics.offsetX) / Math.max(currentMetrics.renderedW, 1)
        );
        const ny = clamp01(
          (localY - currentMetrics.offsetY) / Math.max(currentMetrics.renderedH, 1)
        );
        return { nx, ny };
      },
      [containerRef, readMetrics]
    );

    const handleMouseMove = useCallback(
      (e: React.MouseEvent<HTMLDivElement>) => {
        if (isPinned) return;
        const next = pointFromClientCoords(e.clientX, e.clientY);
        if (next) {
          setPosition(next);
        }
      },
      [isPinned, pointFromClientCoords, setPosition]
    );

    const handleClick = useCallback(
      (e: React.MouseEvent<HTMLDivElement>) => {
        if (e.button !== 0) return;
        if (!isPinned) {
          const next = pointFromClientCoords(e.clientX, e.clientY);
          if (next) {
            setPosition(next);
          }
          setPinned(true);
        } else {
          setPinned(false);
          const next = pointFromClientCoords(e.clientX, e.clientY);
          if (next) {
            setPosition(next);
          }
        }
      },
      [isPinned, pointFromClientCoords, setPinned, setPosition]
    );

    const handleWheel = useCallback(
      (e: React.WheelEvent<HTMLDivElement>) => {
        e.preventDefault();
        const idx = LOUPE_ZOOM_LEVELS.indexOf(zoom);
        if (idx === -1) return;
        if (e.deltaY < 0 && idx < LOUPE_ZOOM_LEVELS.length - 1) {
          setZoom(LOUPE_ZOOM_LEVELS[idx + 1]);
        } else if (e.deltaY > 0 && idx > 0) {
          setZoom(LOUPE_ZOOM_LEVELS[idx - 1]);
        }
      },
      [zoom, setZoom]
    );

    const renderOffscreenExportCanvas = useCallback((): {
      canvas: HTMLCanvasElement;
      filename: string;
      effectiveTimestamp: number;
    } => {
      const video = videoRef.current;
      const currentMetrics = readMetrics();
      if (!video || !currentMetrics) {
        throw new Error(t.loupeFrameNotReady);
      }

      const currentCrop = computeSourceCropRect(currentMetrics, position, lensSize, zoom);
      const targetSize = Math.max(560, exportSize);

      const offscreen = document.createElement("canvas");
      offscreen.width = targetSize;
      offscreen.height = targetSize;

      const ctx = offscreen.getContext("2d");
      if (!ctx) {
        throw new Error(t.loupeFrameNotReady);
      }

      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(
        video,
        currentCrop.srcX,
        currentCrop.srcY,
        currentCrop.srcW,
        currentCrop.srcH,
        0,
        0,
        targetSize,
        targetSize
      );

      const effectiveTimestamp =
        typeof timestampSeconds === "number" && Number.isFinite(timestampSeconds)
          ? timestampSeconds
          : video.currentTime || 0;

      const filename = buildLoupeFilename(baseId, side, effectiveTimestamp, zoom);
      return { canvas: offscreen, filename, effectiveTimestamp };
    }, [
      videoRef,
      readMetrics,
      position,
      lensSize,
      zoom,
      exportSize,
      timestampSeconds,
      baseId,
      side,
      t.loupeFrameNotReady,
    ]);

    const formatError = useCallback(
      (err: unknown, fallback: string): string => {
        if (
          err &&
          typeof err === "object" &&
          (("name" in err && (err as { name?: string }).name === "SecurityError") ||
            ("message" in err &&
              typeof (err as { message?: string }).message === "string" &&
              /security|tainted|cross-origin/i.test((err as { message: string }).message)))
        ) {
          return t.loupeSecurityError;
        }
        if (err instanceof Error && err.message) {
          return err.message;
        }
        return fallback;
      },
      [t.loupeSecurityError]
    );

    const captureZoomedScreenshot = useCallback(async (): Promise<string | null> => {
      try {
        const { canvas, filename } = renderOffscreenExportCanvas();
        const blob = await canvasToPngBlob(canvas);
        const blobUrl = URL.createObjectURL(blob);

        const link = document.createElement("a");
        link.href = blobUrl;
        link.download = filename;
        link.style.display = "none";
        document.body.appendChild(link);
        link.click();
        document.body.removeChild(link);

        setTimeout(() => {
          URL.revokeObjectURL(blobUrl);
        }, 250);

        return filename;
      } catch (err) {
        const message = formatError(err, t.loupeFrameNotReady);
        onExportError?.(message);
        return null;
      }
    }, [renderOffscreenExportCanvas, formatError, t.loupeFrameNotReady, onExportError]);

    const copyZoomedToClipboard = useCallback(async (): Promise<{
      ok: boolean;
      error?: string;
    }> => {
      try {
        if (
          typeof navigator === "undefined" ||
          !navigator.clipboard ||
          typeof navigator.clipboard.write !== "function" ||
          typeof ClipboardItem === "undefined"
        ) {
          onExportError?.(t.loupeClipboardUnsupported);
          return { ok: false, error: t.loupeClipboardUnsupported };
        }

        const { canvas } = renderOffscreenExportCanvas();
        const blob = await canvasToPngBlob(canvas);
        const item = new ClipboardItem({ "image/png": blob });
        await navigator.clipboard.write([item]);
        return { ok: true };
      } catch (err) {
        const message = formatError(err, t.loupeClipboardError);
        onExportError?.(message);
        return { ok: false, error: message };
      }
    }, [
      renderOffscreenExportCanvas,
      formatError,
      t.loupeClipboardUnsupported,
      t.loupeClipboardError,
      onExportError,
    ]);

    const captureSnapshotPayload = useCallback(async (): Promise<LoupeSnapshotCapture | null> => {
      try {
        const { canvas, filename, effectiveTimestamp } = renderOffscreenExportCanvas();
        const blob = await canvasToPngBlob(canvas);
        const dataUrl = await blobToDataUrl(blob);

        const safeFps = typeof fps === "number" && Number.isFinite(fps) && fps > 0 ? fps : 25;
        const resolvedFrameNumber =
          typeof frameNumber === "number" && Number.isFinite(frameNumber)
            ? Math.max(0, Math.round(frameNumber))
            : Math.max(0, Math.round(effectiveTimestamp * safeFps));
        const normalizedSide: LoupeSnapshotSide = side === "EMIS" ? "EMIS" : "ACCEPT";

        return {
          id: `${normalizedSide}-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
          side: normalizedSide,
          timestamp: effectiveTimestamp,
          frameNumber: resolvedFrameNumber,
          zoom,
          filename,
          dataUrl,
          blob,
        };
      } catch (err) {
        const message = formatError(err, t.loupeFrameNotReady);
        onExportError?.(message);
        return null;
      }
    }, [
      renderOffscreenExportCanvas,
      fps,
      frameNumber,
      side,
      zoom,
      formatError,
      t.loupeFrameNotReady,
      onExportError,
    ]);

    useImperativeHandle(
      ref,
      () => ({
        captureZoomedScreenshot,
        copyZoomedToClipboard,
        captureZoomedDataUrl: captureSnapshotPayload,
        captureZoomedBlob: captureSnapshotPayload,
      }),
      [captureZoomedScreenshot, copyZoomedToClipboard, captureSnapshotPayload]
    );

    // Compute screen position for target reticle and non-occluding floating lens
    const screenTarget = useMemo(() => {
      if (!metrics) {
        return { targetX: 160, targetY: 90, lensLeft: 12, lensTop: 12 };
      }
      const targetX = metrics.offsetX + clamp01(position.nx) * metrics.renderedW;
      const targetY = metrics.offsetY + clamp01(position.ny) * metrics.renderedH;

      const margin = 12;
      const cursorGap = 20;
      let lensLeft = targetX + cursorGap;
      if (lensLeft + lensSize > metrics.cw - margin) {
        lensLeft = targetX - lensSize - cursorGap;
      }
      lensLeft = Math.max(margin, Math.min(lensLeft, Math.max(margin, metrics.cw - lensSize - margin)));

      let lensTop = targetY - lensSize / 2;
      lensTop = Math.max(margin, Math.min(lensTop, Math.max(margin, metrics.ch - lensSize - margin)));

      return { targetX, targetY, lensLeft, lensTop };
    }, [metrics, position, lensSize]);

    const sourceCoordText = crop
      ? `${Math.round(crop.centerX)}, ${Math.round(crop.centerY)} px`
      : "0, 0 px";

    return (
      <div
        data-testid="video-loupe-overlay"
        data-pinned={isPinned ? "true" : "false"}
        data-zoom={zoom}
        onMouseMove={handleMouseMove}
        onClick={handleClick}
        onWheel={handleWheel}
        title={isPinned ? t.loupeClickToUnpin : t.loupeClickToPin}
        className="absolute inset-0 z-30 cursor-crosshair select-none"
      >
        {/* Target marker on the inspected point of the frame */}
        {metrics && (
          <div
            data-testid="video-loupe-reticle"
            style={{
              left: `${screenTarget.targetX}px`,
              top: `${screenTarget.targetY}px`,
            }}
            className={`pointer-events-none absolute -translate-x-1/2 -translate-y-1/2 w-5 h-5 rounded-full border-2 ${
              isPinned
                ? "border-amber-400 bg-amber-400/20 shadow-[0_0_0_2px_rgba(0,0,0,0.75)]"
                : "border-cyan-400 bg-cyan-400/15 shadow-[0_0_0_2px_rgba(0,0,0,0.65)]"
            }`}
          />
        )}

        {/* Floating magnified 2D canvas lens */}
        <div
          data-testid="video-loupe-lens"
          style={{
            width: `${lensSize}px`,
            height: `${lensSize}px`,
            left: `${screenTarget.lensLeft}px`,
            top: `${screenTarget.lensTop}px`,
          }}
          className={`pointer-events-none absolute rounded-2xl overflow-hidden bg-slate-950 shadow-2xl border-2 transition-colors ${
            isPinned
              ? "border-amber-400 ring-2 ring-amber-400/50"
              : "border-cyan-400/90 ring-1 ring-black/60"
          }`}
        >
          <canvas
            ref={canvasRef}
            data-testid="video-loupe-canvas"
            width={lensSize}
            height={lensSize}
            className="w-full h-full block"
          />

          {/* Top-left Zoom & Pin badge */}
          <div className="absolute top-2 left-2 flex items-center gap-1.5">
            <span
              data-testid="video-loupe-zoom-badge"
              className="px-2 py-0.5 rounded-md bg-black/80 text-white text-[11px] font-black font-mono border border-white/15 shadow"
            >
              {zoom}×
            </span>
            {isPinned && (
              <span
                data-testid="video-loupe-pin-badge"
                className="px-2 py-0.5 rounded-md bg-amber-500/95 text-slate-950 text-[10px] font-black uppercase tracking-wider shadow"
              >
                📌 {t.loupePinned}
              </span>
            )}
          </div>

          {/* Bottom coordinates HUD */}
          <div className="absolute bottom-2 inset-x-2 flex items-center justify-between px-2 py-1 rounded-lg bg-black/80 text-white text-[10px] font-mono font-bold border border-white/10">
            <span data-testid="video-loupe-coords">{sourceCoordText}</span>
            <span className="text-slate-300 truncate ml-2">
              {isPinned ? t.loupeClickToUnpin : t.loupeClickToPin}
            </span>
          </div>
        </div>
      </div>
    );
  }
);

VideoLoupeOverlay.displayName = "VideoLoupeOverlay";

export default VideoLoupeOverlay;
