import React, { useState } from "react";
import {
  CheckCircleIcon,
  ChevronDownIcon,
  ChevronUpIcon,
  ExclamationTriangleIcon,
  InformationCircleIcon,
  XCircleIcon,
} from "@heroicons/react/24/outline";
import { HumanCheckItem, HumanVerdictReport } from "../types";

interface SpecReportCardProps {
  report?: HumanVerdictReport | null;
  skipReason?: string | null;
}

const VERDICT_STYLES: Record<
  HumanVerdictReport["verdict"],
  { badge: string; border: string; bg: string }
> = {
  PASS: {
    badge: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/70 dark:text-emerald-300 border-emerald-300 dark:border-emerald-800",
    border: "border-emerald-200 dark:border-emerald-900/50",
    bg: "bg-emerald-50/40 dark:bg-emerald-950/15",
  },
  FAIL: {
    badge: "bg-rose-100 text-rose-800 dark:bg-rose-950/70 dark:text-rose-300 border-rose-300 dark:border-rose-800",
    border: "border-rose-200 dark:border-rose-900/50",
    bg: "bg-rose-50/40 dark:bg-rose-950/15",
  },
  REVIEW: {
    badge: "bg-amber-100 text-amber-800 dark:bg-amber-950/70 dark:text-amber-300 border-amber-300 dark:border-amber-800",
    border: "border-amber-200 dark:border-amber-900/50",
    bg: "bg-amber-50/40 dark:bg-amber-950/15",
  },
  NOT_APPLICABLE: {
    badge: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300 border-slate-300 dark:border-slate-700",
    border: "border-slate-200 dark:border-white/10",
    bg: "bg-white dark:bg-[#161824]",
  },
  NO_PROFILE: {
    badge: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300 border-slate-300 dark:border-slate-700",
    border: "border-slate-200 dark:border-white/10",
    bg: "bg-white dark:bg-[#161824]",
  },
  ERROR: {
    badge: "bg-rose-100 text-rose-800 dark:bg-rose-950/70 dark:text-rose-300 border-rose-300 dark:border-rose-800",
    border: "border-rose-200 dark:border-rose-900/50",
    bg: "bg-rose-50/30 dark:bg-rose-950/10",
  },
};

const VERBOSE_CHECK_PREFIXES = [
  "Parametr spełnia wymóg specyfikacji profilu (",
  "Wartość parametru przekracza limit lub nie spełnia wymogu specyfikacji profilu (",
];

export const cleanCheckItemMessage = (raw?: string | null): string => {
  const text = (raw ?? "").trim();
  for (const prefix of VERBOSE_CHECK_PREFIXES) {
    if (text.startsWith(prefix)) {
      const inner = text.slice(prefix.length);
      if (inner.endsWith(").")) {
        return inner.slice(0, -2).trim();
      }
      if (inner.endsWith(")")) {
        return inner.slice(0, -1).trim();
      }
    }
  }
  return raw ?? "";
};

const CheckItemRow: React.FC<{ item: HumanCheckItem; tone: "fail" | "review" | "pass" | "info" }> = ({
  item,
  tone,
}) => {
  const toneClasses = {
    fail: "bg-rose-50 dark:bg-rose-950/30 border-rose-200 dark:border-rose-900/40",
    review: "bg-amber-50 dark:bg-amber-950/30 border-amber-200 dark:border-amber-900/40",
    pass: "bg-emerald-50/60 dark:bg-emerald-950/20 border-emerald-200/70 dark:border-emerald-900/30",
    info: "bg-slate-50 dark:bg-[#12131c] border-slate-200 dark:border-white/10",
  }[tone];

  const Icon = {
    fail: XCircleIcon,
    review: ExclamationTriangleIcon,
    pass: CheckCircleIcon,
    info: InformationCircleIcon,
  }[tone];

  const iconColor = {
    fail: "text-rose-600 dark:text-rose-400",
    review: "text-amber-600 dark:text-amber-400",
    pass: "text-emerald-600 dark:text-emerald-400",
    info: "text-slate-500 dark:text-slate-400",
  }[tone];

  return (
    <div className={`rounded-xl border p-3 ${toneClasses}`}>
      <div className="flex items-start space-x-2.5">
        <Icon className={`w-5 h-5 mt-0.5 flex-shrink-0 ${iconColor}`} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-sm font-bold text-slate-900 dark:text-white">
              {item.label}
            </span>
            <span className="text-[11px] font-semibold text-slate-500 dark:text-slate-400">
              {item.source_label}
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-700 dark:text-slate-300 leading-relaxed">
            {cleanCheckItemMessage(
              item.description ?? (item as { message?: string }).message
            )}
          </p>
        </div>
      </div>
    </div>
  );
};

