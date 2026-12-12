import type { SupportFootPracticeMeasurement } from "../types";

export type SupportFootPractice = {
  baseline: SupportFootPracticeMeasurement;
} & (
  | { step: "practice" | "retest" }
  | { step: "comparison"; retest: SupportFootPracticeMeasurement }
);

const storageKey = "coachai.supportFootPractice";

export function isSupportFootMeasurement(value: unknown): value is SupportFootPracticeMeasurement {
  if (!value || typeof value !== "object") return false;
  const measurement = value as Partial<SupportFootPracticeMeasurement>;
  return typeof measurement.distanceTorsoLengths === "number"
    && Number.isFinite(measurement.distanceTorsoLengths)
    && measurement.distanceTorsoLengths >= 0
    && (measurement.kickingFoot === "left" || measurement.kickingFoot === "right")
    && typeof measurement.videoFingerprint === "string"
    && /^[0-9a-f]{64}$/.test(measurement.videoFingerprint);
}

export function getSupportFootPractice(): SupportFootPractice | null {
  try {
    const stored = JSON.parse(window.localStorage.getItem(storageKey) ?? "null");
    if (!isSupportFootMeasurement(stored?.baseline)) return null;
    const baseline = stored.baseline;
    if (stored.step === "practice" || stored.step === "retest") {
      return { step: stored.step, baseline };
    }
    if (stored.step === "comparison" && isSupportFootMeasurement(stored.retest) && !getRetestIssue(baseline, stored.retest)) {
      return { step: "comparison", baseline, retest: stored.retest };
    }
  } catch {
    // Missing or blocked storage leaves the result screen available for a new practice.
  }
  return null;
}

export function saveSupportFootPractice(practice: SupportFootPractice): boolean {
  try {
    window.localStorage.setItem(storageKey, JSON.stringify(practice));
    return true;
  } catch {
    return false;
  }
}

export function getRetestIssue(baseline: SupportFootPracticeMeasurement, retest: SupportFootPracticeMeasurement) {
  if (baseline.videoFingerprint === retest.videoFingerprint) return "Upload a new shot to compare with your first one.";
  if (baseline.kickingFoot !== retest.kickingFoot) return `Use your ${baseline.kickingFoot} foot again for this comparison.`;
  return null;
}

export function formatSupportFootDistance(measurement: SupportFootPracticeMeasurement) {
  return `${Math.round(measurement.distanceTorsoLengths * 100)}% of torso length`;
}
