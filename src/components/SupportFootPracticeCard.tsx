import { useState } from "react";
import type { SupportFootPracticeMeasurement } from "../types";
import {
  formatSupportFootDistance,
  getRetestIssue,
  getSupportFootPractice,
  saveSupportFootPractice,
  type SupportFootPractice,
} from "../utils/supportFootPractice";
import { G } from "../utils/theme";

export function SupportFootPracticeCard({ measurement, onUpload }: {
  measurement?: SupportFootPracticeMeasurement | null;
  onUpload: () => void;
}) {
  const [practice, setPractice] = useState(getSupportFootPractice);
  const [storageError, setStorageError] = useState(false);

  function update(next: SupportFootPractice) {
    if (saveSupportFootPractice(next)) {
      setPractice(next);
      setStorageError(false);
    } else {
      setStorageError(true);
    }
  }

  if (!practice && measurement === undefined) return null;
  const retestIssue = practice?.step === "retest" && measurement ? getRetestIssue(practice.baseline, measurement) : null;
  const comparison = practice?.step === "comparison" ? describeChange(practice.baseline, practice.retest) : null;

  return (
    <section className="rounded-2xl p-4 space-y-3" style={{ background: G.card, border: `1px solid ${G.greenBorder}`, color: G.whiteDim }}>
      <h2 className="text-[15px] font-bold" style={{ color: G.white }}>Support foot practice</h2>

      {!practice && measurement && (
        <>
          <p className="text-[13px]">In this clip, the gap between your support foot and the ball was about {formatSupportFootDistance(measurement)}. Use this shot to see how your placement changes after practice.</p>
          <PracticeButton onClick={() => update({ step: "practice", baseline: measurement })}>Start practice</PracticeButton>
        </>
      )}

      {!practice && measurement === null && (
        <>
          <p className="text-[13px]">Use one continuous shot and keep both feet and the ball in view as you kick.</p>
          <PracticeButton onClick={onUpload}>Upload a clearer shot</PracticeButton>
        </>
      )}

      {practice?.step === "practice" && (
        <>
          <p className="text-[13px]">Put a flat marker beside the ball where you want your support foot to land. Take a few controlled shots and try to land in the same spot each time.</p>
          <PracticeButton onClick={() => update({ ...practice, step: "retest" })}>I finished the drill</PracticeButton>
        </>
      )}

      {practice?.step === "retest" && (
        <>
          <p className="text-[13px] font-bold" role="status">Practice complete</p>
          <p className="text-[13px]">If you want a comparison later, use a shot from the same player, kicking foot and camera position.</p>
          {retestIssue && <p className="text-[12px]" role="status">{retestIssue}</p>}
          {measurement === null && <p className="text-[12px]" role="status">The support-foot gap could not be measured in this clip.</p>}
          {measurement && !retestIssue ? (
            <PracticeButton onClick={() => update({ ...practice, step: "comparison", retest: measurement })}>Compare shots from the same setup</PracticeButton>
          ) : (
            <PracticeButton onClick={onUpload}>Optional video comparison</PracticeButton>
          )}
          {measurement && measurement.videoFingerprint !== practice.baseline.videoFingerprint && (
            <button type="button" className="text-[12px] underline" onClick={() => update({ step: "practice", baseline: measurement })}>Start a new practice with this clip</button>
          )}
        </>
      )}

      {practice?.step === "comparison" && (
        <>
          <dl className="grid grid-cols-2 gap-3 text-[13px]">
            <div>
              <dt style={{ color: G.muted }}>First shot</dt>
              <dd>{formatSupportFootDistance(practice.baseline)}</dd>
            </div>
            <div>
              <dt style={{ color: G.muted }}>After practice</dt>
              <dd>{formatSupportFootDistance(practice.retest)}</dd>
            </div>
          </dl>
          <p className="text-[13px]">{comparison}</p>
          <p className="text-[12px]">Both distances are estimates from the camera view.</p>
          {measurement ? (
            <PracticeButton onClick={() => update({ step: "practice", baseline: measurement })}>Start another practice</PracticeButton>
          ) : (
            <PracticeButton onClick={onUpload}>Upload a shot for another practice</PracticeButton>
          )}
        </>
      )}
      {storageError && <p className="text-[12px]" role="alert">CoachAI could not save your practice. Check that browser storage is enabled and try again.</p>}
    </section>
  );
}

function describeChange(baseline: SupportFootPracticeMeasurement, retest: SupportFootPracticeMeasurement) {
  const change = Math.round(retest.distanceTorsoLengths * 100) - Math.round(baseline.distanceTorsoLengths * 100);
  if (change === 0) return "The gap looks about the same in both clips.";
  return `Your support foot looks ${change < 0 ? "closer to" : "farther from"} the ball in the second clip.`;
}

function PracticeButton({ children, onClick }: { children: string; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} className="block w-full rounded-xl px-3 py-2 text-[13px] font-bold"
      style={{ background: G.greenDim, color: G.green, border: `1px solid ${G.greenBorder}` }}>
      {children}
    </button>
  );
}