const SpecReportCard: React.FC<SpecReportCardProps> = ({ report, skipReason }) => {
  const [showPassed, setShowPassed] = useState(false);

  if (!report) {
    return (
      <div
        className="mt-6 mx-auto max-w-7xl rounded-2xl shadow-lg border p-6 transition-colors border-amber-200 dark:border-amber-900/50 bg-amber-50/40 dark:bg-amber-950/15"
        data-testid="spec-report-card-skipped"
      >
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 pb-3 border-b border-amber-200/70 dark:border-amber-900/40">
          <div className="flex flex-wrap items-center gap-2.5">
            <h3 className="text-base font-black text-slate-900 dark:text-white tracking-tight">
              Raport specyfikacji technicznej (emisja) — Pominięto
            </h3>
            <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-bold border bg-amber-100 text-amber-800 dark:bg-amber-950/70 dark:text-amber-300 border-amber-300 dark:border-amber-800">
              POMINIĘTO
            </span>
          </div>
        </div>
        <div className="mt-3 flex items-start gap-2.5 text-sm text-slate-700 dark:text-slate-300">
          <ExclamationTriangleIcon className="w-5 h-5 mt-0.5 flex-shrink-0 text-amber-600 dark:text-amber-400" />
          <p>
            {skipReason ||
              "Nie dopasowano automatycznie profilu specyfikacji technicznej dla tego pliku emisji."}
          </p>
        </div>
      </div>
    );
  }

  const style = VERDICT_STYLES[report.verdict] || VERDICT_STYLES.NO_PROFILE;
  const rawSourceUrl =
    report.source_url ||
    (report as { profile?: { source_url?: string | null } }).profile?.source_url ||
    "";
  const safeSourceUrl = /^https?:\/\//i.test(rawSourceUrl.trim())
    ? rawSourceUrl.trim()
    : null;
  const visibleFlags = (report.flags || []).filter(
    (flag) =>
      flag.code !== "SPEC_HASH_UNVERIFIED" &&
      flag.label !== "Niezweryfikowano źródła specyfikacji"
  );

  return (
    <div
      className={`mt-6 mx-auto max-w-7xl rounded-2xl shadow-lg border p-6 transition-colors ${style.border} ${style.bg}`}
      data-testid="spec-report-card"
    >
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 pb-4 border-b border-slate-200/80 dark:border-white/10">
        <div>
          <div className="flex flex-wrap items-center gap-2.5">
            <h3 className="text-base font-black text-slate-900 dark:text-white tracking-tight">
              Raport specyfikacji technicznej (emisja)
            </h3>
            <span
              className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-bold border ${style.badge}`}
            >
              {report.status_label}
            </span>
            {safeSourceUrl && (
              <a
                href={safeSourceUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-semibold text-indigo-600 dark:text-indigo-400 hover:text-indigo-700 dark:hover:text-indigo-300 hover:underline bg-indigo-50/70 dark:bg-indigo-950/40 border border-indigo-200/80 dark:border-indigo-800/60 transition-colors"
              >
                Źródło specyfikacji ↗
              </a>
            )}
          </div>
          {report.profile_id && (
            <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
              Profil: <strong className="font-mono">{report.profile_id}</strong>
              {report.profile_description ? ` — ${report.profile_description}` : ""}
            </p>
          )}
        </div>
        <div className="flex items-center gap-3 text-xs font-bold">
          <span className="text-rose-600 dark:text-rose-400">
            Błędy: {report.failed_items.length}
          </span>
          <span className="text-amber-600 dark:text-amber-400">
            Do weryfikacji: {report.review_items.length}
          </span>
          <span className="text-emerald-600 dark:text-emerald-400">
            Zaliczone: {report.passed_items.length}
          </span>
        </div>
      </div>

      <p className="mt-3 text-sm font-medium text-slate-800 dark:text-slate-200">
        {report.summary}
      </p>

      {visibleFlags.length > 0 && (
        <div className="mt-4 space-y-2">
          {visibleFlags.map((flag) => (
            <div
              key={flag.code}
              className={`rounded-xl border px-3.5 py-2.5 text-xs ${
                flag.blocking
                  ? "bg-amber-50 dark:bg-amber-950/40 border-amber-300 dark:border-amber-800 text-amber-900 dark:text-amber-200"
                  : "bg-slate-50 dark:bg-[#12131c] border-slate-200 dark:border-white/10 text-slate-700 dark:text-slate-300"
              }`}
            >
              <div className="font-bold">{flag.label}</div>
              <div className="mt-0.5 opacity-90">{flag.description}</div>
            </div>
          ))}
        </div>
      )}

      {report.failed_items.length > 0 && (
        <div className="mt-5">
          <h4 className="text-xs font-black uppercase tracking-wider text-rose-700 dark:text-rose-300 mb-2.5">
            Niezgodności ({report.failed_items.length})
          </h4>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2" data-testid="spec-failed-list">
            {report.failed_items.map((item) => (
              <CheckItemRow key={item.rule_id} item={item} tone="fail" />
            ))}
          </div>
        </div>
      )}

      {report.review_items.length > 0 && (
        <div className="mt-5">
          <h4 className="text-xs font-black uppercase tracking-wider text-amber-700 dark:text-amber-300 mb-2.5">
            Wymagają ręcznej weryfikacji ({report.review_items.length})
          </h4>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2" data-testid="spec-review-list">
            {report.review_items.map((item) => (
              <CheckItemRow key={item.rule_id} item={item} tone="review" />
            ))}
          </div>
        </div>
      )}

      {report.passed_items.length > 0 && (
        <div className="mt-5">
          <button
            type="button"
            onClick={() => setShowPassed((prev) => !prev)}
            className="w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl bg-slate-100/80 dark:bg-[#12131c] hover:bg-slate-200/70 dark:hover:bg-slate-800/70 border border-slate-200 dark:border-white/10 text-xs font-bold text-slate-700 dark:text-slate-200 transition-colors"
          >
            <span>Zaliczone kontrole ({report.passed_items.length})</span>
            {showPassed ? (
              <ChevronUpIcon className="w-4 h-4" />
            ) : (
              <ChevronDownIcon className="w-4 h-4" />
            )}
          </button>
          {showPassed && (
            <div className="mt-2.5 grid grid-cols-1 md:grid-cols-2 gap-2">
              {report.passed_items.map((item) => (
                <CheckItemRow key={item.rule_id} item={item} tone="pass" />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default SpecReportCard;
