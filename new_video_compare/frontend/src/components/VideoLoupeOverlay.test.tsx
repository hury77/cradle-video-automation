import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import VideoLoupeOverlay, {
  buildLoupeFilename,
  computeObjectContainMetrics,
  computeSourceCropRect,
  formatLoupeTimestamp,
  VideoLoupeHandle,
  VideoLoupeOverlayHandle,
} from "./VideoLoupeOverlay";
import VideoComparison, {
  extractFpsFromSpecReport,
  parseFpsValue,
} from "./VideoComparison";
import { ComparisonJob, HumanVerdictReport } from "../types";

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

const baseJob: ComparisonJob = {
  id: 42,
  job_name: "Test QA Job",
  cradle_id: "1223583",
  client_name: "TestClient",
  acceptance_file_id: 10,
  emission_file_id: 20,
  acceptance_file: {
    id: 10,
    filename: "acc.mp4",
    original_name: "acc_master.mp4",
    file_type: "video/mp4",
    duration: 15,
    width: 1920,
    height: 1080,
  },
  emission_file: {
    id: 20,
    filename: "emis.mp4",
    original_name: "emis_broadcast.mp4",
    file_type: "video/mp4",
    duration: 15,
    width: 1920,
    height: 1080,
  },
  status: "pending",
  created_at: "2026-12-12T10:00:00Z",
  updated_at: "2026-12-12T10:00:00Z",
};

