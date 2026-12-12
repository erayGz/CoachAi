import type { SupportFootPracticeMeasurement } from "../types";
import { isSupportFootMeasurement } from "./supportFootPractice";
import { getWeekStartDate } from "./trainingPlan";
import type { TrainingTimer } from "./trainingSessionTimer";

type TrainingFocus = { week: string; baseline: SupportFootPracticeMeasurement; addedAt: number };
export type TrainingLogEntry = {
  id: string;
  track: TrainingTimer["track"];
  day: number;
  completedAt: number;
  note: string;
};

const focusKey = "coachai.calendarFocus.v1";
const logKey = "coachai.trainingLog.v1";
const maxNoteLength = 300;

export function readTrainingStorage(key: string): unknown {
  try { return JSON.parse(localStorage.getItem(key) ?? "null"); } catch { return null; }
}

export function saveTrainingStorage(key: string, value: unknown): boolean {
  try {
    localStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

export function readTrainingFocus(): TrainingFocus | null {
  const saved = readTrainingStorage(focusKey) as Partial<TrainingFocus> | null;
  if (!saved || typeof saved.week !== "string" || typeof saved.addedAt !== "number"
    || !Number.isFinite(saved.addedAt) || !isSupportFootMeasurement(saved.baseline)) return null;
  return { week: saved.week, baseline: saved.baseline, addedAt: saved.addedAt };
}

export function addSupportFootToWeek(baseline: SupportFootPracticeMeasurement) {
  const now = new Date();
  const week = getWeekStartDate(now);
  const existing = readTrainingFocus();
  if (existing?.week === week && existing.baseline.videoFingerprint === baseline.videoFingerprint) return true;
  return saveTrainingStorage(focusKey, { week, baseline, addedAt: now.getTime() });
}

export function readTrainingLog(): TrainingLogEntry[] {
  const saved = readTrainingStorage(logKey);
  if (!Array.isArray(saved)) return [];
  return saved.filter((entry): entry is TrainingLogEntry => !!entry && typeof entry.id === "string"
    && (entry.track === "shooting" || entry.track === "passing") && Number.isInteger(entry.day)
    && entry.day >= 1 && entry.day <= 5 && typeof entry.completedAt === "number"
    && Number.isFinite(entry.completedAt) && Math.abs(entry.completedAt) <= 8.64e15 && typeof entry.note === "string");
}

export function recordCompletedTraining(timer: Extract<TrainingTimer, { status: "finished" }>) {
  const entries = readTrainingLog();
  const completedAt = timer.completedAt ?? Date.now();
  const id = timer.runId ?? `legacy:${timer.track}:${timer.day}`;
  if (entries.some((entry) => entry.id === id)) return { entries, id, saved: true };
  const next = [{ id, track: timer.track, day: timer.day, completedAt, note: "" }, ...entries];
  return { entries: next, id, saved: saveTrainingStorage(logKey, next) };
}

export function saveTrainingNote(id: string, note: string) {
  const entries = readTrainingLog();
  if (!entries.some((entry) => entry.id === id)) return null;
  const next = entries.map((entry) => entry.id === id ? { ...entry, note: note.trim().slice(0, maxNoteLength) } : entry);
  return saveTrainingStorage(logKey, next) ? next : null;
}

export { maxNoteLength };
