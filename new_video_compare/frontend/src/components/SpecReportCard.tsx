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
import { Language, translations } from "../utils/translations";
import {
  translateSpecCheckDescription,
  translateSpecCheckLabel,
  translateSpecFlag,
  translateSpecSkipReason,
  translateSpecSourceLabel,
  translateSpecStatusLabel,
  translateSpecSummary,
} from "../utils/reportTranslations";

interface SpecReportCardProps {
  report?: HumanVerdictReport | null;
  skipReason?: string | null;
  lang?: Language;
}

const VERDICT_STYLES: Record<
  HumanVerdictReport["verdict"],
  { badge: string; border: string; bg: string }
> = {
  PASS: {
    badge: "bg-emerald-100 text-emerald-800 dark:bg-emerald-950/70 dark:text-emerald-300 border-emerald-300 dark:border-emerald-800 print:border-emerald-400",
    border: "border-emerald-200 dark:border-emerald-900/50 print:border-emerald-300",
    bg: "bg-emerald-50/40 dark:bg-emerald-950/15",
  },
  FAIL: {
    badge: "bg-rose-100 text-rose-800 dark:bg-rose-950/70 dark:text-rose-300 border-rose-300 dark:border-rose-800 print:border-rose-400",
    border: "border-rose-200 dark:border-rose-900/50 print:border-rose-300",
    bg: "bg-rose-50/40 dark:bg-rose-950/15",
  },
  REVIEW: {
    badge: "bg-amber-100 text-amber-800 dark:bg-amber-950/70 dark:text-amber-300 border-amber-300 dark:border-amber-800 print:border-amber-400",
    border: "border-amber-200 dark:border-amber-900/50 print:border-amber-300",
    bg: "bg-amber-50/40 dark:bg-amber-950/15",
  },
  NOT_APPLICABLE: {
    badge: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300 border-slate-300 dark:border-slate-700 print:border-slate-400",
    border: "border-slate-200 dark:border-white/10 print:border-slate-300",
    bg: "bg-white dark:bg-[#161824]",
  },
  NO_PROFILE: {
    badge: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-300 border-slate-300 dark:border-slate-700 print:border-slate-400",
    border: "border-slate-200 dark:border-white/10 print:border-slate-300",
    bg: "bg-white dark:bg-[#161824]",
  },
  ERROR: {
    badge: "bg-rose-100 text-rose-800 dark:bg-rose-950/70 dark:text-rose-300 border-rose-300 dark:border-rose-800 print:border-rose-400",
    border: "border-rose-200 dark:border-rose-900/50 print:border-rose-300",
    bg: "bg-rose-50/30 dark:bg-rose-950/10",
  },
};

