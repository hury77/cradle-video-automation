// frontend/src/types/index.ts
export interface FileInfo {
  id: number;
  filename: string;
  original_name?: string;
  file_type: string;
  duration?: number | null;
  width?: number | null;
  height?: number | null;
  fps?: number | string | null;
}

export interface ComparisonJob {
  id: number;
  job_name: string;
  job_mode?: "pair" | "single";
  cradle_id: string;
  client_name?: string;
  acceptance_file_id: number;
  emission_file_id: number;
  acceptance_file?: FileInfo;
  emission_file?: FileInfo;
  comparison_type?: "video_only" | "audio_only" | "full" | "automation" | "vo_transcript" | "single_qa";
  sensitivity_level?: "low" | "medium" | "high" | "automation";
  status: "pending" | "processing" | "completed" | "failed" | "cancelled";
  created_at: string;
  updated_at: string;
  processing_duration?: number; // seconds
  started_at?: string;
  progress?: number;
  completed_at?: string;
  results?: any;
  spec_qa_report?: HumanVerdictReport | null;
  spec_qa_skip_reason?: string | null;
  publisher?: string | null;
  publisher_format?: string | null;
  metrics?: {
    video_similarity?: number;
    audio_similarity?: number;
    overall_similarity?: number;
  };
}

export interface SafeZoneMarginSpec {
  name: string;
  top_pct: number;
  bottom_pct: number;
  left_pct: number;
  right_pct: number;
}

export interface SafeZoneRectSpec {
  name: string;
  x_pct: number;
  y_pct: number;
  w_pct: number;
  h_pct: number;
}

export type SafeZoneSpec = SafeZoneMarginSpec | SafeZoneRectSpec;

export interface ProfileOption {
  profile_id: string;
  domain: "video" | "html5";
  version: string;
  description: string;
  requires_order_duration: boolean;
  safe_zones: SafeZoneSpec[];
  logo_url?: string | null;
  is_custom?: boolean;
  aspect_ratio?: string;
  metadata?: {
    publisher_title?: string;
    publisher_format_name?: string;
  };
}

export interface ProfileTechnicalDefaults {
  resolutions: string[];
  fps: string[];
  container_formats: string[];
  video_codecs: string[];
  audio_codecs: string[];
  loudness_target: number;
  loudness_tol: number;
  true_peak_max: number;
}

export interface ProfileDetail extends ProfileOption {
  source_url?: string;
  review_by?: string;
  metadata?: {
    publisher_title?: string;
    publisher_format_name?: string;
  };
  technical: ProfileTechnicalDefaults;
}

export interface CreateSpecProfilePayload {
  base_profile_id: string;
  profile_id: string;
  description: string;
  publisher_title?: string;
  publisher_format_name?: string;
  source_url?: string;
  review_by?: string;
  resolutions?: string[];
  fps?: string[];
  container_formats?: string[];
  video_codecs?: string[];
  audio_codecs?: string[];
  loudness_target?: number;
  loudness_tol?: number;
  true_peak_max?: number;
  safe_zones?: SafeZoneSpec[];
  overwrite?: boolean;
}

export interface HumanFlagItem {
  code: string;
  blocking: boolean;
  label: string;
  description: string;
}

export interface HumanCheckItem {
  rule_id: string;
  label: string;
  status: "PASS" | "FAIL" | "REVIEW" | "INFO" | "NOT_SPECIFIED";
  status_label: string;
  strength: "required" | "review" | "info";
  source: "spec" | "order" | "measurement_margin";
  source_label: string;
  measured: any;
  required: any;
  description: string;
}

export interface HumanVerdictReport {
  verdict: "PASS" | "FAIL" | "REVIEW" | "NOT_APPLICABLE" | "NO_PROFILE" | "ERROR";
  status_label: string;
  summary: string;
  profile_id: string | null;
  profile_sha256: string | null;
  profile_description: string | null;
  profile_source_type?: string | null;
  source_url?: string | null;
  source_verified?: boolean;
  flags: HumanFlagItem[];
  failed_items: HumanCheckItem[];
  review_items: HumanCheckItem[];
  passed_items: HumanCheckItem[];
  info_items: HumanCheckItem[];
  safe_zones: SafeZoneSpec[];
}

export interface FileUpload {
  id: number;
  filename: string;
  file_path: string;
  file_type: string;
  file_size: number;
  created_at: string;
}

export interface WebSocketMessage {
  action: string;
  data: any;
  timestamp: string;
}

export interface ComparisonResults {
  video_similarity: number;
  audio_similarity: number;
  overall_similarity: number;
  video_algorithms: Record<string, number>;
  audio_algorithms: Record<string, number>;
  total_frames: number;
  processed_frames: number;
  processing_time: number;
}
