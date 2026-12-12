import { useState } from "react";
import { getTrainingDay } from "../data/trainingSessions";
import { maxNoteLength, saveTrainingNote, type TrainingLogEntry } from "../utils/playerTraining";
import { getWeekStartDate } from "../utils/trainingPlan";
import { G } from "../utils/theme";

const cardStyle = { background: G.card, border: `1px solid ${G.border}`, color: G.whiteDim };

export function TrainingNote({ entry, onSave }: {
  entry: TrainingLogEntry;
  onSave: (entries: TrainingLogEntry[]) => void;
}) {
  const [note, setNote] = useState(entry.note);
  const [status, setStatus] = useState("");

  return (
    <form className="space-y-2" onSubmit={(event) => {
      event.preventDefault();
      const entries = saveTrainingNote(entry.id, note);
      if (entries) {
        onSave(entries);
        setNote(note.trim());
      }
      setStatus(entries ? "Note saved" : "Your note could not be saved in this browser.");
    }}>
      <label className="block space-y-1 text-sm">
        <span className="font-semibold" style={{ color: G.white }}>Practice note (optional)</span>
        <textarea value={note} onChange={(event) => { setNote(event.target.value); setStatus(""); }}
          placeholder="For example, 6 of 10 shots hit the target."
          rows={2} maxLength={maxNoteLength} className="block w-full rounded-lg p-2" style={cardStyle} />
      </label>
      <button type="submit" className="rounded-lg px-3 py-2 text-sm font-bold"
        style={{ background: G.greenDim, color: G.green }}>Save note</button>
      {status && <p className="text-xs" role="status">{status}</p>}
    </form>
  );
}

export function TrainingJournal({ week, entries, onSave }: {
  week: string;
  entries: TrainingLogEntry[];
  onSave: (entries: TrainingLogEntry[]) => void;
}) {
  const [selectedWeek, setSelectedWeek] = useState("");
  const shownWeek = selectedWeek || week;
  const weeks = [...new Set(entries.map((entry) => getWeekStartDate(new Date(entry.completedAt))))].sort().reverse();
  const shown = entries.filter((entry) => getWeekStartDate(new Date(entry.completedAt)) === shownWeek);
  const totalMinutes = shown.reduce((total, entry) => total + getTrainingDay(entry.track, entry.day).activeMinutes, 0);

  return (
    <details className="space-y-3 rounded-2xl p-4" style={cardStyle}>
      <summary className="cursor-pointer font-bold" style={{ color: G.white }}>Training journal</summary>
      {weeks.some((date) => date !== week) && (
        <label className="flex items-center justify-between gap-2 text-sm">
          Journal week
          <select className="rounded-lg p-2" style={cardStyle} value={selectedWeek}
            onChange={(event) => setSelectedWeek(event.target.value)}>
            <option value="">This week</option>
            {weeks.filter((date) => date !== week).map((date) => <option key={date} value={date}>Week of {date}</option>)}
          </select>
        </label>
      )}
      <p className="text-sm" role="status">{shown.length} {shown.length === 1 ? "session" : "sessions"} · {totalMinutes} active min</p>
      {shown.length === 0 && <p className="text-sm">Your completed sessions will appear here.</p>}
      {shown.map((entry) => (
        <details key={entry.id} className="space-y-3 rounded-xl p-3" style={cardStyle}>
          <summary className="cursor-pointer text-sm">
            <span className="font-bold" style={{ color: G.white }}>{getTrainingDay(entry.track, entry.day).title}</span>
            <span className="ml-1 capitalize">· {entry.track} · {new Date(entry.completedAt).toLocaleDateString()}</span>
          </summary>
          <TrainingNote entry={entry} onSave={onSave} />
        </details>
      ))}
    </details>
  );
}
