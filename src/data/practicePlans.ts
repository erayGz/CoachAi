import type { AnalysisMainFocus, PracticePlanId } from "../types";

export type PracticePlan = {
  title: string;
  lab: "shooting" | "passing";
  setup: string;
  practice: string;
  level: 1 | 2 | 3 | 4 | 5;
};

export const difficultyLevels = [
  { value: 1, title: "First steps", cue: "Stationary ball and a wide target" },
  { value: 2, title: "Build control", cue: "More precise technique at your own pace" },
  { value: 3, title: "Play on the move", cue: "Control the ball before the next action" },
  { value: 4, title: "Play at speed", cue: "One-touch decisions with a partner" },
  { value: 5, title: "Match pressure", cue: "Elite-level timing against active opposition" },
] as const;

export const practicePlans: Record<PracticePlanId, PracticePlan> = {
  "first-shot": {
    title: "Your first placed shot", lab: "shooting", level: 1,
    setup: "Put a stationary ball a few steps from a wide goal or target. Start close enough to kick comfortably.",
    practice: "Take one step, plant next to the ball and guide it along the ground. Try six gentle shots and count those that reach the target.",
  },
  "wing-finishing": {
    title: "Wing finishing into the corners",
    lab: "shooting",
    setup: "Mark the goal corners you want to practice. Start wide and take one touch diagonally inside so you can shoot across goal.",
    practice: "Aim for one corner at a time. Try up to 10 controlled shots per corner, in smaller sets if needed. Count how many hit the marked area.",
    level: 3,
  },
  "shooting-support-foot": {
    title: "Consistent shooting support foot",
    lab: "shooting",
    setup: "Place a flat marker beside the ball where you want your support foot to land.",
    practice: "Use a slow approach and take six controlled shots. Try to plant beside the marker each time.",
    level: 2,
  },
  "shooting-posture": {
    title: "Balance through the shot",
    lab: "shooting",
    setup: "Set up a stationary ball and a target. Leave room for a short approach.",
    practice: "Take six controlled shots. Keep your upper body steady as you plant and swing.",
    level: 2,
  },
  "shooting-finish": {
    title: "Finish the kicking motion",
    lab: "shooting",
    setup: "Set up a stationary ball and leave clear space for your kicking leg to continue after contact.",
    practice: "Take six controlled shots. Let your kicking leg continue naturally after the ball leaves.",
    level: 2,
  },
  "first-time-finish": {
    title: "First-time finish from a cutback", lab: "shooting", level: 4,
    setup: "Ask a partner to roll cutbacks from alternating sides. Mark a scoring zone and start a short run outside it.",
    practice: "Time your run to meet the pass and finish with one touch. Alternate sides and count the finishes that reach the target without an extra touch.",
  },
  "finish-under-pressure": {
    title: "Finish under live pressure", lab: "shooting", level: 5,
    setup: "Use a goal, goalkeeper, feeder and active defender. Start wide of the defender and vary the direction of the feed.",
    practice: "Read the defender and keeper as the ball arrives. Create a shot with a first touch or finish first time if the lane is open. Rotate roles after short sets.",
  },
  "passing-gate": {
    title: "Short passes through a gate",
    lab: "passing",
    setup: "Set up a wide gate with two markers and start close with a still ball. A partner can receive the ball if you have one.",
    practice: "Play 10 short ground passes through the gate. Try from another angle and count your clean passes through the markers.",
    level: 1,
  },
  "passing-support-foot": {
    title: "Consistent passing support foot",
    lab: "passing",
    setup: "Put a flat marker by the ball and choose a short target in front of you.",
    practice: "Play six slow ground passes. Plant beside the marker before swinging and watch where each pass goes.",
    level: 2,
  },
  "passing-posture": {
    title: "Steady upper body when passing",
    lab: "passing",
    setup: "Choose a nearby target and stand where you can see both the ball and the target before you pass.",
    practice: "Play six slow ground passes. Keep your upper body steady as your kicking foot swings.",
    level: 2,
  },
  "pass-into-stride": {
    title: "First touch and pass into stride", lab: "passing", level: 3,
    setup: "Set two gates at different angles and ask a partner to feed the ball. Choose a side as the pass arrives.",
    practice: "Take the first touch toward the chosen gate and pass through it with the second. With a runner, aim into their path so they can keep moving.",
  },
  "one-touch-passing": {
    title: "One-touch passing with movement", lab: "passing", level: 4,
    setup: "Make a small triangle with two partners. Use one player as a moving outlet and rotate roles.",
    practice: "Check the next passing lane before receiving, redirect in one touch when the lane is open, then move to offer another option.",
  },
  "pass-through-pressure": {
    title: "Play through an active press", lab: "passing", level: 5,
    setup: "Create a 4v2 possession area with a marked outlet beyond the defenders. Rotate the two pressing players.",
    practice: "Scan before receiving and use one or two touches when possible. Keep the ball moving until you can break the line to the outlet with a weighted pass.",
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
