jest.mock("wavesurfer.js", () => ({}));

import { computeArppAlignment } from "./VideoComparison";

describe("computeArppAlignment", () => {
  it("keeps positive displayDuration when is_arpp_slate is true and loadedDuration comes from shorter 5s acceptance file", () => {
    const res = computeArppAlignment({
      isSingleVideoJob: false,
      isArppSlate: true,
      durAcc: 5.0,
      durEmi: 15.0,
      loadedDuration: 5.0,
    });
    expect(res.acceptanceOffset).toBe(0);
    expect(res.emissionOffset).toBe(10.0);
    expect(res.displayDuration).toBe(5.0);
  });

  it("computes 10s acceptance offset when acceptance is longer (e.g. 25s vs 15s)", () => {
    const res = computeArppAlignment({
      isSingleVideoJob: false,
      isArppSlate: true,
      durAcc: 25.0,
      durEmi: 15.0,
      loadedDuration: 15.0,
    });
    expect(res.acceptanceOffset).toBe(10.0);
    expect(res.emissionOffset).toBe(0);
    expect(res.displayDuration).toBe(15.0);
  });
});
