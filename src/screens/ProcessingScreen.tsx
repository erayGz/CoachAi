import { useEffect, useState } from "react";
import { AlertTriangle, Check, Upload } from "lucide-react";
import { FieldGrid, GlowOrb } from "../components";
import { KickFrameEvidence } from "../components/KickFrameEvidence";
import { analyzeShootingVideo, type ShootingContactResult } from "../utils/api";
import { SHOOTING_VIDEO_DURATION_LABEL } from "../utils/video";
import { G } from "../utils/theme";
import type { AppScreenProps, EstimatedKick, KickFrameReview } from "../types";

const processingSteps = [
  "Uploading video",
  "Sending to CoachAI backend",
  "Detecting body movement",
  "Checking shooting technique",
  "Generating coach feedback",
];

const ANALYSIS_DURATION_MS = 2400;
const RESULT_DELAY_MS = 300;
const backendErrorMessage = "Analysis could not be completed. Please make sure the backend is running and try again.";

export function ProcessingScreen({ go, selectedVideo, currentAnalysisSession, onCompleteAnalysis, onOpenPracticePlan }: AppScreenProps) {
  const [progress, setProgress] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [analysisError, setAnalysisError] = useState("");
  const [contactOnly, setContactOnly] = useState<ShootingContactResult | EstimatedKick>();
  const step = Math.min(Math.floor((progress / 100) * processingSteps.length), processingSteps.length - 1);
  const canProcess = Boolean(selectedVideo?.file && currentAnalysisSession?.status === "processing");

  useEffect(() => {
    if (!selectedVideo?.file || !currentAnalysisSession || !canProcess) {
      return;
    }

    let cancelled = false;
    const startedAt = Date.now();
    let resultTimer: number | undefined;
    setAnalysisError("");
    setContactOnly(undefined);
    setProgress(0);

    const timer = window.setInterval(() => {
      const elapsed = Date.now() - startedAt;
      const nextProgress = Math.min(92, (elapsed / ANALYSIS_DURATION_MS) * 92);
      setProgress(nextProgress);
    }, 50);

    async function runAnalysis() {
      try {
        const [result] = await Promise.all([
          analyzeShootingVideo(selectedVideo.file),
          new Promise((resolve) => window.setTimeout(resolve, ANALYSIS_DURATION_MS)),
        ]);

        if (cancelled) {
          return;
        }

        window.clearInterval(timer);
        setProgress(100);

        resultTimer = window.setTimeout(() => {
          if ("outcome" in result) {
            setContactOnly(result);
            return;
          }
          onCompleteAnalysis(currentAnalysisSession.id, result);
          go("results");
        }, RESULT_DELAY_MS);
      } catch (error) {
        if (cancelled) {
          return;
        }

        window.clearInterval(timer);
        const detail = error instanceof Error ? error.message : "";
        setAnalysisError(detail || backendErrorMessage);
      }
    }

    void runAnalysis();

    return () => {
      cancelled = true;
      window.clearInterval(timer);
      if (resultTimer) {
        window.clearTimeout(resultTimer);
      }
    };
  }, [attempt, canProcess, currentAnalysisSession, go, onCompleteAnalysis, selectedVideo?.file]);

  if (!selectedVideo || !currentAnalysisSession) {
    return (
      <ProcessingGate
        title="No video selected"
        detail={`Choose a shooting clip that is ${SHOOTING_VIDEO_DURATION_LABEL} long.`}
        buttonLabel="Go to Upload"
        onAction={() => go("video-upload")}
      />
    );
  }

  if (currentAnalysisSession.status === "completed") {
    return (
      <ProcessingGate
        title="Analysis already completed"
        detail="This shooting analysis has finished and is ready to review."
        buttonLabel="View Results"
        onAction={() => go("results")}
      />
    );
  }

  if (contactOnly?.outcome === "contact_estimated") {
    return (
      <ProcessingGate
        title="Possible kick observed"
        detail={`Possible ${contactOnly.kickingFoot}-foot contact around ${contactOnly.contactTimeSeconds.toFixed(2)}s. ${contactOnly.detail}`}
        buttonLabel="Back to Upload"
        onAction={() => go("video-upload")}
        feedback
        frameReview={contactOnly.frameReview}
      />
    );
  }

  if (contactOnly) {
    const strike = contactOnly.kickingFoot ? `${contactOnly.kickingFoot}-foot contact` : "ball contact";
    const flight = contactOnly.ballFlight
      ? ` Ball tracked across ${contactOnly.ballFlight.sampleCount} frames.`
      : "";
    return (
      <ProcessingGate
        title={!contactOnly.kickingFoot ? "Possible kick observed" : contactOnly.actionAssessment ? "Kick observed" : "Shot detected"}
        detail={`Estimated ${strike} at ${contactOnly.contactTimeSeconds.toFixed(2)}s. ${contactOnly.detail}${flight}`}
        buttonLabel="Back to Upload"
        onAction={() => go("video-upload")}
        feedback
        onTraining={() => onOpenPracticePlan(contactOnly.actionAssessment === "ground_pass_like" ? "passing-gate" : "first-shot")}
        trainingLabel={contactOnly.actionAssessment === "ground_pass_like" ? "Passing Training Sessions" : "Shooting Training Sessions"}
        success
        frameReview={contactOnly.frameReview}
      />
    );
  }

  if (analysisError) {
    return (
      <ProcessingGate
        title="Shooting analysis feedback"
        detail={analysisError}
        buttonLabel="Try Again"
        onAction={() => setAttempt((currentAttempt) => currentAttempt + 1)}
        secondaryButtonLabel="Back to Upload"
        onSecondaryAction={() => go("video-upload")}
        feedback
      />
    );
  }

  return (
    <div
      className="coachai-scroll-content relative flex flex-col items-center justify-center h-full px-6 gap-7 overflow-y-auto"
      style={{ background: `linear-gradient(165deg, #0B1430 0%, ${G.bg} 60%)`, scrollbarWidth: "none" }}
    >
      <FieldGrid opacity={0.04} />
      <GlowOrb top="0" right="0" size={280} opacity={0.09} />

      <div className="relative flex items-center justify-center">
        <div className="absolute w-36 h-36 rounded-full animate-ping opacity-[0.07]" style={{ background: G.green }} />
        <div
          className="w-28 h-28 rounded-full flex items-center justify-center relative"
          style={{
            background: G.card,
            border: `1.5px solid ${G.greenBorder}`,
            boxShadow: `0 0 40px ${G.green}25`,
          }}
        >
          <svg width="50" height="50" viewBox="0 0 50 50" fill="none" style={{ animation: "spin 4s linear infinite" }}>
            <circle cx="25" cy="25" r="22" stroke={G.green} strokeWidth="1.5" opacity="0.25" />
            <circle cx="25" cy="25" r="22" stroke={G.green} strokeWidth="1.5" strokeDasharray="28 110" strokeLinecap="round" />
          </svg>
          <div className="absolute text-[13px] font-black" style={{ color: G.green, fontFamily: "'Barlow Condensed', sans-serif" }}>
            {Math.round(progress)}%
          </div>
        </div>
      </div>

      <div className="text-center">
        <p className="text-[10px] tracking-[0.22em] uppercase mb-1" style={{ color: G.green }}>AI Analysis Running</p>
        <h2 className="text-[28px] font-black uppercase" style={{ fontFamily: "'Barlow Condensed', sans-serif", color: G.white }}>
          Processing Video
        </h2>
        <p className="text-[11px] mt-1" style={{ color: G.muted }}>Analyzing the player and ball</p>
      </div>

      <div className="w-full rounded-2xl p-5 space-y-3" style={{ background: G.card, border: `1px solid ${G.border}` }}>
        {processingSteps.map((item, index) => {
          const done = progress >= 100 || index < step;
          const active = index === step;
          return (
            <div key={item} className="flex items-center gap-3">
              <div
                className="w-5 h-5 rounded-full flex items-center justify-center flex-shrink-0"
                style={{
                  background: done ? G.greenDim : active ? `${G.green}08` : G.card2,
                  border: `1.5px solid ${done ? G.green : active ? `${G.green}50` : G.border}`,
                }}
              >
                {done ? <Check size={9} color={G.green} strokeWidth={3} /> : active ? <div className="w-1.5 h-1.5 rounded-full animate-pulse" style={{ background: G.green }} /> : null}
              </div>
              <span
                className="text-[12px] font-medium transition-colors"
                style={{
                  color: done ? "#C0F0D0" : active ? G.white : G.muted,
                  fontFamily: "'DM Sans', sans-serif",
                }}
              >
                {item}
              </span>
            </div>
          );
        })}
      </div>

      <div className="w-full">
        <div className="w-full h-1.5 rounded-full overflow-hidden" style={{ background: G.card2 }}>
          <div
            className="h-full rounded-full transition-all duration-75"
            style={{
              width: `${progress}%`,
              background: `linear-gradient(90deg, #1DC959 0%, ${G.green} 100%)`,
              boxShadow: `0 0 10px ${G.green}70`,
            }}
          />
        </div>
      </div>

      <style>{`@keyframes spin { to { transform: rotate(360deg); } }`}</style>
    </div>
  );
}

