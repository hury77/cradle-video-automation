import React, { useEffect, useState } from "react";
import { SafeZoneSpec } from "../types";

interface SafeZonesOverlayProps {
  safeZones: SafeZoneSpec[];
  videoRef: React.RefObject<HTMLVideoElement | null>;
  containerRef: React.RefObject<HTMLDivElement | null>;
}

interface RenderedBox {
  left: number;
  top: number;
  width: number;
  height: number;
}

function isMarginZone(zone: SafeZoneSpec): zone is Extract<SafeZoneSpec, { top_pct: number }> {
  return "top_pct" in zone && typeof zone.top_pct === "number";
}

const SafeZonesOverlay: React.FC<SafeZonesOverlayProps> = ({
  safeZones,
  videoRef,
  containerRef,
}) => {
  const [box, setBox] = useState<RenderedBox | null>(null);

  useEffect(() => {
    const computeBox = () => {
      const container = containerRef.current;
      const video = videoRef.current;
      if (!container) return;

      const cw = container.clientWidth;
      const ch = container.clientHeight;
      if (cw <= 0 || ch <= 0) return;

      const vw = video?.videoWidth || 0;
      const vh = video?.videoHeight || 0;

      if (vw <= 0 || vh <= 0) {
        setBox({ left: 0, top: 0, width: cw, height: ch });
        return;
      }

      const containerRatio = cw / ch;
      const videoRatio = vw / vh;

      if (videoRatio > containerRatio) {
        const renderedHeight = cw / videoRatio;
        setBox({
          left: 0,
          top: (ch - renderedHeight) / 2,
          width: cw,
          height: renderedHeight,
        });
      } else {
        const renderedWidth = ch * videoRatio;
        setBox({
          left: (cw - renderedWidth) / 2,
          top: 0,
          width: renderedWidth,
          height: ch,
        });
      }
    };

    computeBox();

    const videoEl = videoRef.current;
    const containerEl = containerRef.current;

    if (videoEl) {
      videoEl.addEventListener("loadedmetadata", computeBox);
      videoEl.addEventListener("resize", computeBox);
    }

    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined" && containerEl) {
      observer = new ResizeObserver(computeBox);
      observer.observe(containerEl);
    }

    return () => {
      if (videoEl) {
        videoEl.removeEventListener("loadedmetadata", computeBox);
        videoEl.removeEventListener("resize", computeBox);
      }
      if (observer) {
        observer.disconnect();
      }
    };
  }, [videoRef, containerRef, safeZones]);

  if (!box || safeZones.length === 0) return null;

  return (
    <div
      className="absolute inset-0 z-20 pointer-events-none"
      data-testid="safe-zones-overlay"
    >
      <div
        style={{
          position: "absolute",
          left: `${box.left}px`,
          top: `${box.top}px`,
          width: `${box.width}px`,
          height: `${box.height}px`,
        }}
      >
        {safeZones.map((zone) => {
          if (isMarginZone(zone)) {
            const widthPct = Math.max(0, 100 - zone.left_pct - zone.right_pct);
            const heightPct = Math.max(0, 100 - zone.top_pct - zone.bottom_pct);
            return (
              <div
                key={`margin-${zone.name}`}
                style={{
                  position: "absolute",
                  left: `${zone.left_pct}%`,
                  top: `${zone.top_pct}%`,
                  width: `${widthPct}%`,
                  height: `${heightPct}%`,
                }}
                className="border-2 border-dashed border-cyan-400/90 shadow-[0_0_0_1px_rgba(0,0,0,0.45)]"
              >
                <span className="absolute -top-5 left-0 bg-cyan-600/90 text-white text-[10px] font-bold px-1.5 py-0.5 rounded shadow">
                  {zone.name}
                </span>
              </div>
            );
          }

          return (
            <div
              key={`rect-${zone.name}`}
              style={{
                position: "absolute",
                left: `${zone.x_pct}%`,
                top: `${zone.y_pct}%`,
                width: `${zone.w_pct}%`,
                height: `${zone.h_pct}%`,
              }}
              className="border border-amber-400/90 bg-amber-400/20"
            >
              <span className="absolute top-1 left-1 bg-amber-600/90 text-white text-[10px] font-bold px-1.5 py-0.5 rounded shadow">
                {zone.name}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
};

export default SafeZonesOverlay;
