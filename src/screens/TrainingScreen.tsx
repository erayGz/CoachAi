import { useState } from "react";
import { BottomNav, Header } from "../components";
import { practicePlans } from "../data/practicePlans";
import type { AppScreenProps, PracticePlanId } from "../types";
import { G } from "../utils/theme";

const planIds = Object.keys(practicePlans) as PracticePlanId[];
const cardStyle = { background: G.card, border: `1px solid ${G.border}`, color: G.whiteDim };
const buttonStyle = { background: G.greenDim, color: G.green, border: `1px solid ${G.greenBorder}` };

function progressKey(id: PracticePlanId) {
  return `coachai.practicePlan.v1.${id}`;
}

function readProgress(id: PracticePlanId | null) {
  try {
    const stored = id ? window.localStorage.getItem(progressKey(id)) : null;
    return stored === "1" ? 1 : stored === "2" ? 2 : 0;
  } catch {
    return 0;
  }
}

export function TrainingScreen({ go, selectedPracticePlan, onOpenPracticePlan, onClearSelectedVideo }: AppScreenProps) {
  const [id, setId] = useState(selectedPracticePlan);
  const [progress, setProgress] = useState(() => readProgress(selectedPracticePlan));
  const plan = id ? practicePlans[id] : null;

  function updateProgress(next: number) {
    if (!id) return;
    try { window.localStorage.setItem(progressKey(id), String(next)); } catch { /* Continue for this visit. */ }
    setProgress(next);
  }

  return (
    <div className="coachai-has-bottom-nav flex h-full flex-col">
      <Header title={plan?.title ?? "Training Plans"} onBack={() => id ? setId(null) : go("labs")} />
      <div className="coachai-scroll-content flex-1 space-y-4 overflow-y-auto px-5 pb-6">
        {plan ? (
          <>
            <section className="space-y-3 rounded-2xl p-4" style={cardStyle}>
              <h2 className="text-sm font-bold" style={{ color: G.white }}>Set up</h2>
              <p className="text-sm">{plan.setup}</p>
              <button type="button" className="rounded-xl px-3 py-2 text-sm font-bold disabled:opacity-60"
                style={buttonStyle} disabled={progress >= 1} onClick={() => updateProgress(1)}>
                {progress >= 1 ? "Setup complete" : "Setup ready"}
              </button>
            </section>
            <section className="space-y-3 rounded-2xl p-4" style={cardStyle}>
              <h2 className="text-sm font-bold" style={{ color: G.white }}>Practice</h2>
              <p className="text-sm">{plan.practice}</p>
              <button type="button" className="rounded-xl px-3 py-2 text-sm font-bold disabled:opacity-60"
                style={buttonStyle} disabled={progress !== 1} onClick={() => updateProgress(2)}>
                {progress >= 2 ? "Practice complete" : "Finish practice"}
              </button>
            </section>
            <section className="space-y-3 rounded-2xl p-4" style={cardStyle}>
              <h2 className="text-sm font-bold" style={{ color: G.white }}>Record another attempt</h2>
              <p className="text-sm">{plan.retest}</p>
              <button type="button" className="rounded-xl px-3 py-2 text-sm font-bold disabled:opacity-60" style={buttonStyle}
                disabled={progress < 2} onClick={() => {
                  onClearSelectedVideo();
                  go(plan.lab === "shooting" ? "video-upload" : "passing");
                }}>
                {plan.lab === "shooting" ? "Upload a new shot" : "Upload a new pass"}
              </button>
            </section>
            {progress === 2 && <button type="button" className="text-sm underline" style={{ color: G.whiteDim }}
              onClick={() => updateProgress(0)}>Repeat this plan</button>}
          </>
        ) : (
          (["shooting", "passing"] as const).map((lab) => (
            <section key={lab} className="space-y-2">
              <h2 className="text-sm font-bold capitalize" style={{ color: G.white }}>{lab}</h2>
              {planIds.filter((planId) => practicePlans[planId].lab === lab).map((planId) => (
                <button key={planId} type="button" onClick={() => onOpenPracticePlan(planId)}
                  className="block w-full rounded-xl px-4 py-3 text-left text-sm font-bold" style={cardStyle}>
                  {practicePlans[planId].title}
                </button>
              ))}
            </section>
          ))
        )}
      </div>
      <BottomNav active="labs" onNav={go} />
    </div>
  );
}
