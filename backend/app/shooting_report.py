from datetime import datetime, timezone
from uuid import uuid4

from .shot_detection import Evidence

from .models import (
    AnalysisMainFocus,
    DrillValidityCheck,
    DrillValidityReport,
    PoseAnalysisSummary,
    SampledFrameInfo,
    ShootingAnalysisCategory,
    ShootingAnalysisResponse,
    ShotBallFlight,
    ShotMeasurements,
    TechnicalBreakdownItem,
    TrainingPlanItem,
    UploadedFileMetadata,
    VideoMetadata,
    VideoQualityReport,
)


ADVICE: dict[ShootingAnalysisCategory, tuple[str, TrainingPlanItem]] = {
    "Plant Foot Position": (
        "Use a marker next to the ball to practice a consistent support-foot position.",
        TrainingPlanItem(name="Marker beside ball drill", reps="3 x 10 shots", focus="Distance"),
    ),
    "Body Posture": (
        "Rehearse slow strikes and review your torso position at the moment of contact.",
        TrainingPlanItem(name="Balance line shooting", reps="5 sets", focus="Posture"),
    ),
    "Follow-through": (
        "Practice letting your kicking leg continue naturally along the shot direction.",
        TrainingPlanItem(name="Follow-through gate drill", reps="4 x 8 shots", focus="Finish"),
    ),
}
RECORDING_GUIDANCE: dict[ShootingAnalysisCategory, str] = {
    "Plant Foot Position": "Keep the support foot and ball visible together at contact.",
    "Body Posture": "Keep your shoulders and hips in frame at contact.",
    "Follow-through": "Keep your kicking leg and hips visible just after the strike.",
}
STRONG_SCORE_MIN = 90


def build_shooting_report(
    uploaded_file: UploadedFileMetadata,
    metadata: VideoMetadata,
    quality: VideoQualityReport,
    sampled_frames: list[SampledFrameInfo],
    pose: PoseAnalysisSummary,
    measurements: ShotMeasurements,
    *,
    evidence: Evidence = "tracked",
    ball_flight: ShotBallFlight | None = None,
) -> ShootingAnalysisResponse:
    if measurements.stanceVerified:
        breakdown, findings = _score_measurements(measurements)
    else:
        breakdown, findings = [], {}
    missing = [label for label in ADVICE if label not in findings]
    technique_score = None
    observation_note = ""
    if not measurements.stanceVerified:
        observation_note = "I couldn't confirm your stance across the frames around contact."
    elif missing:
        visibility_tips = " ".join(RECORDING_GUIDANCE[label] for label in missing)
        observation_note = f"I couldn't measure {', '.join(missing).lower()} in this clip. {visibility_tips}"

    weakest = min(breakdown, key=lambda item: item.score, default=None)
    focus: AnalysisMainFocus = "No clear weakness"
    guidance = "No clear weakness was found in the measured areas."
    description = guidance
    training = []
    if weakest is not None and weakest.status != "Strong":
        focus = weakest.label
        guidance, drill = ADVICE[weakest.label]
        description = f"{findings[weakest.label]} {guidance}"
        training = [drill]
    elif missing:
        focus = "Recording Clarity"
        description = observation_note
        guidance = ""
    if not missing and weakest is not None:
        average = sum(item.score for item in breakdown) / len(breakdown)
        technique_score = round((average + weakest.score) / 2)

    warnings = list(quality.warnings)
    if not measurements.stanceVerified:
        warnings.append(observation_note)
    elif missing:
        warnings.append(f"Partial assessment. Measured {len(breakdown)} of {len(ADVICE)} technique areas. {observation_note}")
    limited_ball_track = evidence != "tracked"
    ball_explanation = {
        "tracked": "The visible ball moved away immediately afterwards.",
        "short-flight": "The ball likely left the frame shortly after contact.",
        "occluded": "Contact was estimated from the ball's path before and after it briefly disappeared.",
        "edge-disappearance": "Contact was estimated from the foot movement as the ball disappeared at the frame edge.",
    }[evidence]
    if limited_ball_track:
        warnings.append(ball_explanation)
    if pose.poseQuality != "Good":
        warnings.append("Pose visibility varied across the clip. Scoring uses the visible joints around contact.")
    limited = limited_ball_track or bool(missing) or pose.poseQuality != "Good" or quality.reliability == "Medium"
    reliability = "Medium" if limited else "Good"
    quality = quality.model_copy(update={"reliability": reliability, "warnings": warnings})

    contact_summary = f"Estimated {measurements.kickingFoot}-foot contact at {measurements.contactTimeSeconds:.2f}s."
    scope = f"Measured {len(breakdown)} of {len(ADVICE)} technique areas." if measurements.stanceVerified else ""
    swing = measurements.preContactSwingTorsoLengths if measurements.stanceVerified else None
    preparation = f"The kicking ankle moved {swing:.2f} torso lengths from its earlier position to contact in this view. " if swing is not None else ""
    flight = (f"The outgoing ball was tracked in {ball_flight.sampleCount} frames over "
              f"{ball_flight.observedSeconds:.2f} seconds. " if ball_flight is not None else
              "The visible ball track was too short or ambiguous to measure. ")
    validity = DrillValidityReport(
        status="Valid",
        confidence="Medium",
        warnings=[],
        checks=[DrillValidityCheck(
            label="Shot action",
            status="pass",
            message=f"{contact_summary} {ball_explanation}",
        )],
    )
    feedback = " ".join(part.strip() for part in (
        contact_summary, scope, observation_note, preparation, flight, *findings.values(), guidance,
        "Goal outcome is unverified.",
    ) if part)

    return ShootingAnalysisResponse(
        id=str(uuid4()),
        createdAt=datetime.now(timezone.utc),
        moduleName="Football · Shooting Lab",
        drillName="Shooting Analysis",
        techniqueScore=technique_score,
        ballFlight=ball_flight,
        detectedShots="Likely",
        videoQuality=quality.quality,
        analysisReliability=reliability,
        analysisConfidence="Low" if pose.poseQuality == "Poor" else "Medium",
        mainFocus=focus,
        mainFocusDescription=description,
        technicalBreakdown=breakdown,
        techniqueMetricsTotal=len(ADVICE),
        aiCoachFeedback=feedback,
        recommendedTraining=training,
        uploadedFile=uploaded_file,
        videoMetadata=metadata,
        videoQualityReport=quality,
        drillValidityReport=validity,
        sampledFrames=sampled_frames,
        poseAnalysis=pose,
        shotMeasurements=measurements if measurements.stanceVerified else ShotMeasurements(
            contactTimeSeconds=measurements.contactTimeSeconds, kickingFoot=measurements.kickingFoot,
        ),
        scoringVersion="shooting-technique-v4-preview",
    )


