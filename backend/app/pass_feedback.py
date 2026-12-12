from .kick_assessment import MAX_GROUND_PASS_VERTICAL_TRAVEL, assess_kick, projected_ball_rise
from .models import PassingMetric, PassingResult


def build_passing_feedback(result: PassingResult, *, target_marked: bool, second_player_visible: bool) -> PassingResult:
    action = result.actionAssessment or assess_kick(result.ballFlight, result.passingMechanics)
    if action == "uncertain" and result.outcome == "completed_pass":
        # A second player controlling the same ball supports the selected pass drill.
        action = "ground_pass_like"
    metrics: list[PassingMetric] = []
    observed_pose = result.passingMechanics
    verified_pose = observed_pose if observed_pose is not None and observed_pose.stanceVerified else None
    mechanics = verified_pose if result.contactVerified and action == "ground_pass_like" else None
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
    outcome_bonus = 5 if outcome_verified and technique_score is not None else 0
    overall_score = min(100, technique_score + outcome_bonus) if technique_score is not None else None

    second_player_detected = second_player_visible or result.secondPlayerDetected or result.outcome == "completed_pass"
    focus = min(metrics, key=lambda metric: metric.score, default=None)
    if action == "shot_like":
        notes = ["The kick looks more like a shot. Try Shooting Lab or upload a short ground pass."]
        drill = None
    elif not result.contactVerified:
        notes = (["I tracked the ball leaving, but couldn't verify the last foot contact that sent it away. "
                  "I left your technique unscored."]
                 if result.releaseContactReviewed else
                 ["CoachAI tracked the ball leaving, but estimated the contact frame. "
                  "Keep the kicking foot and ball visible together to get technique feedback."])
        drill = None
    elif action == "uncertain":
        notes = [f"I tracked the ball leaving your {result.kickingFoot} foot."]
        flight = result.ballFlight
        follow_up = result.ballFollowUp
        if follow_up is not None:
            notes.append(f"I followed the same ball for at least {follow_up.observedSeconds:.2f} s in the camera view. "
                         "It rose and then came down.")
            if follow_up.motion == "possible_bounce":
                notes.append("It rose briefly again, consistent with a bounce.")
            notes.append("The path alone didn't confirm whether the kick was a pass or a shot.")
        elif flight is None:
            notes.append("I couldn't follow enough of its path to confirm a short ground pass.")
        elif projected_ball_rise(flight) > MAX_GROUND_PASS_VERTICAL_TRAVEL:
            notes.append(f"The ball moved upward in the camera view during the {flight.observedSeconds:.2f} s I could track. "
                         "I couldn't confirm a short ground pass from that path.")
        else:
            notes.append("The visible ball path wasn't clear enough to confirm a short ground pass.")
        notes.append("I left your technique unscored.")
        drill = None
    elif focus is None:
        notes = [f"I tracked the ball leaving your {result.kickingFoot} foot."]
        tilt = observed_pose.torsoTiltDegrees if result.torsoPoseVerified and observed_pose is not None else None
        if tilt is not None:
            notes.append("Your upper body appeared mostly upright at contact in this view."
                         if tilt <= 15 else "Your upper body leaned to one side at contact in this view.")
            notes.append("I couldn't verify your support foot across the frames around contact.")
        else:
            notes.append("I couldn't confirm your stance across the frames around contact.")
        notes.append("I left your technique unscored.")
        drill = None
    elif all(metric.score == 100 for metric in metrics):
        notes = [metric.feedback for metric in metrics]
        drill = None
    else:
        notes = [focus.feedback]
        drill = ("Play 6 short ground passes. Plant your support foot beside the ball before each pass."
                 if focus.label == "Support-foot placement"
                 else "Play 6 slow ground passes. Keep your upper body steady as the kicking foot swings.")
        if len(metrics) == 1:
            notes.append(f"Only {focus.label.lower()} was measurable in this clip.")

    if result.contactEvidence == "neighboring_frames":
        notes.insert(0, "I matched the ball before and after the kick to the same moving foot.")
    elif result.ballOcclusionBridged:
        notes.insert(0, "I matched the ball on both sides of the gap and compared its direction and speed.")
        if result.occludedSwingFoot is not None and not result.contactVerified:
            support = "right" if result.occludedSwingFoot == "left" else "left"
            notes.insert(1, f"The {result.occludedSwingFoot} foot swung toward the ball while the {support} foot stayed steadier.")
        if result.occludedTrackedBallSamples >= 2:
            notes.insert(1, f"I followed the ball's appearance through {result.occludedTrackedBallSamples} more frames.")
        if result.occludedContactWindowSeconds and not result.contactVerified:
            first, last = result.occludedContactWindowSeconds
            possible = f"{first:.3f} s" if first == last else f"{first:.3f}–{last:.3f} s"
            notes.insert(2, f"The ball accelerated near the moving foot. The estimated contact is at {possible}.")

    if result.supportFootGapVerified and technique_score is not None:
        notes.append("I checked your support foot against the surrounding frames after one frame missed a landmark.")

    if result.outcome == "completed_pass":
        notes.append("CoachAI verified that a second player controlled the same ball.")
    elif second_player_detected:
        notes.append("CoachAI detected a second player but could not verify their control of the ball.")
    else:
        notes.append("CoachAI couldn't verify that another player received the ball.")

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
        "passingMechanics": verified_pose if result.contactVerified else None,
        "techniqueScore": technique_score,
        "outcomeBonus": outcome_bonus,
        "overallScore": overall_score,
        "technicalBreakdown": metrics,
        "aiCoachFeedback": " ".join(notes),
        "recommendedDrill": drill,
    })
