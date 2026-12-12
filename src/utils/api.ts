import type { AnalysisResult, EstimatedKick, FirstTouchResult, KickFrameReview, PassingResult, PassingTarget, ShotBallFlight } from "../types";

const env = import.meta.env as Record<string, string | undefined>;

export const API_BASE_URL = (env.VITE_API_BASE_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");

export type ShootingContactResult = {
  outcome: "contact_only";
  contactTimeSeconds: number;
  kickingFoot: "left" | "right" | null;
  detail: string;
  frameReview?: KickFrameReview | null;
  ballFlight?: ShotBallFlight | null;
  actionAssessment?: "ground_pass_like" | "uncertain" | null;
};

export async function analyzeShootingVideo(file: File): Promise<AnalysisResult | ShootingContactResult | EstimatedKick> {
  return analyzeVideo<AnalysisResult | ShootingContactResult | EstimatedKick>("shooting", file);
}

export function analyzePassingVideo(file: File, target: PassingTarget | null, signal: AbortSignal) {
  return analyzeVideo<PassingResult | EstimatedKick>("passing", file, target, signal);
}

export function analyzeFirstTouchVideo(file: File, signal: AbortSignal) {
  return analyzeVideo<FirstTouchResult>("first-touch", file, null, signal);
}

async function analyzeVideo<Result>(drill: "shooting" | "passing" | "first-touch", file: File, target?: PassingTarget | null, signal?: AbortSignal): Promise<Result> {
  const formData = new FormData();
  formData.append("file", file.type ? file : new Blob([file], { type: "video/octet-stream" }), file.name);
  if (target) {
    formData.append("target", JSON.stringify(target));
  }

  let response: Response;

  try {
    response = await fetch(`${API_BASE_URL}/analyze/${drill}`, {
      method: "POST",
      body: formData,
      signal,
    });
  } catch {
    throw new Error("Please make sure the backend is running and try again.");
  }

  if (!response.ok) {
    const detail = await readErrorDetail(response);
    throw new Error(detail ?? "Please make sure the backend is running and try again.");
  }

  try {
    return (await response.json()) as Result;
  } catch {
    throw new Error("Analysis request returned an invalid response.");
  }
}

async function readErrorDetail(response: Response) {
  try {
    const body = (await response.json()) as { detail?: unknown };
    return typeof body.detail === "string" ? body.detail : null;
  } catch {
    return null;
  }
}
