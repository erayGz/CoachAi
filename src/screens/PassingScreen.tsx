import { useEffect, useRef, useState, type MouseEvent } from "react";
import { Header } from "../components";
import { KickFrameEvidence } from "../components/KickFrameEvidence";
import { analyzePassingVideo } from "../utils/api";
import { G } from "../utils/theme";
import type { AppScreenProps, EstimatedKick, PassingResult, PassingTarget, PracticePlanId, VideoValidationResult } from "../types";
import { VideoUploadScreen } from "./VideoUploadScreen";

type AnalysisState =
  | { status: "upload" | "processing" }
  | { status: "error"; message: string }
  | { status: "result"; result: PassingResult | EstimatedKick };

const cardStyle = { background: G.card, border: `1px solid ${G.border}` };
const primaryStyle = { background: G.green, color: G.bg };

export function PassingScreen(props: AppScreenProps) {
  const [validation, setValidation] = useState<VideoValidationResult | null>(null);
  const [target, setTarget] = useState<PassingTarget | null>(null);
  const [analysis, setAnalysis] = useState<AnalysisState>({ status: "upload" });
  const request = useRef<AbortController | null>(null);
  const video = validation?.isValid ? validation.metadata : null;

  useEffect(() => () => request.current?.abort(), []);

  function changeVideo(next: VideoValidationResult | null) {
    setTarget(null);
    setValidation(next);
  }

  function returnToUpload() {
    request.current?.abort();
    setAnalysis({ status: "upload" });
  }

  async function analyze() {
    if (!video) {
      return;
    }

    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setAnalysis({ status: "processing" });
    try {
      const result = await analyzePassingVideo(video.file, target, controller.signal);
      if (!controller.signal.aborted) {
        setAnalysis({ status: "result", result });
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        const message = error instanceof Error ? error.message : "The passing analysis could not be completed.";
        setAnalysis({ status: "error", message });
      }
    } finally {
      if (request.current === controller) {
        request.current = null;
      }
    }
  }

  if (analysis.status === "upload") {
    return (
      <VideoUploadScreen
        {...props}
        drill="passing"
        selectedVideoValidation={validation}
        onVideoValidationChange={changeVideo}
        onClearSelectedVideo={() => changeVideo(null)}
        onStartAnalysis={analyze}
        extra={video && <PassingTargetPicker file={video.file} target={target} onChange={setTarget} />}
      />
    );
  }

  return (
    <div className="flex flex-col h-full">
      <Header title="Passing Analysis" sub={analysis.status === "result" ? "Results" : "Video analysis"} onBack={returnToUpload} />
      <div className="coachai-scroll-content flex-1 overflow-y-auto px-5 pb-6 space-y-4">
        {analysis.status === "processing" && (
          <div className="rounded-2xl p-5 space-y-2" role="status" style={cardStyle}>
            <p className="font-bold" style={{ color: G.white }}>Analyzing your pass</p>
            <p className="text-sm" style={{ color: G.muted }}>Checking the kick, ball path, and any visible reception or target.</p>
          </div>
        )}
        {analysis.status === "error" && (
          <>
            <div className="rounded-2xl p-5 space-y-2" role="alert" style={cardStyle}>
              <p className="font-bold" style={{ color: G.white }}>Pass analysis feedback</p>
              <p className="text-sm" style={{ color: G.whiteDim }}>{analysis.message}</p>
            </div>
            <button type="button" className="w-full rounded-xl py-3 font-bold" style={primaryStyle} onClick={analyze}>Try Again</button>
            <button type="button" className="w-full rounded-xl py-3 font-bold" style={{ ...cardStyle, color: G.whiteDim }}
              onClick={() => { changeVideo(null); returnToUpload(); }}>Choose Another Video</button>
          </>
        )}
        {analysis.status === "result" && (analysis.result.outcome === "contact_estimated" ? (
          <>
            <section className="rounded-2xl p-5 space-y-2" role="status" style={cardStyle}>
              <h2 className="font-bold" style={{ color: G.white }}>Possible kick observed</h2>
              <p className="text-sm" style={{ color: G.whiteDim }}>
                Possible {analysis.result.kickingFoot}-foot contact around {analysis.result.contactTimeSeconds.toFixed(2)}s. {analysis.result.detail}
              </p>
            </section>
            {analysis.result.frameReview && <KickFrameEvidence review={analysis.result.frameReview} />}
            <button type="button" className="w-full rounded-xl py-3 font-bold" style={primaryStyle}
              onClick={() => { changeVideo(null); returnToUpload(); }}>Choose Another Video</button>
          </>
        ) : (
          <PassingReport result={analysis.result} onOpenPracticePlan={props.onOpenPracticePlan} onAnalyzeAgain={() => {
            changeVideo(null);
            returnToUpload();
          }} />
        )
        )}
      </div>
    </div>
  );
}