const VERBOSE_CHECK_PREFIXES = [
  "Parametr spełnia wymóg specyfikacji profilu (",
  "Wartość parametru przekracza limit lub nie spełnia wymogu specyfikacji profilu (",
  "Parametr spełnia wymóg ze zlecenia produkcyjnego (",
  "Wartość parametru nie spełnia wymogu ze zlecenia produkcyjnego (",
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

const CheckItemRow: React.FC<{
  item: HumanCheckItem;
  tone: "fail" | "review" | "pass" | "info";
  lang: Language;
}> = ({ item, tone, lang }) => {
  const toneClasses = {
    fail: "bg-rose-50 dark:bg-rose-950/30 border-rose-200 dark:border-rose-900/40 print:border-rose-300",
    review: "bg-amber-50 dark:bg-amber-950/30 border-amber-200 dark:border-amber-900/40 print:border-amber-300",
    pass: "bg-emerald-50/60 dark:bg-emerald-950/20 border-emerald-200/70 dark:border-emerald-900/30 print:border-emerald-300",
    info: "bg-slate-50 dark:bg-[#12131c] border-slate-200 dark:border-white/10 print:border-slate-300",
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
    <div className={`rounded-xl border p-3 break-inside-avoid page-break-inside-avoid ${toneClasses}`}>
      <div className="flex items-start space-x-2.5">
        <Icon className={`w-5 h-5 mt-0.5 flex-shrink-0 ${iconColor}`} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-sm font-bold text-slate-900 dark:text-white">
              {translateSpecCheckLabel(item.label, lang)}
            </span>
            <span className="text-[11px] font-semibold text-slate-500 dark:text-slate-400">
              {translateSpecSourceLabel(item.source_label, lang)}
            </span>
          </div>
          <p className="mt-1 text-xs text-slate-700 dark:text-slate-300 leading-relaxed">
            {translateSpecCheckDescription(
              cleanCheckItemMessage(
                item.description ?? (item as { message?: string }).message
              ),
              lang
            )}
          </p>
        </div>
      </div>
    </div>
  );
};

const SpecReportCard: React.FC<SpecReportCardProps> = ({
  report,
  skipReason,
  lang = "PL",
}) => {
  const [showPassed, setShowPassed] = useState(false);

  if (!report) {
    return (
      <div
        className="mt-6 mx-auto max-w-7xl rounded-2xl shadow-lg print:shadow-none border p-6 transition-colors border-amber-200 dark:border-amber-900/50 print:border-amber-300 bg-amber-50/40 dark:bg-amber-950/15 break-inside-avoid page-break-inside-avoid"
        data-testid="spec-report-card-skipped"
      >
        <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 pb-3 border-b border-amber-200/70 dark:border-amber-900/40">
          <div className="flex flex-wrap items-center gap-2.5">
            <h3 className="text-base font-black text-slate-900 dark:text-white tracking-tight">
              {lang === "EN"
                ? "Technical Specification Report (Emission) — Skipped"
                : "Raport specyfikacji technicznej (emisja) — Pominięto"}
            </h3>
            <span className="inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-bold border bg-amber-100 text-amber-800 dark:bg-amber-950/70 dark:text-amber-300 border-amber-300 dark:border-amber-800">
              {lang === "EN" ? "SKIPPED" : "POMINIĘTO"}
            </span>
          </div>
        </div>
        <div className="mt-3 flex items-start gap-2.5 text-sm text-slate-700 dark:text-slate-300">
          <ExclamationTriangleIcon className="w-5 h-5 mt-0.5 flex-shrink-0 text-amber-600 dark:text-amber-400" />
          <p>{translateSpecSkipReason(skipReason, lang)}</p>
        </div>
      </div>
    );
  }

  const style = VERDICT_STYLES[report.verdict] || VERDICT_STYLES.NO_PROFILE;
  const rawSourceUrl =
    report.source_url ||
    (report as { profile?: { source_url?: string | null } }).profile?.source_url ||
    "";
  const safeSourceUrl = (() => {
    const trimmed = rawSourceUrl.trim();
    if (!/^https?:\/\//i.test(trimmed) || /todo/i.test(trimmed)) {
      return null;
    }
    try {
      const host = new URL(trimmed).hostname.toLowerCase();
      if (
        !host ||
        ["example.com", "example.org", "example.net", "localhost", "127.0.0.1", "0.0.0.0"].includes(host) ||
        host.endsWith(".example.com") ||
        host.endsWith(".example.org") ||
        host.endsWith(".example.net") ||
        host.endsWith(".localhost") ||
        host.endsWith(".local")
      ) {
        return null;
      }
      return trimmed;
    } catch {
      return null;
    }
  })();
  const isBaselineTemplate =
    report.profile_source_type === "inferred_campaign_baseline" && !safeSourceUrl;
  const visibleFlags = (report.flags || []).filter(
    (flag) =>
      flag.code !== "SPEC_HASH_UNVERIFIED" &&
      flag.label !== "Niezweryfikowano źródła specyfikacji"
  );

  return (
    <div
      className={`mt-6 mx-auto max-w-7xl rounded-2xl shadow-lg print:shadow-none border p-6 transition-colors ${style.border} ${style.bg}`}
      data-testid="spec-report-card"
    >
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-3 pb-4 border-b border-slate-200/80 dark:border-white/10">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h3 className="text-base font-black text-slate-900 dark:text-white tracking-tight">
              {lang === "EN"
                ? "Technical Specification Report (Emission)"
                : "Raport specyfikacji technicznej (emisja)"}
            </h3>
            <span
              className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-bold border ${style.badge}`}
            >
              {translateSpecStatusLabel(report.status_label, report.verdict, lang)}
            </span>
            {safeSourceUrl && (
              <a
                href={safeSourceUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-semibold text-indigo-600 dark:text-indigo-400 hover:text-indigo-700 dark:hover:text-indigo-300 hover:underline bg-indigo-50/70 dark:bg-indigo-950/40 border border-indigo-200/80 dark:border-indigo-800/60 transition-colors"
              >
                {lang === "EN" ? "Specification Source ↗" : "Źródło specyfikacji ↗"}
              </a>
            )}
            {isBaselineTemplate && (
              <span
                data-testid="spec-baseline-template-badge"
                className="inline-flex items-center px-2 py-0.5 rounded-md text-[11px] font-semibold text-amber-800 dark:text-amber-300 bg-amber-50/80 dark:bg-amber-950/40 border border-amber-300/80 dark:border-amber-800/60"
              >
                {translations[lang].specBaselineBadge}
              </span>
            )}
          </div>
          {report.profile_id && (
            <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
              {lang === "EN" ? "Profile:" : "Profil:"}{" "}
              <strong className="font-mono">{report.profile_id}</strong>
              {report.profile_description ? ` — ${report.profile_description}` : ""}
            </p>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-3 text-xs font-bold">
          <span className="whitespace-nowrap text-rose-600 dark:text-rose-400">
            {lang === "EN" ? "Errors" : "Błędy"}: {report.failed_items.length}
          </span>
          <span className="whitespace-nowrap text-amber-600 dark:text-amber-400">
            {lang === "EN" ? "To Review" : "Do weryfikacji"}: {report.review_items.length}
          </span>
          <span className="whitespace-nowrap text-emerald-600 dark:text-emerald-400">
            {lang === "EN" ? "Passed" : "Zaliczone"}: {report.passed_items.length}
          </span>
        </div>
      </div>

      <p className="mt-3 text-sm font-medium text-slate-800 dark:text-slate-200">
        {translateSpecSummary(report.summary, lang)}
      </p>

      {visibleFlags.length > 0 && (
        <div className="mt-4 space-y-2">
          {visibleFlags.map((rawFlag) => {
            const flag = translateSpecFlag(rawFlag, lang);
            return (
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
            );
          })}
        </div>
      )}

      {report.failed_items.length > 0 && (
        <div className="mt-5">
          <h4 className="text-xs font-black uppercase tracking-wider text-rose-700 dark:text-rose-300 mb-2.5">
            {lang === "EN" ? "Failed Checks" : "Niezgodności"} ({report.failed_items.length})
          </h4>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2" data-testid="spec-failed-list">
            {report.failed_items.map((item) => (
              <CheckItemRow key={item.rule_id} item={item} tone="fail" lang={lang} />
            ))}
          </div>
        </div>
      )}

      {report.review_items.length > 0 && (
        <div className="mt-5">
          <h4 className="text-xs font-black uppercase tracking-wider text-amber-700 dark:text-amber-300 mb-2.5">
            {lang === "EN" ? "Manual Review Required" : "Wymagają ręcznej weryfikacji"} ({report.review_items.length})
          </h4>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-2" data-testid="spec-review-list">
            {report.review_items.map((item) => (
              <CheckItemRow key={item.rule_id} item={item} tone="review" lang={lang} />
            ))}
          </div>
        </div>
      )}

      {report.passed_items.length > 0 && (
        <div className="mt-5">
          <button
            type="button"
            onClick={() => setShowPassed((prev) => !prev)}
            className="w-full flex items-center justify-between px-3.5 py-2.5 rounded-xl bg-slate-100/80 dark:bg-[#12131c] hover:bg-slate-200/70 dark:hover:bg-slate-800/70 border border-slate-200 dark:border-white/10 print:border-slate-300 text-xs font-bold text-slate-700 dark:text-slate-200 transition-colors"
          >
            <span>
              {lang === "EN" ? "Passed Checks" : "Zaliczone kontrole"} ({report.passed_items.length})
            </span>
            {showPassed ? (
              <ChevronUpIcon className="w-4 h-4 print:hidden" />
            ) : (
              <ChevronDownIcon className="w-4 h-4 print:hidden" />
            )}
          </button>
          <div
            data-testid="spec-passed-list"
            className={`mt-2.5 ${
              showPassed ? "grid grid-cols-1 md:grid-cols-2 gap-2" : "hidden"
            } print:grid print:grid-cols-1 md:print:grid-cols-2 print:gap-2`}
          >
            {report.passed_items.map((item) => (
              <CheckItemRow key={item.rule_id} item={item} tone="pass" lang={lang} />
            ))}
          </div>
        </div>
      )}
    </div>
  );
};

export default SpecReportCard;
