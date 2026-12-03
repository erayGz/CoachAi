import type { AnalysisMainFocus, PracticePlanId } from "../types";

export type PracticePlan = {
  title: string;
  lab: "shooting" | "passing";
  setup: string;
  practice: string;
  retest: string;
};

export const practicePlans: Record<PracticePlanId, PracticePlan> = {
  "wing-finishing": {
    title: "Wing finishing into the corners",
    lab: "shooting",
    setup: "Mark the goal corners you want to practice. Start wide and take one touch diagonally inside so you can shoot across goal.",
    practice: "Aim for one corner at a time. Try up to 10 controlled shots per corner, in smaller sets if needed. Count how many hit the marked area.",
    retest: "Film one new shot from the same position for technique feedback. Compare your target hits using your own tally.",
  },
  "shooting-support-foot": {
    title: "Consistent shooting support foot",
    lab: "shooting",
    setup: "Place a flat marker beside the ball where you want your support foot to land.",
    practice: "Use a slow approach and take six controlled shots. Try to plant beside the marker each time.",
    retest: "Record one new shot with the same kicking foot and camera position. Keep the ball and both feet visible at contact.",
  },
  "shooting-posture": {
    title: "Balance through the shot",
    lab: "shooting",
    setup: "Set up a stationary ball and a target. Leave room for a short approach.",
    practice: "Take six controlled shots. Keep your upper body steady as you plant and swing.",
    retest: "Film a new controlled shot from the same camera position with your full body visible.",
  },
  "shooting-finish": {
    title: "Finish the kicking motion",
    lab: "shooting",
    setup: "Set up a stationary ball and leave clear space for your kicking leg to continue after contact.",
    practice: "Take six controlled shots. Let your kicking leg continue naturally after the ball leaves.",
    retest: "Film a new shot and keep the kicking leg in frame through the follow-through.",
  },
  "passing-gate": {
    title: "Short passes through a gate",
    lab: "passing",
    setup: "Make a gate with two markers. Choose a distance where you can pass comfortably. A partner can receive the ball if you have one.",
    practice: "Play 10 short ground passes through the gate. Try from another angle and count your clean passes through the markers.",
    retest: "Film one new ground pass. Keep the passer and ball visible. Include the gate if you want to mark a target.",
  },
  "passing-support-foot": {
    title: "Consistent passing support foot",
    lab: "passing",
    setup: "Put a flat marker by the ball and choose a short target in front of you.",
    practice: "Play six slow ground passes. Plant beside the marker before swinging and watch where each pass goes.",
    retest: "Film one new pass with both feet and the ball visible at contact.",
  },
  "passing-posture": {
    title: "Steady upper body when passing",
    lab: "passing",
    setup: "Choose a nearby target and stand where you can see both the ball and the target before you pass.",
    practice: "Play six slow ground passes. Keep your upper body steady as your kicking foot swings.",
    retest: "Film one new pass from the same position with your full body visible.",
  },
};

export function shootingPracticePlan(focus: AnalysisMainFocus): PracticePlanId {
  switch (focus) {
    case "Plant Foot Position": return "shooting-support-foot";
    case "Body Posture": return "shooting-posture";
    case "Follow-through": return "shooting-finish";
    default: return "wing-finishing";
  }
}