function PassingReport({ result, onOpenPracticePlan, onAnalyzeAgain }: {
  result: PassingResult;
  onOpenPracticePlan: (id: PracticePlanId) => void;
  onAnalyzeAgain: () => void;
}) {
  const reception = result.outcome === "completed_pass"
    ? "Second player controlled the ball"
    : result.secondPlayerDetected ? "Second player detected · control unverified" : "Receiver unverified";
  const targetStatus = result.targetArrival
    ? `Marked target reached at ${result.targetArrival.timeSeconds.toFixed(2)}s`
    : result.targetMarked ? "Marked target · arrival unverified" : null;
  const actionUnclear = result.actionAssessment === "shot_like" || result.actionAssessment === "uncertain";
  const focus = result.technicalBreakdown.reduce<PassingResult["technicalBreakdown"][number] | null>(
    (weakest, metric) => weakest === null || metric.score < weakest.score ? metric : weakest, null,
  );
  let practicePlan: PracticePlanId = "passing-gate";
  if (focus && focus.score < 82) {
    if (focus.label === "Support-foot placement") practicePlan = "passing-support-foot";
    if (focus.label === "Body posture") practicePlan = "passing-posture";
  }

  return (
    <div className="space-y-4">
      <section className="rounded-2xl p-5 space-y-2" style={cardStyle}>
        <h2 className="text-sm font-bold" style={{ color: G.white }}>{actionUnclear ? "Observed kick" : "Pass outcome"}</h2>
        <p className="font-bold" style={{ color: G.green }}>
          {actionUnclear ? "Ball departure observed" : result.outcome === "completed_pass" ? "Reception verified"
            : result.outcome === "target_reached" ? "Target reached" : "Ball departure verified"}
        </p>
        <p className="text-sm" style={{ color: G.whiteDim }}>{reception}</p>
        {targetStatus && <p className="text-sm" style={{ color: G.whiteDim }}>{targetStatus}</p>}
        <p className="text-sm capitalize" style={{ color: G.muted }}>
          {result.kickingFoot} foot · Contact at {result.contactTimeSeconds.toFixed(2)}s
        </p>
      </section>
      {!actionUnclear && <section className="rounded-2xl p-5 space-y-3" style={cardStyle}>
        <h2 className="text-sm font-bold" style={{ color: G.white }}>Ground-pass technique preview</h2>
        <p className="text-2xl font-black" style={{ color: G.green }}>
          {result.techniqueScore === null ? "Insufficient measurements" : `${result.techniqueScore}/100`}
        </p>
        {result.outcomeBonus > 0 && result.techniqueScore !== null && (
          <p className="text-sm font-semibold" style={{ color: G.whiteDim }}>
            Verified outcome +{result.outcomeBonus} · Total {result.overallScore}/100
          </p>
        )}
        {result.technicalBreakdown.map((metric) => (
          <div key={metric.label} className="space-y-1">
            <p className="text-sm font-semibold" style={{ color: G.whiteDim }}>{metric.label} · {metric.score}/100</p>
            <p className="text-sm" style={{ color: G.muted }}>{metric.feedback}</p>
          </div>
        ))}
      </section>}
      {result.frameReview && <KickFrameEvidence review={result.frameReview} />}
      <section className="rounded-2xl p-5 space-y-2" style={cardStyle}>
        <h2 className="text-sm font-bold" style={{ color: G.white }}>AI Coach Feedback</h2>
        <p className="text-sm leading-relaxed" style={{ color: G.whiteDim }}>{result.aiCoachFeedback}</p>
        {result.recommendedDrill && <p className="text-sm leading-relaxed" style={{ color: G.green }}>{result.recommendedDrill}</p>}
      </section>
      <button type="button" className="w-full rounded-xl py-3 font-bold" style={cardStyle} onClick={onAnalyzeAgain}>Analyze Another Pass</button>
      {!actionUnclear && result.techniqueScore !== null && (
        <button type="button" className="w-full rounded-xl px-3 py-3 text-sm font-bold" style={primaryStyle}
          onClick={() => onOpenPracticePlan(practicePlan)}>Improve your passing · Training Sessions</button>
      )}
    </div>
  );
}

