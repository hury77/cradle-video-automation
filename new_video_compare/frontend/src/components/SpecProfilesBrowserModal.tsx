import React, { useEffect, useMemo, useState } from "react";
import { compareApi } from "../services/api";
import {
  ProfileDetail,
  ProfileOption,
  SafeZoneMarginSpec,
  SafeZoneSpec,
} from "../types";
import { Language } from "../utils/translations";

interface SpecProfilesBrowserModalProps {
  isOpen: boolean;
  profiles: ProfileOption[];
  lang?: Language;
  onClose: () => void;
  onClone: (profileId: string) => void;
  onEdit: (profileId: string) => void;
}

function isMarginZone(zone: SafeZoneSpec): zone is SafeZoneMarginSpec {
  return "top_pct" in zone;
}

function getPublisherMonogram(publisher?: string, profileId?: string): string {
  const raw = (publisher || profileId || "SP").replace(/[^a-zA-Z0-9]/g, "");
  return (raw.slice(0, 2) || "SP").toUpperCase();
}

function getPublisherAccentClass(publisher?: string, profileId?: string): string {
  const key = (publisher || profileId || "").toLowerCase();
  if (key.includes("youtube") || key.includes("yt")) return "bg-red-600 text-white";
  if (key.includes("google") || key.includes("pmax")) return "bg-blue-600 text-white";
  if (key.includes("meta") || key.includes("reels")) return "bg-indigo-600 text-white";
  if (key.includes("tiktok")) return "bg-slate-900 text-white dark:bg-slate-700";
  if (key.includes("broadcast") || key.includes("tv")) return "bg-teal-700 text-white";
  return "bg-indigo-600 text-white";
}

function parseAspectRatioDims(aspectRatio?: string, resolutions?: string[]): { width: number; height: number } {
  if (resolutions && resolutions.length > 0) {
    for (const r of resolutions) {
      const m = r.trim().match(/^(\d+)\s*[x×]\s*(\d+)$/i);
      if (m) {
        const w = parseInt(m[1], 10);
        const h = parseInt(m[2], 10);
        if (w > 0 && h > 0) return { width: w, height: h };
      }
    }
  }
  switch (aspectRatio) {
    case "9:16":
      return { width: 1080, height: 1920 };
    case "1:1":
      return { width: 1080, height: 1080 };
    case "4:5":
      return { width: 1080, height: 1350 };
    default:
      return { width: 1920, height: 1080 };
  }
}