describe("VideoLoupeOverlay math, pinning, zoom, and PNG export", () => {
  let mockCtx: Record<string, jest.Mock | boolean | string | number>;
  let playSpy: jest.SpyInstance;
  let pauseSpy: jest.SpyInstance;

  beforeEach(() => {
    mockCtx = {
      imageSmoothingEnabled: true,
      fillStyle: "#000",
      strokeStyle: "#fff",
      lineWidth: 1,
      clearRect: jest.fn(),
      fillRect: jest.fn(),
      drawImage: jest.fn(),
      save: jest.fn(),
      restore: jest.fn(),
      beginPath: jest.fn(),
      moveTo: jest.fn(),
      lineTo: jest.fn(),
      stroke: jest.fn(),
      arc: jest.fn(),
    };

    jest
      .spyOn(HTMLCanvasElement.prototype, "getContext")
      .mockImplementation(() => mockCtx as unknown as CanvasRenderingContext2D);

    HTMLCanvasElement.prototype.toBlob = jest.fn((callback: BlobCallback) => {
      callback(new Blob(["fake-png"], { type: "image/png" }));
    });

    (global.URL as any).createObjectURL = jest.fn(() => "blob:http://localhost/loupe-crop");
    (global.URL as any).revokeObjectURL = jest.fn();

    playSpy = jest
      .spyOn(window.HTMLMediaElement.prototype, "play")
      .mockImplementation(() => Promise.resolve());
    pauseSpy = jest
      .spyOn(window.HTMLMediaElement.prototype, "pause")
      .mockImplementation(() => {});

    (global as any).fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ exists: false }),
      blob: async () => new Blob(["media"], { type: "video/mp4" }),
    });
  });

  afterEach(() => {
    playSpy.mockRestore();
    pauseSpy.mockRestore();
    jest.restoreAllMocks();
  });

  test("computes object-contain geometry accurately for 16:9 and 9:16 videos", () => {
    // 16:9 video in 16:9 container (640x360, native 1920x1080)
    const landscape = computeObjectContainMetrics(640, 360, 1920, 1080);
    expect(landscape).not.toBeNull();
    expect(landscape!.renderedW).toBeCloseTo(640);
    expect(landscape!.renderedH).toBeCloseTo(360);
    expect(landscape!.offsetX).toBeCloseTo(0);
    expect(landscape!.offsetY).toBeCloseTo(0);

    // 9:16 portrait video (1080x1920) inside 16:9 container (640x360)
    const portrait = computeObjectContainMetrics(640, 360, 1080, 1920);
    expect(portrait).not.toBeNull();
    expect(portrait!.renderedH).toBeCloseTo(360);
    expect(portrait!.renderedW).toBeCloseTo(202.5);
    expect(portrait!.offsetX).toBeCloseTo((640 - 202.5) / 2);
    expect(portrait!.offsetY).toBeCloseTo(0);

    const crop = computeSourceCropRect(portrait!, { nx: 0.5, ny: 0.5 }, 280, 4);
    expect(crop.centerX).toBeCloseTo(540);
    expect(crop.centerY).toBeCloseTo(960);
    expect(crop.srcX).toBeGreaterThanOrEqual(0);
    expect(crop.srcY).toBeGreaterThanOrEqual(0);
    expect(crop.srcX + crop.srcW).toBeLessThanOrEqual(1080);
    expect(crop.srcY + crop.srcH).toBeLessThanOrEqual(1920);
  });

  test("formats timestamp and filename matching {baseId}_{SIDE}_{timestamp}_zoom{zoom}x.png", () => {
    expect(formatLoupeTimestamp(3.42)).toBe("00-03-420");
    expect(buildLoupeFilename("1223583", "EMIS", 3.42, 4)).toBe(
      "1223583_EMIS_00-03-420_zoom4x.png"
    );
    expect(buildLoupeFilename("1223583", "ACC", 65.05, 6)).toBe(
      "1223583_ACC_01-05-050_zoom6x.png"
    );
  });

  test("tracks cursor, pins/unpins on click, zooms with wheel, and exports PNG + handles SecurityError", async () => {
    const loupeRef = React.createRef<VideoLoupeHandle>();
    const onExportError = jest.fn();

    const Harness: React.FC = () => {
      const containerRef = React.useRef<HTMLDivElement>(null);
      const videoRef = React.useRef<HTMLVideoElement>(null);

      React.useEffect(() => {
        if (containerRef.current) {
          Object.defineProperty(containerRef.current, "clientWidth", {
            value: 640,
            configurable: true,
          });
          Object.defineProperty(containerRef.current, "clientHeight", {
            value: 360,
            configurable: true,
          });
          containerRef.current.getBoundingClientRect = () =>
            ({
              left: 0,
              top: 0,
              width: 640,
              height: 360,
              right: 640,
              bottom: 360,
              x: 0,
              y: 0,
              toJSON: () => ({}),
            } as DOMRect);
        }
        if (videoRef.current) {
          Object.defineProperty(videoRef.current, "videoWidth", {
            value: 1920,
            configurable: true,
          });
          Object.defineProperty(videoRef.current, "videoHeight", {
            value: 1080,
            configurable: true,
          });
        }
      }, []);

      return (
        <div ref={containerRef}>
          <video ref={videoRef} />
          <VideoLoupeOverlay
            ref={loupeRef}
            videoRef={videoRef}
            containerRef={containerRef}
            baseId="1223583"
            side="EMIS"
            timestampSeconds={3.42}
            lang="PL"
            onExportError={onExportError}
          />
        </div>
      );
    };

    render(<Harness />);
    const overlay = screen.getByTestId("video-loupe-overlay");

    // Move mouse to quarter of 640x360 -> 480, 270 px in 1920x1080
    fireEvent.mouseMove(overlay, { clientX: 160, clientY: 90 });
    expect(screen.getByTestId("video-loupe-coords")).toHaveTextContent("480, 270 px");
    expect(overlay).toHaveAttribute("data-pinned", "false");

    // Click to pin at (160, 90)
    fireEvent.click(overlay, { button: 0, clientX: 160, clientY: 90 });
    expect(overlay).toHaveAttribute("data-pinned", "true");
    expect(screen.getByTestId("video-loupe-pin-badge")).toHaveTextContent(/Przypięto/);

    // Moving mouse while pinned does not change coordinates
    fireEvent.mouseMove(overlay, { clientX: 480, clientY: 270 });
    expect(screen.getByTestId("video-loupe-coords")).toHaveTextContent("480, 270 px");

    // Wheel up zooms from 4x to 6x
    fireEvent.wheel(overlay, { deltaY: -100 });
    expect(screen.getByTestId("video-loupe-zoom-badge")).toHaveTextContent("6×");

    // Wheel down zooms back to 4x
    fireEvent.wheel(overlay, { deltaY: 100 });
    expect(screen.getByTestId("video-loupe-zoom-badge")).toHaveTextContent("4×");

    // Click again to unpin
    fireEvent.click(overlay, { button: 0, clientX: 320, clientY: 180 });
    expect(overlay).toHaveAttribute("data-pinned", "false");
    expect(screen.getByTestId("video-loupe-coords")).toHaveTextContent("960, 540 px");

    // Export screenshot PNG and verify downloaded anchor filename
    const appendSpy = jest.spyOn(document.body, "appendChild");
    const anchorClickSpy = jest
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});

    const filename = await loupeRef.current!.captureZoomedScreenshot();
    expect(filename).toBe("1223583_EMIS_00-03-420_zoom4x.png");

    const appendedAnchor = appendSpy.mock.calls.find(
      ([node]) => node instanceof HTMLAnchorElement
    )?.[0] as HTMLAnchorElement | undefined;
    expect(appendedAnchor).toBeDefined();
    expect(appendedAnchor!.download).toBe("1223583_EMIS_00-03-420_zoom4x.png");

    anchorClickSpy.mockRestore();
    appendSpy.mockRestore();

    // Verify graceful SecurityError handling during export
    (mockCtx.drawImage as jest.Mock).mockImplementationOnce(() => {
      const err = new Error("Tainted canvases may not be exported.");
      err.name = "SecurityError";
      throw err;
    });

    const failedFilename = await loupeRef.current!.captureZoomedScreenshot();
    expect(failedFilename).toBeNull();
    expect(onExportError).toHaveBeenCalledWith(
      expect.stringMatching(/CORS \/ SecurityError/i)
    );
  });
});

