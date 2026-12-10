import React, { useEffect, useMemo, useState } from "react";
import { compareApi } from "../services/api";
import {
  CreateSpecProfilePayload,
  ProfileOption,
  SafeZoneMarginSpec,
  SafeZoneRectSpec,
  SafeZoneSpec,
} from "../types";

interface SpecProfileWizardModalProps {
  isOpen: boolean;
  profiles: ProfileOption[];
  initialBaseProfileId?: string;
  initialProfileId?: string;
  onClose: () => void;
  onCreated: (created: ProfileOption) => void;
}

const PROFILE_ID_REGEX = /^[a-z0-9][a-z0-9._-]{2,63}$/;
const STANDARD_CONTAINERS = [
  { label: "MP4 / MOV (mov,mp4,m4a,3gp,3g2,mj2)", value: "mov,mp4,m4a,3gp,3g2,mj2" },
  { label: "MXF (mxf)", value: "mxf" },
];

function isMarginZone(zone: SafeZoneSpec): zone is SafeZoneMarginSpec {
  return "top_pct" in zone;
}

function parseResolutionDims(resList: string[]): { width: number; height: number } {
  for (const item of resList) {
    const match = item.trim().match(/^(\d+)\s*[x×]\s*(\d+)$/i);
    if (match) {
      const w = parseInt(match[1], 10);
      const h = parseInt(match[2], 10);
      if (w > 0 && h > 0) return { width: w, height: h };
    }
  }
  return { width: 1920, height: 1080 };
}