const SpecProfilesBrowserModal: React.FC<SpecProfilesBrowserModalProps> = ({
  isOpen,
  profiles,
  lang = "PL",
  onClose,
  onClone,
  onEdit,
}) => {
  const [search, setSearch] = useState<string>("");
  const [publisherFilter, setPublisherFilter] = useState<string>("all");
  const [aspectFilter, setAspectFilter] = useState<string>("all");
  const [selectedId, setSelectedId] = useState<string>("");
  const [detail, setDetail] = useState<ProfileDetail | null>(null);
  const [loadingDetail, setLoadingDetail] = useState<boolean>(false);
  const [downloadingPdf, setDownloadingPdf] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const publisherOptions = useMemo(() => {
    const pubs = new Set<string>();
    for (const p of profiles) {
      const title = p.metadata?.publisher_title?.trim();
      if (title) pubs.add(title);
    }
    return Array.from(pubs).sort();
  }, [profiles]);

  const aspectOptions = useMemo(() => {
    const ratios = new Set<string>(["16:9", "9:16", "1:1", "4:5"]);
    for (const p of profiles) {
      if (p.aspect_ratio) ratios.add(p.aspect_ratio);
    }
    return Array.from(ratios);
  }, [profiles]);

  const filteredProfiles = useMemo(() => {
    const q = search.trim().toLowerCase();
    return profiles.filter((p) => {
      const pubTitle = p.metadata?.publisher_title?.trim() || "";
      const pubFormat = p.metadata?.publisher_format_name?.trim() || "";

      if (publisherFilter === "base" && p.is_custom) return false;
      if (publisherFilter === "custom" && !p.is_custom) return false;
      if (
        publisherFilter !== "all" &&
        publisherFilter !== "base" &&
        publisherFilter !== "custom" &&
        pubTitle !== publisherFilter
      ) {
        return false;
      }

      if (aspectFilter !== "all" && (p.aspect_ratio || "16:9") !== aspectFilter) {
        return false;
      }

      if (!q) return true;
      return (
        p.profile_id.toLowerCase().includes(q) ||
        p.description.toLowerCase().includes(q) ||
        pubTitle.toLowerCase().includes(q) ||
        pubFormat.toLowerCase().includes(q)
      );
    });
  }, [profiles, search, publisherFilter, aspectFilter]);

  const publishersCount = publisherOptions.length;
  const totalProfilesCount = profiles.length;
  const filteredProfilesCount = filteredProfiles.length;
  const publishersLabel = lang === "EN" ? "Publishers" : "Wydawcy";
  const profilesLabel = lang === "EN" ? "Profiles" : "Profile";

  useEffect(() => {
    if (!isOpen) return;
    if (!selectedId || !filteredProfiles.some((p) => p.profile_id === selectedId)) {
      setSelectedId(filteredProfiles[0]?.profile_id || profiles[0]?.profile_id || "");
    }
  }, [isOpen, filteredProfiles, profiles, selectedId]);

  useEffect(() => {
    if (!isOpen || !selectedId) {
      setDetail(null);
      return;
    }
    let active = true;
    setLoadingDetail(true);
    setError(null);
    compareApi
      .getSpecProfileDetail(selectedId)
      .then((res) => {
        if (active) setDetail(res);
      })
      .catch((err: any) => {
        if (active) setError(err?.message || "Nie udało się pobrać szczegółów profilu.");
      })
      .finally(() => {
        if (active) setLoadingDetail(false);
      });
    return () => {
      active = false;
    };
  }, [isOpen, selectedId]);

  const refDims = useMemo(
    () => parseAspectRatioDims(detail?.aspect_ratio, detail?.technical?.resolutions),
    [detail]
  );

  const previewBoxStyle = useMemo(() => {
    const ratio = refDims.width / refDims.height;
    const maxW = 200;
    const maxH = 200;
    if (ratio >= 1) {
      return {
        width: `${maxW}px`,
        height: `${Math.max(70, Math.round(maxW / ratio))}px`,
      };
    }
    return {
      width: `${Math.max(70, Math.round(maxH * ratio))}px`,
      height: `${maxH}px`,
    };
  }, [refDims]);

  if (!isOpen) return null;

  const handleDownloadPdf = async () => {
    if (!detail) return;
    setDownloadingPdf(true);
    setError(null);
    try {
      const blob = await compareApi.downloadSpecProfilePdf(detail.profile_id);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${detail.profile_id}_spec.pdf`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err: any) {
      setError(err?.message || "Nie udało się wygenerować karty PDF.");
    } finally {
      setDownloadingPdf(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="spec-browser-title"
    >
      <div className="w-full max-w-6xl h-[86vh] flex flex-col rounded-2xl border border-slate-200 dark:border-white/10 bg-white dark:bg-[#161824] shadow-2xl overflow-hidden">
        {/* Top bar */}
        <div className="flex items-center justify-between gap-4 px-6 py-4 border-b border-slate-200 dark:border-white/10 shrink-0">
          <div>
            <h2
              id="spec-browser-title"
              className="text-base font-bold text-slate-900 dark:text-white"
            >
              Przeglądarka Specyfikacji Technicznych
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Przeglądaj profile bazowe i własne, sprawdzaj Safe Zones oraz pobieraj karty PDF (A4)
            </p>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <span
              data-testid="spec-browser-publishers-count"
              className="inline-flex items-center rounded-full border border-slate-200 dark:border-white/10 bg-slate-100 dark:bg-white/5 px-2.5 py-1 text-xs font-medium text-slate-700 dark:text-slate-200 tabular-nums"
            >
              {publishersLabel}: {publishersCount}
            </span>
            <span
              data-testid="spec-browser-profiles-count"
              className="inline-flex items-center rounded-full border border-indigo-200 dark:border-indigo-500/30 bg-indigo-50 dark:bg-indigo-500/15 px-2.5 py-1 text-xs font-medium text-indigo-700 dark:text-indigo-300 tabular-nums"
            >
              {profilesLabel}:{" "}
              {filteredProfilesCount !== totalProfilesCount
                ? `${filteredProfilesCount} / ${totalProfilesCount}`
                : totalProfilesCount}
            </span>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg px-2.5 py-1 text-sm text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"
              aria-label={lang === "EN" ? "Close" : "Zamknij"}
            >
              ✕
            </button>
          </div>
        </div>

        {/* Two-column body */}
        <div className="flex-1 min-h-0 grid grid-cols-1 md:grid-cols-12">
          {/* Left sidebar: search, filters, list */}
          <div className="md:col-span-4 border-b md:border-b-0 md:border-r border-slate-200 dark:border-white/10 flex flex-col min-h-0 bg-slate-50/60 dark:bg-[#12131c]">
            <div className="p-3 space-y-2 border-b border-slate-200 dark:border-white/10">
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="Szukaj po ID, wydawcy, opisie..."
                className="w-full px-3 py-2 text-xs rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-900 dark:text-white"
              />
              <div className="grid grid-cols-2 gap-2">
                <select
                  value={publisherFilter}
                  onChange={(e) => setPublisherFilter(e.target.value)}
                  className="px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-800 dark:text-slate-200"
                >
                  <option value="all">Wydawca: Wszystkie</option>
                  <option value="base">Tylko Bazowe</option>
                  <option value="custom">Tylko Własne</option>
                  {publisherOptions.map((pub) => (
                    <option key={pub} value={pub}>
                      {pub}
                    </option>
                  ))}
                </select>
                <select
                  value={aspectFilter}
                  onChange={(e) => setAspectFilter(e.target.value)}
                  className="px-2.5 py-1.5 text-xs rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-800 dark:text-slate-200"
                >
                  <option value="all">Proporcje: Wszystkie</option>
                  {aspectOptions.map((ar) => (
                    <option key={ar} value={ar}>
                      {ar}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div className="flex-1 overflow-y-auto p-2 space-y-1.5">
              {filteredProfiles.length === 0 ? (
                <div className="p-4 text-center text-xs text-slate-500 dark:text-slate-400">
                  Brak profili spełniających kryteria.
                </div>
              ) : (
                filteredProfiles.map((p) => {
                  const active = p.profile_id === selectedId;
                  const pubTitle = p.metadata?.publisher_title;
                  return (
                    <button
                      key={p.profile_id}
                      type="button"
                      onClick={() => setSelectedId(p.profile_id)}
                      className={`w-full text-left p-2.5 rounded-xl border transition flex items-start gap-2.5 ${
                        active
                          ? "bg-indigo-50 dark:bg-indigo-500/15 border-indigo-400 dark:border-indigo-500/50"
                          : "bg-white dark:bg-[#161824] border-slate-200 dark:border-white/5 hover:border-slate-300 dark:hover:border-white/20"
                      }`}
                    >
                      {p.logo_url ? (
                        <img
                          src={p.logo_url}
                          alt={pubTitle || p.profile_id}
                          className="w-9 h-9 rounded-lg object-contain bg-white border border-slate-200 p-0.5 shrink-0"
                        />
                      ) : (
                        <div
                          className={`w-9 h-9 rounded-lg flex items-center justify-center text-xs font-bold shrink-0 ${getPublisherAccentClass(
                            pubTitle,
                            p.profile_id
                          )}`}
                        >
                          {getPublisherMonogram(pubTitle, p.profile_id)}
                        </div>
                      )}

                      <div className="min-w-0 flex-1">
                        <div className="flex items-center justify-between gap-1.5">
                          <span className="text-xs font-bold text-slate-900 dark:text-white truncate">
                            {p.profile_id}
                          </span>
                          <span
                            className={`text-[10px] font-bold px-1.5 py-0.5 rounded shrink-0 ${
                              p.is_custom
                                ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300"
                                : "bg-slate-200 text-slate-700 dark:bg-white/10 dark:text-slate-300"
                            }`}
                          >
                            {p.is_custom ? "Własny" : "Bazowy"}
                          </span>
                        </div>
                        <p className="text-[11px] text-slate-500 dark:text-slate-400 line-clamp-2 mt-0.5">
                          {p.description}
                        </p>
                        <div className="flex items-center gap-1.5 mt-1">
                          {p.aspect_ratio && (
                            <span className="text-[10px] font-mono px-1.5 py-0.2 rounded bg-slate-100 dark:bg-white/5 text-slate-600 dark:text-slate-300">
                              {p.aspect_ratio}
                            </span>
                          )}
                          {pubTitle && (
                            <span className="text-[10px] font-semibold text-indigo-600 dark:text-indigo-400 truncate">
                              {pubTitle}
                            </span>
                          )}
                        </div>
                      </div>
                    </button>
                  );
                })
              )}
            </div>
          </div>

          {/* Right detail panel */}
          <div className="md:col-span-8 overflow-y-auto p-6 space-y-5">
            {error && (
              <div className="rounded-lg border border-red-300 dark:border-red-500/40 bg-red-50 dark:bg-red-500/10 px-3 py-2 text-xs text-red-700 dark:text-red-300">
                {error}
              </div>
            )}

            {loadingDetail ? (
              <div className="py-16 text-center text-xs text-slate-500 dark:text-slate-400">
                Ładowanie szczegółów specyfikacji...
              </div>
            ) : !detail ? (
              <div className="py-16 text-center text-xs text-slate-500 dark:text-slate-400">
                Wybierz profil z listy po lewej stronie.
              </div>
            ) : (
              <>
                {/* Header & actions */}
                <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-4 pb-4 border-b border-slate-200 dark:border-white/10">
                  <div className="flex items-start gap-3.5">
                    {detail.logo_url ? (
                      <img
                        src={detail.logo_url}
                        alt={detail.metadata?.publisher_title || detail.profile_id}
                        className="w-14 h-14 rounded-xl object-contain bg-white border border-slate-200 dark:border-white/10 p-1.5 shrink-0"
                      />
                    ) : (
                      <div
                        className={`w-14 h-14 rounded-xl flex items-center justify-center text-lg font-extrabold shrink-0 ${getPublisherAccentClass(
                          detail.metadata?.publisher_title,
                          detail.profile_id
                        )}`}
                      >
                        {getPublisherMonogram(detail.metadata?.publisher_title, detail.profile_id)}
                      </div>
                    )}

                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-mono font-bold text-indigo-600 dark:text-cyan-400">
                          {detail.profile_id}
                        </span>
                        <span
                          className={`text-[10px] font-bold px-2 py-0.5 rounded-full ${
                            detail.is_custom
                              ? "bg-emerald-100 text-emerald-700 dark:bg-emerald-500/20 dark:text-emerald-300"
                              : "bg-slate-200 text-slate-700 dark:bg-white/10 dark:text-slate-300"
                          }`}
                        >
                          {detail.is_custom ? "Własny" : "Bazowy"}
                        </span>
                        {detail.metadata?.publisher_title && (
                          <span className="text-[11px] font-semibold text-slate-600 dark:text-slate-300">
                            • {detail.metadata.publisher_title}
                            {detail.metadata.publisher_format_name
                              ? ` (${detail.metadata.publisher_format_name})`
                              : ""}
                          </span>
                        )}
                      </div>
                      <h3 className="text-base font-bold text-slate-900 dark:text-white mt-1">
                        {detail.description}
                      </h3>
                      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 mt-1.5 text-[11px] text-slate-500 dark:text-slate-400">
                        <span>
                          Review by:{" "}
                          <strong className="text-slate-700 dark:text-slate-200">
                            {detail.review_by || "—"}
                          </strong>
                        </span>
                        {detail.source_url && (
                          <a
                            href={detail.source_url}
                            target="_blank"
                            rel="noreferrer"
                            className="text-indigo-600 dark:text-cyan-400 hover:underline truncate max-w-xs"
                          >
                            Source URL ↗
                          </a>
                        )}
                      </div>
                    </div>
                  </div>

                  {/* Action buttons */}
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <button
                      type="button"
                      onClick={handleDownloadPdf}
                      disabled={downloadingPdf}
                      className="px-3 py-2 rounded-lg text-xs font-bold bg-indigo-600 hover:bg-indigo-500 disabled:opacity-60 text-white shadow-sm"
                    >
                      {downloadingPdf ? "Generowanie..." : "Pobierz PDF"}
                    </button>
                    <button
                      type="button"
                      onClick={() => onClone(detail.profile_id)}
                      className="px-3 py-2 rounded-lg text-xs font-bold bg-slate-100 hover:bg-slate-200 dark:bg-white/10 dark:hover:bg-white/15 text-slate-800 dark:text-white"
                    >
                      Klonuj
                    </button>
                    {detail.is_custom && (
                      <button
                        type="button"
                        onClick={() => onEdit(detail.profile_id)}
                        className="px-3 py-2 rounded-lg text-xs font-bold bg-emerald-600 hover:bg-emerald-500 text-white"
                      >
                        Edytuj
                      </button>
                    )}
                  </div>
                </div>

                {/* Technical cards: Obraz & Audio */}
                <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                  <div className="rounded-xl border border-slate-200 dark:border-white/10 bg-slate-50 dark:bg-[#12131c] p-4 space-y-2.5">
                    <div className="text-xs font-bold uppercase tracking-wider text-indigo-600 dark:text-indigo-400">
                      Obraz i Kontener
                    </div>
                    <div className="space-y-1.5 text-xs">
                      <div className="flex justify-between gap-2">
                        <span className="text-slate-500 dark:text-slate-400">Rozdzielczości</span>
                        <span className="font-semibold text-slate-900 dark:text-white text-right">
                          {detail.technical.resolutions.join(", ") || "—"}
                        </span>
                      </div>
                      <div className="flex justify-between gap-2">
                        <span className="text-slate-500 dark:text-slate-400">Proporcje</span>
                        <span className="font-semibold text-slate-900 dark:text-white">
                          {detail.aspect_ratio || "—"}
                        </span>
                      </div>
                      <div className="flex justify-between gap-2">
                        <span className="text-slate-500 dark:text-slate-400">FPS</span>
                        <span className="font-semibold text-slate-900 dark:text-white text-right">
                          {detail.technical.fps.join(", ") || "—"}
                        </span>
                      </div>
                      <div className="flex justify-between gap-2">
                        <span className="text-slate-500 dark:text-slate-400">Kontenery</span>
                        <span className="font-semibold text-slate-900 dark:text-white text-right truncate max-w-[180px]">
                          {detail.technical.container_formats.join(", ") || "—"}
                        </span>
                      </div>
                      <div className="flex justify-between gap-2">
                        <span className="text-slate-500 dark:text-slate-400">Kodeki wideo</span>
                        <span className="font-semibold text-slate-900 dark:text-white text-right">
                          {detail.technical.video_codecs.join(", ").toUpperCase() || "—"}
                        </span>
                      </div>
                    </div>
                  </div>

                  <div className="rounded-xl border border-slate-200 dark:border-white/10 bg-slate-50 dark:bg-[#12131c] p-4 space-y-2.5">
                    <div className="text-xs font-bold uppercase tracking-wider text-emerald-600 dark:text-emerald-400">
                      Audio i Głośność
                    </div>
                    <div className="space-y-1.5 text-xs">
                      <div className="flex justify-between gap-2">
                        <span className="text-slate-500 dark:text-slate-400">Kodeki audio</span>
                        <span className="font-semibold text-slate-900 dark:text-white text-right">
                          {detail.technical.audio_codecs.join(", ").toUpperCase() || "—"}
                        </span>
                      </div>
                      <div className="flex justify-between gap-2">
                        <span className="text-slate-500 dark:text-slate-400">Docelowa głośność</span>
                        <span className="font-semibold text-slate-900 dark:text-white">
                          {detail.technical.loudness_target} LUFS (±{detail.technical.loudness_tol} LU)
                        </span>
                      </div>
                      <div className="flex justify-between gap-2">
                        <span className="text-slate-500 dark:text-slate-400">True Peak</span>
                        <span className="font-semibold text-slate-900 dark:text-white">
                          max {detail.technical.true_peak_max} dBTP
                        </span>
                      </div>
                    </div>
                  </div>
                </div>

                {/* Safe Zones visual preview & coordinates */}
                <div className="rounded-xl border border-slate-200 dark:border-white/10 bg-slate-50 dark:bg-[#12131c] p-4">
                  <div className="flex items-center justify-between mb-3">
                    <div className="text-xs font-bold uppercase tracking-wider text-slate-700 dark:text-slate-200">
                      Podgląd Safe Zones ({detail.aspect_ratio || "16:9"} — {refDims.width}×{refDims.height} px)
                    </div>
                  </div>

                  <div className="grid grid-cols-1 sm:grid-cols-12 gap-4 items-center">
                    <div className="sm:col-span-5 flex items-center justify-center rounded-lg bg-slate-950 p-3 border border-slate-800">
                      <div
                        style={previewBoxStyle}
                        className="relative bg-slate-900 border border-slate-600 overflow-hidden"
                      >
                        {(detail.safe_zones || []).map((zone, idx) =>
                          isMarginZone(zone) ? (
                            <div
                              key={idx}
                              style={{
                                top: `${zone.top_pct}%`,
                                bottom: `${zone.bottom_pct}%`,
                                left: `${zone.left_pct}%`,
                                right: `${zone.right_pct}%`,
                              }}
                              className="absolute border-2 border-dashed border-emerald-400 bg-emerald-500/10 pointer-events-none flex items-start justify-start p-0.5"
                            >
                              <span className="text-[9px] font-mono text-emerald-200 bg-emerald-900/80 px-1 rounded">
                                {zone.name}
                              </span>
                            </div>
                          ) : (
                            <div
                              key={idx}
                              style={{
                                left: `${zone.x_pct}%`,
                                top: `${zone.y_pct}%`,
                                width: `${zone.w_pct}%`,
                                height: `${zone.h_pct}%`,
                              }}
                              className="absolute border border-amber-400 bg-amber-500/25 pointer-events-none flex items-center justify-center"
                            >
                              <span className="text-[9px] font-mono text-amber-200 bg-amber-900/80 px-1 rounded truncate max-w-full">
                                {zone.name}
                              </span>
                            </div>
                          )
                        )}
                      </div>
                    </div>

                    <div className="sm:col-span-7 space-y-2">
                      {(detail.safe_zones || []).length === 0 ? (
                        <p className="text-xs text-slate-500 dark:text-slate-400">
                          Brak zdefiniowanych stref safe zones.
                        </p>
                      ) : (
                        detail.safe_zones.map((zone, idx) => (
                          <div
                            key={idx}
                            className="rounded-lg border border-slate-200 dark:border-white/10 bg-white dark:bg-[#161824] px-3 py-2 text-xs"
                          >
                            <div className="font-bold text-slate-900 dark:text-white">
                              {zone.name}
                            </div>
                            {isMarginZone(zone) ? (
                              <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5 font-mono">
                                T:{zone.top_pct}% B:{zone.bottom_pct}% L:{zone.left_pct}% R:{zone.right_pct}%
                                {"  "}({Math.round((zone.top_pct / 100) * refDims.height)}px /{" "}
                                {Math.round((zone.bottom_pct / 100) * refDims.height)}px /{" "}
                                {Math.round((zone.left_pct / 100) * refDims.width)}px /{" "}
                                {Math.round((zone.right_pct / 100) * refDims.width)}px)
                              </div>
                            ) : (
                              <div className="text-[11px] text-slate-500 dark:text-slate-400 mt-0.5 font-mono">
                                X:{zone.x_pct}% Y:{zone.y_pct}% {zone.w_pct}×{zone.h_pct}%
                                {"  "}({Math.round((zone.x_pct / 100) * refDims.width)},{" "}
                                {Math.round((zone.y_pct / 100) * refDims.height)}{" "}
                                {Math.round((zone.w_pct / 100) * refDims.width)}×
                                {Math.round((zone.h_pct / 100) * refDims.height)}px)
                              </div>
                            )}
                          </div>
                        ))
                      )}
                    </div>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default SpecProfilesBrowserModal;