function ProcessingGate({
  title,
  detail,
  buttonLabel,
  onAction,
  secondaryButtonLabel,
  onSecondaryAction,
  onTraining,
  trainingLabel,
  feedback = false,
  success = false,
  frameReview,
}: {
  title: string;
  detail: string;
  buttonLabel: string;
  onAction: () => void;
  secondaryButtonLabel?: string;
  onSecondaryAction?: () => void;
  onTraining?: () => void;
  trainingLabel?: string;
  feedback?: boolean;
  success?: boolean;
  frameReview?: KickFrameReview | null;
}) {
  return (
    <div
      className="coachai-scroll-content relative flex flex-col items-center justify-center h-full px-6 gap-5 text-center overflow-y-auto"
      style={{ background: `linear-gradient(165deg, #0B1430 0%, ${G.bg} 60%)`, scrollbarWidth: "none" }}
    >
      <FieldGrid opacity={0.04} />
      <GlowOrb top="0" right="0" size={240} opacity={0.08} />
      <div className="relative w-14 h-14 rounded-2xl flex items-center justify-center" style={{ background: G.card, border: `1px solid ${G.border}` }}>
        {success ? <Check size={24} color={G.green} /> : <AlertTriangle size={24} color={G.amber} />}
      </div>
      <div className="relative">
        <h2 className="text-[24px] font-black uppercase" style={{ fontFamily: "'Barlow Condensed', sans-serif", color: G.white }}>
          {title}
        </h2>
        {feedback && <h3 className="mt-3 text-sm font-bold" style={{ color: G.white }}>AI Coach Feedback</h3>}
        <p className="text-[12px] mt-2 leading-relaxed" style={{ color: feedback ? G.whiteDim : G.muted }}>{detail}</p>
      </div>
      {frameReview && <KickFrameEvidence review={frameReview} />}
      <div className="relative flex flex-col gap-2 w-full">
        <button
          onClick={onAction}
          className="w-full px-5 py-3 rounded-2xl text-[13px] font-black tracking-wide uppercase flex items-center justify-center gap-2 transition-all active:scale-[0.97]"
          style={{ background: "linear-gradient(90deg, #2EE86B 0%, #1DC959 100%)", color: G.bg, fontFamily: "'Barlow Condensed', sans-serif" }}
        >
          <Upload size={14} />
          {buttonLabel}
        </button>
        {secondaryButtonLabel && onSecondaryAction && (
          <button
            onClick={onSecondaryAction}
            className="w-full px-5 py-3 rounded-2xl text-[13px] font-black tracking-wide uppercase transition-all active:scale-[0.97]"
            style={{ background: G.card, color: G.whiteDim, border: `1px solid ${G.border}`, fontFamily: "'Barlow Condensed', sans-serif" }}
          >
            {secondaryButtonLabel}
          </button>
        )}
        {onTraining && <button type="button" className="w-full rounded-2xl px-5 py-3 text-sm font-bold" onClick={onTraining}
          style={{ background: G.greenDim, color: G.green, border: `1px solid ${G.greenBorder}` }}>{trainingLabel}</button>}
      </div>
    </div>
  );
}
