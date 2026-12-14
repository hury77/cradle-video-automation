// frontend/src/components/FileUpload.tsx
import React, { useState, useCallback, useRef, useEffect, useMemo } from "react";
import {
  CloudArrowUpIcon,
  FilmIcon,
  CheckCircleIcon,
  XCircleIcon,
  ArrowPathIcon,
  PlusIcon,
} from "@heroicons/react/24/outline";
import SpecProfileSelector from "./SpecProfileSelector";
import { compareApi } from "../services/api";
import { ProfileOption } from "../types";
import { translations, Language } from "../utils/translations";

interface UploadedFile {
  id: number;
  filename: string;
  original_name?: string;
  file_type: string;
  duration: number | null;
  width: number | null;
  height: number | null;
}

interface FileUploadProps {
  onJobCreated: () => void;
  lang?: Language;
}

export function extractLeadingCradleId(filename: string): string {
  const baseName = filename.replace(/^.*[\\/]/, "");
  const stem = baseName.replace(/\.[^/.]+$/, "");
  const match = stem.match(/^(\d{4,12})(?:[\s_\-.]|$)/);
  return match ? match[1] : "";
}

export function extractFilenameStem(filename: string): string {
  const baseName = filename.replace(/^.*[\\/]/, "");
  return baseName.replace(/\.[^/.]+$/, "").trim();
}