function PassingTargetPicker({ file, target, onChange }: { file: File; target: PassingTarget | null; onChange: (value: PassingTarget | null) => void }) {
  const video = useRef<HTMLVideoElement>(null);
  const [url, setUrl] = useState("");
  const [marking, setMarking] = useState(false);
  const [time, setTime] = useState(0);
  const [targetWidthPercent, setTargetWidthPercent] = useState(8);

  useEffect(() => {
    const objectUrl = URL.createObjectURL(file);
    setUrl(objectUrl);
    setMarking(false);
    setTime(0);
    return () => URL.revokeObjectURL(objectUrl);
  }, [file]);

  function mark(event: MouseEvent<HTMLButtonElement>) {
    const element = video.current;
    if (!element || !element.videoWidth || element.seeking) {
      return;
    }
    const bounds = event.currentTarget.getBoundingClientRect();
    const x = event.detail === 0 ? 0.5 : (event.clientX - bounds.left) / bounds.width;
    const y = event.detail === 0 ? 0.5 : (event.clientY - bounds.top) / bounds.height;
    onChange({ x, y, timeSeconds: element.currentTime });
    setTime(element.currentTime);
    setMarking(false);
  }

  return (
    <details className="rounded-xl p-4 space-y-3" style={cardStyle}>
      <summary className="cursor-pointer text-sm font-bold" style={{ color: G.white }}>Mark a target (optional)</summary>
      <p className="text-xs leading-relaxed" style={{ color: G.whiteDim }}>
        Pause near the ball’s arrival. Select the intended target in that frame, such as a cone gate or rebound board.
      </p>
      <div className="relative overflow-hidden rounded-lg">
        <video ref={video} className="block h-auto w-full" src={url || undefined} controls playsInline preload="metadata"
          onLoadedMetadata={({ currentTarget }) => setTargetWidthPercent(
            8 * Math.max(currentTarget.videoWidth, currentTarget.videoHeight) / currentTarget.videoWidth,
          )}
          onSeeked={(event) => setTime(event.currentTarget.currentTime)}
          onTimeUpdate={(event) => setTime(event.currentTarget.currentTime)} />
        {marking && <button type="button" className="absolute inset-0 w-full cursor-crosshair"
          aria-label="Select target in the video. Press Enter to select the center." onClick={mark} />}
        {target && Math.abs(time - target.timeSeconds) <= 0.05 && (
          <span className="absolute pointer-events-none -translate-x-1/2 -translate-y-1/2 rounded-full border-2"
            style={{ left: `${target.x * 100}%`, top: `${target.y * 100}%`, width: `${targetWidthPercent}%`,
              aspectRatio: "1", borderColor: G.green, background: `${G.green}25` }} />
        )}
      </div>
      <div className="flex flex-wrap gap-3 text-xs">
        <button type="button" className="font-semibold" style={{ color: G.green }} onClick={() => {
          video.current?.pause();
          setMarking((current) => !current);
        }}>
          {marking ? "Cancel selection" : "Select Target in This Frame"}
        </button>
        {target && (
          <button type="button" style={{ color: G.whiteDim }} onClick={() => onChange(null)}>
            Remove target at {target.timeSeconds.toFixed(2)}s
          </button>
        )}
      </div>
    </details>
  );
}
