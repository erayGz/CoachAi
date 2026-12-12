import asyncio
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from hashlib import file_digest
import logging
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated, TypeVar

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError

from .config import (
    ALLOWED_ORIGINS,
    MAX_VIDEO_DURATION_SECONDS,
    MAX_VIDEO_SIZE_BYTES,
    MIN_VIDEO_DURATION_SECONDS,
    READ_CHUNK_SIZE_BYTES,
    SERVICE_NAME,
    VERSION,
)
from .contact_tracking import ball_search_regions as _pass_regions
from .models import (
    EstimatedKickResponse,
    FirstTouchResponse,
    HealthResponse,
    PassingResult,
    PassingTarget,
    RootResponse,
    ShootingAnalysisResponse,
    ShootingContactResponse,
    SupportFootPracticeMeasurement,
    UploadedFileMetadata,
)
from .first_touch import (
    FirstTouchError, find_first_touch, merge_reception_observations, receiver_searches, reception_context_regions,
)
from .kick_assessment import assess_kick, has_airborne_shot_evidence, has_fast_short_release, has_short_release_foot_evidence
from .kick_estimate import review_kick_estimate
from .kick_review import build_frame_review
from .pass_detection import PassEvidence, UnverifiedPassError, find_single_pass, second_player_visible
from .pass_feedback import build_passing_feedback
from .pass_follow_up import review_rising_pass
from .pass_recovery import recover_occluded_pass, recover_pass, review_final_pass_contact, review_pass_contact, target_zone
from .pass_release import estimate_slow_pass_release
from .shooting_report import build_shooting_report
from .shot_detection import ShotContact, UnscorableShotError, find_single_contact, has_continuous_contact_pose, measure_shot
from .shot_recovery import recover_shot
from .shot_short_release import recover_short_release
from .shot_tracking import observe_ball_flight
from .shot_vision import (
    FrameObservation, ShotVisionError, _restore_frame_coordinates, observe_video, scout_small_balls, summarize_pose,
)
from .video_processing import (
    InvalidVideoError,
    VideoMetadataExtractionError,
    VideoTimeline,
    evaluate_video_quality,
    extract_video_timeline,
)


logger = logging.getLogger(__name__)
analysis_slots = asyncio.Semaphore(2)
AnalysisResult = TypeVar("AnalysisResult")