describe("VideoComparison Single Mode, Loupe integration, keyboard shortcuts, and PL/EN labels", () => {
  let playSpy: jest.SpyInstance;
  let pauseSpy: jest.SpyInstance;

  beforeEach(() => {
    const mockCtx = {
      imageSmoothingEnabled: true,
      fillStyle: "#000",
      strokeStyle: "#fff",
      lineWidth: 1,
      clearRect: jest.fn(),
      fillRect: jest.fn(),
      drawImage: jest.fn(),
      save: jest.fn(),
      restore: jest.fn(),
      beginPath: jest.fn(),
      moveTo: jest.fn(),
      lineTo: jest.fn(),
      stroke: jest.fn(),
      arc: jest.fn(),
    };

    jest
      .spyOn(HTMLCanvasElement.prototype, "getContext")
      .mockImplementation(() => mockCtx as unknown as CanvasRenderingContext2D);

    HTMLCanvasElement.prototype.toBlob = jest.fn((callback: BlobCallback) => {
      callback(new Blob(["fake-png"], { type: "image/png" }));
    });

    (global.URL as any).createObjectURL = jest.fn(() => "blob:http://localhost/crop");
    (global.URL as any).revokeObjectURL = jest.fn();

    playSpy = jest
      .spyOn(window.HTMLMediaElement.prototype, "play")
      .mockImplementation(() => Promise.resolve());
    pauseSpy = jest
      .spyOn(window.HTMLMediaElement.prototype, "pause")
      .mockImplementation(() => {});

    (global as any).fetch = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ exists: false }),
      blob: async () => new Blob(["media"], { type: "video/mp4" }),
    });
  });

  afterEach(() => {
    playSpy.mockRestore();
    pauseSpy.mockRestore();
    jest.restoreAllMocks();
  });

  test("switches Side-by-Side <-> Acceptance <-> Emission without unmounting hidden <video>", () => {
    const { container } = render(<VideoComparison job={baseJob} lang="PL" />);

    const accCard = screen.getByTestId("acceptance-player-card");
    const emiCard = screen.getByTestId("emission-player-card");
    const videosBefore = container.querySelectorAll("video");
    expect(videosBefore.length).toBe(2);
    expect(accCard).not.toHaveClass("hidden");
    expect(emiCard).not.toHaveClass("hidden");

    // Switch to Single: Acceptance
    fireEvent.click(screen.getByTestId("view-mode-acceptance"));
    expect(accCard).not.toHaveClass("hidden");
    expect(emiCard).toHaveClass("hidden");
    expect(container.querySelectorAll("video").length).toBe(2);
    expect(container.querySelectorAll("video")[0]).toBe(videosBefore[0]);
    expect(container.querySelectorAll("video")[1]).toBe(videosBefore[1]);

    // Switch to Single: Emission via keyboard shortcut "2"
    fireEvent.keyDown(window, { key: "2" });
    expect(accCard).toHaveClass("hidden");
    expect(emiCard).not.toHaveClass("hidden");
    expect(container.querySelectorAll("video").length).toBe(2);

    // Ignore shortcut when focus is inside INPUT
    const rangeInputs = container.querySelectorAll("input");
    fireEvent.keyDown(rangeInputs[0], { key: "0" });
    expect(accCard).toHaveClass("hidden");

    // Return to Side-by-Side via keyboard shortcut "0"
    fireEvent.keyDown(window, { key: "0" });
    expect(accCard).not.toHaveClass("hidden");
    expect(emiCard).not.toHaveClass("hidden");
    expect(container.querySelectorAll("video").length).toBe(2);
  });

  test("activates Loupe in Single Mode, pauses playback, switches zoom 2x-6x, exports PNG, and disables Loupe on Play", async () => {
    const { container } = render(<VideoComparison job={baseJob} lang="PL" />);

    const videos = container.querySelectorAll("video");
    videos.forEach((v) => {
      Object.defineProperty(v, "videoWidth", { value: 1920, configurable: true });
      Object.defineProperty(v, "videoHeight", { value: 1080, configurable: true });
    });

    // Start playback first
    const playPauseBtn = container
      .querySelector("#video-player-section")!
      .nextElementSibling!.querySelector("button")!;
    fireEvent.click(playPauseBtn);
    expect(playSpy).toHaveBeenCalled();

    // Enter Single Emission mode via card header toggle button
    fireEvent.click(screen.getByTestId("card-toggle-single-emission"));
    expect(screen.getByTestId("acceptance-player-card")).toHaveClass("hidden");

    // Activate Loupe -> automatically pauses both videos
    pauseSpy.mockClear();
    fireEvent.click(screen.getByTestId("loupe-toggle-btn"));
    expect(pauseSpy).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId("video-loupe-overlay")).toBeInTheDocument();

    // Change zoom levels 2x -> 3x -> 6x
    fireEvent.click(screen.getByTestId("loupe-zoom-2x"));
    expect(screen.getByTestId("video-loupe-zoom-badge")).toHaveTextContent("2×");
    fireEvent.click(screen.getByTestId("loupe-zoom-6x"));
    expect(screen.getByTestId("video-loupe-zoom-badge")).toHaveTextContent("6×");

    // Trigger zoomed crop screenshot download
    const anchorClickSpy = jest
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    const appendSpy = jest.spyOn(document.body, "appendChild");

    fireEvent.click(screen.getByTestId("loupe-capture-btn"));

    await waitFor(() => {
      const anchor = appendSpy.mock.calls.find(
        ([node]) => node instanceof HTMLAnchorElement
      )?.[0] as HTMLAnchorElement | undefined;
      expect(anchor).toBeDefined();
      expect(anchor!.download).toBe("1223583_EMIS_00-00-000_zoom6x.png");
    });

    anchorClickSpy.mockRestore();
    appendSpy.mockRestore();

    // Starting playback automatically disables Loupe
    fireEvent.click(playPauseBtn);
    expect(screen.queryByTestId("video-loupe-overlay")).toBeNull();
  });

  test("preserves normalized coordinates across Acceptance <-> Emission switch, copies crop to clipboard, and handles Escape step-by-step", async () => {
    const writeMock = jest.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { write: writeMock },
      configurable: true,
    });
    (global as any).ClipboardItem = class MockClipboardItem {
      items: Record<string, Blob>;
      constructor(items: Record<string, Blob>) {
        this.items = items;
      }
    };

    const { container } = render(<VideoComparison job={baseJob} lang="PL" />);
    const videos = container.querySelectorAll("video");
    videos.forEach((v) => {
      Object.defineProperty(v, "videoWidth", { value: 1920, configurable: true });
      Object.defineProperty(v, "videoHeight", { value: 1080, configurable: true });
    });

    const accContainer = screen.getByTestId("acceptance-video-container");
    const emiContainer = screen.getByTestId("emission-video-container");
    [accContainer, emiContainer].forEach((el) => {
      Object.defineProperty(el, "clientWidth", { value: 640, configurable: true });
      Object.defineProperty(el, "clientHeight", { value: 360, configurable: true });
      el.getBoundingClientRect = () =>
        ({
          left: 0,
          top: 0,
          width: 640,
          height: 360,
          right: 640,
          bottom: 360,
          x: 0,
          y: 0,
          toJSON: () => ({}),
        } as DOMRect);
    });

    // Press "1" -> Single: Acceptance, then "l" -> enable Loupe
    fireEvent.keyDown(window, { key: "1" });
    fireEvent.keyDown(window, { key: "l" });
    const accOverlay = screen.getByTestId("video-loupe-overlay");
    fireEvent.mouseMove(accOverlay, { clientX: 160, clientY: 90 });
    expect(screen.getByTestId("video-loupe-coords")).toHaveTextContent("480, 270 px");

    // Switch to Single: Emission ("2") -> Loupe stays on the exact same normalized point
    fireEvent.keyDown(window, { key: "2" });
    expect(screen.getByTestId("video-loupe-coords")).toHaveTextContent("480, 270 px");

    // Copy crop to clipboard -> shows "Skopiowano!"
    fireEvent.click(screen.getByTestId("loupe-copy-btn"));
    await waitFor(() => expect(writeMock).toHaveBeenCalledTimes(1));
    expect(await screen.findByText("Skopiowano!")).toBeInTheDocument();

    // First Escape exits Loupe while staying in Single Mode
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByTestId("video-loupe-overlay")).toBeNull();
    expect(screen.getByTestId("acceptance-player-card")).toHaveClass("hidden");

    // Second Escape exits Single Mode back to Side-by-Side
    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.getByTestId("acceptance-player-card")).not.toHaveClass("hidden");
    expect(screen.getByTestId("emission-player-card")).not.toHaveClass("hidden");
  });

  test("renders accurate PL and EN labels across toolbar and Single Mode controls", () => {
    const { rerender } = render(<VideoComparison job={baseJob} lang="PL" />);

    expect(screen.getByTestId("view-mode-split")).toHaveTextContent("Porównanie");
    expect(screen.getByTestId("view-mode-acceptance")).toHaveTextContent("Akceptacja");
    expect(screen.getByTestId("view-mode-emission")).toHaveTextContent("Emisja");

    fireEvent.click(screen.getByTestId("view-mode-emission"));
    expect(screen.getByTestId("loupe-toggle-btn")).toHaveTextContent("Lupa");
    expect(screen.getByTestId("loupe-capture-btn")).toHaveTextContent("Zrzut fragmentu");
    expect(screen.getByTestId("loupe-copy-btn")).toHaveTextContent("Kopiuj wycinek");

    rerender(<VideoComparison job={baseJob} lang="EN" />);

    expect(screen.getByTestId("view-mode-split")).toHaveTextContent("Side-by-Side");
    expect(screen.getByTestId("view-mode-acceptance")).toHaveTextContent("Acceptance");
    expect(screen.getByTestId("view-mode-emission")).toHaveTextContent("Emission");
    expect(screen.getByTestId("loupe-toggle-btn")).toHaveTextContent("Loupe");
    expect(screen.getByTestId("loupe-add-snapshot-btn")).toHaveTextContent("+ Add Snapshot");
    expect(screen.getByTestId("loupe-capture-btn")).toHaveTextContent("Capture Crop");
    expect(screen.getByTestId("loupe-copy-btn")).toHaveTextContent("Copy Crop");
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
      "00:00.00 • fr. 0 @ 25 fps"
    );
  });

  test("parses FPS from spec_qa_report fractions (25/1, 50/1, 30000/1001) and file fps with fallback 25", async () => {
    expect(parseFpsValue("25/1")).toBe(25);
    expect(parseFpsValue("50/1")).toBe(50);
    expect(parseFpsValue("30000/1001")).toBeCloseTo(29.97002997, 5);
    expect(parseFpsValue(undefined)).toBeNull();

    const makeReport = (label: string, measured: string): HumanVerdictReport => ({
      verdict: "PASS",
      status_label: "Zgodny ze specyfikacją",
      summary: "OK",
      profile_id: "tv_50",
      profile_sha256: null,
      profile_description: null,
      flags: [],
      failed_items: [],
      review_items: [],
      passed_items: [
        {
          rule_id: "video.fps",
          label,
          status: "PASS",
          status_label: "OK",
          strength: "required",
          source: "spec",
          source_label: "Specyfikacja profilu",
          measured,
          required: ["50/1"],
          description: `zmierzono: ${measured}`,
        },
      ],
      info_items: [],
      safe_zones: [],
    });

    expect(extractFpsFromSpecReport(makeReport("Klatkaż (FPS)", "50/1"))).toBe(50);
    expect(
      extractFpsFromSpecReport(makeReport("Frame Rate (FPS)", "30000/1001"))
    ).toBeCloseTo(29.97002997, 5);

    (global as any).fetch = jest.fn().mockImplementation((url: string) => {
      if (String(url).includes("/results")) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            job_id: 42,
            job_name: "Test QA Job",
            status: "completed",
            overall_result: null,
            video_result: null,
            audio_result: null,
            differences: [],
            spec_qa_report: makeReport("Klatkaż (FPS)", "50/1"),
          }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({ exists: false }),
        blob: async () => new Blob(["media"], { type: "video/mp4" }),
      });
    });

    const completedJob: ComparisonJob = {
      ...baseJob,
      status: "completed",
      acceptance_file: {
        ...baseJob.acceptance_file!,
        fps: "25/1",
      },
    };

    render(<VideoComparison job={completedJob} lang="PL" />);
    fireEvent.click(screen.getByTestId("view-mode-emission"));

    await waitFor(() => {
      expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
        "00:00.00 • kl. 0 @ 50 fps"
      );
    });

    // Stepping +5 frames at 50 fps advances by 0.10s -> kl. 5
    fireEvent.keyDown(window, { key: "ArrowRight", shiftKey: true });
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
      "00:00.10 • kl. 5 @ 50 fps"
    );

    // Switching to Acceptance uses acceptance_file.fps ("25/1" -> 25 fps)
    fireEvent.click(screen.getByTestId("view-mode-acceptance"));
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent("@ 25 fps");
  });

  test("steps ±1f (ArrowLeft/Right), ±5f (Shift+ArrowLeft/Right), and ±1s (Alt+ArrowLeft/Right) in Single Mode while keeping both videos synced", () => {
    const { container } = render(<VideoComparison job={baseJob} lang="PL" />);
    const videos = container.querySelectorAll("video");
    const accVideo = videos[0];
    const emiVideo = videos[1];

    // ArrowRight in Split mode does NOT step Single timeline
    fireEvent.keyDown(window, { key: "ArrowRight" });
    expect(accVideo.currentTime).toBe(0);
    expect(emiVideo.currentTime).toBe(0);

    // Enter Single Emission mode and start playback to verify stepping pauses both players
    fireEvent.click(screen.getByTestId("view-mode-emission"));
    const playPauseBtn = container
      .querySelector("#video-player-section")!
      .nextElementSibling!.querySelector("button")!;
    fireEvent.click(playPauseBtn);
    expect(playSpy).toHaveBeenCalled();
    pauseSpy.mockClear();

    // ArrowRight -> +1 frame at fallback 25 fps = +0.04s, pauses both players, prevents default
    const step1Event = new KeyboardEvent("keydown", {
      key: "ArrowRight",
      bubbles: true,
      cancelable: true,
    });
    const notCancelled = fireEvent(window, step1Event);
    expect(notCancelled).toBe(false); // preventDefault() was called
    expect(pauseSpy).toHaveBeenCalledTimes(2);
    expect(accVideo.currentTime).toBeCloseTo(0.04, 5);
    expect(emiVideo.currentTime).toBeCloseTo(0.04, 5);
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
      "00:00.04 • kl. 1 @ 25 fps"
    );

    // Shift + ArrowRight -> +5 frames (+0.20s -> 0.24s, frame 6)
    fireEvent.keyDown(window, { key: "ArrowRight", shiftKey: true });
    expect(accVideo.currentTime).toBeCloseTo(0.24, 5);
    expect(emiVideo.currentTime).toBeCloseTo(0.24, 5);
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
      "00:00.24 • kl. 6 @ 25 fps"
    );

    // Alt + ArrowRight -> +1.0s (1.24s, frame 31)
    fireEvent.keyDown(window, { key: "ArrowRight", altKey: true });
    expect(accVideo.currentTime).toBeCloseTo(1.24, 5);
    expect(emiVideo.currentTime).toBeCloseTo(1.24, 5);
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
      "00:01.24 • kl. 31 @ 25 fps"
    );

    // Shift + ArrowLeft -> -5 frames (-0.20s -> 1.04s, frame 26)
    fireEvent.keyDown(window, { key: "ArrowLeft", shiftKey: true });
    expect(accVideo.currentTime).toBeCloseTo(1.04, 5);
    expect(emiVideo.currentTime).toBeCloseTo(1.04, 5);
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
      "00:01.04 • kl. 26 @ 25 fps"
    );

    // ArrowLeft -> -1 frame (-0.04s -> 1.00s, frame 25)
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(accVideo.currentTime).toBeCloseTo(1.0, 5);
    expect(emiVideo.currentTime).toBeCloseTo(1.0, 5);
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
      "00:01.00 • kl. 25 @ 25 fps"
    );

    // Alt + ArrowLeft twice -> clamps cleanly at 0.00s (never negative)
    fireEvent.keyDown(window, { key: "ArrowLeft", altKey: true });
    fireEvent.keyDown(window, { key: "ArrowLeft", altKey: true });
    expect(accVideo.currentTime).toBe(0);
    expect(emiVideo.currentTime).toBe(0);
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
      "00:00.00 • kl. 0 @ 25 fps"
    );

    // On-screen step buttons work identically (+1s, +1s, +1s, +5f, +5f -> 3.40s = kl. 85)
    fireEvent.click(screen.getByTestId("step-forward-1s"));
    fireEvent.click(screen.getByTestId("step-forward-1s"));
    fireEvent.click(screen.getByTestId("step-forward-1s"));
    fireEvent.click(screen.getByTestId("step-forward-5f"));
    fireEvent.click(screen.getByTestId("step-forward-5f"));
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
      "00:03.40 • kl. 85 @ 25 fps"
    );

    // Ignore ArrowRight when focus is inside an INPUT element
    const rangeInputs = container.querySelectorAll("input");
    fireEvent.keyDown(rangeInputs[0], { key: "ArrowRight" });
    expect(screen.getByTestId("single-frame-counter")).toHaveTextContent(
      "00:03.40 • kl. 85 @ 25 fps"
    );
  });

  test("redraws Loupe canvas immediately upon video seeked event during frame-by-frame navigation", () => {
    const drawImageMock = jest.fn();
    jest.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      () =>
        ({
          imageSmoothingEnabled: true,
          fillStyle: "#000",
          strokeStyle: "#fff",
          lineWidth: 1,
          clearRect: jest.fn(),
          fillRect: jest.fn(),
          drawImage: drawImageMock,
          save: jest.fn(),
          restore: jest.fn(),
          beginPath: jest.fn(),
          moveTo: jest.fn(),
          lineTo: jest.fn(),
          stroke: jest.fn(),
          arc: jest.fn(),
        } as unknown as CanvasRenderingContext2D)
    );

    const loupeRef = React.createRef<VideoLoupeOverlayHandle>();
    let videoElement: HTMLVideoElement | null = null;

    const SeekHarness: React.FC = () => {
      const containerRef = React.useRef<HTMLDivElement>(null);
      const videoRef = React.useRef<HTMLVideoElement>(null);

      React.useEffect(() => {
        if (containerRef.current) {
          Object.defineProperty(containerRef.current, "clientWidth", {
            value: 640,
            configurable: true,
          });
          Object.defineProperty(containerRef.current, "clientHeight", {
            value: 360,
            configurable: true,
          });
        }
        if (videoRef.current) {
          videoElement = videoRef.current;
          Object.defineProperty(videoRef.current, "videoWidth", {
            value: 1920,
            configurable: true,
          });
          Object.defineProperty(videoRef.current, "videoHeight", {
            value: 1080,
            configurable: true,
          });
        }
      }, []);

      return (
        <div ref={containerRef}>
          <video ref={videoRef} />
          <VideoLoupeOverlay
            ref={loupeRef}
            videoRef={videoRef}
            containerRef={containerRef}
            baseId="1223583"
            side="EMIS"
          />
        </div>
      );
    };

    render(<SeekHarness />);
    expect(videoElement).not.toBeNull();

    // Trigger initial metadata so metrics become valid, then clear drawImage call counter
    fireEvent(videoElement!, new Event("loadedmetadata"));
    drawImageMock.mockClear();

    // Simulate frame step seek completion on <video>
    videoElement!.currentTime = 0.04;
    fireEvent(videoElement!, new Event("seeked"));

    expect(drawImageMock).toHaveBeenCalledTimes(1);

    // Simulate +5f seek completion
    videoElement!.currentTime = 0.24;
    fireEvent(videoElement!, new Event("seeked"));

    expect(drawImageMock).toHaveBeenCalledTimes(2);
  });

  test("collects multiple crops in Snapshot Tray across frames/sides, supports single & bulk download, removal, and clear", async () => {
    const { container } = render(<VideoComparison job={baseJob} lang="PL" />);
    const videos = container.querySelectorAll("video");
    videos.forEach((v) => {
      Object.defineProperty(v, "videoWidth", { value: 1920, configurable: true });
      Object.defineProperty(v, "videoHeight", { value: 1080, configurable: true });
    });

    [
      screen.getByTestId("acceptance-video-container"),
      screen.getByTestId("emission-video-container"),
    ].forEach((el) => {
      Object.defineProperty(el, "clientWidth", { value: 640, configurable: true });
      Object.defineProperty(el, "clientHeight", { value: 360, configurable: true });
    });

    // Enter Single Emission mode & enable Loupe
    fireEvent.click(screen.getByTestId("view-mode-emission"));
    expect(screen.queryByTestId("loupe-snapshot-tray")).toBeNull();
    expect(screen.getByTestId("loupe-add-snapshot-btn")).toBeDisabled();

    fireEvent.click(screen.getByTestId("loupe-toggle-btn"));
    expect(screen.getByTestId("loupe-add-snapshot-btn")).not.toBeDisabled();

    // Snapshot 1: EMIS at 0.00s (frame 0, 4x)
    fireEvent.click(screen.getByTestId("loupe-add-snapshot-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("loupe-snapshot-tray")).toBeInTheDocument();
    });
    expect(screen.getByTestId("loupe-snapshot-tray-title")).toHaveTextContent(
      "Koszyk wycinków (1)"
    );

    // Step +5 frames (0.20s -> kl. 5), switch zoom to 6x, add Snapshot 2 (EMIS)
    fireEvent.keyDown(window, { key: "ArrowRight", shiftKey: true });
    fireEvent.click(screen.getByTestId("loupe-zoom-6x"));
    fireEvent.click(screen.getByTestId("loupe-add-snapshot-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("loupe-snapshot-tray-title")).toHaveTextContent(
        "Koszyk wycinków (2)"
      );
    });

    // Switch to Acceptance ("1") at same frame 5 (0.20s), add Snapshot 3 (ACCEPT)
    fireEvent.keyDown(window, { key: "1" });
    fireEvent.click(screen.getByTestId("loupe-add-snapshot-btn"));
    await waitFor(() => {
      expect(screen.getByTestId("loupe-snapshot-tray-title")).toHaveTextContent(
        "Koszyk wycinków (3)"
      );
    });
    expect(screen.getByTestId("loupe-snapshot-item-2")).toHaveTextContent("ACCEPT");
    expect(screen.getByTestId("loupe-snapshot-item-2")).toHaveTextContent("00:00.20 · kl. 5");

    // Click thumbnail 0 to download a single snapshot
    const anchorClickSpy = jest
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(() => {});
    const appendSpy = jest.spyOn(document.body, "appendChild");

    fireEvent.click(screen.getByTestId("loupe-snapshot-download-0"));
    const singleDownloaded = appendSpy.mock.calls
      .map(([n]) => n)
      .filter((n): n is HTMLAnchorElement => n instanceof HTMLAnchorElement);
    expect(singleDownloaded.length).toBe(1);
    expect(singleDownloaded[0].download).toBe("1223583_EMIS_00-00-000_zoom4x.png");

    // Remove middle snapshot (index 1) -> tray count drops from 3 to 2
    fireEvent.click(screen.getByTestId("loupe-snapshot-remove-1"));
    expect(screen.getByTestId("loupe-snapshot-tray-title")).toHaveTextContent(
      "Koszyk wycinków (2)"
    );
    expect(screen.getByTestId("loupe-download-all-btn")).toHaveTextContent(
      "Pobierz wszystkie (2)"
    );

    // Bulk download all 2 remaining snapshots
    appendSpy.mockClear();
    fireEvent.click(screen.getByTestId("loupe-download-all-btn"));

    await waitFor(
      () => {
        const bulkAnchors = appendSpy.mock.calls
          .map(([n]) => n)
          .filter((n): n is HTMLAnchorElement => n instanceof HTMLAnchorElement);
        expect(bulkAnchors.length).toBe(2);
        expect(bulkAnchors[0].download).toBe("1223583_EMIS_00-00-000_zoom4x.png");
        expect(bulkAnchors[1].download).toBe("1223583_ACC_00-00-200_zoom6x.png");
      },
      { timeout: 2000 }
    );

    anchorClickSpy.mockRestore();
    appendSpy.mockRestore();

    // Clear entire tray
    fireEvent.click(screen.getByTestId("loupe-clear-snapshots-btn"));
    expect(screen.queryByTestId("loupe-snapshot-tray")).toBeNull();
  });
});
