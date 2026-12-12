import { getTrainingDay, type TrainingTrack } from "../data/trainingSessions";

type SessionPosition = { track: TrainingTrack; day: number; index: number; runId?: string };
export type TrainingTimer = SessionPosition & (
  | { status: "running"; endsAt: number }
  | { status: "paused"; remaining: number }
  | { status: "finished"; completedAt?: number }
);

export function startTraining(track: TrainingTrack, day: number, now: number): TrainingTimer {
  const first = getTrainingDay(track, day).phases[0];
  const runId = globalThis.crypto?.randomUUID?.() ?? `${now}-${Math.random().toString(36).slice(2)}`;
  return { track, day, runId, index: 0, status: "running", endsAt: now + first.minutes * 60_000 };
}

export function advanceTraining(timer: TrainingTimer, now: number): TrainingTimer {
  if (timer.status !== "running" || timer.endsAt > now) return timer;
  const { track, day, index, runId } = timer;
  const next = getTrainingDay(track, day).phases[index + 1];
  return next ? { track, day, runId, index: index + 1, status: "running", endsAt: now + next.minutes * 60_000 }
    : { track, day, runId, index, status: "finished", completedAt: now };
}

export function toggleTrainingPause(timer: TrainingTimer, now: number): TrainingTimer {
  const { track, day, index, runId } = timer;
  if (timer.status === "running") {
    if (timer.endsAt <= now) return advanceTraining(timer, now);
    return { track, day, runId, index, status: "paused", remaining: timer.endsAt - now };
  }
  if (timer.status === "paused") return { track, day, runId, index, status: "running", endsAt: now + timer.remaining };
  return timer;
}

export function formatTrainingClock(timer: TrainingTimer, now: number) {
  const remaining = timer.status === "running" ? timer.endsAt - now : timer.status === "paused" ? timer.remaining : 0;
  const seconds = Math.max(0, Math.ceil(remaining / 1000));
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
}

export function isTrainingTimer(value: unknown): value is TrainingTimer {
  if (typeof value !== "object" || value === null) return false;
  const candidate = value as Partial<TrainingTimer>;
  if (candidate.runId !== undefined && typeof candidate.runId !== "string") return false;
  if ((candidate.track !== "shooting" && candidate.track !== "passing") || typeof candidate.day !== "number"
    || !Number.isInteger(candidate.day) || candidate.day < 1 || candidate.day > 5 || typeof candidate.index !== "number"
    || !Number.isInteger(candidate.index) || candidate.index < 0 || !getTrainingDay(candidate.track, candidate.day).phases[candidate.index]) return false;
  if (candidate.status === "running") return Number.isFinite(candidate.endsAt);
  if (candidate.status === "paused") return typeof candidate.remaining === "number" && Number.isFinite(candidate.remaining) && candidate.remaining > 0;
  return candidate.status === "finished" && (candidate.completedAt === undefined
    || (Number.isFinite(candidate.completedAt) && Math.abs(candidate.completedAt) <= 8.64e15));
}
