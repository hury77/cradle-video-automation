import React from "react";
import { render, screen, fireEvent } from "@testing-library/react";
import SpecReportCard from "./SpecReportCard";
import { HumanVerdictReport } from "../types";

const sampleReport: HumanVerdictReport = {
  verdict: "FAIL",
  status_label: "Niezgodny ze specyfikacją",
  summary: "Plik nie spełnia wymagań specyfikacji: wykryto 1 błąd oraz 1 uwagę do weryfikacji.",
  profile_id: "broadcast.hd.1080p25",
  profile_sha256: "a".repeat(64),
  profile_description: "Broadcast HD 16:9",
  flags: [],
  failed_items: [
    {
      rule_id: "video.fps",
      label: "Klatkaż (FPS)",
      status: "FAIL",
      status_label: "Niezgodny",
      strength: "required",
      source: "spec",
      source_label: "Specyfikacja profilu",
      measured: "30/1",
      required: "25/1",
      description: "Wartość parametru przekracza limit.",
    },
  ],
  review_items: [
    {
      rule_id: "video.duration_s",
      label: "Czas trwania wideo (s)",
      status: "REVIEW",
      status_label: "Do weryfikacji",
      strength: "required",
      source: "order",
      source_label: "Zlecenie produkcyjne",
      measured: 15.0,
      required: null,
      description: "Brak wartości w zleceniu produkcyjnym — wymagana ręczna weryfikacja.",
    },
  ],
  passed_items: [
    {
      rule_id: "video.resolution",
      label: "Rozdzielczość obrazu",
      status: "PASS",
      status_label: "Zgodny",
      strength: "required",
      source: "spec",
      source_label: "Specyfikacja profilu",
      measured: "1920x1080",
      required: "1920x1080",
      description: "Parametr spełnia wymóg specyfikacji profilu.",
    },
  ],
  info_items: [],
  safe_zones: [],
};

