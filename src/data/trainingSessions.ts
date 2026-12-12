import type { PracticePlanId } from "../types";
import { practicePlans, type PracticePlan } from "./practicePlans";

export type TrainingTrack = PracticePlan["lab"];
export type TrainingPhase = {
  title: string;
  minutes: number;
  kind: "warmup" | "drill" | "rest" | "cooldown";
  instructions: string[];
};

type Drill = readonly [title: string, instruction: string];

const sessions: Record<TrainingTrack, readonly { plan: PracticePlanId; build: Drill; challenge: Drill }[]> = {
  shooting: [
    { plan: "first-shot", build: ["Plant and aim", "Walk one step to the ball. Point your support foot toward a wide target. Pause between easy kicks and reset the ball."],
      challenge: ["Two close targets", "Mark two wide areas in the goal. Alternate targets with controlled ground shots and count the times you reach your chosen area."] },
    { plan: "shooting-support-foot", build: ["Balanced approach", "Walk in from the same starting mark and plant beside the ball. Alternate rehearsals without striking with gentle shots."],
      challenge: ["Finish the swing", "Leave room in front of you. Let the kicking leg continue naturally after contact. Try the same movement from two starting angles."] },
    { plan: "wing-finishing", build: ["Touch inside from wide", "Start at a wide cone. Move the ball diagonally inward with your first touch and rehearse the approach at walking pace."],
      challenge: ["Finish across goal", "Alternate the wing you start from. Pick a far-side target before the first touch and aim low across goal. Reset between attempts."] },
    { plan: "first-time-finish", build: ["Time a run to the cutback", "Ask a feeder to roll the ball back from wide. Rehearse arriving rather than waiting at the finishing spot, then add a controlled shot."],
      challenge: ["One-touch finishes from both sides", "Alternate the side and pace of the feed. Adjust your steps early and finish with one touch when you can meet the pass comfortably."] },
    { plan: "finish-under-pressure", build: ["Receive beside a defender", "Use a feeder and a passive defender. Receive on either side, take a touch into a clear lane and finish before the defender closes it."],
      challenge: ["Read the goalkeeper and defender", "Make the defender active. Choose a first-time shot or take a touch into space depending on the open lane. Rotate roles after short sets."] },
  ],
  passing: [
    { plan: "passing-gate", build: ["Inside-foot contact", "Set the ball still and use the inside of the foot to guide it at a wide target a few steps away. Reset after each pass."],
      challenge: ["Pass through two gates", "Put two wide gates at different angles. Pick one before you kick, guide the ball along the ground and count the clean passes."] },
    { plan: "passing-support-foot", build: ["Weight the pass", "Set two targets at comfortable distances. Alternate between them and adjust the pace so the ball reaches the chosen mark under control."],
      challenge: ["Pass from a new angle", "Move your starting mark between attempts. Turn toward your target before the kick and keep your upper body steady."] },
    { plan: "pass-into-stride", build: ["Receive and face the gate", "Ask a partner for gentle feeds. Open up toward a chosen gate and use the first touch to set up the pass."],
      challenge: ["Lead a moving partner", "Have your partner walk into a marked channel after feeding you. Pass in front of them so they can receive without stopping."] },
    { plan: "one-touch-passing", build: ["Scan before the feed", "With two partners, call the available outlet before receiving. Start with two touches and use one as the angles become familiar."],
      challenge: ["Pass and move again", "Your partners alternate as the next outlet. Redirect in one touch when the lane is open, then move to offer a return pass."] },
    { plan: "pass-through-pressure", build: ["Find the spare player", "Set up four players and two defenders. Use controlled possession while the defenders start with light pressure. Check both shoulders before receiving."],
      challenge: ["Break the line under pressure", "Let the defenders press actively. Use quick support passes to draw a defender out, then play into the marked outlet when it opens. Rotate roles."] },
  ],
};

const rest: TrainingPhase = {
  title: "Water break", kind: "rest", minutes: 5,
  instructions: ["Take a drink, catch your breath, and set up for the next activity."],
};

function drill([title, instruction]: Drill): TrainingPhase {
  return { title, kind: "drill", minutes: 10, instructions: [instruction, "Work in short sets and take time to collect the ball and reset."] };
}

export function getTrainingDay(track: TrainingTrack, day: number) {
  const { plan: planId, build, challenge } = sessions[track][day - 1];
  const plan = practicePlans[planId];
  const phases: TrainingPhase[] = [
    { title: "Warm-up", kind: "warmup", minutes: 10, instructions: [
      "Minutes 1–3. Walk briskly, then jog gently around your practice area.",
      "Minutes 4–6. Do easy side steps, ankle circles and controlled knee lifts. Change direction slowly.",
      track === "shooting" ? "Minutes 7–10. Take slow touches with both feet and finish with a few gentle shots."
        : "Minutes 7–10. Roll the ball with both feet and finish with a few easy passes through a wide gate.",
    ] },
    drill(build), rest,
    { title: plan.title, kind: "drill", minutes: 10, instructions: [plan.setup, plan.practice] },
    rest, drill(challenge), rest,
    { title: "Cool-down", kind: "cooldown", minutes: 5,
      instructions: ["Walk until your breathing settles. Collect the markers, take a drink, and think of one detail you want to repeat next time."] },
  ];
  const activities = phases.filter((phase) => phase.kind !== "rest");
  const activeMinutes = activities.reduce((total, activity) => total + activity.minutes, 0);
  return { title: plan.title, phases, activities, activeMinutes };
}
