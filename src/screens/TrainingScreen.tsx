import { useEffect, useRef, useState } from "react";
import { Check, ChevronRight, Clock3, X } from "lucide-react";
import { BottomNav, Header } from "../components";
import { TrainingJournal, TrainingNote } from "../components/TrainingJournal";
import { difficultyLevels, practicePlans } from "../data/practicePlans";
import { getTrainingDay, type TrainingPhase, type TrainingTrack } from "../data/trainingSessions";
import type { AppScreenProps } from "../types";
import { readTrainingFocus, readTrainingLog, readTrainingStorage as readStorage, recordCompletedTraining,
  saveTrainingStorage as saveStorage } from "../utils/playerTraining";
import { formatSupportFootDistance, getSupportFootPractice, saveSupportFootPractice } from "../utils/supportFootPractice";
import { getWeekStartDate } from "../utils/trainingPlan";
import { G } from "../utils/theme";
import {
  advanceTraining, formatTrainingClock, isTrainingTimer, startTraining, toggleTrainingPause, type TrainingTimer,
} from "../utils/trainingSessionTimer";

const cardStyle = { background: G.card, border: `1px solid ${G.border}`, color: G.whiteDim };
const primaryStyle = { background: G.green, color: G.bg };
const actionClass = "w-full rounded-xl px-4 py-3 text-sm font-bold";
const modes = ["shooting", "passing", "mixed"] as const;
type TrainingMode = typeof modes[number];
type ScheduledSession = { track: TrainingTrack; day: number };
const mixedSessions: ScheduledSession[] = [
  { track: "shooting", day: 1 }, { track: "passing", day: 1 }, { track: "shooting", day: 2 },
  { track: "passing", day: 2 }, { track: "shooting", day: 3 },
];
const supportFootDay = practicePlans["shooting-support-foot"].level;
const weekdays = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"] as const;
type Weekday = typeof weekdays[number];
const timerKey = "coachai.trainingTimer.v1";
const daysKey = "coachai.trainingDays.v1";
const matchDayKey = "coachai.trainingMatchDay.v1";
const modeKey = "coachai.trainingCalendarMode.v1";

function Instructions({ phase }: { phase: TrainingPhase }) {
  return (
    <ol className="list-decimal space-y-2 pl-5 text-sm leading-relaxed">
      {phase.instructions.map((instruction) => <li key={instruction}>{instruction}</li>)}
    </ol>
  );
}

function PhaseDialog({ phase, onClose }: { phase: TrainingPhase; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { dialog.current?.showModal(); }, []);

  return (
    <dialog ref={dialog} onClose={onClose} aria-labelledby="training-phase-title"
      className="m-auto w-[calc(100%_-_2rem)] max-w-sm rounded-2xl p-0 backdrop:bg-black/70"
      style={cardStyle} onClick={(event) => {
        if (event.target === event.currentTarget) dialog.current?.close();
      }}>
      <div className="space-y-3 p-5">
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="text-xs font-bold" style={{ color: G.green }}>{phase.minutes} min</p>
            <h2 id="training-phase-title" className="mt-1 font-bold" style={{ color: G.white }}>{phase.title}</h2>
          </div>
          <button type="button" className="rounded-lg p-2" aria-label="Close activity" onClick={() => dialog.current?.close()}><X size={18} /></button>
        </div>
        <Instructions phase={phase} />
      </div>
    </dialog>
  );
}

