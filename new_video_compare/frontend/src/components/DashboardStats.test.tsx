import React from "react";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import Dashboard from "./Dashboard";
import { compareApi, DashboardStats } from "../services/api";

jest.mock("react-chartjs-2", () => ({
  Line: ({ data, options }: any) => (
    <div
      data-testid="mock-line-chart"
      data-labels={JSON.stringify(data?.labels || [])}
      data-datasets={JSON.stringify(data?.datasets || [])}
      data-legend={String(options?.plugins?.legend?.display)}
    />
  ),
}));

jest.mock("../services/api", () => ({
  compareApi: {
    getJobs: jest.fn(),
    getDashboardStats: jest.fn(),
    getSpecProfiles: jest.fn(),
    cleanupOldJobs: jest.fn(),
  },
}));

const mockStatsFull: DashboardStats = {
  kpi: {
    total_jobs: 10,
    active_jobs: 0,
    success_rate: 90,
    avg_processing_time: 12.5,
    throughput_24h: 3,
  },
  chart_data: [
    { date: "2026-12-13", count: 2 },
    { date: "2026-12-14", count: 3 },
  ],
  breakdown: { completed: 9, failed: 1, pending: 0 },
  clients: [
    { name: "Electrolux", total: 6, completed: 5, failed: 1 },
    { name: "Philips", total: 4, completed: 4, failed: 0 },
  ],
  publishers: [
    { name: "DPG Media", total: 5, completed: 5, failed: 0 },
    { name: "TVN", total: 3, completed: 2, failed: 1 },
  ],
  unassigned_publisher_jobs: 2,
  client_trends: {
    labels: ["2026-12-13", "2026-12-14"],
    series: [
      { name: "Electrolux", data: [1, 2] },
      { name: "Philips", data: [1, 1] },
    ],
  },
  publisher_trends: {
    labels: ["2026-12-13", "2026-12-14"],
    series: [
      { name: "DPG Media", data: [2, 1] },
      { name: "TVN", data: [0, 2] },
    ],
  },
  storage: {
    total_size_gb: 1.5,
    file_count: 20,
    db_size_mb: 4.2,
    kb_count: 15,
  },
  recent_logs: [],
};

describe("Dashboard Stats Client/Publisher toggle", () => {
  beforeEach(() => {
    jest.clearAllMocks();
    (compareApi.getJobs as jest.Mock).mockResolvedValue([]);
    (compareApi.getSpecProfiles as jest.Mock).mockResolvedValue([]);
    (compareApi.getDashboardStats as jest.Mock).mockResolvedValue(mockStatsFull);
  });

  test("toggles between Clients and Publishers in PL and updates chart and table", async () => {
    render(<Dashboard onSelectJob={jest.fn()} viewMode="stats" lang="PL" theme="dark" />);

    await waitFor(() => expect(screen.getByTestId("mock-line-chart")).toBeInTheDocument());

    expect(screen.getByTestId("job-trend-heading")).toHaveTextContent("Trend zleceń — Klienci");
    expect(screen.getByTestId("entity-table-heading")).toHaveTextContent("Top Klienci");
    expect(screen.getByText("Electrolux")).toBeInTheDocument();

    let datasets = JSON.parse(screen.getByTestId("mock-line-chart").getAttribute("data-datasets") || "[]");
    expect(datasets.map((d: any) => d.label)).toEqual(["Electrolux", "Philips"]);

    // Switch via trend toggle to Publishers
    fireEvent.click(screen.getByTestId("trend-toggle-publishers"));

    expect(screen.getByTestId("job-trend-heading")).toHaveTextContent("Trend zleceń — Wydawcy");
    expect(screen.getByTestId("entity-table-heading")).toHaveTextContent("Top Wydawcy");
    expect(screen.getByText("DPG Media")).toBeInTheDocument();
    expect(screen.getByTestId("unassigned-publishers-info")).toHaveTextContent("Zadania bez przypisanego wydawcy: 2");

    datasets = JSON.parse(screen.getByTestId("mock-line-chart").getAttribute("data-datasets") || "[]");
    expect(datasets.map((d: any) => d.label)).toEqual(["DPG Media", "TVN"]);

    // Click row to filter chart to TVN, then click again to reset
    fireEvent.click(screen.getByTestId("entity-row-TVN"));
    datasets = JSON.parse(screen.getByTestId("mock-line-chart").getAttribute("data-datasets") || "[]");
    expect(datasets.map((d: any) => d.label)).toEqual(["TVN"]);

    fireEvent.click(screen.getByTestId("entity-row-TVN"));
    datasets = JSON.parse(screen.getByTestId("mock-line-chart").getAttribute("data-datasets") || "[]");
    expect(datasets.map((d: any) => d.label)).toEqual(["DPG Media", "TVN"]);
  });

  test("renders EN labels and empty publisher state with Switch to All Time button", async () => {
    const emptyPubStats: DashboardStats = {
      ...mockStatsFull,
      publishers: [],
      publisher_trends: { labels: ["2026-12-13", "2026-12-14"], series: [] },
    };
    (compareApi.getDashboardStats as jest.Mock).mockResolvedValue(emptyPubStats);

    render(<Dashboard onSelectJob={jest.fn()} viewMode="stats" lang="EN" theme="light" />);
    await waitFor(() => expect(screen.getByTestId("mock-line-chart")).toBeInTheDocument());

    expect(screen.getByTestId("job-trend-heading")).toHaveTextContent("Job Trend — Clients");
    expect(screen.getByTestId("entity-table-heading")).toHaveTextContent("Top Clients");

    // Change range to 7d, then switch via table toggle to Publishers
    fireEvent.change(screen.getByLabelText("Chart range"), { target: { value: "7d" } });
    const tableTogglePublishers = await screen.findByTestId("table-toggle-publishers");
    fireEvent.click(tableTogglePublishers);

    await waitFor(() => expect(screen.getByTestId("publisher-trends-empty")).toBeInTheDocument());
    expect(screen.getByTestId("publisher-trends-empty")).toHaveTextContent("No assigned publishers in the selected range.");

    fireEvent.click(screen.getByText("Switch to All Time"));
    await waitFor(() => expect(compareApi.getDashboardStats).toHaveBeenCalledWith("all"));
  });
});
