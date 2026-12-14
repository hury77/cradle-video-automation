// frontend/src/components/Dashboard.tsx
import React, { useState, useEffect } from "react";
import {
  PlayIcon,
  PauseIcon,
  TrashIcon,
  EyeIcon,
  ClockIcon,
  CheckCircleIcon,
  XCircleIcon,
  SparklesIcon,
  FilmIcon,
  DocumentTextIcon,
  ArrowPathIcon,
  CircleStackIcon,
  ChartBarIcon,
  UserGroupIcon,
  BoltIcon
} from "@heroicons/react/24/outline";

import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Title,
  Tooltip,
  Legend,
  Filler
} from 'chart.js';
import { Line } from 'react-chartjs-2';

import { ComparisonJob, ProfileOption } from "../types";
import { compareApi, DashboardStats } from "../services/api";
import FileUpload from "./FileUpload";
import SpecProfileWizardModal from "./SpecProfileWizardModal";
import SpecProfilesBrowserModal from "./SpecProfilesBrowserModal";
import { translations, Language } from "../utils/translations";

ChartJS.register(
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Title,
  Tooltip,
  Legend,
  Filler
);

const JobTimer: React.FC<{ startedAt?: string }> = ({ startedAt }) => {
  const [elapsed, setElapsed] = useState<number>(0);

  useEffect(() => {
    if (!startedAt) return;
    const dateStr = startedAt.endsWith('Z') || startedAt.includes('+') ? startedAt : `${startedAt}Z`;
    const start = new Date(dateStr).getTime();
    setElapsed(Math.max(0, Date.now() - start));
    const interval = setInterval(() => setElapsed(Math.max(0, Date.now() - start)), 1000);
    return () => clearInterval(interval);
  }, [startedAt]);

  const formatElapsed = (ms: number) => {
    const totalSeconds = Math.floor(ms / 1000);
    const minutes = Math.floor(totalSeconds / 60);
    const seconds = totalSeconds % 60;
    return `${minutes}:${seconds.toString().padStart(2, '0')}`;
  };

  return <span className="font-mono text-xs text-blue-600 font-medium">{formatElapsed(elapsed)}</span>;
};

interface DashboardProps {
  onSelectJob: (job: ComparisonJob) => void;
  viewMode: 'list' | 'stats' | 'kb';
  lang?: Language;
  theme?: "dark" | "light";
}