function splitCommaList(raw: string): string[] {
  return raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

function roundPct(val: number): number {
  return Math.round(Math.max(0, Math.min(100, val)) * 100) / 100;
}

const SpecProfileWizardModal: React.FC<SpecProfileWizardModalProps> = ({
  isOpen,
  profiles,
  initialBaseProfileId,
  initialProfileId,
  onClose,
  onCreated,
}) => {
  const isEditMode = Boolean(initialProfileId);

  const defaultBase = useMemo(() => {
    if (initialProfileId) return initialProfileId;
    if (initialBaseProfileId && profiles.some((p) => p.profile_id === initialBaseProfileId)) {
      return initialBaseProfileId;
    }
    return profiles[0]?.profile_id || "digital.olv.16x9";
  }, [initialProfileId, initialBaseProfileId, profiles]);

  const [step, setStep] = useState<1 | 2 | 3>(1);
  const [baseProfileId, setBaseProfileId] = useState<string>(defaultBase);
  const [profileId, setProfileId] = useState<string>("");
  const [description, setDescription] = useState<string>("");
  const [publisherTitle, setPublisherTitle] = useState<string>("");
  const [publisherFormatName, setPublisherFormatName] = useState<string>("");
  const [sourceUrl, setSourceUrl] = useState<string>("");
  const [reviewBy, setReviewBy] = useState<string>(
    new Date().toISOString().slice(0, 10)
  );
  const [logoFile, setLogoFile] = useState<File | null>(null);
  const [logoPreviewUrl, setLogoPreviewUrl] = useState<string | null>(null);

  // Step 2: Technical parameters
  const [resolutionsText, setResolutionsText] = useState<string>("1920x1080");
  const [fpsText, setFpsText] = useState<string>("25/1, 30/1");
  const [selectedContainers, setSelectedContainers] = useState<string[]>([
    "mov,mp4,m4a,3gp,3g2,mj2",
  ]);
  const [customContainersText, setCustomContainersText] = useState<string>("");
  const [videoCodecsText, setVideoCodecsText] = useState<string>("h264");
  const [audioCodecsText, setAudioCodecsText] = useState<string>("aac");
  const [loudnessTarget, setLoudnessTarget] = useState<string>("-14.0");
  const [loudnessTol, setLoudnessTol] = useState<string>("1.0");
  const [truePeakMax, setTruePeakMax] = useState<string>("-1.0");

  // Step 3: Safe zones
  const [safeZones, setSafeZones] = useState<SafeZoneSpec[]>([]);
  const [unit, setUnit] = useState<"pct" | "px">("pct");

  const [loadingBase, setLoadingBase] = useState<boolean>(false);
  const [submitting, setSubmitting] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    setStep(1);
    setError(null);
    setLogoFile(null);
    setBaseProfileId(defaultBase);
    if (initialProfileId) {
      setProfileId(initialProfileId);
    } else {
      setProfileId("");
      setDescription("");
      setPublisherTitle("");
      setPublisherFormatName("");
      setSourceUrl("");
      setReviewBy(new Date().toISOString().slice(0, 10));
      setLogoPreviewUrl(null);
    }
  }, [isOpen, defaultBase, initialProfileId]);

  useEffect(() => {
    if (!logoFile) return;
    const objectUrl = URL.createObjectURL(logoFile);
    setLogoPreviewUrl(objectUrl);
    return () => {
      URL.revokeObjectURL(objectUrl);
    };
  }, [logoFile]);

  useEffect(() => {
    if (!isOpen || !baseProfileId) return;
    let active = true;
    setLoadingBase(true);
    compareApi
      .getSpecProfileDetail(baseProfileId)
      .then((detail) => {
        if (!active) return;
        if (initialProfileId && baseProfileId === initialProfileId) {
          setProfileId(detail.profile_id);
          setDescription(detail.description || "");
          setPublisherTitle(detail.metadata?.publisher_title || "");
          setPublisherFormatName(detail.metadata?.publisher_format_name || "");
          setSourceUrl(detail.source_url || "");
          setReviewBy(detail.review_by || new Date().toISOString().slice(0, 10));
          setLogoPreviewUrl(detail.logo_url || null);
        }
        const tech = detail.technical;
        if (tech) {
          setResolutionsText((tech.resolutions || []).join(", "));
          setFpsText((tech.fps || []).join(", "));
          const stdValues = new Set(STANDARD_CONTAINERS.map((c) => c.value));
          const std = (tech.container_formats || []).filter((c) => stdValues.has(c));
          const custom = (tech.container_formats || []).filter((c) => !stdValues.has(c));
          setSelectedContainers(std.length > 0 ? std : ["mov,mp4,m4a,3gp,3g2,mj2"]);
          setCustomContainersText(custom.join("; "));
          setVideoCodecsText((tech.video_codecs || []).join(", "));
          setAudioCodecsText((tech.audio_codecs || []).join(", "));
          setLoudnessTarget(String(tech.loudness_target ?? -14.0));
          setLoudnessTol(String(tech.loudness_tol ?? 1.0));
          setTruePeakMax(String(tech.true_peak_max ?? -1.0));
        }
        setSafeZones(Array.isArray(detail.safe_zones) ? detail.safe_zones : []);
      })
      .catch(() => {
        if (!active) return;
        const fallback = profiles.find((p) => p.profile_id === baseProfileId);
        if (fallback) {
          setSafeZones(fallback.safe_zones || []);
        }
      })
      .finally(() => {
        if (active) setLoadingBase(false);
      });
    return () => {
      active = false;
    };
    },
    [isOpen, baseProfileId, initialProfileId, profiles]
  );

  const refDims = useMemo(
    () => parseResolutionDims(splitCommaList(resolutionsText)),
    [resolutionsText]
  );

  const aspectBoxStyle = useMemo(() => {
    const ratio = refDims.width / refDims.height;
    const maxW = 260;
    const maxH = 260;
    if (ratio >= 1) {
      const w = maxW;
      const h = Math.max(80, Math.round(maxW / ratio));
      return { width: `${w}px`, height: `${h}px` };
    }
    const h = maxH;
    const w = Math.max(80, Math.round(maxH * ratio));
    return { width: `${w}px`, height: `${h}px` };
  }, [refDims]);

  if (!isOpen) return null;

  const toggleContainer = (val: string) => {
    setSelectedContainers((prev) =>
      prev.includes(val) ? prev.filter((item) => item !== val) : [...prev, val]
    );
  };

  const addMarginZone = () => {
    const idx = safeZones.length + 1;
    setSafeZones((prev) => [
      ...prev,
      {
        name: `margin_zone_${idx}`,
        top_pct: 10,
        bottom_pct: 10,
        left_pct: 5,
        right_pct: 5,
      },
    ]);
  };

  const addRectZone = () => {
    const idx = safeZones.length + 1;
    setSafeZones((prev) => [
      ...prev,
      {
        name: `rect_zone_${idx}`,
        x_pct: 10,
        y_pct: 75,
        w_pct: 80,
        h_pct: 20,
      },
    ]);
  };

  const removeZone = (index: number) => {
    setSafeZones((prev) => prev.filter((_, i) => i !== index));
  };

  const updateZoneName = (index: number, name: string) => {
    setSafeZones((prev) =>
      prev.map((z, i) => (i === index ? { ...z, name } : z))
    );
  };

  const getDisplayValue = (pctValue: number, axis: "x" | "y"): string => {
    if (unit === "pct") return String(roundPct(pctValue));
    const dim = axis === "x" ? refDims.width : refDims.height;
    return String(Math.round((pctValue / 100) * dim));
  };

  const updateZoneNumeric = (
    index: number,
    field: string,
    rawVal: string,
    axis: "x" | "y"
  ) => {
    const num = parseFloat(rawVal);
    if (Number.isNaN(num)) return;
    const dim = axis === "x" ? refDims.width : refDims.height;
    const pct = unit === "pct" ? roundPct(num) : roundPct((num / dim) * 100);
    setSafeZones((prev) =>
      prev.map((z, i) => (i === index ? { ...z, [field]: pct } : z))
    );
  };

  const validateStep1 = (): boolean => {
    const trimmedId = profileId.trim();
    if (!PROFILE_ID_REGEX.test(trimmedId) || !trimmedId.includes(".")) {
      setError(
        "Podaj prawidłowe ID profilu w notacji kropkowej (np. 'google.pmax.vertical', małe litery, cyfry, '.', '_', '-')."
      );
      return false;
    }
    if (!description.trim()) {
      setError("Podaj krótki opis profilu.");
      return false;
    }
    setError(null);
    return true;
  };

  const handleNext = () => {
    if (step === 1 && !validateStep1()) return;
    setError(null);
    setStep((prev) => (prev === 1 ? 2 : 3));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!validateStep1()) {
      setStep(1);
      return;
    }

    const customContainers = customContainersText
      .split(";")
      .map((s) => s.trim())
      .filter(Boolean);
    const containers = Array.from(new Set([...selectedContainers, ...customContainers]));

    const payload: CreateSpecProfilePayload = {
      base_profile_id: baseProfileId,
      profile_id: profileId.trim(),
      description: description.trim(),
      publisher_title: publisherTitle.trim() || undefined,
      publisher_format_name: publisherFormatName.trim() || undefined,
      source_url: sourceUrl.trim() || undefined,
      review_by: reviewBy.trim() || undefined,
      resolutions: splitCommaList(resolutionsText),
      fps: splitCommaList(fpsText),
      container_formats: containers.length > 0 ? containers : undefined,
      video_codecs: splitCommaList(videoCodecsText),
      audio_codecs: splitCommaList(audioCodecsText),
      loudness_target: parseFloat(loudnessTarget),
      loudness_tol: parseFloat(loudnessTol),
      true_peak_max: parseFloat(truePeakMax),
      safe_zones: safeZones,
      overwrite: isEditMode,
    };

    setSubmitting(true);
    setError(null);
    try {
      const created = await compareApi.createSpecProfile(payload);
      if (logoFile) {
        const logoRes = await compareApi.uploadSpecProfileLogo(created.profile_id, logoFile);
        created.logo_url = logoRes.logo_url;
      }
      onCreated(created);
      onClose();
    } catch (err: any) {
      setError(err?.message || "Nie udało się zapisać profilu.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="spec-wizard-title"
    >
      <div className="w-full max-w-3xl max-h-[90vh] overflow-y-auto rounded-2xl border border-slate-200 dark:border-white/10 bg-white dark:bg-[#161824] shadow-2xl">
        <div className="flex items-center justify-between px-6 py-4 border-b border-slate-200 dark:border-white/10">
          <div>
            <h2
              id="spec-wizard-title"
              className="text-base font-bold text-slate-900 dark:text-white"
            >
              {isEditMode ? `Edycja profilu: ${initialProfileId}` : "Kreator profilu specyfikacji YAML"}
            </h2>
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Krok {step} z 3 — {step === 1 ? "Baza i Publisher" : step === 2 ? "Parametry techniczne" : "Edytor Safe Zones"}
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg px-2.5 py-1 text-sm text-slate-500 hover:text-slate-800 dark:text-slate-400 dark:hover:text-white"
            aria-label="Zamknij"
          >
            ✕
          </button>
        </div>

        {/* Stepper */}
        <div className="grid grid-cols-3 gap-2 px-6 pt-4">
          {[
            { num: 1, label: "1. Baza i Publisher" },
            { num: 2, label: "2. Parametry techniczne" },
            { num: 3, label: "3. Safe Zones" },
          ].map((item) => (
            <button
              key={item.num}
              type="button"
              onClick={() => setStep(item.num as 1 | 2 | 3)}
              className={`py-2 px-3 rounded-lg text-xs font-semibold text-left transition ${
                step === item.num
                  ? "bg-indigo-600 text-white"
                  : "bg-slate-100 dark:bg-white/5 text-slate-600 dark:text-slate-300"
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>

        <form onSubmit={handleSubmit} className="p-6 space-y-4">
          {error && (
            <div className="rounded-lg border border-red-300 dark:border-red-500/40 bg-red-50 dark:bg-red-500/10 px-3 py-2 text-xs text-red-700 dark:text-red-300">
              {error}
            </div>
          )}

          {step === 1 && (
            <div className="space-y-3">
              <div>
                <label
                  htmlFor="wizard-base-profile"
                  className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                >
                  Profil bazowy do sklonowania
                </label>
                <select
                  id="wizard-base-profile"
                  value={baseProfileId}
                  disabled={isEditMode}
                  onChange={(e) => setBaseProfileId(e.target.value)}
                  className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white disabled:opacity-60"
                >
                  {profiles.map((p) => (
                    <option key={p.profile_id} value={p.profile_id}>
                      {p.profile_id} — {p.description}
                    </option>
                  ))}
                </select>
                {loadingBase && (
                  <p className="mt-1 text-[11px] text-indigo-500">
                    Ładowanie parametrów szablonu bazowego...
                  </p>
                )}
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label
                    htmlFor="wizard-profile-id"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    ID nowego profilu *
                  </label>
                  <input
                    id="wizard-profile-id"
                    type="text"
                    value={profileId}
                    disabled={isEditMode}
                    onChange={(e) => setProfileId(e.target.value)}
                    placeholder="np. google.pmax.vertical"
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white disabled:opacity-60"
                  />
                </div>
                <div>
                  <label
                    htmlFor="wizard-review-by"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    Data przeglądu (review_by)
                  </label>
                  <input
                    id="wizard-review-by"
                    type="date"
                    value={reviewBy}
                    onChange={(e) => setReviewBy(e.target.value)}
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                  />
                </div>
              </div>

              <div>
                <label
                  htmlFor="wizard-description"
                  className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                >
                  Opis profilu *
                </label>
                <input
                  id="wizard-description"
                  type="text"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="np. Google Performance Max 9:16 1080p"
                  className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label
                    htmlFor="wizard-publisher-title"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    Publisher Title (Cradle, opcjonalne)
                  </label>
                  <input
                    id="wizard-publisher-title"
                    type="text"
                    value={publisherTitle}
                    onChange={(e) => setPublisherTitle(e.target.value)}
                    placeholder="np. Meta / TVN / Google"
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                  />
                </div>
                <div>
                  <label
                    htmlFor="wizard-publisher-format"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    Publisher Format Name (Cradle, opcjonalne)
                  </label>
                  <input
                    id="wizard-publisher-format"
                    type="text"
                    value={publisherFormatName}
                    onChange={(e) => setPublisherFormatName(e.target.value)}
                    placeholder="np. Reels / OLV 16:9"
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                  />
                </div>
              </div>

              <div>
                <label
                  htmlFor="wizard-source-url"
                  className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                >
                  Source URL (opcjonalne)
                </label>
                <input
                  id="wizard-source-url"
                  type="url"
                  value={sourceUrl}
                  onChange={(e) => setSourceUrl(e.target.value)}
                  placeholder="https://..."
                  className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                />
              </div>

              <div>
                <label
                  htmlFor="wizard-publisher-logo"
                  className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                >
                  Logo publishera (PNG/JPG/SVG, max 2 MB, opcjonalne)
                </label>
                <div className="flex items-center gap-3">
                  {logoPreviewUrl && (
                    <img
                      src={logoPreviewUrl}
                      alt="Podgląd logo publishera"
                      className="w-11 h-11 rounded-lg object-contain bg-white border border-slate-200 dark:border-white/10 p-1 shrink-0"
                    />
                  )}
                  <input
                    id="wizard-publisher-logo"
                    type="file"
                    accept=".png,.jpg,.jpeg,.svg,image/png,image/jpeg,image/svg+xml"
                    onChange={(e) => {
                      const file = e.target.files?.[0] || null;
                      setLogoFile(file);
                    }}
                    className="block w-full text-xs text-slate-600 dark:text-slate-300 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-semibold file:bg-indigo-50 file:text-indigo-700 dark:file:bg-indigo-500/20 dark:file:text-indigo-300 hover:file:bg-indigo-100"
                  />
                </div>
              </div>
            </div>
          )}

          {step === 2 && (
            <div className="space-y-3">
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label
                    htmlFor="wizard-resolutions"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    Dozwolone rozdzielczości (oddzielone przecinkiem)
                  </label>
                  <input
                    id="wizard-resolutions"
                    type="text"
                    value={resolutionsText}
                    onChange={(e) => setResolutionsText(e.target.value)}
                    placeholder="1920x1080, 1280x720"
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                  />
                </div>
                <div>
                  <label
                    htmlFor="wizard-fps"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    Dozwolone FPS (oddzielone przecinkiem)
                  </label>
                  <input
                    id="wizard-fps"
                    type="text"
                    value={fpsText}
                    onChange={(e) => setFpsText(e.target.value)}
                    placeholder="25/1, 30/1, 30000/1001"
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                  />
                </div>
              </div>

              <div>
                <span className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1">
                  Kontenery
                </span>
                <div className="flex flex-wrap gap-3 mb-2">
                  {STANDARD_CONTAINERS.map((c) => (
                    <label
                      key={c.value}
                      className="inline-flex items-center gap-1.5 text-xs text-slate-700 dark:text-slate-200"
                    >
                      <input
                        type="checkbox"
                        checked={selectedContainers.includes(c.value)}
                        onChange={() => toggleContainer(c.value)}
                      />
                      {c.label}
                    </label>
                  ))}
                </div>
                <input
                  type="text"
                  value={customContainersText}
                  onChange={(e) => setCustomContainersText(e.target.value)}
                  placeholder="Inne kontenery (opcjonalnie, oddzielone średnikiem ';')"
                  className="w-full px-3 py-1.5 text-xs rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                />
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label
                    htmlFor="wizard-video-codecs"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    Kodeki wideo (oddzielone przecinkiem)
                  </label>
                  <input
                    id="wizard-video-codecs"
                    type="text"
                    value={videoCodecsText}
                    onChange={(e) => setVideoCodecsText(e.target.value)}
                    placeholder="h264, prores"
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                  />
                </div>
                <div>
                  <label
                    htmlFor="wizard-audio-codecs"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    Kodeki audio (oddzielone przecinkiem)
                  </label>
                  <input
                    id="wizard-audio-codecs"
                    type="text"
                    value={audioCodecsText}
                    onChange={(e) => setAudioCodecsText(e.target.value)}
                    placeholder="aac, pcm_s16le"
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                  />
                </div>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div>
                  <label
                    htmlFor="wizard-lufs-target"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    Docelowa głośność (LUFS)
                  </label>
                  <input
                    id="wizard-lufs-target"
                    type="number"
                    step="0.1"
                    value={loudnessTarget}
                    onChange={(e) => setLoudnessTarget(e.target.value)}
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                  />
                </div>
                <div>
                  <label
                    htmlFor="wizard-lufs-tol"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    Tolerancja LUFS (±)
                  </label>
                  <input
                    id="wizard-lufs-tol"
                    type="number"
                    step="0.1"
                    min="0"
                    value={loudnessTol}
                    onChange={(e) => setLoudnessTol(e.target.value)}
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                  />
                </div>
                <div>
                  <label
                    htmlFor="wizard-true-peak"
                    className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1"
                  >
                    Maks. True Peak (dBTP)
                  </label>
                  <input
                    id="wizard-true-peak"
                    type="number"
                    step="0.1"
                    value={truePeakMax}
                    onChange={(e) => setTruePeakMax(e.target.value)}
                    className="w-full px-3 py-2 text-sm rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#12131c] text-slate-900 dark:text-white"
                  />
                </div>
              </div>
            </div>
          )}

          {step === 3 && (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={addMarginZone}
                    className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-indigo-50 dark:bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 hover:bg-indigo-100"
                  >
                    + Dodaj margines
                  </button>
                  <button
                    type="button"
                    onClick={addRectZone}
                    className="px-3 py-1.5 rounded-lg text-xs font-semibold bg-emerald-50 dark:bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 hover:bg-emerald-100"
                  >
                    + Dodaj prostokąt
                  </button>
                </div>

                <div className="inline-flex rounded-lg border border-slate-300 dark:border-white/10 overflow-hidden text-xs">
                  <button
                    type="button"
                    onClick={() => setUnit("pct")}
                    className={`px-3 py-1 font-semibold ${
                      unit === "pct"
                        ? "bg-indigo-600 text-white"
                        : "bg-white dark:bg-[#12131c] text-slate-600 dark:text-slate-300"
                    }`}
                  >
                    %
                  </button>
                  <button
                    type="button"
                    onClick={() => setUnit("px")}
                    className={`px-3 py-1 font-semibold ${
                      unit === "px"
                        ? "bg-indigo-600 text-white"
                        : "bg-white dark:bg-[#12131c] text-slate-600 dark:text-slate-300"
                    }`}
                  >
                    px ({refDims.width}×{refDims.height})
                  </button>
                </div>
              </div>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 items-start">
                <div className="space-y-2.5 max-h-72 overflow-y-auto pr-1">
                  {safeZones.length === 0 && (
                    <p className="text-xs text-slate-500 dark:text-slate-400">
                      Brak zdefiniowanych stref safe_zones. Dodaj margines lub prostokąt.
                    </p>
                  )}
                  {safeZones.map((zone, idx) => (
                    <div
                      key={idx}
                      className="rounded-xl border border-slate-200 dark:border-white/10 bg-slate-50 dark:bg-[#12131c] p-3 space-y-2"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <input
                          type="text"
                          value={zone.name}
                          onChange={(e) => updateZoneName(idx, e.target.value)}
                          aria-label={`Nazwa strefy ${idx + 1}`}
                          className="flex-1 px-2 py-1 text-xs font-semibold rounded border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-900 dark:text-white"
                        />
                        <span className="text-[10px] uppercase font-bold px-1.5 py-0.5 rounded bg-slate-200 dark:bg-white/10 text-slate-700 dark:text-slate-300">
                          {isMarginZone(zone) ? "margin" : "rect"}
                        </span>
                        <button
                          type="button"
                          onClick={() => removeZone(idx)}
                          className="text-xs text-red-500 hover:text-red-700 px-1"
                          aria-label={`Usuń strefę ${zone.name}`}
                        >
                          Usuń
                        </button>
                      </div>

                      {isMarginZone(zone) ? (
                        <div className="grid grid-cols-2 gap-2 text-xs">
                          {(
                            [
                              ["top_pct", "Góra", "y"],
                              ["bottom_pct", "Dół", "y"],
                              ["left_pct", "Lewo", "x"],
                              ["right_pct", "Prawo", "x"],
                            ] as const
                          ).map(([key, label, axis]) => (
                            <label key={key} className="block">
                              <span className="text-[10px] text-slate-500 dark:text-slate-400">
                                {label} ({unit === "pct" ? "%" : "px"})
                              </span>
                              <input
                                type="number"
                                step={unit === "pct" ? "0.5" : "1"}
                                min="0"
                                value={getDisplayValue(zone[key], axis)}
                                onChange={(e) =>
                                  updateZoneNumeric(idx, key, e.target.value, axis)
                                }
                                className="w-full px-2 py-1 text-xs rounded border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-900 dark:text-white"
                              />
                            </label>
                          ))}
                        </div>
                      ) : (
                        <div className="grid grid-cols-2 gap-2 text-xs">
                          {(
                            [
                              ["x_pct", "X", "x"],
                              ["y_pct", "Y", "y"],
                              ["w_pct", "Szer.", "x"],
                              ["h_pct", "Wys.", "y"],
                            ] as const
                          ).map(([key, label, axis]) => (
                            <label key={key} className="block">
                              <span className="text-[10px] text-slate-500 dark:text-slate-400">
                                {label} ({unit === "pct" ? "%" : "px"})
                              </span>
                              <input
                                type="number"
                                step={unit === "pct" ? "0.5" : "1"}
                                min="0"
                                value={getDisplayValue(
                                  (zone as SafeZoneRectSpec)[key],
                                  axis
                                )}
                                onChange={(e) =>
                                  updateZoneNumeric(idx, key, e.target.value, axis)
                                }
                                className="w-full px-2 py-1 text-xs rounded border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-900 dark:text-white"
                              />
                            </label>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>

                {/* Live Safe Zone Preview */}
                <div className="flex flex-col items-center justify-center rounded-xl border border-slate-200 dark:border-white/10 bg-slate-900 p-4">
                  <div className="text-[11px] text-slate-400 mb-2">
                    Podgląd ({refDims.width}×{refDims.height})
                  </div>
                  <div
                    data-testid="safe-zone-preview"
                    style={aspectBoxStyle}
                    className="relative bg-slate-800 border border-slate-600 overflow-hidden"
                  >
                    {safeZones.map((zone, idx) =>
                      isMarginZone(zone) ? (
                        <div
                          key={idx}
                          style={{
                            top: `${zone.top_pct}%`,
                            bottom: `${zone.bottom_pct}%`,
                            left: `${zone.left_pct}%`,
                            right: `${zone.right_pct}%`,
                          }}
                          className="absolute border-2 border-dashed border-indigo-400 bg-indigo-500/10 pointer-events-none flex items-start justify-start p-0.5"
                        >
                          <span className="text-[9px] font-mono text-indigo-200 bg-indigo-900/80 px-1 rounded">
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
                          className="absolute border border-amber-400 bg-amber-500/20 pointer-events-none flex items-center justify-center"
                        >
                          <span className="text-[9px] font-mono text-amber-200 bg-amber-900/80 px-1 rounded truncate max-w-full">
                            {zone.name}
                          </span>
                        </div>
                      )
                    )}
                  </div>
                </div>
              </div>
            </div>
          )}

          {/* Footer actions */}
          <div className="flex items-center justify-between pt-3 border-t border-slate-200 dark:border-white/10">
            <button
              type="button"
              onClick={step === 1 ? onClose : () => setStep((s) => (s === 3 ? 2 : 1))}
              className="px-4 py-2 rounded-lg text-xs font-semibold text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-white/5"
            >
              {step === 1 ? "Anuluj" : "Wstecz"}
            </button>

            <div className="flex items-center gap-2">
              {step < 3 ? (
                <button
                  type="button"
                  onClick={handleNext}
                  className="px-4 py-2 rounded-lg text-xs font-bold bg-indigo-600 hover:bg-indigo-500 text-white"
                >
                  Dalej
                </button>
              ) : (
                <button
                  type="submit"
                  disabled={submitting}
                  className="px-4 py-2 rounded-lg text-xs font-bold bg-emerald-600 hover:bg-emerald-500 disabled:opacity-60 text-white"
                >
                  {submitting ? "Zapisywanie..." : isEditMode ? "Zapisz zmiany" : "Zapisz profil"}
                </button>
              )}
            </div>
          </div>
        </form>
      </div>
    </div>
  );
};

export default SpecProfileWizardModal;