const FileUpload: React.FC<FileUploadProps> = ({ onJobCreated, lang = "PL" }) => {
  const t = translations[lang];
  const [isOpen, setIsOpen] = useState(false);
  const [jobMode, setJobMode] = useState<"pair" | "single">("pair");
  const [isDragging, setIsDragging] = useState(false);
  const [acceptanceFile, setAcceptanceFile] = useState<UploadedFile | null>(null);
  const [emissionFile, setEmissionFile] = useState<UploadedFile | null>(null);
  const [uploading, setUploading] = useState<"acceptance" | "emission" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [jobName, setJobName] = useState("");
  const [creatingJob, setCreatingJob] = useState(false);
  const [sensitivityLevel, setSensitivityLevel] = useState<"low" | "high">("high");
  const [specProfileId, setSpecProfileId] = useState("auto");
  const [expectedDurationS, setExpectedDurationS] = useState("");

  // Single Video QA optional metadata fields
  const [publisher, setPublisher] = useState("");
  const [clientName, setClientName] = useState("");
  const [cradleId, setCradleId] = useState("");
  const [cradleIdManuallyEdited, setCradleIdManuallyEdited] = useState(false);
  const [profiles, setProfiles] = useState<ProfileOption[]>([]);

  const acceptanceInputRef = useRef<HTMLInputElement>(null);
  const emissionInputRef = useRef<HTMLInputElement>(null);

  // Load spec profiles when modal opens to power Publisher <datalist> suggestions
  useEffect(() => {
    if (!isOpen) return;
    let active = true;
    compareApi
      .getSpecProfiles()
      .then((data) => {
        if (!active) return;
        setProfiles(Array.isArray(data) ? data : []);
      })
      .catch(() => {
        if (!active) return;
        setProfiles([]);
      });
    return () => {
      active = false;
    };
  }, [isOpen]);

  const publisherSuggestions = useMemo(() => {
    const set = new Set<string>();
    profiles.forEach((p) => {
      const pubTitle = p.metadata?.publisher_title?.trim();
      if (pubTitle) {
        set.add(pubTitle);
      }
    });
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [profiles]);

  const uploadFile = async (file: File, fileType: "acceptance" | "emission") => {
    setUploading(fileType);
    setError(null);

    const formData = new FormData();
    formData.append("file", file);
    formData.append("file_type", fileType);

    try {
      const response = await fetch("/api/v1/files/upload", {
        method: "POST",
        body: formData,
      });

      if (!response.ok) {
        const errorData = await response.json().catch(() => null);
        throw new Error(`Upload failed: ${errorData?.detail || response.statusText}`);
      }

      const data = await response.json();

      const uploadedFile: UploadedFile = {
        id: data.file_id ?? data.id,
        filename: data.filename || file.name,
        original_name: file.name,
        file_type: fileType,
        duration: null,
        width: null,
        height: null,
      };

      if (fileType === "acceptance") {
        setAcceptanceFile(uploadedFile);
      } else {
        setEmissionFile(uploadedFile);
        if (!cradleIdManuallyEdited) {
          const detectedId = extractLeadingCradleId(file.name);
          if (detectedId) {
            setCradleId(detectedId);
          }
        }
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Upload failed");
    } finally {
      setUploading(null);
    }
  };

  const handleDragEnter = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(true);
  }, []);

  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
  }, []);

  // Auto-fill Job Name from Acceptance File in pair mode
  useEffect(() => {
    if (jobMode === "pair" && acceptanceFile && !jobName) {
      const name = acceptanceFile.original_name || acceptanceFile.filename;
      setJobName(name.substring(0, 7));
    }
  }, [jobMode, acceptanceFile, jobName]);

  // Auto-detect Cradle ID if user switches to single mode after uploading emission file
  useEffect(() => {
    if (jobMode === "single" && emissionFile && !cradleId && !cradleIdManuallyEdited) {
      const rawName = emissionFile.original_name || emissionFile.filename;
      const detected = extractLeadingCradleId(rawName);
      if (detected) {
        setCradleId(detected);
      }
    }
  }, [jobMode, emissionFile, cradleId, cradleIdManuallyEdited]);

  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
  }, []);

  const handleDrop = (
    e: React.DragEvent,
    fileType: "acceptance" | "emission"
  ) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);

    const files = e.dataTransfer.files;
    if (files.length > 0) {
      uploadFile(files[0], fileType);
    }
  };

  const handleFileSelect = (
    e: React.ChangeEvent<HTMLInputElement>,
    fileType: "acceptance" | "emission"
  ) => {
    const files = e.target.files;
    if (files && files.length > 0) {
      uploadFile(files[0], fileType);
    }
  };

  const canSubmit =
    jobMode === "single"
      ? Boolean(emissionFile) && !creatingJob
      : Boolean(acceptanceFile && emissionFile) && !creatingJob;

  const createJob = async () => {
    if (jobMode === "single") {
      if (!emissionFile) {
        setError("Please upload a video file to inspect");
        return;
      }
    } else if (!acceptanceFile || !emissionFile) {
      setError("Please upload both acceptance and emission files");
      return;
    }

    setCreatingJob(true);
    setError(null);

    const parsedDuration = expectedDurationS.trim()
      ? Number(expectedDurationS)
      : undefined;

    let payload: Record<string, any>;

    if (jobMode === "single" && emissionFile) {
      const stem = extractFilenameStem(
        emissionFile.original_name || emissionFile.filename
      );
      payload = {
        job_name: stem || cradleId.trim() || `Single QA ${new Date().toLocaleString()}`,
        job_mode: "single",
        comparison_type: "single_qa",
        emission_file_id: emissionFile.id,
      };
      if (publisher.trim()) {
        payload.publisher = publisher.trim();
      }
      if (clientName.trim()) {
        payload.client_name = clientName.trim();
      }
      if (cradleId.trim()) {
        payload.cradle_id = cradleId.trim();
      }
    } else {
      payload = {
        job_name: jobName || `Comparison ${new Date().toLocaleString()}`,
        job_mode: "pair",
        acceptance_file_id: acceptanceFile!.id,
        emission_file_id: emissionFile!.id,
        comparison_type: "full",
        sensitivity_level: sensitivityLevel,
      };
    }

    if (specProfileId) {
      payload.spec_profile_id = specProfileId;
    }
    if (parsedDuration && !Number.isNaN(parsedDuration) && parsedDuration > 0) {
      payload.expected_duration_s = parsedDuration;
    }

    try {
      const response = await fetch("/api/v1/compare/", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
        },
        body: JSON.stringify(payload),
      });

      if (!response.ok) {
        const errorData = await response.json().catch(() => null);
        const errorDetail = errorData?.detail || response.statusText;
        throw new Error(`Failed to create job: ${JSON.stringify(errorDetail)}`);
      }

      resetForm();
      setIsOpen(false);
      onJobCreated();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create job");
    } finally {
      setCreatingJob(false);
    }
  };

  const resetForm = () => {
    setAcceptanceFile(null);
    setEmissionFile(null);
    setJobName("");
    setSensitivityLevel("high");
    setSpecProfileId("auto");
    setExpectedDurationS("");
    setPublisher("");
    setClientName("");
    setCradleId("");
    setCradleIdManuallyEdited(false);
    setError(null);
  };

  const formatDuration = (seconds: number | null) => {
    if (!seconds) return "N/A";
    const mins = Math.floor(seconds / 60);
    const secs = Math.floor(seconds % 60);
    return `${mins}:${secs.toString().padStart(2, "0")}`;
  };

  const renderDropZone = ({
    fileType,
    file,
    inputRef,
    customLabel,
    singleAccent = false,
  }: {
    fileType: "acceptance" | "emission";
    file: UploadedFile | null;
    inputRef: React.RefObject<HTMLInputElement | null>;
    customLabel?: string;
    singleAccent?: boolean;
  }) => {
    const isAcceptance = fileType === "acceptance";
    const bgColor = singleAccent
      ? "bg-indigo-50/70 dark:bg-indigo-950/30"
      : isAcceptance
      ? "bg-green-50"
      : "bg-red-50";
    const borderColor = singleAccent
      ? isDragging
        ? "border-indigo-500"
        : "border-indigo-300 dark:border-indigo-500/40"
      : isAcceptance
      ? isDragging
        ? "border-green-500"
        : "border-green-300"
      : isDragging
      ? "border-red-500"
      : "border-red-300";
    const iconColor = singleAccent
      ? "text-indigo-600 dark:text-cyan-400"
      : isAcceptance
      ? "text-green-500"
      : "text-red-500";
    const label =
      customLabel || (isAcceptance ? t.acceptanceVideo : t.emissionVideo);

    return (
      <div className="flex-1">
        <label className={`block text-sm font-bold mb-2 ${iconColor}`}>
          {label}
        </label>

        {file ? (
          <div className={`${bgColor} rounded-xl p-4 border-2 ${borderColor}`}>
            <div className="flex items-center justify-between">
              <div className="flex items-center space-x-3 min-w-0">
                <CheckCircleIcon className={`w-8 h-8 shrink-0 ${iconColor}`} />
                <div className="min-w-0">
                  <p className="font-bold text-slate-900 dark:text-white truncate max-w-[340px]">
                    {file.original_name || file.filename}
                  </p>
                  <p className="text-xs text-slate-500 dark:text-slate-400">
                    {file.width && file.height
                      ? `${file.width}x${file.height} • ${formatDuration(file.duration)}`
                      : `ID: ${file.id}`}
                  </p>
                </div>
              </div>
              <button
                type="button"
                onClick={() => {
                  if (isAcceptance) {
                    setAcceptanceFile(null);
                  } else {
                    setEmissionFile(null);
                    if (!cradleIdManuallyEdited) {
                      setCradleId("");
                    }
                  }
                }}
                className="p-2 hover:bg-white/80 dark:hover:bg-slate-800 rounded-lg transition-colors"
              >
                <XCircleIcon className="w-5 h-5 text-gray-400 hover:text-gray-600" />
              </button>
            </div>
          </div>
        ) : (
          <div
            onDragEnter={handleDragEnter}
            onDragOver={handleDragOver}
            onDragLeave={handleDragLeave}
            onDrop={(e) => handleDrop(e, fileType)}
            onClick={() => inputRef.current?.click()}
            data-testid={`dropzone-${singleAccent ? "single" : fileType}`}
            className={`
              ${bgColor} rounded-xl p-8 border-2 border-dashed ${borderColor}
              flex flex-col items-center justify-center cursor-pointer
              hover:border-opacity-100 transition-all min-h-[150px]
              ${uploading === fileType ? "opacity-50 pointer-events-none" : ""}
            `}
          >
            {uploading === fileType ? (
              <ArrowPathIcon className={`w-10 h-10 ${iconColor} animate-spin`} />
            ) : (
              <>
                <CloudArrowUpIcon className={`w-10 h-10 ${iconColor} mb-2`} />
                <p className="text-sm text-slate-700 dark:text-slate-300 text-center">
                  <span className="font-semibold">Click to upload</span> or drag & drop
                </p>
                <p className="text-xs text-slate-400 mt-1 font-semibold">
                  MP4, MOV, MXF, GIF, ZIP
                </p>
              </>
            )}
          </div>
        )}

        <input
          ref={inputRef}
          type="file"
          data-testid={`file-input-${singleAccent ? "single" : fileType}`}
          accept="video/*,image/gif,.gif,.mp4,.mov,.mxf,.zip"
          className="hidden"
          onChange={(e) => handleFileSelect(e, fileType)}
        />
      </div>
    );
  };

  return (
    <>
      {/* Upload Button */}
      <button
        type="button"
        data-testid="open-upload-modal-btn"
        onClick={() => setIsOpen(true)}
        className="inline-flex items-center px-4 py-2.5 bg-gradient-to-r from-blue-500 to-blue-600 text-white font-medium rounded-xl hover:from-blue-600 hover:to-blue-700 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500 shadow-lg shadow-blue-500/25 transition-all"
      >
        <PlusIcon className="w-5 h-5 mr-2" />
        {t.newComparisonBtn}
      </button>

      {/* Modal */}
      {isOpen && (
        <div className="fixed inset-0 z-50 overflow-y-auto">
          <div className="flex items-center justify-center min-h-screen px-4 pt-4 pb-20 text-center">
            {/* Backdrop */}
            <div
              className="fixed inset-0 bg-gray-900/60 backdrop-blur-sm transition-opacity"
              onClick={() => setIsOpen(false)}
            />

            {/* Modal Panel */}
            <div className="relative bg-white dark:bg-[#161824] rounded-2xl shadow-2xl border border-slate-200 dark:border-white/10 max-w-2xl w-full p-6 text-left transform transition-all">
              <div className="flex items-center justify-between mb-5">
                <div className="flex items-center space-x-3">
                  <div className="p-2.5 bg-indigo-100 dark:bg-indigo-950/60 rounded-xl">
                    <FilmIcon className="w-6 h-6 text-indigo-600 dark:text-cyan-400" />
                  </div>
                  <div>
                    <h3 className="text-xl font-black text-slate-900 dark:text-white">
                      {jobMode === "single" ? t.modalTitleSingle : t.modalTitlePair}
                    </h3>
                    <p className="text-xs font-bold text-slate-500 dark:text-slate-400">
                      {jobMode === "single" ? t.modalSubtitleSingle : t.modalSubtitlePair}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={() => setIsOpen(false)}
                  className="p-2 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-lg transition-colors"
                >
                  <XCircleIcon className="w-6 h-6 text-slate-400 dark:text-slate-500" />
                </button>
              </div>

              {/* Job Mode Toggle: Pair vs Single Video (Spec + QA) */}
              <div
                role="tablist"
                aria-label="Job Mode"
                className="grid grid-cols-2 gap-2 p-1.5 mb-6 rounded-xl bg-slate-100 dark:bg-[#10121b] border border-slate-200 dark:border-white/10"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={jobMode === "pair"}
                  data-testid="mode-pair-btn"
                  onClick={() => {
                    setJobMode("pair");
                    setError(null);
                  }}
                  className={`py-2.5 px-3 rounded-lg text-xs font-black transition-all ${
                    jobMode === "pair"
                      ? "bg-white dark:bg-[#1d2030] text-indigo-700 dark:text-cyan-300 shadow-sm border border-slate-200/80 dark:border-white/10"
                      : "text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white"
                  }`}
                >
                  {t.modePairComparison}
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={jobMode === "single"}
                  data-testid="mode-single-btn"
                  onClick={() => {
                    setJobMode("single");
                    setError(null);
                  }}
                  className={`py-2.5 px-3 rounded-lg text-xs font-black transition-all ${
                    jobMode === "single"
                      ? "bg-white dark:bg-[#1d2030] text-indigo-700 dark:text-cyan-300 shadow-sm border border-slate-200/80 dark:border-white/10"
                      : "text-slate-600 dark:text-slate-400 hover:text-slate-900 dark:hover:text-white"
                  }`}
                >
                  {t.modeSingleVideoQa}
                </button>
              </div>

              {/* Sensitivity Level (Pair Mode Only) */}
              {jobMode === "pair" && (
                <div className="mb-6">
                  <label className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-2">
                    Sensitivity Level
                  </label>
                  <div className="grid grid-cols-2 gap-4">
                    <button
                      type="button"
                      onClick={() => setSensitivityLevel("low")}
                      className={`p-3 rounded-xl border-2 text-left transition-all ${
                        sensitivityLevel === "low"
                          ? "border-emerald-500 bg-emerald-50 dark:bg-emerald-950/40"
                          : "border-slate-200 dark:border-white/10 bg-slate-50 dark:bg-[#12131c] hover:border-slate-300"
                      }`}
                    >
                      <div className="flex items-center mb-1">
                        <span className="w-2 h-2 rounded-full bg-emerald-500 mr-2"></span>
                        <span className="font-bold text-slate-900 dark:text-white text-xs">
                          Low
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-500 dark:text-slate-400 font-medium">
                        Quick check
                      </p>
                    </button>
                    <button
                      type="button"
                      onClick={() => setSensitivityLevel("high")}
                      className={`p-3 rounded-xl border-2 text-left transition-all ${
                        sensitivityLevel === "high"
                          ? "border-rose-500 bg-rose-50 dark:bg-rose-950/40"
                          : "border-slate-200 dark:border-white/10 bg-slate-50 dark:bg-[#12131c] hover:border-slate-300"
                      }`}
                    >
                      <div className="flex items-center mb-1">
                        <span className="w-2 h-2 rounded-full bg-rose-500 mr-2"></span>
                        <span className="font-bold text-slate-900 dark:text-white text-xs">
                          High
                        </span>
                      </div>
                      <p className="text-[11px] text-slate-500 dark:text-slate-400 font-medium">
                        Critical QA
                      </p>
                    </button>
                  </div>
                </div>
              )}

              {/* Upload Areas */}
              {jobMode === "pair" ? (
                <div className="flex space-x-4 mb-6">
                  {renderDropZone({
                    fileType: "acceptance",
                    file: acceptanceFile,
                    inputRef: acceptanceInputRef,
                    customLabel: "Acceptance Video",
                  })}
                  {renderDropZone({
                    fileType: "emission",
                    file: emissionFile,
                    inputRef: emissionInputRef,
                    customLabel: "Emission Video",
                  })}
                </div>
              ) : (
                <div className="mb-5">
                  {renderDropZone({
                    fileType: "emission",
                    file: emissionFile,
                    inputRef: emissionInputRef,
                    customLabel: t.videoFileToInspect,
                    singleAccent: true,
                  })}
                </div>
              )}

              {/* Spec QA Profile Selector */}
              <div className="mb-5">
                <SpecProfileSelector
                  profileId={specProfileId}
                  expectedDurationS={expectedDurationS}
                  onProfileChange={setSpecProfileId}
                  onExpectedDurationChange={setExpectedDurationS}
                  disabled={creatingJob}
                />
              </div>

              {/* Optional Metadata Fields (Single Video QA Mode) */}
              {jobMode === "single" && (
                <div className="mb-6 grid grid-cols-1 sm:grid-cols-3 gap-3 p-4 rounded-xl border border-slate-200 dark:border-white/10 bg-slate-50 dark:bg-[#12131c]">
                  <div>
                    <label
                      htmlFor="single-qa-publisher"
                      className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1.5"
                    >
                      {t.publisherFieldLabel}
                    </label>
                    <input
                      id="single-qa-publisher"
                      data-testid="single-publisher-input"
                      type="text"
                      list="single-qa-publishers-list"
                      value={publisher}
                      onChange={(e) => setPublisher(e.target.value)}
                      placeholder={t.publisherPlaceholder}
                      disabled={creatingJob}
                      className="block w-full px-3 py-2 text-xs rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                    <datalist id="single-qa-publishers-list">
                      {publisherSuggestions.map((pubName) => (
                        <option key={pubName} value={pubName} />
                      ))}
                    </datalist>
                  </div>

                  <div>
                    <label
                      htmlFor="single-qa-client"
                      className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1.5"
                    >
                      {t.clientFieldLabel}
                    </label>
                    <input
                      id="single-qa-client"
                      data-testid="single-client-input"
                      type="text"
                      value={clientName}
                      onChange={(e) => setClientName(e.target.value)}
                      placeholder={t.clientPlaceholder}
                      disabled={creatingJob}
                      className="block w-full px-3 py-2 text-xs rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="single-qa-cradle-id"
                      className="block text-xs font-bold text-slate-700 dark:text-slate-200 mb-1.5"
                    >
                      {t.cradleIdFieldLabel}
                    </label>
                    <input
                      id="single-qa-cradle-id"
                      data-testid="single-cradle-id-input"
                      type="text"
                      value={cradleId}
                      onChange={(e) => {
                        setCradleId(e.target.value);
                        setCradleIdManuallyEdited(true);
                      }}
                      placeholder={t.cradleIdPlaceholder}
                      disabled={creatingJob}
                      className="block w-full px-3 py-2 text-xs rounded-lg border border-slate-300 dark:border-white/10 bg-white dark:bg-[#161824] text-slate-900 dark:text-white focus:outline-none focus:ring-2 focus:ring-indigo-500"
                    />
                  </div>
                </div>
              )}

              {/* Error Message */}
              {error && (
                <div className="mb-4 p-3 bg-rose-50 dark:bg-rose-950/40 border border-rose-200 dark:border-rose-900/40 rounded-xl text-rose-700 dark:text-rose-300 text-xs font-bold">
                  {error}
                </div>
              )}

              {/* Actions */}
              <div className="flex justify-between">
                <button
                  type="button"
                  onClick={resetForm}
                  className="px-4 py-2.5 text-xs font-bold text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-slate-800 rounded-xl transition-colors"
                >
                  Reset
                </button>
                <div className="flex space-x-3">
                  <button
                    type="button"
                    onClick={() => setIsOpen(false)}
                    className="px-4 py-2.5 border border-slate-200 dark:border-white/10 text-xs font-bold text-slate-700 dark:text-slate-200 rounded-xl hover:bg-slate-100 dark:hover:bg-slate-800 transition-colors"
                  >
                    {t.cancelBtn}
                  </button>
                  <button
                    type="button"
                    data-testid="submit-create-job-btn"
                    onClick={createJob}
                    disabled={!canSubmit}
                    className={`
                      px-6 py-2.5 rounded-xl text-xs font-black uppercase tracking-wider transition-all
                      ${
                        canSubmit
                          ? "bg-gradient-to-r from-[#350F9C] to-[#4960E6] text-white hover:opacity-90 shadow-md"
                          : "bg-slate-200 dark:bg-slate-800 text-slate-400 dark:text-slate-500 cursor-not-allowed"
                      }
                    `}
                  >
                    {creatingJob ? (
                      <span className="flex items-center">
                        <ArrowPathIcon className="w-4 h-4 mr-2 animate-spin" />
                        Creating...
                      </span>
                    ) : jobMode === "single" ? (
                      t.startSingleQaBtn
                    ) : (
                      t.startComparisonBtn
                    )}
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
};

export default FileUpload;
