import type { KickFrameReview } from "../types";
import { G } from "../utils/theme";

export function KickFrameEvidence({ review, reception = false }: { review: KickFrameReview; reception?: boolean }) {
  const estimated = review.verification === "frame_estimate";
  const frames = [
    { label: "Before contact", frame: review.before },
    { label: estimated ? "Possible contact" : "Contact", frame: review.contact },
    { label: reception ? "After first touch" : "Tracked departure", frame: review.departure },
  ];

  return (
    <details className="relative w-full rounded-2xl p-4 text-left" style={{ background: G.card, border: `1px solid ${G.border}` }}>
      <summary className="cursor-pointer text-sm font-bold" style={{ color: G.white }}>
        Contact frames · {estimated ? "Estimated" : "Verified"}
      </summary>
      <p className="mb-3 mt-2 text-xs leading-relaxed" style={{ color: G.whiteDim }}>
        {estimated ? "CoachAI estimated contact from the surrounding frames. The exact touch could not be verified."
          : reception ? "These frames show the ball approaching, the selected touch, and what followed."
          : "These frames show the lead-in, the selected contact frame, and the tracked departure when available."}
      </p>
      <div className="grid grid-cols-3 gap-2">
        {frames.map(({ label, frame }) => (
          <figure key={label} className="min-w-0 overflow-hidden rounded-lg" style={{ background: G.card2 }}>
            {frame?.jpegBase64 && <img className="aspect-video w-full object-contain" src={`data:image/jpeg;base64,${frame.jpegBase64}`} alt={label} loading="lazy" />}
            <figcaption className="space-y-0.5 p-2 text-[11px]" style={{ color: G.whiteDim }}>
              <span className="block font-semibold">{label}</span>
              <span className="block tabular-nums">{frame ? `${frame.timeSeconds.toFixed(3)}s` : "Unavailable"}</span>
            </figcaption>
          </figure>
        ))}
      </div>
    </details>
  );
}
