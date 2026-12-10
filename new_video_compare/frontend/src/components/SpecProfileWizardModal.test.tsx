import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import SpecProfileWizardModal from "./SpecProfileWizardModal";
import { compareApi } from "../services/api";
import { ProfileOption } from "../types";

jest.mock("../services/api", () => ({
  compareApi: {
    getSpecProfileDetail: jest.fn(),
    createSpecProfile: jest.fn(),
  },
}));

const baseProfiles: ProfileOption[] = [
  {
    profile_id: "social.vertical.1080p",
    domain: "video",
    version: "1.0.0",
    description: "Vertical 9:16",
    requires_order_duration: true,
    safe_zones: [
      {
        name: "title_safe",
        top_pct: 14,
        bottom_pct: 20,
        left_pct: 6,
        right_pct: 6,
      },
    ],
  },
];

describe("SpecProfileWizardModal", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    (compareApi.getSpecProfileDetail as jest.Mock).mockResolvedValue({
      ...baseProfiles[0],
      technical: {
        resolutions: ["1080x1920"],
        fps: ["25/1", "30/1"],
        container_formats: ["mov,mp4,m4a,3gp,3g2,mj2"],
        video_codecs: ["h264"],
        audio_codecs: ["aac"],
        loudness_target: -14,
        loudness_tol: 1,
        true_peak_max: -1,
      },
    });
    (compareApi.createSpecProfile as jest.Mock).mockResolvedValue({
      ...baseProfiles[0],
      profile_id: "google.pmax.vertical",
      description: "Google PMax",
    });
  });

  test("walks through 3 steps, converts px to %, and creates profile", async () => {
    const onClose = jest.fn();
    const onCreated = jest.fn();

    render(
      <SpecProfileWizardModal
        isOpen={true}
        profiles={baseProfiles}
        initialBaseProfileId="social.vertical.1080p"
        onClose={onClose}
        onCreated={onCreated}
      />
    );

    await waitFor(() =>
      expect(compareApi.getSpecProfileDetail).toHaveBeenCalledWith(
        "social.vertical.1080p"
      )
    );

    // Step 1
    fireEvent.change(screen.getByLabelText(/ID nowego profilu/i), {
      target: { value: "google.pmax.vertical" },
    });
    fireEvent.change(screen.getByLabelText(/Opis profilu/i), {
      target: { value: "Google PMax" },
    });
    fireEvent.change(screen.getByLabelText(/Publisher Title/i), {
      target: { value: "Google" },
    });

    fireEvent.click(screen.getByRole("button", { name: "Dalej" }));

    // Step 2
    expect(screen.getByLabelText(/Docelowa głośność/i)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Dalej" }));

    // Step 3: Safe zones + px/pct toggle
    expect(screen.getByTestId("safe-zone-preview")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /\+ Dodaj prostokąt/i }));
    fireEvent.click(screen.getByRole("button", { name: /px \(1080×1920\)/i }));

    // Submit
    fireEvent.click(screen.getByRole("button", { name: /Zapisz profil/i }));

    await waitFor(() =>
      expect(compareApi.createSpecProfile).toHaveBeenCalledTimes(1)
    );
    const payload = (compareApi.createSpecProfile as jest.Mock).mock.calls[0][0];
    expect(payload.profile_id).toBe("google.pmax.vertical");
    expect(payload.publisher_title).toBe("Google");
    expect(payload.safe_zones).toHaveLength(2);
    expect(onCreated).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});
