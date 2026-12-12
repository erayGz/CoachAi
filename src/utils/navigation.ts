import type { Screen } from "../types";

export const initialScreen: Screen = "splash";

export const screenRegistry: { id: Screen; label: string }[] = [
  { id: "splash", label: "Splash" },
  { id: "dashboard", label: "Home" },
  { id: "labs", label: "Labs" },
  { id: "training", label: "Training" },
  { id: "shooting-guide", label: "Guide" },
  { id: "passing", label: "Pass Lab" },
  { id: "first-touch", label: "First Touch Lab" },
  { id: "video-upload", label: "Upload" },
  { id: "processing", label: "Processing" },
  { id: "results", label: "Results" },
  { id: "history", label: "History" },
  { id: "profile", label: "Profile" },
];

const labFlow: Screen[] = [
  "labs",
  "shooting-guide",
  "passing",
  "first-touch",
  "video-upload",
  "processing",
  "results",
];

export function isLabScreen(screen: Screen) {
  return labFlow.includes(screen);
}
