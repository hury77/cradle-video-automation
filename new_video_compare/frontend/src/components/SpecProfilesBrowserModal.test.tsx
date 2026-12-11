import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import SpecProfilesBrowserModal from "./SpecProfilesBrowserModal";
import { compareApi } from "../services/api";
import { ProfileOption } from "../types";

jest.mock("../services/api", () => ({
  compareApi: {
    getSpecProfileDetail: jest.fn(),
    downloadSpecProfilePdf: jest.fn(),
  },
}));

const sampleProfiles: ProfileOption[] = [
  {
    profile_id: "base.16x9.1080p",
    domain: "video",
    version: "1.0.0",
    description: "Base 16:9",
    requires_order_duration: false,
    safe_zones: [],
    is_custom: false,
    aspect_ratio: "16:9",
  },
  {
    profile_id: "yt.bumper.16x9",
    domain: "video",
    version: "1.0.0",
    description: "YouTube Bumper",
    requires_order_duration: true,
    safe_zones: [],
    is_custom: true,
    aspect_ratio: "16:9",
    metadata: {
      publisher_title: "YouTube",
      publisher_format_name: "Bumper 6s",
    },
  },
  {
    profile_id: "yt.shorts.9x16",
    domain: "video",
    version: "1.0.0",
    description: "YouTube Shorts",
    requires_order_duration: true,
    safe_zones: [],
    is_custom: true,
    aspect_ratio: "9:16",
    metadata: {
      publisher_title: "  YouTube  ",
      publisher_format_name: "Shorts",
    },
  },
  {
    profile_id: "meta.reels.9x16",
    domain: "video",
    version: "1.0.0",
    description: "Meta Reels",
    requires_order_duration: false,
    safe_zones: [],
    is_custom: true,
    aspect_ratio: "9:16",
    metadata: {
      publisher_title: "Meta",
      publisher_format_name: "Reels",
    },
  },
];

describe("SpecProfilesBrowserModal", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    (compareApi.getSpecProfileDetail as jest.Mock).mockResolvedValue({
      ...sampleProfiles[0],
      technical: {
        resolutions: ["1920x1080"],
        fps: ["25/1"],
        container_formats: ["mp4"],
        video_codecs: ["h264"],
        audio_codecs: ["aac"],
        loudness_target: -23,
        loudness_tol: 1,
        true_peak_max: -1,
      },
    });
  });

  test("displays unique normalized publishers and profiles counts in PL and updates on filtering", async () => {
    render(
      <SpecProfilesBrowserModal
        isOpen={true}
        profiles={sampleProfiles}
        onClose={jest.fn()}
        onClone={jest.fn()}
        onEdit={jest.fn()}
      />
    );

    await waitFor(() =>
      expect(compareApi.getSpecProfileDetail).toHaveBeenCalled()
    );
    await waitFor(() =>
      expect(screen.queryByText(/Ładowanie szczegółów/i)).not.toBeInTheDocument()
    );

    expect(
      screen.getByTestId("spec-browser-publishers-count")
    ).toHaveTextContent("Wydawcy: 2");
    expect(
      screen.getByTestId("spec-browser-profiles-count")
    ).toHaveTextContent("Profile: 4");

    // Filter by search
    const searchInput = screen.getByPlaceholderText(
      /Szukaj po ID, wydawcy, opisie/i
    );
    fireEvent.change(searchInput, { target: { value: "youtube" } });

    expect(
      screen.getByTestId("spec-browser-publishers-count")
    ).toHaveTextContent("Wydawcy: 2");
    expect(
      screen.getByTestId("spec-browser-profiles-count")
    ).toHaveTextContent("Profile: 2 / 4");

    // Further filter by aspect ratio
    const aspectSelect = screen.getByDisplayValue("Proporcje: Wszystkie");
    fireEvent.change(aspectSelect, { target: { value: "9:16" } });

    expect(
      screen.getByTestId("spec-browser-profiles-count")
    ).toHaveTextContent("Profile: 1 / 4");

    // Reset filters
    fireEvent.change(searchInput, { target: { value: "" } });
    fireEvent.change(aspectSelect, { target: { value: "all" } });

    expect(
      screen.getByTestId("spec-browser-profiles-count")
    ).toHaveTextContent("Profile: 4");
    await waitFor(() =>
      expect(screen.queryByText(/Ładowanie szczegółów/i)).not.toBeInTheDocument()
    );
  });

  test("renders EN labels when lang is EN", async () => {
    render(
      <SpecProfilesBrowserModal
        isOpen={true}
        profiles={sampleProfiles}
        lang="EN"
        onClose={jest.fn()}
        onClone={jest.fn()}
        onEdit={jest.fn()}
      />
    );

    await waitFor(() =>
      expect(compareApi.getSpecProfileDetail).toHaveBeenCalled()
    );
    await waitFor(() =>
      expect(screen.queryByText(/Ładowanie szczegółów/i)).not.toBeInTheDocument()
    );

    expect(
      screen.getByTestId("spec-browser-publishers-count")
    ).toHaveTextContent("Publishers: 2");
    expect(
      screen.getByTestId("spec-browser-profiles-count")
    ).toHaveTextContent("Profiles: 4");

    fireEvent.change(screen.getByDisplayValue("Wydawca: Wszystkie"), {
      target: { value: "Meta" },
    });

    expect(
      screen.getByTestId("spec-browser-profiles-count")
    ).toHaveTextContent("Profiles: 1 / 4");
    await waitFor(() =>
      expect(screen.queryByText(/Ładowanie szczegółów/i)).not.toBeInTheDocument()
    );
  });
});
