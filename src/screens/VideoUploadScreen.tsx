import { useRef, useState, type ChangeEvent, type MouseEvent, type ReactNode } from "react";
import { AlertTriangle, Camera, Check, RefreshCw, Trash2, Upload } from "lucide-react";
import { FieldGrid, Header } from "../components";
import { formatVideoDuration, formatVideoSize, SHOOTING_VIDEO_DURATION_LABEL, validateShootingVideo } from "../utils/video";
import { G } from "../utils/theme";
import type { AppScreenProps } from "../types";

const checklist = [
  "One player, one shot",
  "Full body, including both feet, in frame",
  "Ball visible around the strike",
];

const passingChecklist = [
  "One short ground-pass attempt",
  "Keep the passer, both feet, and the ball visible",
  "Include the receiver or target if you want to check the outcome",
];

const firstTouchChecklist = [
  "Show a moving ball arriving at your foot",
  "A pass, wall rebound, or self-juggle works",
  "Keep the receiver, both feet, and the ball visible",
];

export function VideoUploadScreen({
  go,
  selectedVideoValidation,
  onVideoValidationChange,
  onClearSelectedVideo,
  onStartAnalysis,
  drill = "shooting",
  extra,
}: AppScreenProps & { drill?: "shooting" | "passing" | "first-touch"; extra?: ReactNode }) {
  const galleryInputRef = useRef<HTMLInputElement>(null);
  const cameraInputRef = useRef<HTMLInputElement>(null);
  const [isReadingVideo, setIsReadingVideo] = useState(false);

  const metadata = selectedVideoValidation?.metadata ?? null;
  const isValidVideo = selectedVideoValidation?.isValid ?? false;
  const isPassing = drill === "passing";
  const isFirstTouch = drill === "first-touch";

  async function handleFileChange(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";

    if (!file) {
      return;
    }

    setIsReadingVideo(true);
    const result = await validateShootingVideo(file);
    onVideoValidationChange(result);
    setIsReadingVideo(false);
  }

  function openGalleryPicker() {
    galleryInputRef.current?.click();
  }

  function openCameraPicker() {
    cameraInputRef.current?.click();
  }

  function changeVideo(event: MouseEvent<HTMLButtonElement>) {
    event.stopPropagation();
    openGalleryPicker();
  }

  function removeVideo(event: MouseEvent<HTMLButtonElement>) {
    event.stopPropagation();
    onClearSelectedVideo();
  }

  return (
    <div className="flex flex-col h-full">
      <Header title="Upload Video" sub={isFirstTouch ? "First-touch analysis" : isPassing ? "Passing analysis" : "Single-shot analysis"}
        onBack={() => go(drill === "shooting" ? "shooting-guide" : "labs")} />
      <div className="coachai-scroll-content flex-1 overflow-y-auto px-5 space-y-4" style={{ scrollbarWidth: "none" }}>
        <input ref={galleryInputRef} type="file" accept="video/*" className="hidden" onChange={handleFileChange} />
        <input ref={cameraInputRef} type="file" accept="video/*" capture="environment" className="hidden" onChange={handleFileChange} />

        <div
          onClick={openGalleryPicker}
          className="relative rounded-2xl flex flex-col items-center justify-center gap-3 cursor-pointer transition-all active:scale-[0.98]"
          style={{
            height: 188,
            background: isValidVideo ? `${G.green}08` : G.card,
            border: `2px dashed ${isValidVideo ? G.green : selectedVideoValidation?.message ? `${G.red}55` : G.border}`,
            borderRadius: 20,
          }}
        >
          <FieldGrid opacity={isValidVideo ? 0.06 : 0.03} />
          <div className="relative text-center flex flex-col items-center gap-2">
            {isReadingVideo ? (
              <>
                <div className="w-14 h-14 rounded-full flex items-center justify-center" style={{ background: G.card2 }}>
                  <Upload size={24} color={G.green} />
                </div>
                <p className="text-[13px] font-bold" style={{ color: G.green }}>Reading video...</p>
                <p className="text-[11px]" style={{ color: G.muted }}>Checking duration and file metadata</p>
              </>
            ) : metadata ? (
              <>
                <div className="w-14 h-14 rounded-full flex items-center justify-center" style={{ background: G.greenDim }}>
                  {isValidVideo ? (
                    <Check size={26} color={G.green} strokeWidth={2.5} />
                  ) : (
                    <AlertTriangle size={24} color={G.red} />
                  )}
                </div>
                <p className="text-[13px] font-bold" style={{ color: isValidVideo ? G.green : G.red }}>
                  {isValidVideo ? "Video ready" : "Video selected"}
                </p>
                <p className="text-[11px] max-w-[270px] truncate" title={metadata.fileName} style={{ color: G.whiteDim }}>
                  {metadata.fileName}
                </p>
                <p className="text-[11px]" style={{ color: G.muted }}>
                  {formatVideoDuration(metadata.durationSeconds)}&nbsp;&nbsp;·&nbsp;&nbsp;{formatVideoSize(metadata.fileSizeMb)}
                </p>
                <p className="text-[10px] font-bold tracking-wide uppercase" style={{ color: isValidVideo ? G.green : G.red }}>
                  {isValidVideo ? "Validation: Ready for analysis" : "Validation: Needs attention"}
                </p>
                <div className="flex items-center gap-2 pt-1">
                  <button
                    onClick={changeVideo}
                    className="px-2.5 py-1 rounded-lg text-[10px] font-bold tracking-wide uppercase flex items-center gap-1"
                    style={{ background: G.card2, color: G.whiteDim, border: `1px solid ${G.border}` }}
                  >
                    <RefreshCw size={10} />
                    Change
                  </button>
                  <button
                    onClick={removeVideo}
                    className="px-2.5 py-1 rounded-lg text-[10px] font-bold tracking-wide uppercase flex items-center gap-1"
                    style={{ background: `${G.red}10`, color: G.red, border: `1px solid ${G.red}28` }}
                  >
                    <Trash2 size={10} />
                    Remove
                  </button>
                </div>
              </>
            ) : (
              <>
                <div className="w-14 h-14 rounded-full flex items-center justify-center" style={{ background: G.card2 }}>
                  <Upload size={24} color={G.muted} />
                </div>
                <p className="text-[13px] font-semibold" style={{ color: G.white }}>Tap to select video</p>
                <p className="text-[11px]" style={{ color: G.muted }}>
                  {isPassing ? "MP4 recommended" : "Video files only"} · {SHOOTING_VIDEO_DURATION_LABEL}
                </p>
                <p className="text-[10px] max-w-[240px] leading-relaxed" style={{ color: G.muted }}>
                  {isFirstTouch ? "Choose a clip where a moving ball reaches your foot."
                    : isPassing ? "Choose a short clip of your ground pass."
                    : "Choose a short shooting clip for the AI technique analysis preview."}
                </p>
              </>
            )}
          </div>
        </div>

        <div className="grid grid-cols-2 gap-3">
          {[
            { icon: Upload, label: "Upload from Gallery" },
            { icon: Camera, label: "Record or Choose Video" },
          ].map(({ icon: Icon, label }) => (
            <button
              key={label}
              onClick={label === "Record or Choose Video" ? openCameraPicker : openGalleryPicker}
              className="py-3.5 px-2 rounded-xl flex items-center justify-center gap-2 transition-all active:scale-[0.97]"
              style={{ background: G.card, border: `1px solid ${G.border}` }}
            >
              <Icon size={17} color={G.green} />
              <span className="text-[12px] font-bold leading-tight text-center" style={{ color: G.white, fontFamily: "'DM Sans', sans-serif" }}>{label}</span>
            </button>
          ))}
        </div>
        <p className="text-[10px] leading-relaxed -mt-2" style={{ color: G.muted }}>
          Camera support depends on your device and browser.
        </p>

        <div className="rounded-xl p-4 space-y-2.5" style={{ background: G.card, border: `1px solid ${G.border}` }}>
          <p className="text-[10px] font-black tracking-widest uppercase mb-3" style={{ color: G.muted }}>
            Pre-upload Checklist
          </p>
          {(isFirstTouch ? firstTouchChecklist : isPassing ? passingChecklist : checklist).map((item) => (
            <div key={item} className="flex items-center gap-3">
              <div
                className="w-4 h-4 rounded-full flex items-center justify-center flex-shrink-0 transition-all"
                style={{
                  background: isValidVideo ? G.greenDim : G.card2,
                  border: `1.5px solid ${isValidVideo ? G.green : G.border}`,
                }}
              >
                {isValidVideo && <Check size={8} color={G.green} strokeWidth={3} />}
              </div>
              <span className="text-[12px]" style={{ color: isValidVideo ? "#C4F5D4" : G.muted, fontFamily: "'DM Sans', sans-serif" }}>
                {item}
              </span>
            </div>
          ))}
        </div>

        {selectedVideoValidation?.message && <UploadError title="Upload issue" detail={selectedVideoValidation.message} />}
        {isValidVideo && extra}

        <button
          disabled={!isValidVideo || isReadingVideo}
          onClick={onStartAnalysis}
          className="w-full py-[17px] rounded-2xl font-black text-[16px] tracking-[0.1em] uppercase transition-all active:scale-[0.97]"
          style={{
            background: isValidVideo ? "linear-gradient(90deg, #2EE86B 0%, #1DC959 100%)" : G.card2,
            color: isValidVideo ? G.bg : G.muted,
            fontFamily: "'Barlow Condensed', sans-serif",
            boxShadow: isValidVideo ? `0 6px 28px ${G.green}40` : "none",
          }}
        >
          Analyze Video
        </button>
      </div>
    </div>
  );
}

function UploadError({ title, detail }: { title: string; detail: string }) {
  return (
    <div className="flex items-start gap-3 rounded-xl px-4 py-3.5" style={{ background: `${G.red}0F`, border: `1px solid ${G.red}28` }}>
      <AlertTriangle size={15} color={G.red} className="flex-shrink-0 mt-0.5" />
      <div>
        <p className="text-[13px] font-bold" style={{ color: G.red }}>{title}</p>
        <p className="text-[11px] mt-0.5" style={{ color: `${G.red}AA` }}>{detail}</p>
      </div>
    </div>
  );
}
