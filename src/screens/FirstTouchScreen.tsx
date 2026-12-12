import { useEffect, useRef, useState } from "react";
import { Header } from "../components";
import { KickFrameEvidence } from "../components/KickFrameEvidence";
import type { AppScreenProps, FirstTouchResult, VideoValidationResult } from "../types";
import { analyzeFirstTouchVideo } from "../utils/api";
import { G } from "../utils/theme";
import { VideoUploadScreen } from "./VideoUploadScreen";

type Analysis =
  | { status: "upload" | "processing" }
  | { status: "error"; message: string }
  | { status: "result"; result: FirstTouchResult };

const card = { background: G.card, border: `1px solid ${G.border}` };

const ballOutcomes: Record<FirstTouchResult["outcome"], string> = {
  controlled: "Ball stayed close",
  directed: "Ball played onward",
  redirected: "Ball redirected on contact",
  got_away: "Ball moved away from your feet",
  unclear: "Ball outcome unclear",
};

export function FirstTouchScreen(props: AppScreenProps) {
  const [validation, setValidation] = useState<VideoValidationResult | null>(null);
  const [analysis, setAnalysis] = useState<Analysis>({ status: "upload" });
  const request = useRef<AbortController | null>(null);
  const video = validation?.isValid ? validation.metadata : null;

  useEffect(() => () => request.current?.abort(), []);

  function returnToUpload() {
    request.current?.abort();
    setAnalysis({ status: "upload" });
  }

  async function analyze() {
    if (!video) return;
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setAnalysis({ status: "processing" });
    try {
      const result = await analyzeFirstTouchVideo(video.file, controller.signal);
      if (!controller.signal.aborted) setAnalysis({ status: "result", result });
    } catch (error) {
      if (!controller.signal.aborted) {
        setAnalysis({ status: "error", message: error instanceof Error ? error.message : "First-touch analysis failed." });
      }
    } finally {
      if (request.current === controller) request.current = null;
    }
  }

  if (analysis.status === "upload") {
    return <VideoUploadScreen {...props} drill="first-touch" selectedVideoValidation={validation}
      onVideoValidationChange={setValidation} onClearSelectedVideo={() => setValidation(null)} onStartAnalysis={analyze} />;
  }

  return (
    <div className="flex h-full flex-col">
      <Header title="First Touch Lab" sub={analysis.status === "result" ? "Results" : "Video analysis"} onBack={returnToUpload} />
      <div className="coachai-scroll-content flex-1 space-y-4 overflow-y-auto px-5 pb-6">
        {analysis.status === "processing" && (
          <p role="status" className="rounded-2xl p-5 text-sm" style={{ ...card, color: G.whiteDim }}>
            Checking the first contact, your stance at that moment, and what the ball did next.
          </p>
        )}
        {analysis.status === "error" && (
          <p role="alert" className="rounded-2xl p-5 text-sm" style={{ ...card, color: G.whiteDim }}>{analysis.message}</p>
        )}
        {analysis.status === "result" && (
          <>
            <section className="space-y-2 rounded-2xl p-5" style={{ ...card, color: G.white }}>
              <h2 className="font-bold">Stance at first contact</h2>
              <p className="text-sm capitalize" style={{ color: G.whiteDim }}>
                {analysis.result.receivingFoot} foot · {analysis.result.contactTimeSeconds.toFixed(2)}s
              </p>
              {analysis.result.stance?.qualityScore != null && (
                <p className="font-semibold">Receiving stance · {analysis.result.stance.qualityScore}/100</p>
              )}
              {analysis.result.stance?.feedback && (
                <p className="text-sm leading-relaxed" style={{ color: G.whiteDim }}>{analysis.result.stance.feedback}</p>
              )}
              <ContactStance stance={analysis.result.stance} />
            </section>
            <section className="space-y-2 rounded-2xl p-5" style={{ ...card, color: G.white }}>
              <h2 className="font-bold">{ballOutcomes[analysis.result.outcome]}</h2>
              <p className="text-sm leading-relaxed" style={{ color: G.whiteDim }}>{analysis.result.feedback}</p>
            </section>
            {analysis.result.frameReview && <KickFrameEvidence review={analysis.result.frameReview} reception />}
          </>
        )}
        {analysis.status !== "processing" && (
          <button type="button" className="w-full rounded-xl py-3 font-bold" style={{ background: G.green, color: G.bg }}
            onClick={() => { setValidation(null); returnToUpload(); }}>
            Choose Another Video
          </button>
        )}
      </div>
    </div>
  );
}

function ContactStance({ stance }: { stance: FirstTouchResult["stance"] }) {
  if (!stance) {
    return <p className="text-sm" style={{ color: G.whiteDim }}>Stance measurements unavailable.</p>;
  }
  if (stance.torsoLeanDegrees == null) return null;
  const metrics = [
    ["Torso lean", `${stance.torsoLeanDegrees}°`],
    ["Receiving knee bend", stance.receivingKneeBendDegrees === null ? null : `${stance.receivingKneeBendDegrees}°`],
    ["Other knee bend", stance.oppositeKneeBendDegrees === null ? null : `${stance.oppositeKneeBendDegrees}°`],
    ["Foot spacing", stance.feetSpacingTorsoLengths === null ? null : `${stance.feetSpacingTorsoLengths} torso lengths`],
  ];
  return (
    <>
      <dl className="grid grid-cols-2 gap-3 text-xs" style={{ color: G.whiteDim }}>
        {metrics.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd className="mt-1 font-semibold" style={{ color: G.white }}>{value ?? "Unavailable"}</dd>
          </div>
        ))}
      </dl>
      <p className="text-xs" style={{ color: G.muted }}>Stance estimate from this camera view.</p>
    </>
  );
}
