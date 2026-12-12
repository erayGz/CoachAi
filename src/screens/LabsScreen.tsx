import { ArrowRightLeft, ChevronRight, Footprints, ListChecks, Target } from "lucide-react";
import { BottomNav, FieldGrid, Header } from "../components";
import type { ScreenProps } from "../types";
import { G } from "../utils/theme";

const labs = [
  { id: "shooting-guide", icon: Target, title: "Shooting Lab", detail: "Analyze one shot and review your kicking technique." },
  { id: "passing", icon: ArrowRightLeft, title: "Pass Lab", detail: "Analyze one ground pass to a teammate or a target." },
  { id: "first-touch", icon: Footprints, title: "First Touch Lab", detail: "Review how you receive and control one rolling ball." },
  { id: "training", icon: ListChecks, title: "Training Sessions", detail: "Choose a shooting or passing drill and track completed sessions." },
] as const;

export function LabsScreen({ go }: ScreenProps) {
  return (
    <div className="coachai-has-bottom-nav flex h-full flex-col">
      <Header title="Choose a Lab" onBack={() => go("dashboard")} />
      <div className="coachai-scroll-content flex-1 space-y-3 overflow-y-auto px-5 pb-6">
        {labs.map(({ id, icon: Icon, title, detail }) => (
          <button
            type="button"
            key={id}
            onClick={() => go(id)}
            className="relative flex w-full items-center gap-4 overflow-hidden rounded-2xl p-5 text-left transition-transform active:scale-[0.98]"
            style={{ background: G.card, border: `1px solid ${G.greenBorder}` }}
          >
            <FieldGrid opacity={0.06} />
            <span className="relative grid h-11 w-11 flex-shrink-0 place-items-center rounded-xl" style={{ background: G.greenDim }}>
              <Icon size={22} color={G.green} />
            </span>
            <span className="relative flex-1">
              <span className="block text-lg font-black uppercase" style={{ color: G.white, fontFamily: "'Barlow Condensed', sans-serif" }}>{title}</span>
              <span className="mt-1 block text-xs leading-relaxed" style={{ color: G.whiteDim }}>{detail}</span>
            </span>
            <ChevronRight size={18} color={G.green} className="relative flex-shrink-0" />
          </button>
        ))}
      </div>
      <BottomNav active="labs" onNav={go} />
    </div>
  );
}