const Dashboard: React.FC<DashboardProps> = ({ onSelectJob, viewMode, lang = "PL", theme = "dark" }) => {
  const t = translations[lang];
  const [jobs, setJobs] = useState<ComparisonJob[]>([]);
  const [loading, setLoading] = useState(true);
  const [dashboardStats, setDashboardStats] = useState<DashboardStats | null>(null);
  const [cleaningUp, setCleaningUp] = useState(false);
  
  // Filters
  const [chartRange, setChartRange] = useState<string>("all");
  const [entityMode, setEntityMode] = useState<"client" | "publisher">("client");
  const [selectedEntity, setSelectedEntity] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState<string>("");
  const [cradleIdFilter, setCradleIdFilter] = useState<string>("");
  const [clientFilter, setClientFilter] = useState<string>("");
  const [typeFilter, setTypeFilter] = useState<string>("");
  const [publisherFilter, setPublisherFilter] = useState<string>("");
  const [specWizardOpen, setSpecWizardOpen] = useState<boolean>(false);
  const [specBrowserOpen, setSpecBrowserOpen] = useState<boolean>(false);
  const [wizardBaseProfileId, setWizardBaseProfileId] = useState<string | undefined>(undefined);
  const [wizardEditProfileId, setWizardEditProfileId] = useState<string | undefined>(undefined);
  const [specProfiles, setSpecProfiles] = useState<ProfileOption[]>([]);

  const loadSpecProfiles = () => {
    compareApi
      .getSpecProfiles()
      .then((data) => setSpecProfiles(Array.isArray(data) ? data : []))
      .catch(() => setSpecProfiles([]));
  };

  useEffect(() => {
    loadSpecProfiles();
  }, []);

  const uniquePublishers = React.useMemo(() => {
    const set = new Set<string>();
    for (const j of jobs) {
      if (j.publisher && j.publisher.trim()) {
        set.add(j.publisher.trim());
      }
    }
    return Array.from(set).sort((a, b) => a.localeCompare(b));
  }, [jobs]);

  const filteredJobs = React.useMemo(() => {
    if (!publisherFilter) return jobs;
    return jobs.filter((j) => j.publisher === publisherFilter);
  }, [jobs, publisherFilter]);

  useEffect(() => {
    fetchJobs();
    const interval = setInterval(() => fetchJobs(true), 30000); // Background refresh
    return () => clearInterval(interval);
  }, [statusFilter, cradleIdFilter, clientFilter, typeFilter, chartRange]);

  const fetchJobs = async (isBackground = false) => {
    try {
      if (!isBackground) setLoading(true);

      const [jobsResponse, statsResponse] = await Promise.all([
        compareApi.getJobs({
          status: statusFilter || undefined,
          cradleId: cradleIdFilter || undefined,
          clientName: clientFilter || undefined,
          comparisonType: typeFilter || undefined,
          limit: 50
        }),
        compareApi.getDashboardStats(chartRange).catch(err => null)
      ]);
      
      setJobs(jobsResponse);
      if (statsResponse) setDashboardStats(statsResponse);
      
    } catch (error) {
      console.error("Failed to fetch jobs:", error);
    } finally {
      if (!isBackground) setLoading(false);
    }
  };

  const handleStartJob = async (jobId: number) => {
    try {
      await compareApi.startJob(jobId);
      fetchJobs();
    } catch (error) {
      console.error("Failed to start job:", error);
    }
  };

  const handleStopJob = async (jobId: number) => {
    try {
      await compareApi.cancelJob(jobId);
      fetchJobs();
    } catch (error) {
      console.error("Failed to stop job:", error);
    }
  };

  const handleRetryJob = async (jobId: number) => {
    try {
      await compareApi.retryJob(jobId);
      fetchJobs();
    } catch (error) {
      console.error("Failed to retry job:", error);
      alert("Failed to retry job. Check console for details.");
    }
  };

  const handleDeleteJob = async (jobId: number) => {
    if (!window.confirm("Are you sure you want to delete this job?")) return;
    try {
      await compareApi.deleteJob(jobId);
      fetchJobs();
    } catch (error) {
      console.error("Failed to delete job:", error);
    }
  };

  const handleCleanup = async () => {
    if (!window.confirm(`Are you sure you want to delete the 10 oldest jobs and their associated files to free up disk space?`)) return;
    
    setCleaningUp(true);
    try {
      const result = await compareApi.cleanupOldJobs(0, 10);
      alert(`Cleanup complete!\n${result.message}\nFreed: ${result.freed_space_mb} MB`);
      fetchJobs();
    } catch (error) {
      alert("Cleanup failed.");
    } finally {
      setCleaningUp(false);
    }
  };

  const getStatusIcon = (status: string) => {
    switch (status) {
      case "pending":
      case "processing": return <ArrowPathIcon className="w-5 h-5 text-blue-500 animate-spin" />;
      case "completed": return <CheckCircleIcon className="w-5 h-5 text-green-500" />;
      case "failed": return <XCircleIcon className="w-5 h-5 text-red-500" />;
      default: return <ClockIcon className="w-5 h-5 text-gray-400" />;
    }
  };

  const getStatusBadge = (status: string) => {
    const base = "inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-medium";
    switch (status) {
      case "pending":
      case "processing": return `${base} bg-blue-100 text-blue-800`;
      case "completed": return `${base} bg-green-100 text-green-800`;
      case "failed": return `${base} bg-red-100 text-red-800`;
      default: return `${base} bg-gray-100 text-gray-800`;
    }
  };

  const MetricBadge: React.FC<{ label: string; value?: number }> = ({ label, value }) => {
    if (value === undefined || value === null) return null;
    const score = Math.round(value * 100);
    let bgColor = "bg-gray-100 text-gray-600";
    if (score >= 95) bgColor = "bg-emerald-100 text-emerald-700 border-emerald-200";
    else if (score >= 85) bgColor = "bg-amber-100 text-amber-700 border-amber-200";
    else bgColor = "bg-rose-100 text-rose-700 border-rose-200";

    return (
      <div className={`flex items-center gap-1.5 px-2 py-0.5 rounded border text-[10px] font-bold ${bgColor} uppercase tracking-tight`}>
        <span className="opacity-60">{label}:</span>
        <span>{score}%</span>
      </div>
    );
  };

  const formatDate = (dateString: string) => {
    const utcString = dateString.endsWith('Z') || dateString.includes('+') ? dateString : `${dateString}Z`;
    return new Date(utcString).toLocaleString();
  };
  const formatDuration = (seconds?: number) => (seconds === undefined || seconds === null) ? "-" : `${seconds.toFixed(2)}s`;

  if (loading) {
    return (
      <div className="min-h-screen bg-slate-50 dark:bg-[#0d0e15] text-slate-900 dark:text-slate-100 p-6 flex items-center justify-center transition-colors">
        <div className="animate-pulse flex flex-col items-center">
            <div className="h-4 w-32 bg-slate-200 dark:bg-slate-800 rounded mb-4"></div>
            <div className="text-slate-400 font-bold">Loading Dashboard...</div>
        </div>
      </div>
    );
  }

  // View: Stats (Dashboard)
  if (viewMode === 'stats') {
      const TREND_PALETTE = [
        { border: '#4960E6', bg: 'rgba(73, 96, 230, 0.12)' },
        { border: '#10B981', bg: 'rgba(16, 185, 129, 0.12)' },
        { border: '#F59E0B', bg: 'rgba(245, 158, 11, 0.12)' },
        { border: '#EC4899', bg: 'rgba(236, 72, 153, 0.12)' },
        { border: '#06B6D4', bg: 'rgba(6, 182, 212, 0.12)' },
      ];

      const formatChartLabel = (rawDate: string) => {
        if (rawDate.length === 7) {
          const [y, m] = rawDate.split('-');
          const date = new Date(parseInt(y, 10), parseInt(m, 10) - 1, 1);
          return date.toLocaleDateString(undefined, { month: 'short', year: 'numeric' });
        }
        const dateStr = rawDate.endsWith('Z') || rawDate.includes('+') ? rawDate : `${rawDate}Z`;
        const date = new Date(dateStr);
        return date.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric' });
      };

      const handleEntityModeChange = (mode: "client" | "publisher") => {
        setEntityMode(mode);
        setSelectedEntity(null);
      };

      const handleChartRangeChange = (nextRange: string) => {
        setChartRange(nextRange);
        setSelectedEntity(null);
      };

      const activeTrends = entityMode === 'client'
        ? dashboardStats?.client_trends
        : dashboardStats?.publisher_trends;
      const allSeries = activeTrends?.series || [];
      const hasTrendSeries = allSeries.length > 0;
      const visibleSeries = selectedEntity
        ? allSeries.filter(s => s.name === selectedEntity)
        : allSeries;

      const tableRows = (entityMode === 'client'
        ? dashboardStats?.clients
        : dashboardStats?.publishers) || [];

      const renderEntitySwitch = (testIdPrefix: string) => (
        <div
          className="inline-flex bg-slate-100 dark:bg-[#12131c] p-0.5 rounded-lg border border-slate-200 dark:border-white/10"
          role="group"
          aria-label="Entity mode"
        >
          <button
            type="button"
            data-testid={`${testIdPrefix}-clients`}
            onClick={() => handleEntityModeChange("client")}
            className={`px-2.5 py-1 text-xs font-bold rounded-md transition-all ${
              entityMode === "client"
                ? "bg-gradient-to-r from-[#350F9C] to-[#4960E6] text-white shadow-sm"
                : "text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white"
            }`}
          >
            {t.statsModeClients}
          </button>
          <button
            type="button"
            data-testid={`${testIdPrefix}-publishers`}
            onClick={() => handleEntityModeChange("publisher")}
            className={`px-2.5 py-1 text-xs font-bold rounded-md transition-all ${
              entityMode === "publisher"
                ? "bg-gradient-to-r from-[#350F9C] to-[#4960E6] text-white shadow-sm"
                : "text-slate-600 dark:text-slate-300 hover:text-slate-900 dark:hover:text-white"
            }`}
          >
            {t.statsModePublishers}
          </button>
        </div>
      );

      return (
        <div className="min-h-screen bg-slate-50 dark:bg-[#0d0e15] text-slate-900 dark:text-slate-100 p-6 transition-colors">
          <div className="max-w-[1600px] mx-auto">
            {/* Header */}
            <div className="mb-8 flex justify-between items-end">
              <div>
                <h1 className="text-3xl font-black text-slate-900 dark:text-white flex items-center gap-3">
                  <div className="p-2.5 bg-gradient-to-r from-[#350F9C] to-[#4960E6] rounded-xl shadow-md">
                     <ChartBarIcon className="w-6 h-6 text-white" />
                  </div>
                  System Statistics
                </h1>
                <p className="text-slate-500 dark:text-slate-400 mt-1 ml-14 font-semibold text-sm">Analytics and Performance Metrics</p>
              </div>
              <button onClick={() => fetchJobs()} className="text-sm font-bold text-indigo-600 dark:text-cyan-400 hover:underline">Refresh Data</button>
            </div>
    
            {/* KPI Grid */}
            <div className="grid grid-cols-1 md:grid-cols-4 gap-4 mb-8">
                {/* KPI 1: Success Rate */}
                <div className="bg-white dark:bg-[#161824] rounded-2xl shadow-lg border border-slate-200 dark:border-white/10 p-5 transition-colors">
                    <div className="flex justify-between items-start">
                        <div>
                            <p className="text-xs font-extrabold uppercase tracking-wider text-slate-500 dark:text-slate-400">Success Rate</p>
                            <h3 className="text-3xl font-black text-slate-900 dark:text-white mt-1">
                                {dashboardStats?.kpi.success_rate}%
                            </h3>
                        </div>
                        <div className="p-2.5 bg-emerald-50 dark:bg-emerald-950/40 rounded-xl">
                            <ChartBarIcon className="w-5 h-5 text-emerald-600 dark:text-emerald-400" />
                        </div>
                    </div>
                    <div className="mt-4 text-xs text-emerald-600 dark:text-emerald-400 font-bold">
                        {dashboardStats?.breakdown.completed} Completed / {dashboardStats?.breakdown.failed} Failed
                    </div>
                </div>
    
                {/* KPI 2: Throughput 24h */}
                <div className="bg-white dark:bg-[#161824] rounded-2xl shadow-lg border border-slate-200 dark:border-white/10 p-5 transition-colors">
                    <div className="flex justify-between items-start">
                        <div>
                            <p className="text-xs font-extrabold uppercase tracking-wider text-slate-500 dark:text-slate-400">24h Throughput</p>
                            <h3 className="text-3xl font-black text-slate-900 dark:text-white mt-1">
                                {dashboardStats?.kpi.throughput_24h}
                            </h3>
                        </div>
                        <div className="p-2.5 bg-purple-50 dark:bg-purple-950/40 rounded-xl">
                            <BoltIcon className="w-5 h-5 text-purple-600 dark:text-purple-400" />
                        </div>
                    </div>
                     <div className="mt-4 text-xs text-purple-600 dark:text-purple-400 font-bold">
                        Jobs processed in last 24h
                    </div>
                </div>
    
                {/* KPI 3: Avg Processing Time */}
                <div className="bg-white dark:bg-[#161824] rounded-2xl shadow-lg border border-slate-200 dark:border-white/10 p-5 transition-colors">
                    <div className="flex justify-between items-start">
                        <div>
                            <p className="text-xs font-extrabold uppercase tracking-wider text-slate-500 dark:text-slate-400">Avg Processing Time</p>
                            <h3 className="text-3xl font-black text-slate-900 dark:text-white mt-1">
                                {dashboardStats?.kpi.avg_processing_time}s
                            </h3>
                        </div>
                        <div className="p-2.5 bg-indigo-50 dark:bg-indigo-950/40 rounded-xl">
                            <ClockIcon className="w-5 h-5 text-indigo-600 dark:text-indigo-400" />
                        </div>
                    </div>
                     <div className="mt-4 text-xs text-indigo-600 dark:text-cyan-400 font-bold">
                        Per completed job
                    </div>
                </div>
    
                {/* KPI 4: Active Jobs */}
                <div className="bg-white dark:bg-[#161824] rounded-2xl shadow-lg border border-slate-200 dark:border-white/10 p-5 transition-colors">
                    <div className="flex justify-between items-start">
                        <div>
                            <p className="text-xs font-extrabold uppercase tracking-wider text-slate-500 dark:text-slate-400">Active Queue</p>
                            <h3 className="text-3xl font-black text-slate-900 dark:text-white mt-1">
                                {dashboardStats?.kpi.active_jobs}
                            </h3>
                        </div>
                        <div className={`p-2.5 rounded-xl ${dashboardStats?.kpi.active_jobs ? 'bg-amber-50 dark:bg-amber-950/40' : 'bg-slate-50 dark:bg-slate-800'}`}>
                            <ArrowPathIcon className={`w-5 h-5 ${dashboardStats?.kpi.active_jobs ? 'text-amber-600 dark:text-amber-400 animate-spin' : 'text-slate-400'}`} />
                        </div>
                    </div>
                     <div className="mt-4 text-xs text-slate-500 dark:text-slate-400 font-bold">
                        Jobs pending or processing
                    </div>
                </div>
            </div>
    
            <div className="grid grid-cols-1 lg:grid-cols-3 gap-8 mb-8">
                {/* Trend Chart */}
                <div className="lg:col-span-2 bg-white dark:bg-[#161824] rounded-2xl shadow-lg border border-slate-200 dark:border-white/10 p-6 transition-colors">
                     <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
                        <div className="flex items-center gap-2 flex-wrap">
                           <ChartBarIcon className="w-5 h-5 text-slate-400" />
                           <h3 className="font-extrabold text-slate-900 dark:text-white" data-testid="job-trend-heading">
                              {entityMode === 'client' ? t.statsJobTrendClients : t.statsJobTrendPublishers}{' '}
                              {chartRange === 'all' ? `(${t.statsRangeAll})` : `(${chartRange.replace('d', '')}d)`}
                           </h3>
                           {selectedEntity && (
                             <button
                               type="button"
                               onClick={() => setSelectedEntity(null)}
                               className="inline-flex items-center gap-1 px-2 py-0.5 text-xs font-bold rounded-full bg-indigo-50 dark:bg-indigo-950/60 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-500/40 hover:bg-indigo-100"
                             >
                               <span>{selectedEntity}</span>
                               <span aria-hidden="true">×</span>
                             </button>
                           )}
                        </div>
                        <div className="flex items-center gap-2">
                           {renderEntitySwitch("trend-toggle")}
                           <select
                              aria-label="Chart range"
                              value={chartRange}
                              onChange={(e) => handleChartRangeChange(e.target.value)}
                              className="text-xs font-bold bg-slate-50 dark:bg-[#12131c] border border-slate-200 dark:border-white/10 rounded-lg px-2.5 py-1 text-slate-700 dark:text-slate-200 focus:ring-0 shadow-sm"
                           >
                              <option value="7d">{t.statsRange7d}</option>
                              <option value="30d">{t.statsRange30d}</option>
                              <option value="90d">{t.statsRange90d}</option>
                              <option value="all">{t.statsRangeAll}</option>
                           </select>
                        </div>
                     </div>
                     <div className="h-64 w-full">
                        {hasTrendSeries ? (
                            <Line
                                data={{
                                    labels: (activeTrends?.labels || []).map(formatChartLabel),
                                    datasets: (visibleSeries.length > 0 ? visibleSeries : allSeries).map((seriesItem) => {
                                        const originalIndex = allSeries.findIndex(s => s.name === seriesItem.name);
                                        const color = TREND_PALETTE[(originalIndex >= 0 ? originalIndex : 0) % TREND_PALETTE.length];
                                        return {
                                            label: seriesItem.name,
                                            data: seriesItem.data,
                                            borderColor: color.border,
                                            backgroundColor: color.bg,
                                            tension: 0.3,
                                            fill: visibleSeries.length === 1,
                                        };
                                    })
                                }}
                                options={{
                                    responsive: true,
                                    maintainAspectRatio: false,
                                    plugins: {
                                        legend: {
                                            display: true,
                                            position: 'bottom' as const,
                                            labels: {
                                                color: theme === "dark" ? '#cbd5e1' : '#334155',
                                                boxWidth: 12,
                                                font: { size: 11, weight: 'bold' as const }
                                            }
                                        },
                                        tooltip: {
                                            mode: 'index',
                                            intersect: false,
                                        }
                                    },
                                    scales: {
                                        y: {
                                            beginAtZero: true,
                                            grid: { color: theme === "dark" ? 'rgba(255,255,255,0.05)' : '#f3f4f6' },
                                            ticks: { precision: 0, color: theme === "dark" ? '#94a3b8' : '#64748b' }
                                        },
                                        x: {
                                            grid: { display: false },
                                            ticks: { color: theme === "dark" ? '#94a3b8' : '#64748b' }
                                        }
                                    }
                                }}
                            />
                        ) : entityMode === 'publisher' && dashboardStats ? (
                            <div className="h-full flex flex-col items-center justify-center gap-3 text-center px-4" data-testid="publisher-trends-empty">
                                <p className="text-slate-500 dark:text-slate-400 text-sm font-bold">
                                    {t.statsNoPublisherTrends}
                                </p>
                                {chartRange !== 'all' && (
                                    <button
                                        type="button"
                                        onClick={() => handleChartRangeChange('all')}
                                        className="px-3 py-1.5 text-xs font-bold rounded-lg bg-gradient-to-r from-[#350F9C] to-[#4960E6] text-white shadow-sm hover:opacity-90 transition-opacity"
                                    >
                                        {t.statsSwitchToAllTime}
                                    </button>
                                )}
                            </div>
                        ) : dashboardStats?.chart_data ? (
                            <Line
                                data={{
                                    labels: dashboardStats.chart_data.map(d => formatChartLabel(d.date)),
                                    datasets: [
                                        {
                                            label: 'Jobs Processed',
                                            data: dashboardStats.chart_data.map(d => d.count),
                                            borderColor: '#4960E6',
                                            backgroundColor: 'rgba(73, 96, 230, 0.1)',
                                            tension: 0.3,
                                            fill: true,
                                        }
                                    ]
                                }}
                                options={{
                                    responsive: true,
                                    maintainAspectRatio: false,
                                    plugins: {
                                        legend: { display: true },
                                        tooltip: {
                                            mode: 'index',
                                            intersect: false,
                                        }
                                    },
                                    scales: {
                                        y: {
                                            beginAtZero: true,
                                            grid: { color: theme === "dark" ? 'rgba(255,255,255,0.05)' : '#f3f4f6' },
                                            ticks: { precision: 0, color: theme === "dark" ? '#94a3b8' : '#64748b' }
                                        },
                                        x: {
                                            grid: { display: false },
                                            ticks: { color: theme === "dark" ? '#94a3b8' : '#64748b' }
                                        }
                                    }
                                }}
                            />
                        ) : (
                            <div className="h-full flex items-center justify-center text-slate-400 text-sm font-bold">
                                No chart data available
                            </div>
                        )}
                     </div>
                </div>
    
                {/* Storage Widget */}
                 <div className="bg-white dark:bg-[#161824] rounded-2xl shadow-lg border border-slate-200 dark:border-white/10 p-6 relative overflow-hidden transition-colors">
                    <div className="flex items-center gap-3 mb-4">
                         <CircleStackIcon className="w-6 h-6 text-indigo-600 dark:text-cyan-400" />
                         <h3 className="font-extrabold text-slate-900 dark:text-white">System Storage</h3>
                    </div>
                    
                    <div className="space-y-4 relative z-10">
                        <div>
                            <div className="flex justify-between text-xs font-bold mb-1">
                                <span className="text-slate-500 dark:text-slate-400">Total Usage</span>
                                <span className="text-slate-900 dark:text-white">{dashboardStats?.storage.total_size_gb} GB</span>
                            </div>
                             <div className="w-full bg-slate-100 dark:bg-slate-800 rounded-full h-2">
                                 <div className="bg-gradient-to-r from-[#350F9C] to-[#4960E6] h-2 rounded-full" style={{ width: `${Math.min((dashboardStats?.storage.total_size_gb || 0) / 100 * 100, 100)}%` }}></div>
                             </div>
                        </div>
                        
                        <div className="flex justify-between text-xs font-bold">
                            <span className="text-slate-500 dark:text-slate-400">Total Files</span>
                            <span className="text-slate-900 dark:text-white">{dashboardStats?.storage.file_count}</span>
                        </div>

                        <div className="pt-2 mt-2 border-t border-slate-100 dark:border-white/10 space-y-2">
                            <div className="flex justify-between text-xs font-bold">
                                <span className="text-slate-500 dark:text-slate-400">KB Database Size</span>
                                <span className="text-slate-900 dark:text-white">{dashboardStats?.storage.db_size_mb} MB</span>
                            </div>
                            <div className="flex justify-between text-xs font-bold">
                                <span className="text-slate-500 dark:text-slate-400">KB Entries</span>
                                <span className="text-slate-900 dark:text-white">{dashboardStats?.storage.kb_count} records</span>
                            </div>
                        </div>

                        <button
                            onClick={handleCleanup}
                            disabled={cleaningUp}
                            className="w-full mt-2 py-2 px-3 border border-slate-200 dark:border-white/10 text-slate-700 dark:text-slate-200 hover:bg-slate-50 dark:hover:bg-slate-800 text-xs font-bold rounded-xl transition-colors flex items-center justify-center gap-2"
                        >
                             {cleaningUp ? <ArrowPathIcon className="w-4 h-4 animate-spin"/> : <TrashIcon className="w-4 h-4"/>}
                             Cleanup Oldest 10 Jobs
                        </button>
                    </div>
                </div>
    
                {/* Clients / Publishers Table */}
                <div className="lg:col-span-2 bg-white dark:bg-[#161824] rounded-2xl shadow-lg border border-slate-200 dark:border-white/10 overflow-hidden transition-colors">
                    <div className="px-6 py-4 border-b border-slate-100 dark:border-white/10 flex flex-wrap justify-between items-center gap-3">
                         <div className="flex items-center gap-2">
                            <UserGroupIcon className="w-5 h-5 text-slate-400" />
                            <h3 className="font-extrabold text-slate-900 dark:text-white" data-testid="entity-table-heading">
                              {entityMode === 'client' ? t.statsTopClients : t.statsTopPublishers} ({t.statsRangeAll})
                            </h3>
                         </div>
                         <div className="flex items-center gap-3">
                            {renderEntitySwitch("table-toggle")}
                            <span className="text-xs font-bold text-slate-400 hidden sm:inline">
                              {t.statsFilterRowHint}
                            </span>
                         </div>
                    </div>
                    
                    <div className="overflow-x-auto">
                        <table className="min-w-full divide-y divide-slate-100 dark:divide-white/5">
                            <thead className="bg-slate-50 dark:bg-slate-800/80">
                                <tr>
                                    <th className="px-6 py-3 text-left text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase">
                                      {entityMode === 'client' ? t.statsColClient : t.statsColPublisher}
                                    </th>
                                    <th className="px-6 py-3 text-left text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase">{t.statsColTotalJobs}</th>
                                    <th className="px-6 py-3 text-left text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase">{t.statsColCompleted}</th>
                                    <th className="px-6 py-3 text-left text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase">{t.statsColFailed}</th>
                                    <th className="px-6 py-3 text-left text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase">{t.statsColReliability}</th>
                                </tr>
                            </thead>
                            <tbody className="bg-white dark:bg-[#161824] divide-y divide-slate-100 dark:divide-white/5">
                                {tableRows.slice(0, 10).map((entity) => {
                                    const reliability = entity.total > 0 ? Math.round((entity.completed / entity.total) * 100) : 0;
                                    const isSelected = selectedEntity === entity.name;
                                    return (
                                        <tr
                                          key={entity.name}
                                          data-testid={`entity-row-${entity.name}`}
                                          onClick={() => setSelectedEntity(prev => prev === entity.name ? null : entity.name)}
                                          className={`cursor-pointer transition-colors ${
                                            isSelected
                                              ? 'bg-indigo-50/80 dark:bg-indigo-950/40'
                                              : 'hover:bg-slate-50 dark:hover:bg-slate-800/40'
                                          }`}
                                        >
                                            <td className="px-6 py-3 text-sm font-bold text-slate-900 dark:text-white flex items-center gap-2">
                                              <span>{entity.name}</span>
                                              {isSelected && (
                                                <span className="text-[10px] font-extrabold uppercase px-1.5 py-0.5 rounded bg-indigo-100 dark:bg-indigo-900 text-indigo-700 dark:text-indigo-300">
                                                  Filtered
                                                </span>
                                              )}
                                            </td>
                                            <td className="px-6 py-3 text-sm font-bold text-slate-500">{entity.total}</td>
                                            <td className="px-6 py-3 text-sm font-bold text-emerald-600">{entity.completed}</td>
                                            <td className="px-6 py-3 text-sm font-bold text-rose-600">{entity.failed}</td>
                                            <td className="px-6 py-3 whitespace-nowrap">
                                                <div className="flex items-center gap-2">
                                                    <div className="w-16 bg-slate-100 dark:bg-slate-700 rounded-full h-1.5">
                                                        <div className={`h-1.5 rounded-full ${reliability > 90 ? 'bg-emerald-500' : reliability > 70 ? 'bg-amber-500' : 'bg-rose-500'}`} style={{width: `${reliability}%`}}></div>
                                                    </div>
                                                    <span className="text-xs font-bold text-slate-500">{reliability}%</span>
                                                </div>
                                            </td>
                                        </tr>
                                    )
                                })}
                                {!tableRows.length && (
                                    <tr>
                                        <td colSpan={5} className="px-6 py-4 text-center text-sm font-bold text-slate-500">
                                          {entityMode === 'client' ? t.statsNoClientData : t.statsNoPublisherData}
                                        </td>
                                    </tr>
                                )}
                            </tbody>
                        </table>
                    </div>
                    {entityMode === 'publisher' && (dashboardStats?.unassigned_publisher_jobs ?? 0) > 0 && (
                        <div className="px-6 py-3 border-t border-slate-100 dark:border-white/10 bg-slate-50/70 dark:bg-slate-800/40 text-xs font-bold text-slate-500 dark:text-slate-400" data-testid="unassigned-publishers-info">
                            {t.statsUnassignedPublishers} <span className="text-slate-900 dark:text-white">{dashboardStats?.unassigned_publisher_jobs}</span>
                        </div>
                    )}
                </div>
                
                {/* System Logs (Recent 10) */}
                <div className="bg-white dark:bg-[#161824] rounded-2xl shadow-lg border border-slate-200 dark:border-white/10 overflow-hidden flex flex-col h-[400px] transition-colors">
                    <div className="px-6 py-4 border-b border-slate-100 dark:border-white/10 flex justify-between items-center bg-slate-50 dark:bg-slate-800/80 shrink-0">
                         <div className="flex items-center gap-2">
                            <DocumentTextIcon className="w-5 h-5 text-slate-400" />
                            <h3 className="font-extrabold text-slate-900 dark:text-white">System Logs</h3>
                         </div>
                    </div>
                    <div className="overflow-y-auto flex-1 p-4 space-y-3">
                        {dashboardStats?.recent_logs && dashboardStats.recent_logs.length > 0 ? (
                            dashboardStats.recent_logs.map(log => (
                                <div key={log.id} className={`p-3 text-sm rounded-xl border flex gap-3 ${log.is_error ? 'bg-rose-50 dark:bg-rose-950/20 border-rose-100 dark:border-rose-900/50' : 'bg-blue-50 dark:bg-blue-950/20 border-blue-100 dark:border-blue-900/50'}`}>
                                    <div className="mt-0.5 shrink-0">
                                        {log.is_error ? <XCircleIcon className="w-5 h-5 text-rose-500"/> : <CheckCircleIcon className="w-5 h-5 text-blue-500"/>}
                                    </div>
                                    <div>
                                        <div className="flex items-center gap-2 mb-1">
                                            <span className={`font-black ${log.is_error ? 'text-rose-700 dark:text-rose-400' : 'text-blue-700 dark:text-blue-400'}`}>{log.component}</span>
                                            {log.cradle_id && <span className="bg-white dark:bg-slate-900 px-1.5 rounded border text-[10px] font-bold text-slate-600 dark:text-slate-300">{log.cradle_id}</span>}
                                            <span className="text-xs font-bold text-slate-400">{new Date(log.created_at.endsWith('Z') ? log.created_at : log.created_at + 'Z').toLocaleTimeString()}</span>
                                        </div>
                                        <p className="text-slate-700 dark:text-slate-300 font-medium">{log.message}</p>
                                    </div>
                                </div>
                            ))
                        ) : (
                            <div className="h-full flex items-center justify-center text-slate-400 text-sm font-bold">
                                No recent logs
                            </div>
                        )}
                    </div>
                </div>

            </div>
          </div>
        </div>
      );
  }

  // View: List (Default / Home)
  return (
    <div className="min-h-screen bg-slate-50 dark:bg-[#0d0e15] text-slate-900 dark:text-slate-100 p-6 transition-colors">
      <div className="max-w-[1600px] mx-auto">
        {/* Header - Simpler for Home */}
        <div className="mb-6 flex justify-between items-center">
            <div>
                 <h1 className="text-2xl font-black text-slate-900 dark:text-white flex items-center gap-2.5">
                    <FilmIcon className="w-6 h-6 text-indigo-600 dark:text-cyan-400" />
                    Recent Comparisons
                 </h1>
            </div>
            <button onClick={() => fetchJobs()} className="text-xs font-bold text-indigo-600 dark:text-cyan-400 hover:underline">Refresh List</button>
        </div>

        {/* Jobs Table & Filters */}
        <div className="bg-white dark:bg-[#161824] rounded-2xl shadow-xl border border-slate-200 dark:border-white/10 overflow-hidden mb-8 transition-colors">
          <div className="px-6 py-4 border-b border-slate-200 dark:border-white/10 bg-white dark:bg-[#161824]">
            <div className="flex flex-col md:flex-row md:items-center justify-between gap-4">
              <h2 className="text-lg font-black text-slate-900 dark:text-white">Active Jobs & History</h2>
              <div className="flex items-center space-x-3">
                <button
                  type="button"
                  onClick={() => {
                    if (specProfiles.length === 0) loadSpecProfiles();
                    setSpecBrowserOpen(true);
                  }}
                  className="inline-flex items-center px-4 py-2.5 bg-slate-100 dark:bg-white/10 text-slate-800 dark:text-slate-200 border border-slate-300 dark:border-white/15 font-medium rounded-xl hover:bg-slate-200 dark:hover:bg-white/15 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-indigo-500 shadow-sm transition-all"
                >
                  Specyfikacje
                </button>
                <button
                  type="button"
                  onClick={() => {
                    if (specProfiles.length === 0) loadSpecProfiles();
                    setWizardEditProfileId(undefined);
                    setWizardBaseProfileId(undefined);
                    setSpecWizardOpen(true);
                  }}
                  className="inline-flex items-center px-4 py-2.5 bg-indigo-50 dark:bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border border-indigo-300 dark:border-indigo-500/40 font-medium rounded-xl hover:bg-indigo-100 dark:hover:bg-indigo-500/25 focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-indigo-500 shadow-sm transition-all"
                >
                  + Nowy profil
                </button>
                <FileUpload onJobCreated={() => fetchJobs()} lang={lang} />
              </div>
            </div>
            
            {/* Filter Bar */}
            <div className="mt-4 flex flex-wrap items-center gap-3 p-3 bg-slate-100 dark:bg-slate-800/60 rounded-xl border border-slate-200 dark:border-white/10">
               <div className="text-xs font-black text-slate-400 uppercase tracking-wider mr-1 ml-1">Filters:</div>
               
               <div className="flex items-center bg-white dark:bg-[#12131c] border border-slate-200 dark:border-white/10 rounded-lg px-2.5 py-1 shadow-sm">
                  <span className="text-xs font-bold text-slate-400 mr-2">Status:</span>
                  <select 
                    value={statusFilter}
                    onChange={(e) => setStatusFilter(e.target.value)}
                    className="text-xs font-bold bg-transparent border-none focus:ring-0 text-slate-700 dark:text-slate-200"
                  >
                    <option value="" className="dark:bg-[#161824]">All Statuses</option>
                    <option value="pending" className="dark:bg-[#161824]">Pending</option>
                    <option value="processing" className="dark:bg-[#161824]">Processing</option>
                    <option value="completed" className="dark:bg-[#161824]">Completed</option>
                    <option value="failed" className="dark:bg-[#161824]">Failed</option>
                  </select>
               </div>

               <div className="flex items-center bg-white dark:bg-[#12131c] border border-slate-200 dark:border-white/10 rounded-lg px-2.5 py-1 shadow-sm">
                  <span className="text-xs font-bold text-slate-400 mr-2">Client:</span>
                  <select 
                    value={clientFilter}
                    onChange={(e) => setClientFilter(e.target.value)}
                    className="text-xs font-bold bg-transparent border-none focus:ring-0 text-slate-700 dark:text-slate-200"
                  >
                    <option value="" className="dark:bg-[#161824]">All Clients</option>
                    {dashboardStats?.clients.map(c => (
                      <option key={c.name} value={c.name} className="dark:bg-[#161824]">{c.name}</option>
                    ))}
                  </select>
               </div>

               <div className="flex items-center bg-white dark:bg-[#12131c] border border-slate-200 dark:border-white/10 rounded-lg px-2.5 py-1 shadow-sm">
                  <span className="text-xs font-bold text-slate-400 mr-2">Type:</span>
                  <select 
                    value={typeFilter}
                    onChange={(e) => setTypeFilter(e.target.value)}
                    className="text-xs font-bold bg-transparent border-none focus:ring-0 text-slate-700 dark:text-slate-200"
                  >
                    <option value="" className="dark:bg-[#161824]">All Types</option>
                    <option value="full" className="dark:bg-[#161824]">Full Comparison</option>
                    <option value="single_qa" className="dark:bg-[#161824]">Single Video QA</option>
                    <option value="video_only" className="dark:bg-[#161824]">Video Only</option>
                    <option value="audio_only" className="dark:bg-[#161824]">Audio Only</option>
                    <option value="automation" className="dark:bg-[#161824]">Automation</option>
                  </select>
               </div>

               <div className="flex items-center bg-white dark:bg-[#12131c] border border-slate-200 dark:border-white/10 rounded-lg px-2.5 py-1 shadow-sm">
                  <span className="text-xs font-bold text-slate-400 mr-2">Publisher:</span>
                  <select
                    value={publisherFilter}
                    onChange={(e) => setPublisherFilter(e.target.value)}
                    className="text-xs font-bold bg-transparent border-none focus:ring-0 text-slate-700 dark:text-slate-200"
                  >
                    <option value="" className="dark:bg-[#161824]">All Publishers</option>
                    {uniquePublishers.map((pub) => (
                      <option key={pub} value={pub} className="dark:bg-[#161824]">{pub}</option>
                    ))}
                  </select>
               </div>

               <div className="flex items-center bg-white dark:bg-[#12131c] border border-slate-200 dark:border-white/10 rounded-lg px-3 py-1 shadow-sm flex-1 min-w-[160px]">
                  <input 
                    type="text" 
                    placeholder="Search Cradle ID..." 
                    value={cradleIdFilter}
                    onChange={(e) => setCradleIdFilter(e.target.value)}
                    className="text-xs font-bold border-none focus:ring-0 w-full bg-transparent text-slate-900 dark:text-white placeholder-slate-400"
                  />
               </div>

               {(statusFilter || clientFilter || typeFilter || publisherFilter || cradleIdFilter) && (
                 <button 
                  onClick={() => {
                    setStatusFilter("");
                    setClientFilter("");
                    setTypeFilter("");
                    setPublisherFilter("");
                    setCradleIdFilter("");
                  }}
                  className="text-xs text-indigo-600 dark:text-cyan-400 hover:underline font-bold ml-2"
                 >
                   Clear All
                 </button>
               )}
            </div>
          </div>

          {!filteredJobs.length ? (
            <div className="px-6 py-12 text-center">
              <SparklesIcon className="mx-auto h-12 w-12 text-slate-400" />
              <h3 className="mt-2 text-sm font-bold text-slate-900 dark:text-white">No comparison jobs</h3>
              <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">Get started by creating your first comparison job.</p>
            </div>
          ) : (
            <div className="w-full overflow-x-auto">
              <table className="w-full divide-y divide-slate-100 dark:divide-white/5">
                <thead className="bg-slate-100 dark:bg-slate-800/80">
                  <tr>
                    <th className="w-[30%] max-w-[320px] px-3 py-3.5 text-left text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase tracking-wider">Job Details</th>
                    <th className="px-3 py-3.5 text-left text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase tracking-wider whitespace-nowrap">Status</th>
                    <th className="px-3 py-3.5 text-left text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase tracking-wider whitespace-nowrap">Metrics</th>
                    <th className="px-3 py-3.5 text-left text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase tracking-wider whitespace-nowrap">Created</th>
                    <th className="px-3 py-3.5 text-left text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase tracking-wider whitespace-nowrap">Duration</th>
                    <th className="px-3 py-3.5 text-right text-xs font-extrabold text-slate-500 dark:text-slate-400 uppercase tracking-wider whitespace-nowrap">Actions</th>
                  </tr>
                </thead>
                <tbody className="bg-white dark:bg-[#161824] divide-y divide-slate-100 dark:divide-white/5">
                  {filteredJobs.map((job: ComparisonJob) => {
                    const isSingleQa =
                      job.job_mode === "single" || job.comparison_type === "single_qa";
                    const specVerdict = job.spec_qa_report?.verdict;
                    return (
                    <tr key={job.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/40 transition-colors">
                      <td className="w-[30%] max-w-[320px] px-3 py-4">
                        <div className="flex items-center min-w-0 max-w-[280px] xl:max-w-[320px] cursor-pointer group" onClick={() => job.status === "completed" && onSelectJob(job)}>
                          <div className="h-10 w-10 shrink-0 rounded-xl bg-gradient-to-r from-[#350F9C] to-[#4960E6] flex items-center justify-center text-white font-black text-xs shadow-md">
                             {job.id}
                          </div>
                          <div className="ml-3 min-w-0 flex-1">
                            <div
                              title={job.job_name}
                              className="text-sm font-black text-slate-900 dark:text-white group-hover:text-indigo-600 dark:group-hover:text-cyan-400 transition-colors truncate"
                            >
                              {job.job_name}
                            </div>
                            <div className="flex items-center flex-wrap gap-1.5 text-xs font-bold text-slate-400 truncate mt-0.5">
                              <span>ID: {job.cradle_id || "—"}</span>
                              {isSingleQa && (
                                <span
                                  data-testid={`single-qa-badge-${job.id}`}
                                  className="inline-flex items-center px-1.5 py-0.5 rounded-md text-[10px] font-black uppercase tracking-wider bg-cyan-50 dark:bg-cyan-500/15 text-cyan-700 dark:text-cyan-300 border border-cyan-200 dark:border-cyan-500/30"
                                >
                                  {t.singleQaBadge}
                                </span>
                              )}
                              {job.publisher && (
                                <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[10px] font-bold bg-indigo-50 dark:bg-indigo-500/15 text-indigo-700 dark:text-indigo-300 border border-indigo-200 dark:border-indigo-500/30">
                                  {job.publisher}
                                </span>
                              )}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="px-3 py-4 whitespace-nowrap">
                         <div className="flex items-center space-x-2">
                          {getStatusIcon(job.status)}
                          <span className={getStatusBadge(job.status)}>
                            {(job.status === "pending" || job.status === "processing") ? "Processing" : job.status}
                          </span>
                        </div>
                      </td>
                      <td className="px-3 py-4 whitespace-nowrap">
                        {isSingleQa ? (
                          job.status === "completed" ? (
                            specVerdict === "PASS" ? (
                              <span className="inline-flex items-center px-2.5 py-1 rounded-lg text-xs font-black bg-emerald-100 dark:bg-emerald-500/15 text-emerald-700 dark:text-emerald-300 border border-emerald-200 dark:border-emerald-500/30">
                                SPEC: PASS
                              </span>
                            ) : specVerdict === "FAIL" ? (
                              <span className="inline-flex items-center px-2.5 py-1 rounded-lg text-xs font-black bg-rose-100 dark:bg-rose-500/15 text-rose-700 dark:text-rose-300 border border-rose-200 dark:border-rose-500/30">
                                SPEC: FAIL
                              </span>
                            ) : specVerdict === "REVIEW" ? (
                              <span className="inline-flex items-center px-2.5 py-1 rounded-lg text-xs font-black bg-amber-100 dark:bg-amber-500/15 text-amber-700 dark:text-amber-300 border border-amber-200 dark:border-amber-500/30">
                                SPEC: REVIEW
                              </span>
                            ) : (
                              <span className="inline-flex items-center px-2.5 py-1 rounded-lg text-[11px] font-bold bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border border-slate-200 dark:border-white/10">
                                {t.specNoProfileBadge}
                              </span>
                            )
                          ) : (
                            <span className="text-slate-400 text-xs font-bold">-</span>
                          )
                        ) : job.status === "completed" && job.metrics ? (
                          <div className="flex flex-wrap gap-1.5">
                            <MetricBadge label="O" value={job.metrics.overall_similarity} />
                            <MetricBadge label="V" value={job.metrics.video_similarity} />
                            <MetricBadge label="A" value={job.metrics.audio_similarity} />
                          </div>
                        ) : (
                          <span className="text-slate-400 text-xs font-bold">-</span>
                        )}
                      </td>
                      <td className="px-3 py-4 whitespace-nowrap text-xs font-bold text-slate-600 dark:text-slate-300">{formatDate(job.created_at)}</td>
                      <td className="px-3 py-4 whitespace-nowrap text-xs font-bold text-slate-600 dark:text-slate-300">
                        {(job.status === "processing" || job.status === "pending") ? (
                           <div className="w-full max-w-[140px]">
                             <div className="flex justify-between text-xs mb-1">
                               <span className="text-indigo-600 dark:text-cyan-400 font-bold">{Math.round(job.progress || 0)}%</span>
                               {job.started_at && <JobTimer startedAt={job.started_at} />}
                             </div>
                             <div className="w-full bg-slate-200 dark:bg-slate-700 rounded-full h-1.5">
                               <div className="bg-gradient-to-r from-[#350F9C] to-[#4960E6] h-1.5 rounded-full transition-all duration-500" style={{ width: `${job.progress || 0}%` }}></div>
                             </div>
                           </div>
                        ) : formatDuration(job.processing_duration)}
                      </td>
                      <td className="px-3 py-4 whitespace-nowrap text-right text-xs font-bold">
                        <div className="flex items-center justify-end space-x-2">
                            {job.status === "completed" && (
                            <button
                              onClick={() => onSelectJob(job)}
                              className="p-2 text-indigo-600 dark:text-cyan-400 hover:bg-indigo-50 dark:hover:bg-slate-800 rounded-lg transition-colors"
                              title="View Details"
                            >
                              <EyeIcon className="w-5 h-5" />
                            </button>
                          )}
                          <button
                            onClick={() => handleDeleteJob(job.id)}
                            className="p-2 text-rose-500 hover:bg-rose-50 dark:hover:bg-slate-800 rounded-lg transition-colors"
                            title="Delete Job"
                          >
                            <TrashIcon className="w-5 h-5" />
                          </button>
                        </div>
                      </td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      <SpecProfilesBrowserModal
        isOpen={specBrowserOpen}
        profiles={specProfiles}
        lang={lang}
        onClose={() => setSpecBrowserOpen(false)}
        onClone={(profileId) => {
          setSpecBrowserOpen(false);
          setWizardEditProfileId(undefined);
          setWizardBaseProfileId(profileId);
          setSpecWizardOpen(true);
        }}
        onEdit={(profileId) => {
          setSpecBrowserOpen(false);
          setWizardBaseProfileId(undefined);
          setWizardEditProfileId(profileId);
          setSpecWizardOpen(true);
        }}
      />

      <SpecProfileWizardModal
        isOpen={specWizardOpen}
        profiles={specProfiles}
        initialBaseProfileId={wizardBaseProfileId}
        initialProfileId={wizardEditProfileId}
        onClose={() => setSpecWizardOpen(false)}
        onCreated={() => loadSpecProfiles()}
      />
    </div>
  );
};

export default Dashboard;
