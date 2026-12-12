import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import VideoLoupeOverlay, {
  buildLoupeFilename,
  computeObjectContainMetrics,
  computeSourceCropRect,
  formatLoupeTimestamp,
  VideoLoupeHandle,
} from "./VideoLoupeOverlay";
import VideoComparison from "./VideoComparison";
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
    expect(screen.getByTestId("loupe-capture-btn")).toHaveTextContent("Capture Crop");
    expect(screen.getByTestId("loupe-copy-btn")).toHaveTextContent("Copy Crop");
  });
});