app = FastAPI(
    title="CoachAI Backend",
    description="Local football video analysis using player pose and ball tracking.",
    version=VERSION,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", response_model=RootResponse)
async def root() -> RootResponse:
    return RootResponse(
        service=SERVICE_NAME,
        message="CoachAI backend is running",
        docs="/docs",
    )


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    return HealthResponse(status="ok", service=SERVICE_NAME, version=VERSION)


@app.post("/analyze/shooting", response_model=ShootingAnalysisResponse | ShootingContactResponse | EstimatedKickResponse)
async def analyze_shooting(file: UploadFile = File(...)) -> ShootingAnalysisResponse | ShootingContactResponse | EstimatedKickResponse:
    return await _analyze_upload(file, _analyze_video, default_filename="shooting-video")


@app.post("/analyze/passing", response_model=PassingResult | EstimatedKickResponse)
async def analyze_passing(file: UploadFile = File(...), target: Annotated[str | None, Form()] = None) -> PassingResult | EstimatedKickResponse:
    try:
        marked_target = PassingTarget.model_validate_json(target) if target is not None else None
    except ValidationError as exc:
        await file.close()
        raise HTTPException(status_code=400, detail="Choose a valid target in the video preview.") from exc
    return await _analyze_upload(file, partial(_analyze_pass_video, target=marked_target), default_filename="passing-video")


@app.post("/analyze/first-touch", response_model=FirstTouchResponse)
async def analyze_first_touch(file: UploadFile = File(...)) -> FirstTouchResponse:
    return await _analyze_upload(file, _analyze_first_touch, default_filename="first-touch-video")


async def _analyze_upload(
    file: UploadFile, analyze: Callable[[str, UploadedFileMetadata], AnalysisResult], *, default_filename: str,
) -> AnalysisResult:
    temp_video_path: str | None = None
    try:
        content_type = file.content_type or ""
        if not content_type.startswith("video/"):
            raise HTTPException(status_code=400, detail="Only video files are supported.")

        temp_video_path, file_size_bytes = await _write_upload_to_temp_file(file)
        if file_size_bytes == 0:
            raise HTTPException(status_code=400, detail="Uploaded video is empty.")

        uploaded_file = UploadedFileMetadata(
            filename=file.filename or default_filename,
            contentType=content_type,
            fileSizeBytes=file_size_bytes,
        )
        async with analysis_slots:
            return await run_in_threadpool(analyze, temp_video_path, uploaded_file)
    finally:
        try:
            await file.close()
        finally:
            if temp_video_path:
                Path(temp_video_path).unlink(missing_ok=True)


def _validated_timeline(video_path: str, drill: str, timeline: VideoTimeline | None = None) -> VideoTimeline:
    if timeline is None:
        timeline = extract_video_timeline(video_path)
    duration = timeline.metadata.durationSeconds
    if not MIN_VIDEO_DURATION_SECONDS <= duration <= MAX_VIDEO_DURATION_SECONDS:
        problem = "too short" if duration < MIN_VIDEO_DURATION_SECONDS else "too long"
        duration_range = f"{MIN_VIDEO_DURATION_SECONDS}–{MAX_VIDEO_DURATION_SECONDS}"
        raise HTTPException(status_code=400, detail=f"Video is {problem}. Please upload a {duration_range} second {drill} video.")
    return timeline


def _analyze_first_touch(video_path: str, _file: UploadedFileMetadata) -> FirstTouchResponse:
    try:
        timeline = _validated_timeline(video_path, "first-touch")
        frames = observe_video(video_path, timeline)
        try:
            reception = find_first_touch(frames)
        except FirstTouchError as original:
            if original.ambiguous:
                raise
            closest = original
            for target in receiver_searches(frames):
                try:
                    refined = observe_video(video_path, timeline, target.region)
                    reception = find_first_touch(refined, target=target)
                    break
                except FirstTouchError as error:
                    if error.ambiguous:
                        raise
                    if error.evidence > closest.evidence:
                        closest = error
            else:
                regions = _pass_regions(scout_small_balls(video_path, timeline))
                context_regions = reception_context_regions(regions)
                for region in (*regions, *context_regions):
                    local = observe_video(video_path, timeline, region)
                    width, height = timeline.metadata.width, timeline.metadata.height
                    left, top, right, bottom = region.bounds(width, height)
                    restored = [
                        _restore_frame_coordinates(frame, left, top, max(right - left, bottom - top), width, height)
                        for frame in local
                    ] if region.keep_crop_coordinates else local
                    merged = merge_reception_observations(frames, restored)
                    recovered = None
                    # Preserve the regional pose and ball together at the original frame scale.
                    scans = (merged, local, restored) if region.keep_crop_coordinates else (merged, local)
                    for observations in scans:
                        try:
                            recovered = find_first_touch(observations, contextual=region in context_regions)
                            break
                        except FirstTouchError as error:
                            if error.ambiguous:
                                raise
                            if error.evidence > closest.evidence:
                                closest = error
                    if recovered is not None:
                        reception = recovered
                        break
                else:
                    raise closest
        outcome_feedback = {
            "controlled": "The ball stayed close after the touch. Try keeping it within one step as you prepare your next move.",
            "directed": "You played the ball onward with your first touch. Try guiding it into a small gate.",
            "redirected": "The ball changed direction quickly after contact. Compare the new path with your intended next action.",
            "got_away": "The ball moved farther from your feet after contact. Compare that direction with where you wanted to go.",
            "unclear": "The touch is visible. The following frames do not show enough to assess where the ball went.",
        }
        if reception.ball_rose_after_contact:
            feedback = f"The incoming ball rose again after your {reception.foot}-foot touch."
        else:
            feedback = outcome_feedback[reception.outcome]
        return FirstTouchResponse(
            outcome=reception.outcome,
            receivingFoot=reception.foot,
            contactTimeSeconds=round(reception.contact.time, 3),
            stance=reception.stance,
            speedReductionPercent=round(100 * reception.speed_reduction),
            ballSeparationTorsoLengths=round(reception.separation, 2) if reception.separation is not None else None,
            feedback=feedback,
            frameReview=build_frame_review(video_path, timeline, reception.contact.index,
                                          reception.follow_up.time, "verified"),
        )
    except InvalidVideoError as exc:
        raise HTTPException(400, "Uploaded file could not be read as a valid video.") from exc
    except VideoMetadataExtractionError as exc:
        logger.exception("First-touch video metadata extraction failed")
        raise HTTPException(500, "Video metadata extraction failed.") from exc
    except ShotVisionError as exc:
        logger.exception("First-touch inference failed")
        raise HTTPException(503, "First-touch analysis is temporarily unavailable.") from exc
    except FirstTouchError as exc:
        raise HTTPException(422, str(exc)) from exc


def _analyze_pass_video(
    video_path: str, _uploaded_file: UploadedFileMetadata, *, target: PassingTarget | None = None,
) -> PassingResult | EstimatedKickResponse:
    try:
        timeline = _validated_timeline(video_path, "passing")
        if target is not None and target.timeSeconds > timeline.metadata.durationSeconds:
            raise HTTPException(status_code=400, detail="The marked target frame is outside the uploaded video.")
        frames = observe_video(video_path, timeline)
        try:
            result = find_single_pass(frames, target=target_zone(timeline, target))
        except UnverifiedPassError as original_error:
            scans = [frames]
            scout = []
            try:
                result = recover_pass(
                    video_path, timeline, frames, original_error, target=target, scans=scans, scout_observations=scout,
                )
            except ShotVisionError:
                logger.warning("Regional pass inference failed", exc_info=True)
                raise original_error
            except UnverifiedPassError as recovery_error:
                if recovery_error.evidence > PassEvidence.NO_RELEASE:
                    raise
                estimate = _estimated_kick(video_path, timeline, scans)
                if estimate is None:
                    slow_release = estimate_slow_pass_release(frames)
                    if slow_release is not None:
                        estimate = _review_estimated_contact(video_path, timeline, slow_release)
                if estimate is None:
                    result = recover_occluded_pass(video_path, timeline, frames, scout, target)
                    if result is None:
                        raise
                else:
                    result = review_pass_contact(video_path, timeline, frames, estimate, target)
                    if result is None:
                        return estimate
        if not result.contactVerified and result.actionAssessment != "shot_like":
            reviewed = review_pass_contact(video_path, timeline, frames, result, target)
            if reviewed is not None:
                # The close view may omit an already observed receiver or target.
                if reviewed.outcome == "release_verified" and result.outcome != "release_verified":
                    recovered_evidence = reviewed.model_dump(exclude={
                        "outcome", "trackedBallSamples", "targetArrival", "passingMechanics",
                    })
                    reviewed = result.model_copy(update={
                        **recovered_evidence, "passingMechanics": reviewed.passingMechanics,
                        "departureTrace": reviewed.departureTrace,
                        "passerReference": reviewed.passerReference,
                        "torsoPoseVerified": reviewed.torsoPoseVerified,
                        "supportFootGapVerified": reviewed.supportFootGapVerified,
                    })
                result = reviewed
        result = review_final_pass_contact(video_path, timeline, frames, result, target)
        try:
            follow_up = review_rising_pass(video_path, timeline, result)
        except ShotVisionError:
            logger.warning("Pass ball follow-up failed", exc_info=True)
        else:
            if follow_up is not None:
                result = result.model_copy(update={"ballFollowUp": follow_up})
        report = build_passing_feedback(result, target_marked=target is not None,
                                        second_player_visible=second_player_visible(frames, result.contactTimeSeconds))
        report.frameReview = build_frame_review(video_path, timeline, result.contactFrameIndex,
                                                result.departureTimeSeconds,
                                                "verified" if result.contactVerified else "frame_estimate")
        return report
    except InvalidVideoError as exc:
        raise HTTPException(status_code=400, detail="Uploaded file could not be read as a valid video.") from exc
    except VideoMetadataExtractionError as exc:
        logger.exception("Video metadata extraction failed")
        raise HTTPException(status_code=500, detail="Video metadata extraction failed.") from exc
    except ShotVisionError as exc:
        logger.exception("Local passing analysis failed")
        raise HTTPException(status_code=503, detail="Passing analysis is temporarily unavailable. Check the local analysis model setup.") from exc
    except UnverifiedPassError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


def _analyze_video(
    video_path: str, uploaded_file: UploadedFileMetadata, *, timeline: VideoTimeline | None = None
) -> ShootingAnalysisResponse | ShootingContactResponse | EstimatedKickResponse:
    try:
        timeline = _validated_timeline(video_path, "shooting", timeline)
        metadata = timeline.metadata

        sampled_frames = timeline.sample_frames()
        metadata = metadata.model_copy(update={"sampledFrameCount": len(sampled_frames)})
        quality = evaluate_video_quality(metadata)
        frames = observe_video(video_path, timeline)
        try:
            contact = find_single_contact(frames)
            measurements = measure_shot(frames, contact)
        except UnscorableShotError as original_error:
            if not original_error.recoverable:
                raise
            scans = [frames]
            failure = original_error
            try:
                recovered = recover_shot(video_path, timeline, frames, scans=scans)
            except UnscorableShotError as recovery_error:
                if original_error.contact is not None:
                    return _contact_only(video_path, timeline, frames, original_error.contact, str(original_error))
                if not recovery_error.recoverable:
                    raise
                failure = recovery_error
                recovered = None
            verified_contact = original_error.contact
            if verified_contact is not None and (
                recovered is None or abs(recovered[1].time - verified_contact.time) > 0.15
            ):
                return _contact_only(video_path, timeline, frames, verified_contact, str(original_error))
            if recovered is None:
                estimate = _estimated_kick(video_path, timeline, scans)
                if estimate is not None:
                    return estimate
                raise failure
            frames, contact, measurements = recovered
        else:
            if contact.evidence == "short-flight" and len(contact.outgoing_ball) == 1:
                refined = recover_short_release(video_path, timeline, frames, initial=contact)
                if refined is not None:
                    frames, contact, measurements = refined
    except InvalidVideoError as exc:
        raise HTTPException(status_code=400, detail="Uploaded file could not be read as a valid video.") from exc
    except VideoMetadataExtractionError as exc:
        logger.exception("Video metadata extraction failed")
        raise HTTPException(status_code=500, detail="Video metadata extraction failed.") from exc
    except ShotVisionError as exc:
        logger.exception("Local shooting analysis failed")
        raise HTTPException(
            status_code=503,
            detail="Shooting analysis is temporarily unavailable. Check the local analysis model setup.",
        ) from exc
    except UnscorableShotError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if measurements is None:
        return _contact_only(video_path, timeline, frames, contact,
                             "CoachAI found a possible strike but needs a clearer view of the player to score technique.")
    ball_flight = observe_ball_flight(frames, contact)
    if (ball_flight is None and contact.evidence == "tracked" and contact.foot_verified
            and not has_short_release_foot_evidence(contact)):
        contact = replace(contact, foot_verified=False)
    fast_release = ball_flight is None and has_fast_short_release(contact, measurements, frames=frames)
    if not contact.foot_verified:
        action = "uncertain"
        detail = ("I found a possible strike, but couldn't verify which foot contacted the ball. "
                  "Keep the striking foot and the ball visible at contact.")
    elif not has_continuous_contact_pose(frames, contact):
        action = "uncertain"
        detail = ("I verified contact, but couldn't follow the same player's pose through the kick. "
                  "Keep the player in frame just before and after the strike.")
    else:
        action = "shot_like" if fast_release else assess_kick(ball_flight, measurements)
        if action == "uncertain" and has_airborne_shot_evidence(frames, contact, ball_flight, measurements):
            action = "shot_like"
        if action == "ground_pass_like":
            detail = "The ball movement looks like a short ground pass. Try Pass Lab or upload a clear shot."
        elif action == "uncertain":
            if ball_flight is None:
                detail = ("I verified contact, but couldn't track the outgoing ball far enough to identify a shot. "
                          "Keep the ball visible as it leaves the foot.")
            else:
                detail = ("I verified contact and tracked the ball. The ball's movement and the visible kicking motion "
                          "didn't give me enough evidence to identify a shot. Keep the player and ball visible through the strike.")
    if action != "shot_like":
        observation = _contact_only(video_path, timeline, frames, contact, detail)
        observation.actionAssessment = action
        return observation
    report = build_shooting_report(
        uploaded_file, metadata, quality, sampled_frames, summarize_pose(frames), measurements,
        evidence=contact.evidence, ball_flight=ball_flight,
    )
    report.actionAssessment = action
    report.frameReview = _shot_frame_review(video_path, timeline, contact)
    distance = measurements.plantFootDistanceTorsoLengths
    if measurements.stanceVerified and distance is not None and contact.evidence == "tracked" and (
        ball_flight is not None or fast_release
    ):
        with Path(video_path).open("rb") as video:
            fingerprint = file_digest(video, "sha256").hexdigest()
        report.supportFootPractice = SupportFootPracticeMeasurement(
            distanceTorsoLengths=distance,
            kickingFoot=contact.foot,
            videoFingerprint=fingerprint,
        )
    return report


def _estimated_kick(path: str, timeline: VideoTimeline, scans: list[list[FrameObservation]]) -> EstimatedKickResponse | None:
    estimate = review_kick_estimate(path, timeline, scans)
    return _review_estimated_contact(path, timeline, estimate) if estimate is not None else None


def _review_estimated_contact(path: str, timeline: VideoTimeline, estimate: EstimatedKickResponse) -> EstimatedKickResponse:
    estimate.frameReview = build_frame_review(path, timeline, estimate.contactFrameIndex,
                                             estimate.firstDepartureSeconds, "frame_estimate")
    return estimate


def _shot_frame_review(path: str, timeline: VideoTimeline, contact: ShotContact):
    departure = next((time for time, ball in contact.outgoing_ball
                      if time > contact.frame.time and not ball.motion_only and not ball.blurred), None)
    return build_frame_review(path, timeline, contact.frame.index, departure,
                              "verified" if contact.foot_verified else "frame_estimate")


def _contact_only(
    path: str, timeline: VideoTimeline, frames: list[FrameObservation], contact: ShotContact, detail: str,
) -> ShootingContactResponse:
    return ShootingContactResponse(contactTimeSeconds=round(contact.time, 3),
                                   kickingFoot=contact.foot if contact.foot_verified else None, detail=detail,
                                   ballFlight=observe_ball_flight(frames, contact),
                                   frameReview=_shot_frame_review(path, timeline, contact))


async def _write_upload_to_temp_file(file: UploadFile) -> tuple[str, int]:
    file_size_bytes = 0
    temp_video_path: str | None = None
    suffix = Path(file.filename or "").suffix or ".video"
    try:
        with NamedTemporaryFile(delete=False, suffix=suffix) as temp_file:
            temp_video_path = temp_file.name
            while chunk := await file.read(READ_CHUNK_SIZE_BYTES):
                file_size_bytes += len(chunk)
                if file_size_bytes > MAX_VIDEO_SIZE_BYTES:
                    raise HTTPException(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        detail="Video file is too large. Maximum size is 100 MB.",
                    )
                temp_file.write(chunk)
        return temp_video_path, file_size_bytes
    except BaseException:
        if temp_video_path:
            Path(temp_video_path).unlink(missing_ok=True)
        raise