describe("SpecReportCard", () => {
  test("renders failed and review items expanded and keeps passed items print-visible while collapsed on screen by default", () => {
    render(<SpecReportCard report={sampleReport} />);

    expect(screen.getByText("Niezgodny ze specyfikacją")).toBeInTheDocument();
    expect(screen.getByText("Klatkaż (FPS)")).toBeInTheDocument();
    expect(screen.getByText("Czas trwania wideo (s)")).toBeInTheDocument();

    // Passed items remain mounted in DOM with print:grid even when showPassed is collapsed
    const passedList = screen.getByTestId("spec-passed-list");
    expect(passedList).toHaveClass(
      "hidden",
      "print:grid",
      "print:grid-cols-1",
      "md:print:grid-cols-2",
      "print:gap-2"
    );
    expect(screen.getByText("Rozdzielczość obrazu")).toBeInTheDocument();

    // Accordion chevron is hidden in print mode
    const toggleBtn = screen.getByRole("button", { name: /Zaliczone kontrole \(1\)/ });
    const chevronSvg = toggleBtn.querySelector("svg");
    expect(chevronSvg).toHaveClass("print:hidden");

    // Check tiles prevent mid-card page breaks in print
    const passedCard = screen.getByText("Rozdzielczość obrazu").closest(".break-inside-avoid");
    expect(passedCard).not.toBeNull();
    expect(passedCard).toHaveClass("print:border-emerald-300");

    fireEvent.click(toggleBtn);
    expect(passedList).not.toHaveClass("hidden");
    expect(passedList).toHaveClass(
      "grid",
      "grid-cols-1",
      "md:grid-cols-2",
      "gap-2",
      "print:grid"
    );

    expect(screen.getByTestId("spec-failed-list")).toHaveClass(
      "grid",
      "grid-cols-1",
      "md:grid-cols-2",
      "gap-2"
    );
    expect(screen.getByTestId("spec-review-list")).toHaveClass(
      "grid",
      "grid-cols-1",
      "md:grid-cols-2",
      "gap-2"
    );
  });

  test("strips verbose prefixes, hides unverified flag, and renders source_url link", () => {
    const legacyReport: HumanVerdictReport = {
      ...sampleReport,
      source_url: "https://help.x.com/en/business-and-advertising/creative-ad-specifications",
      flags: [
        {
          code: "SPEC_HASH_UNVERIFIED",
          blocking: false,
          label: "Niezweryfikowano źródła specyfikacji",
          description: "Nie dostarczono kontekstu źródłowego do potwierdzenia sumy kontrolnej lub adresu URL specyfikacji.",
        },
      ],
      failed_items: [
        {
          ...sampleReport.failed_items[0],
          description:
            "Wartość parametru przekracza limit lub nie spełnia wymogu specyfikacji profilu (zmierzono: -22.0; wymagano: -14.0 (±3.0)).",
        },
      ],
      passed_items: [
        {
          ...sampleReport.passed_items[0],
          description:
            "Parametr spełnia wymóg specyfikacji profilu (zmierzono: 1080x1920; wymagano: 1080x1920).",
        },
      ],
    };

    render(<SpecReportCard report={legacyReport} />);

    expect(
      screen.queryByText("Niezweryfikowano źródła specyfikacji")
    ).not.toBeInTheDocument();

    const link = screen.getByRole("link", { name: "Źródło specyfikacji ↗" });
    expect(link).toHaveAttribute(
      "href",
      "https://help.x.com/en/business-and-advertising/creative-ad-specifications"
    );
    expect(link).toHaveAttribute("target", "_blank");
    expect(link).toHaveAttribute("rel", "noopener noreferrer");

    expect(
      screen.getByText("zmierzono: -22.0; wymagano: -14.0 (±3.0)")
    ).toBeInTheDocument();

    fireEvent.click(screen.getByText("Zaliczone kontrole (1)"));
    expect(
      screen.getByText("zmierzono: 1080x1920; wymagano: 1080x1920")
    ).toBeInTheDocument();
  });

  test("translates UI labels, check names, summary, and descriptions to EN and supports instant PL/EN switch", () => {
    const { rerender } = render(
      <SpecReportCard
        report={{
          ...sampleReport,
          source_url: "https://support.google.com/youtube/answer/1722171",
          failed_items: [
            {
              ...sampleReport.failed_items[0],
              description: "zmierzono: 30/1; wymagano: jedno z: 25/1, 24/1",
            },
            {
              rule_id: "audio.has_track",
              label: "Obecność ścieżki audio",
              status: "FAIL",
              status_label: "Niezgodny",
              strength: "required",
              source: "spec",
              source_label: "Specyfikacja profilu",
              measured: false,
              required: true,
              description: "zmierzono: nie; wymagano: tak",
            },
          ],
          passed_items: [
            {
              ...sampleReport.passed_items[0],
              description: "zmierzono: 1920x1080; wymagano: 1920x1080",
            },
          ],
        }}
        lang="PL"
      />
    );

    expect(
      screen.getByText("Raport specyfikacji technicznej (emisja)")
    ).toBeInTheDocument();
    expect(screen.getByText("Niezgodny ze specyfikacją")).toBeInTheDocument();

    rerender(
      <SpecReportCard
        report={{
          ...sampleReport,
          source_url: "https://support.google.com/youtube/answer/1722171",
          failed_items: [
            {
              ...sampleReport.failed_items[0],
              description: "zmierzono: 30/1; wymagano: jedno z: 25/1, 24/1",
            },
            {
              rule_id: "audio.has_track",
              label: "Obecność ścieżki audio",
              status: "FAIL",
              status_label: "Niezgodny",
              strength: "required",
              source: "spec",
              source_label: "Specyfikacja profilu",
              measured: false,
              required: true,
              description: "zmierzono: nie; wymagano: tak",
            },
          ],
          passed_items: [
            {
              ...sampleReport.passed_items[0],
              description: "zmierzono: 1920x1080; wymagano: 1920x1080",
            },
          ],
        }}
        lang="EN"
      />
    );

    expect(
      screen.getByText("Technical Specification Report (Emission)")
    ).toBeInTheDocument();
    expect(screen.getByText("Non-compliant")).toBeInTheDocument();
    expect(screen.getByText("Specification Source ↗")).toBeInTheDocument();
    expect(screen.getByText("Errors: 2")).toBeInTheDocument();
    expect(screen.getByText("To Review: 1")).toBeInTheDocument();
    expect(screen.getByText("Passed: 1")).toBeInTheDocument();
    expect(
      screen.getByText(
        "File does not meet specification requirements: 1 error and 1 item to review detected."
      )
    ).toBeInTheDocument();
    expect(screen.getByText("Failed Checks (2)")).toBeInTheDocument();
    expect(screen.getByText("Manual Review Required (1)")).toBeInTheDocument();
    expect(screen.getByText("Frame Rate (FPS)")).toBeInTheDocument();
    expect(screen.getByText("Audio Track Presence")).toBeInTheDocument();
    expect(
      screen.getByText("measured: 30/1; required: one of: 25/1, 24/1")
    ).toBeInTheDocument();
    expect(
      screen.getByText("measured: no; required: yes")
    ).toBeInTheDocument();
    expect(screen.getAllByText("Profile Specification").length).toBeGreaterThan(0);

    fireEvent.click(screen.getByText("Passed Checks (1)"));
    expect(screen.getByText("Video Resolution")).toBeInTheDocument();
    expect(
      screen.getByText("measured: 1920x1080; required: 1920x1080")
    ).toBeInTheDocument();
  });

  test("translates skipped report and skipReason to EN", () => {
    render(
      <SpecReportCard
        report={null}
        skipReason="Brak pasującego profilu specyfikacji dla wydawcy 'TVN (16:9)' (wymiary: 1920x1080, format: mp4)."
        lang="EN"
      />
    );

    expect(
      screen.getByText("Technical Specification Report (Emission) — Skipped")
    ).toBeInTheDocument();
    expect(screen.getByText("SKIPPED")).toBeInTheDocument();
    expect(
      screen.getByText(
        "No matching specification profile for publisher 'TVN (16:9)' (dimensions: 1920x1080, format: mp4)."
      )
    ).toBeInTheDocument();
  });

  test("strips Production Order prefixes and translates standalone 'nie' to 'no' without mangling Polish sentences", () => {
    const orderReport: HumanVerdictReport = {
      ...sampleReport,
      failed_items: [
        {
          rule_id: "video.duration_s",
          label: "Czas trwania wideo (s)",
          status: "FAIL",
          status_label: "Niezgodny",
          strength: "required",
          source: "order",
          source_label: "Zlecenie produkcyjne",
          measured: 49.2,
          required: "target=49.0, tol_frames=1",
          description:
            "Wartość parametru nie spełnia wymogu ze zlecenia produkcyjnego (measured: 49.2; required: target=49.0, tol_frames=1).",
        },
        {
          rule_id: "audio.has_track",
          label: "Obecność ścieżki audio",
          status: "FAIL",
          status_label: "Niezgodny",
          strength: "required",
          source: "spec",
          source_label: "Specyfikacja profilu",
          measured: false,
          required: true,
          description: "Wartość parametru nie spełnia nieznanego warunku (zmierzono: nie; wymagano: tak)",
        },
      ],
      passed_items: [
        {
          ...sampleReport.passed_items[0],
          rule_id: "video.duration_s_ok",
          source: "order",
          source_label: "Zlecenie produkcyjne",
          description:
            "Parametr spełnia wymóg ze zlecenia produkcyjnego (measured: 49.0; required: target=49.0, tol_frames=1).",
        },
      ],
    };

    render(<SpecReportCard report={orderReport} lang="EN" />);

    expect(
      screen.getByText("measured: 49.2; required: target=49.0, tol_frames=1")
    ).toBeInTheDocument();

    // Standalone "nie" -> "no" and "tak" -> "yes", while "nie spełnia" stays untouched
    expect(
      screen.getByText(
        "Wartość parametru nie spełnia nieznanego warunku (measured: no; required: yes)"
      )
    ).toBeInTheDocument();

    fireEvent.click(screen.getByText("Passed Checks (1)"));
    expect(
      screen.getByText("measured: 49.0; required: target=49.0, tol_frames=1")
    ).toBeInTheDocument();
  });

  it("renders baseline template badge only when inferred_campaign_baseline and no source_url", () => {
    const baselineReport: HumanVerdictReport = {
      ...sampleReport,
      profile_source_type: "inferred_campaign_baseline",
      source_url: null,
    };

    const { rerender } = render(<SpecReportCard report={baselineReport} lang="PL" />);
    expect(screen.getByTestId("spec-baseline-template-badge")).toHaveTextContent(
      "Szablon bazowy (zweryfikuj speckę)"
    );

    rerender(<SpecReportCard report={baselineReport} lang="EN" />);
    expect(screen.getByTestId("spec-baseline-template-badge")).toHaveTextContent(
      "Baseline Template (Verify Spec)"
    );

    rerender(
      <SpecReportCard
        report={{
          ...baselineReport,
          source_url: "https://specs.egplusww.pl/media/specifications/LG_Ad_Carousel_Unit_Ad_Specs_fHAUPAn.pdf",
        }}
        lang="EN"
      />
    );
    expect(screen.queryByTestId("spec-baseline-template-badge")).not.toBeInTheDocument();
  });

  it("does not render Specification Source link for placeholder example.com URLs", () => {
    render(
      <SpecReportCard
        report={{
          ...sampleReport,
          source_url: "https://example.com/specs/video/digital-olv-16x9",
        }}
        lang="EN"
      />
    );
    expect(screen.queryByText(/Specification Source/i)).not.toBeInTheDocument();
  });
});