export function TrainingScreen({ go, selectedPracticePlan, onClearSelectedVideo }: AppScreenProps) {
  const suggested = selectedPracticePlan ? practicePlans[selectedPracticePlan] : null;
  const [mode, setMode] = useState<TrainingMode>(() => {
    const storedMode = readStorage(modeKey);
    const saved = modes.find((option) => option === storedMode);
    if (saved === "mixed" && suggested && mixedSessions.some(({ track, day }) => track === suggested.lab && day === suggested.level)) return saved;
    return suggested?.lab ?? saved ?? "shooting";
  });
  const [selection, setSelection] = useState<ScheduledSession | null>(null);
  const [focus] = useState(readTrainingFocus);
  const [entries, setEntries] = useState(readTrainingLog);
  const [logError, setLogError] = useState(false);
  const [retestError, setRetestError] = useState(false);
  const [matchDay, setMatchDay] = useState<Weekday | null>(() => {
    const saved = readStorage(matchDayKey);
    return weekdays.find((weekday) => weekday === saved) ?? null;
  });
  const [details, setDetails] = useState<TrainingPhase | null>(null);
  const [timer, setTimer] = useState<TrainingTimer | null>(() => {
    const saved = readStorage(timerKey);
    return isTrainingTimer(saved) ? saved : null;
  });
  const [completed, setCompleted] = useState<string[]>(() => {
    const saved = readStorage(daysKey);
    return Array.isArray(saved) ? saved.filter((key): key is string => typeof key === "string") : [];
  });
  const [now, setNow] = useState(Date.now);
  const week = getWeekStartDate(new Date(now));
  const weeklyFocus = focus?.week === week ? focus : null;
  const weekEntries = entries.filter((entry) => getWeekStartDate(new Date(entry.completedAt)) === week);
  const focusCompleted = focus && entries.some((entry) =>
    entry.track === "shooting" && entry.day === supportFootDay && entry.completedAt >= focus.addedAt);
  const comparison = focusCompleted ? getSupportFootPractice() : null;
  const focusComparison = comparison?.step === "comparison" && comparison.baseline.videoFingerprint === focus?.baseline.videoFingerprint
    ? comparison : null;
  const calendarSessions = mode === "mixed" ? mixedSessions : difficultyLevels.map(({ value }) => ({ track: mode, day: value }));
  const restDay = matchDay ? weekdays[(weekdays.indexOf(matchDay) + 1) % weekdays.length] : null;
  const trainingDays = matchDay
    ? weekdays.filter((weekday) => weekday !== matchDay && weekday !== restDay)
    : weekdays.slice(0, difficultyLevels.length);
  const slot = selection ? calendarSessions.findIndex(({ track, day }) => track === selection.track && day === selection.day) : -1;
  const weekday = slot < 0 ? null : trainingDays[slot];
  const session = selection ? getTrainingDay(selection.track, selection.day) : null;
  const current = timer && timer.track === selection?.track && timer.day === selection?.day ? timer : null;
  const active = timer !== null && timer.status !== "finished";
  const phase = current && session?.phases[current.index];
  const next = current && session?.phases[current.index + 1];
  const completedCount = calendarSessions.filter(({ track, day }) =>
    weekEntries.some((entry) => entry.track === track && entry.day === day)).length;
  const lifetimeCount = calendarSessions.filter(({ track, day }) => completed.includes(`${track}:${day}`)).length;
  const finishedEntry = current?.status === "finished" ? entries.find((entry) =>
    entry.id === (current.runId ?? `legacy:${current.track}:${current.day}`)) : null;

  useEffect(() => {
    saveStorage(timerKey, timer);
    if (timer?.status !== "finished") return;
    const log = recordCompletedTraining(timer);
    setEntries(log.entries);
    setLogError(!log.saved);
    const key = `${timer.track}:${timer.day}`;
    setCompleted((previous) => previous.includes(key) ? previous : [...previous, key]);
  }, [timer]);

  useEffect(() => { saveStorage(daysKey, completed); }, [completed]);

  useEffect(() => {
    if (timer?.status !== "running" || selection?.day !== timer.day || selection.track !== timer.track) return;
    function tick() {
      const time = Date.now();
      setNow(time);
      setTimer((previous) => previous ? advanceTraining(previous, time) : null);
    }
    tick();
    const interval = window.setInterval(tick, 250);
    return () => window.clearInterval(interval);
  }, [timer, selection]);

  function changePause() {
    const time = Date.now();
    setNow(time);
    setTimer((previous) => previous ? toggleTrainingPause(previous, time) : null);
  }

  function backToRoadmap() {
    if (current?.status === "running") {
      const time = Date.now();
      setTimer(toggleTrainingPause(current, time));
    } else if (current?.status === "finished") {
      setTimer(null);
    }
    setNow(Date.now());
    setSelection(null);
  }

  function reopenSession() {
    if (!timer) return;
    if (!calendarSessions.some(({ track, day }) => track === timer.track && day === timer.day)) setMode(timer.track);
    setSelection({ track: timer.track, day: timer.day });
  }

  function openRetest() {
    if (!focus) return;
    if (!saveSupportFootPractice({ step: "retest", baseline: focus.baseline })) {
      setRetestError(true);
      return;
    }
    onClearSelectedVideo();
    go("video-upload");
  }

  return (
    <div className="coachai-has-bottom-nav flex h-full flex-col">
      <Header title={weekday === null ? "Training Sessions" : `${weekday} · ${selection?.track === "shooting" ? "Shooting" : "Passing"}`}
        onBack={() => selection === null ? go("labs") : backToRoadmap()} />
      <div key={`${selection?.track}:${selection?.day}:${current?.index ?? "preview"}`} className="coachai-scroll-content flex-1 space-y-4 overflow-y-auto px-5 pb-6">
        {!session && (
          <>
            <div className="grid grid-cols-3 gap-2 rounded-2xl p-1" style={cardStyle} aria-label="Training tracks">
              {modes.map((name) => (
                <button key={name} type="button" aria-pressed={mode === name} className="rounded-xl py-2.5 text-sm font-bold capitalize"
                  style={{ background: mode === name ? G.greenDim : "transparent", color: mode === name ? G.green : G.whiteDim }}
                  onClick={() => { setMode(name); saveStorage(modeKey, name); }}>{name}</button>
              ))}
            </div>
            <section className="rounded-2xl border px-4 py-3" style={{ background: G.greenDim, borderColor: G.greenBorder }}>
              <h2 className="font-bold capitalize" style={{ color: G.white }}>{mode} weekly schedule</h2>
              <p className="mt-1 text-xs" style={{ color: G.whiteDim }}>{completedCount} of {calendarSessions.length} sessions complete this week</p>
              {lifetimeCount > completedCount && <p className="mt-1 text-xs" style={{ color: G.whiteDim }}>{lifetimeCount} different sessions completed overall</p>}
            </section>
            {(weeklyFocus || focusCompleted) && mode !== "passing" && (
              <section className="space-y-2 rounded-2xl p-4" style={cardStyle}>
                <h2 className="font-bold" style={{ color: G.white }}>{weeklyFocus ? "This week’s focus" : "Previous focus"} · Support foot</h2>
                {!focusComparison && <p className="text-sm">{focusCompleted ? "Focus session complete. You can compare a new shot whenever you’re ready."
                  : "Work through the highlighted shooting session to practise consistent support-foot placement."}</p>}
                {focusCompleted && !focusComparison && <button type="button" className={actionClass} style={primaryStyle}
                  onClick={openRetest}>Optional shot comparison</button>}
                {retestError && <p role="alert" className="text-sm">The comparison could not be saved in this browser.</p>}
                {focusComparison && (
                  <>
                    <dl className="grid grid-cols-2 gap-3 text-sm">
                      <div><dt>First shot</dt><dd>{formatSupportFootDistance(focusComparison.baseline)}</dd></div>
                      <div><dt>After practice</dt><dd>{formatSupportFootDistance(focusComparison.retest)}</dd></div>
                    </dl>
                    <p className="text-xs">Both distances are estimates from the camera view.</p>
                  </>
                )}
              </section>
            )}
            <TrainingJournal week={week} entries={entries} onSave={setEntries} />
            <section className="space-y-2 rounded-2xl p-3" style={cardStyle}>
              <label className="flex items-center justify-between gap-3 text-sm font-bold" style={{ color: G.white }}>
                Match day
                <select value={matchDay ?? ""} className="min-w-0 rounded-lg px-2 py-2 text-sm" style={cardStyle}
                  aria-describedby="training-match-day-help" onChange={(event) => {
                    const selected = weekdays.find((weekday) => weekday === event.target.value) ?? null;
                    setMatchDay(selected);
                    saveStorage(matchDayKey, selected);
                  }}>
                  <option value="">No match scheduled</option>
                  {weekdays.map((weekday) => <option key={weekday}>{weekday}</option>)}
                </select>
              </label>
              <p id="training-match-day-help" className="text-xs leading-relaxed">
                Applies to all schedules. The day after your match stays free for rest.
              </p>
            </section>
            {active && <button type="button" className={actionClass} style={primaryStyle} onClick={reopenSession}>Return to current session</button>}
            <ol className="relative ml-5 space-y-3 border-l pb-1" style={{ borderColor: G.greenBorder }}>
              {weekdays.map((weekday) => {
                const scheduled = calendarSessions[trainingDays.indexOf(weekday)];
                if (!scheduled) {
                  return (
                    <li key={weekday} className="relative pl-7">
                      <div className="flex items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-sm" style={cardStyle}>
                        <span className="absolute -left-5 top-1/2 grid h-10 w-10 -translate-y-1/2 place-items-center rounded-full text-[10px] font-bold"
                          aria-hidden="true" style={{ background: G.card2, color: G.whiteDim, border: `1px solid ${G.border}` }}>{weekday.slice(0, 3)}</span>
                        <span className="font-semibold">{weekday}</span>
                        <span className="text-xs">{weekday === matchDay ? "Match day" : "Rest day"}</span>
                      </div>
                    </li>
                  );
                }
                const { track, day } = scheduled;
                const { title } = difficultyLevels[day - 1];
                const done = weekEntries.some((entry) => entry.track === track && entry.day === day);
                const focusSession = weeklyFocus && track === "shooting" && day === supportFootDay;
                const recommended = focusSession || (suggested?.lab === track && suggested.level === day);
                const trainingDay = getTrainingDay(track, day);
                return (
                  <li key={weekday} className="relative pl-7">
                    <button type="button" onClick={() => setSelection(scheduled)}
                      className="group flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-left text-sm"
                      style={recommended ? { ...cardStyle, borderColor: G.green } : cardStyle}>
                      <span className="absolute -left-5 top-1/2 grid h-10 w-10 -translate-y-1/2 place-items-center rounded-full text-[10px] font-bold"
                        aria-hidden="true" style={{ background: done ? G.green : G.card2, color: done ? G.bg : G.green, border: `1px solid ${G.greenBorder}` }}>{weekday.slice(0, 3)}</span>
                      <span>
                        <span className="block text-xs capitalize" style={{ color: G.whiteDim }}>
                          {weekday} · {mode === "mixed" && `${track} · `}{title} · {trainingDay.activeMinutes} min active
                        </span>
                        <span className="mt-0.5 block font-bold" style={{ color: G.white }}>{trainingDay.title}</span>
                        {recommended && <span className="text-xs" style={{ color: G.green }}>{focusSession ? "Your weekly focus" : "Suggested from your feedback"}</span>}
                      </span>
                      {done ? <Check className="shrink-0" size={16} color={G.green} aria-label="Completed" /> : <ChevronRight className="shrink-0" size={16} />}
                    </button>
                  </li>
                );
              })}
            </ol>
          </>
        )}
        {session && !current && (
          <>
            <section className="space-y-1 rounded-2xl p-4" style={cardStyle}>
              <p className="flex items-center gap-2 text-xs font-bold" style={{ color: G.green }}><Clock3 size={15} /> {session.activeMinutes} min active</p>
              <h2 className="text-lg font-bold" style={{ color: G.white }}>{session.title}</h2>
              <p className="text-sm">Tap an activity to see how to do it.</p>
            </section>
            <ol className="space-y-2">
              {session.activities.map((activity, index) => (
                <li key={index}>
                  <button type="button" onClick={() => setDetails(activity)}
                    className="flex w-full items-center justify-between gap-3 rounded-xl px-3 py-2.5 text-left text-sm"
                    style={cardStyle}>
                    <span className="font-semibold" style={{ color: G.white }}>{activity.title}</span>
                    <span className="flex shrink-0 items-center gap-1">{activity.minutes} min <ChevronRight size={14} /></span>
                  </button>
                </li>
              ))}
            </ol>
            <section className="space-y-2">
              <h2 className="font-bold" style={{ color: G.white }}>{active ? "You have a session in progress" : "Ready to train?"}</h2>
              <button type="button" className={actionClass} style={primaryStyle} onClick={() => {
                if (active) { reopenSession(); return; }
                if (!selection) return;
                const time = Date.now();
                setNow(time);
                setTimer(startTraining(selection.track, selection.day, time));
              }}>{active ? "Return to current session" : "Start"}</button>
            </section>
          </>
        )}
        {session && current && phase && current.status !== "finished" && (
          <>
            <section className="space-y-3 rounded-2xl p-4" style={cardStyle}>
              <div aria-live="polite">
                <p className="text-xs font-bold uppercase tracking-wider" style={{ color: G.green }}>
                  {phase.kind === "rest" ? "Break" : `Activity ${session.activities.indexOf(phase) + 1} of ${session.activities.length}`}
                  {current.status === "paused" && " · Paused"}
                </p>
                <h2 className="mt-1 text-lg font-bold" style={{ color: G.white }}>{phase.title}</h2>
              </div>
              <p className="text-6xl font-black tabular-nums" style={{ color: G.white }} role="timer" aria-label="Time remaining">
                {formatTrainingClock(current, now)}
              </p>
              <Instructions phase={phase} />
            </section>
            {phase.kind === "rest" && next && (
              <section className="space-y-2 rounded-2xl border p-4" style={{ background: G.greenDim, borderColor: G.greenBorder, color: G.whiteDim }}>
                <p className="text-xs font-bold uppercase tracking-wider" style={{ color: G.green }}>Up next · {next.minutes} min</p>
                <h2 className="font-bold" style={{ color: G.white }}>{next.title}</h2>
                <Instructions phase={next} />
              </section>
            )}
            <button type="button" className={actionClass} style={primaryStyle} onClick={changePause}>
              {current.status === "paused" ? "Resume" : "Pause"}
            </button>
            <button type="button" className={actionClass} style={cardStyle} onClick={() => {
              if (!window.confirm("End this session and return to the roadmap?")) return;
              setTimer(null);
              setSelection(null);
            }}>End session</button>
          </>
        )}
        {current?.status === "finished" && (
          <section className="space-y-3 rounded-2xl p-4" style={cardStyle}>
            <h2 className="flex items-center gap-2 text-lg font-bold" style={{ color: G.green }} role="status"><Check size={20} /> Session complete</h2>
            <p>{session?.title} is complete. Your progress is updated in the weekly schedule.</p>
            {logError && <p className="text-sm" role="alert">Your session could not be saved to the journal in this browser.</p>}
            {finishedEntry && !logError && <TrainingNote key={finishedEntry.id} entry={finishedEntry} onSave={setEntries} />}
            <button type="button" className={actionClass} style={primaryStyle} onClick={backToRoadmap}>Back to roadmap</button>
          </section>
        )}
      </div>
      {details && <PhaseDialog phase={details} onClose={() => setDetails(null)} />}
      <BottomNav active="labs" onNav={go} />
    </div>
  );
}
