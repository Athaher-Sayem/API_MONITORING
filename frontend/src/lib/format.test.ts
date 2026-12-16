import { describe, expect, it } from "vitest";
import { formatBytes, formatDuration, formatMs, formatPercent, healthTone, statusLabel, truncate } from "./format";

describe("format helpers", () => {
  it("formats durations across units", () => {
    expect(formatDuration(42)).toBe("42s");
    expect(formatDuration(125)).toBe("2m 5s");
    expect(formatDuration(3725)).toBe("1h 2m");
    expect(formatDuration(90000)).toBe("1d 1h");
  });

  it("formats latency with sensible precision", () => {
    expect(formatMs(12.34)).toBe("12.3 ms");
    expect(formatMs(234.6)).toBe("235 ms");
    expect(formatMs(1530)).toBe("1.53 s");
    expect(formatMs(null)).toBe("—");
  });

  it("maps statuses to labels and tones", () => {
    expect(statusLabel("partial_degradation")).toBe("Partial degradation");
    expect(healthTone("down")).toBe("danger");
    expect(healthTone("healthy")).toBe("success");
    expect(healthTone("paused")).toBe("neutral");
  });

  it("formats bytes, percentages and truncation", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(formatPercent(99.987, 2)).toBe("99.99%");
    expect(truncate("abcdefghij", 5)).toBe("abcd…");
  });
});
