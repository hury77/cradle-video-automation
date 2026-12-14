import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import FileUpload from "./FileUpload";
import VideoComparison from "./VideoComparison";
import { compareApi } from "../services/api";
import { ComparisonJob } from "../types";

jest.mock("wavesurfer.js", () => ({
  __esModule: true,
  default: {
    create: jest.fn(() => ({
      on: jest.fn(),
      load: jest.fn().mockResolvedValue(undefined),
      setOptions: jest.fn(),
      destroy: jest.fn(),
    })),
  },
}));

jest.mock("../services/api", () => ({
  compareApi: {
    getSpecProfiles: jest.fn(),
  },
}));

describe("FileUpload Single Video QA Mode", () => {
  const originalFetch = global.fetch;

  beforeEach(() => {
    jest.clearAllMocks();
    (compareApi.getSpecProfiles as jest.Mock).mockResolvedValue([
      {
        profile_id: "social.vertical.1080p",
        domain: "video",
        version: "1.0.0",
        description: "Vertical 9:16 Social",
        requires_order_duration: false,
        safe_zones: [],
        metadata: {
          publisher_title: "TikTok",
          publisher_format_name: "In-Feed 9:16",
        },
      },
    ]);
  });

  afterEach(() => {
    global.fetch = originalFetch;
  });

  test("switches between Pair and Single Video mode, unlocks submit with one file, and posts job_mode='single'", async () => {
    const mockFetch = jest.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/files/upload")) {
        return {
          ok: true,
          json: async () => ({
            file_id: 501,
            filename: "7654321_Tiktok_spot_15s_a1b2c3d4.mp4",
          }),
        } as Response;
      }
      if (url.includes("/api/v1/compare/")) {
        return {
          ok: true,
          json: async () => ({
            id: 9001,
            job_name: "7654321_Tiktok_spot_15s",
            job_mode: "single",
            comparison_type: "single_qa",
            acceptance_file_id: 501,
            emission_file_id: 501,
            status: "pending",
          }),
        } as Response;
      }
      throw new Error(`Unexpected fetch URL: ${url}`);
    });
    global.fetch = mockFetch as unknown as typeof fetch;

    const onJobCreated = jest.fn();
    render(<FileUpload onJobCreated={onJobCreated} lang="PL" />);

    // Open upload modal
    fireEvent.click(screen.getByTestId("open-upload-modal-btn"));

    // Verify Pair mode is active by default and submit is disabled
    const pairTab = screen.getByTestId("mode-pair-btn");
    const singleTab = screen.getByTestId("mode-single-btn");
    const submitBtn = screen.getByTestId("submit-create-job-btn");

    expect(pairTab).toHaveAttribute("aria-selected", "true");
    expect(singleTab).toHaveAttribute("aria-selected", "false");
    expect(submitBtn).toBeDisabled();
    expect(screen.getByTestId("dropzone-acceptance")).toBeInTheDocument();
    expect(screen.getByTestId("dropzone-emission")).toBeInTheDocument();

    // Switch to Single Video (Spec + QA) mode
    fireEvent.click(singleTab);
    expect(singleTab).toHaveAttribute("aria-selected", "true");
    expect(screen.queryByTestId("dropzone-acceptance")).not.toBeInTheDocument();
    expect(screen.getByTestId("dropzone-single")).toBeInTheDocument();
    expect(submitBtn).toBeDisabled();

    // Upload a single video file with leading Cradle ID prefix
    const fileInput = screen.getByTestId("file-input-single") as HTMLInputElement;
    const videoFile = new File(["dummy-video-bytes"], "7654321_Tiktok_spot_15s.mp4", {
      type: "video/mp4",
    });
    fireEvent.change(fileInput, { target: { files: [videoFile] } });

    // Wait for upload to complete and verify submit unlocks with 1 file + auto-detected Cradle ID
    await waitFor(() => {
      expect(submitBtn).not.toBeDisabled();
    });

    const uploadCall = mockFetch.mock.calls.find(([url]) =>
      String(url).includes("/api/v1/files/upload")
    );
    expect(uploadCall).toBeDefined();
    const uploadedFormData = uploadCall![1]?.body as FormData;
    expect(uploadedFormData.get("file_type")).toBe("emission");

    const cradleInput = screen.getByTestId("single-cradle-id-input") as HTMLInputElement;
    expect(cradleInput.value).toBe("7654321");

    // Fill optional Publisher and Client metadata
    fireEvent.change(screen.getByTestId("single-publisher-input"), {
      target: { value: "TikTok" },
    });
    fireEvent.change(screen.getByTestId("single-client-input"), {
      target: { value: "Citroen" },
    });

    // Submit Single Video QA job
    fireEvent.click(submitBtn);

    await waitFor(() => {
      expect(onJobCreated).toHaveBeenCalledTimes(1);
    });

    const compareCall = mockFetch.mock.calls.find(([url]) =>
      String(url).includes("/api/v1/compare/")
    );
    expect(compareCall).toBeDefined();
    const sentPayload = JSON.parse(String(compareCall![1]?.body));

    expect(sentPayload).toMatchObject({
      job_mode: "single",
      comparison_type: "single_qa",
      emission_file_id: 501,
      publisher: "TikTok",
      client_name: "Citroen",
      cradle_id: "7654321",
      spec_profile_id: "auto",
    });
    expect(sentPayload.acceptance_file_id).toBeUndefined();
  });

  test("VideoComparison in Single Video QA mode hides pair similarity cards and shows single inspection view + Emission LUFS", async () => {
    const singleJob: ComparisonJob = {
      id: 9001,
      job_name: "7654321_Tiktok_spot_15s",
      job_mode: "single",
      comparison_type: "single_qa",
      cradle_id: "7654321",
      client_name: "Citroen",
      publisher: "TikTok",
      acceptance_file_id: 501,
      emission_file_id: 501,
      emission_file: {
        id: 501,
        filename: "7654321_Tiktok_spot_15s.mp4",
        original_name: "7654321_Tiktok_spot_15s.mp4",
        file_type: "emission",
        duration: 15.0,
        width: 1080,
        height: 1920,
        fps: 25,
      },
      status: "completed",
      created_at: "2026-12-14T12:00:00Z",
      updated_at: "2026-12-14T12:00:10Z",
    };

    const mockFetch = jest.fn(async (input: RequestInfo | URL) => {
      const url = typeof input === "string" ? input : input.toString();
      if (url.includes("/api/v1/compare/9001/results")) {
        return {
          ok: true,
          json: async () => ({
            job_id: 9001,
            job_name: "7654321_Tiktok_spot_15s",
            job_mode: "single",
            comparison_type: "single_qa",
            status: "completed",
            publisher: "TikTok",
            overall_result: {
              overall_similarity: null,
              is_match: null,
              video_similarity: null,
              audio_similarity: null,
              video_differences_count: null,
              audio_differences_count: null,
              report_data: {
                job_mode: "single",
                audio: {
                  has_audio: true,
                  no_audio_tracks: false,
                  emission_lufs: -14.2,
                  emission_true_peak: -1.1,
                  loudness: {
                    acceptance: null,
                    emission: {
                      integrated_lufs: -14.2,
                      true_peak_db: -1.1,
                      duration_seconds: 15.0,
                    },
                    comparison: null,
                    has_loudness_differences: false,
                  },
                },
              },
            },
            video_result: null,
            audio_result: {
              similarity_score: null,
              emission_lufs: -14.2,
              emission_true_peak: -1.1,
            },
            differences: [],
            spec_qa_report: {
              verdict: "PASS",
              status_label: "ZGODNY ZE SPECYFIKACJĄ",
              summary: "OK",
              profile_id: "social.vertical.1080p",
              profile_sha256: "a".repeat(64),
              profile_description: "Vertical 9:16",
              flags: [],
              failed_items: [],
              review_items: [],
              passed_items: [],
              info_items: [],
              safe_zones: [
                { name: "title_safe", top_pct: 14, bottom_pct: 20, left_pct: 6, right_pct: 6 },
              ],
            },
          }),
        } as Response;
      }
      if (url.includes("/api/v1/compare/9001/decision")) {
        return {
          ok: true,
          json: async () => ({ exists: false }),
        } as Response;
      }
      return {
        ok: true,
        blob: async () => new Blob(["fake"], { type: "video/mp4" }),
        json: async () => ({}),
      } as Response;
    });
    global.fetch = mockFetch as unknown as typeof fetch;

    render(<VideoComparison job={singleJob} lang="PL" />);

    // Single mode hides pair view switcher and acceptance player card, keeping Loupe + frame stepping
    expect(screen.queryByTestId("view-mode-split")).not.toBeInTheDocument();
    expect(screen.queryByTestId("view-mode-acceptance")).not.toBeInTheDocument();
    expect(screen.queryByTestId("acceptance-player-card")).not.toBeInTheDocument();
    expect(screen.getByTestId("emission-player-card")).toBeInTheDocument();
    expect(screen.getByTestId("loupe-toggle-btn")).toBeInTheDocument();
    expect(screen.getByTestId("timeline-arrow-step-controls")).toBeInTheDocument();

    // Wait for results to load and verify Single Audio Loudness + Export PDF without pair % cards
    await waitFor(() => {
      expect(screen.getByTestId("single-audio-results-section")).toBeInTheDocument();
    });
    expect(screen.getByTestId("single-emission-lufs-value")).toHaveTextContent("-14.2");
    expect(screen.getByTestId("single-emission-peak-value")).toHaveTextContent("-1.1 dBTP");
    expect(screen.getByTestId("export-pdf-btn")).toBeInTheDocument();
    expect(screen.queryByText("Zgodność ogólna")).not.toBeInTheDocument();
  });
});