def _score_measurements(
    measurements: ShotMeasurements,
) -> tuple[list[TechnicalBreakdownItem], dict[ShootingAnalysisCategory, str]]:
    breakdown: list[TechnicalBreakdownItem] = []
    findings: dict[ShootingAnalysisCategory, str] = {}

    def add(label: ShootingAnalysisCategory, value: float, description: str) -> None:
        score = round(max(0, min(100, value)))
        if score >= STRONG_SCORE_MIN:
            item = TechnicalBreakdownItem(label=label, score=score, color="#2EE86B", delta="", status="Strong")
        elif score >= 68:
            item = TechnicalBreakdownItem(label=label, score=score, color="#5DA8FF", delta="", status="Good")
        else:
            item = TechnicalBreakdownItem(label=label, score=score, color="#FFB020", delta="", status="Needs Work")
        breakdown.append(item)
        findings[label] = description

    distance = measurements.plantFootDistanceTorsoLengths
    if distance is not None:
        outside_band = max(0.25 - distance, distance - 0.60, 0)
        placement_score = 100 - 120 * outside_band
        support_foot = f"The support foot was {distance:.2f} torso lengths from the ball in this view."
        if round(placement_score) < STRONG_SCORE_MIN:
            support_foot += (" Try planting a little closer to the ball." if distance > 0.60
                             else " Leave a little more room for the kicking foot to swing.")
        add("Plant Foot Position", placement_score, support_foot)

    tilt = measurements.torsoTiltDegrees
    if tilt is not None:
        add("Body Posture", 100 - 2 * max(tilt - 20, 0),
            f"The torso was tilted {tilt:.0f}° from vertical at contact in this view.")

    finish = measurements.followThroughTorsoLengths
    if finish is not None:
        add("Follow-through", 100 * finish / 0.45,
            f"The kicking ankle moved {finish:.2f} torso lengths relative to the hips after contact in this view.")

    return breakdown, findings
