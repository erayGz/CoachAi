from .kick_assessment import assess_kick
from .models import PassingMetric, PassingResult


def build_passing_feedback(result: PassingResult, *, target_marked: bool, second_player_visible: bool) -> PassingResult:
    action = assess_kick(result.ballFlight, result.passingMechanics)
    if action == "uncertain" and result.outcome == "completed_pass":
        # A second player controlling the same ball supports the selected pass drill.
        action = "ground_pass_like"
    metrics: list[PassingMetric] = []
    mechanics = result.passingMechanics if action == "ground_pass_like" else None
    placement = mechanics.plantFootDistanceTorsoLengths if mechanics is not None else None
    if placement is not None:
        # A provisional placement guideline for short ground passes, measured in the image.
        deviation = max(0.20 - placement, placement - 0.70, 0)
        score = round(max(0, 100 - 120 * deviation))
        if placement > 0.70:
            feedback = "Your support foot appears far from the ball. Try planting a little closer on the next repetition."
        elif placement < 0.20:
            feedback = "Your support foot appears very close to the ball. Leave a little room for the kicking foot to swing."
        else:
            feedback = "Your support foot stayed close enough to the ball to give the kicking foot room to swing."
        metrics.append(PassingMetric(label="Support-foot placement", score=score, feedback=feedback))

    tilt = mechanics.torsoTiltDegrees if mechanics is not None else None
    if tilt is not None:
        # Apparent torso lean in the camera view is a provisional cue for short ground passes.
        score = round(max(0, 100 - 2 * max(tilt - 25, 0)))
        feedback = ("Your torso appears to lean noticeably at contact. Try a slower repetition with a steady upper body."
                    if tilt > 25 else "Your torso stayed close to upright at contact in this view.")
        metrics.append(PassingMetric(label="Body posture", score=score, feedback=feedback))

    technique_score = round(sum(metric.score for metric in metrics) / len(metrics)) if metrics else None
    outcome_verified = result.outcome == "completed_pass" or result.targetArrival is not None
    outcome_bonus = 5 if outcome_verified and action == "ground_pass_like" else 0
    overall_score = min(100, technique_score + outcome_bonus) if technique_score is not None else None

    second_player_detected = second_player_visible or result.secondPlayerDetected or result.outcome == "completed_pass"
    focus = min(metrics, key=lambda metric: metric.score, default=None)
    if action == "shot_like":
        notes = ["The kick looks more like a shot. Try Shooting Lab or upload a short ground pass."]
        drill = None
    elif action == "uncertain":
        notes = ["CoachAI observed the ball leaving the foot. A clearer short ground pass is needed for technique feedback."]
        drill = None
    elif focus is None:
        notes = ["Keep both feet and the ball visible at contact so CoachAI can give a technique score."]
        drill = None
    else:
        notes = [focus.feedback]
        drill = ("Play 6 short ground passes. Plant your support foot beside the ball before each pass."
                 if focus.label == "Support-foot placement"
                 else "Play 6 slow ground passes. Keep your upper body steady as the kicking foot swings.")
        if len(metrics) == 1:
            notes.append(f"Only {focus.label.lower()} was measurable in this clip.")

    if result.outcome == "completed_pass":
        notes.append("CoachAI verified that a second player controlled the same ball.")
    elif second_player_detected:
        notes.append("CoachAI detected a second player but could not verify their control of the ball.")
    else:
        notes.append("CoachAI did not detect a second player in this clip.")

    if result.targetArrival is not None:
        notes.append("The tracked ball reached the marked target.")
    elif target_marked:
        notes.append("CoachAI could not verify the ball reaching the marked target. Keep the ball and target visible at arrival.")
    elif result.outcome != "completed_pass" and not second_player_detected:
        notes.append("For solo practice, mark a visible target to check where the ball went.")

    return result.model_copy(update={
        "actionAssessment": action,
        "secondPlayerDetected": second_player_detected,
        "targetMarked": target_marked,
        "techniqueScore": technique_score,
        "outcomeBonus": outcome_bonus,
        "overallScore": overall_score,
        "technicalBreakdown": metrics,
        "aiCoachFeedback": " ".join(notes),
        "recommendedDrill": drill,
    })
