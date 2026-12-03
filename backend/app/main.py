import asyncio
from collections.abc import Callable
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
from .models import (
    HealthResponse,
    PassingResult,
    PassingTarget,
    RootResponse,
    ShootingAnalysisResponse,
    ShootingContactResponse,
    SupportFootPracticeMeasurement,
    UploadedFileMetadata,
)
from .kick_assessment import assess_kick, has_fast_short_release
from .pass_detection import UnverifiedPassError, find_single_pass, second_player_visible
from .pass_feedback import build_passing_feedback
from .pass_recovery import recover_pass, target_zone
from .shooting_report import build_shooting_report
from .shot_detection import ShotContact, UnscorableShotError, find_single_contact, has_continuous_contact_pose, measure_shot
from .shot_recovery import recover_shot
from .shot_tracking import observe_ball_flight
from .shot_vision import FrameObservation, ShotVisionError, observe_video, summarize_pose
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
    description="Local football shooting analysis using player pose and ball tracking.",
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


@app.post("/analyze/shooting", response_model=ShootingAnalysisResponse | ShootingContactResponse)
async def analyze_shooting(file: UploadFile = File(...)) -> ShootingAnalysisResponse | ShootingContactResponse:
    return await _analyze_upload(file, _analyze_video, default_filename="shooting-video")


@app.post("/analyze/passing", response_model=PassingResult)
async def analyze_passing(file: UploadFile = File(...), target: Annotated[str | None, Form()] = None) -> PassingResult:
    try:
        marked_target = PassingTarget.model_validate_json(target) if target is not None else None
    except ValidationError as exc:
        await file.close()
        raise HTTPException(status_code=400, detail="Choose a valid target in the video preview.") from exc
    return await _analyze_upload(file, partial(_analyze_pass_video, target=marked_target), default_filename="passing-video")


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


def _analyze_pass_video(
    video_path: str, _uploaded_file: UploadedFileMetadata, *, target: PassingTarget | None = None,
) -> PassingResult:
    try:
        timeline = _validated_timeline(video_path, "passing")
        if target is not None and target.timeSeconds > timeline.metadata.durationSeconds:
            raise HTTPException(status_code=400, detail="The marked target frame is outside the uploaded video.")
        frames = observe_video(video_path, timeline)
        try:
            result = find_single_pass(frames, target=target_zone(timeline, target))
        except UnverifiedPassError as original_error:
            try:
                result = recover_pass(video_path, timeline, frames, original_error, target=target)
            except ShotVisionError:
                logger.warning("Regional pass inference failed", exc_info=True)
                raise original_error
        return build_passing_feedback(result, target_marked=target is not None,
                                      second_player_visible=second_player_visible(frames, result.contactTimeSeconds))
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
) -> ShootingAnalysisResponse | ShootingContactResponse:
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
            try:
                recovered = recover_shot(video_path, timeline, frames)
            except UnscorableShotError:
                if original_error.contact is not None:
                    return _contact_only(frames, original_error.contact, str(original_error))
                raise
            verified_contact = original_error.contact
            if verified_contact is not None and (
                recovered is None or abs(recovered[1].time - verified_contact.time) > 0.15
            ):
                return _contact_only(frames, verified_contact, str(original_error))
            if recovered is None:
                raise
            frames, contact, measurements = recovered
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
        return _contact_only(frames, contact, "CoachAI verified the strike but needs a clearer view of the player to score technique.")
    ball_flight = observe_ball_flight(frames, contact)
    fast_release = ball_flight is None and has_fast_short_release(contact, measurements)
    continuous_pose = has_continuous_contact_pose(frames, contact)
    if not contact.foot_verified or not continuous_pose:
        action = "uncertain"
    else:
        action = "shot_like" if fast_release else assess_kick(ball_flight, measurements)
    if action != "shot_like":
        detail = (
            "The ball movement looks like a short ground pass. Try Pass Lab or upload a clear shot."
            if action == "ground_pass_like" else
            "CoachAI found a kick but needs clearer evidence of a shot. Keep both feet and the ball visible as it leaves."
        )
        return ShootingContactResponse(contactTimeSeconds=round(contact.time, 3),
                                        kickingFoot=contact.foot if contact.foot_verified else None,
                                        ballFlight=ball_flight, detail=detail, actionAssessment=action)
    report = build_shooting_report(
        uploaded_file, metadata, quality, sampled_frames, summarize_pose(frames), measurements,
        evidence=contact.evidence, ball_flight=ball_flight,
    )
    report.actionAssessment = action
    distance = measurements.plantFootDistanceTorsoLengths
    if distance is not None and contact.evidence == "tracked" and (ball_flight is not None or fast_release):
        with Path(video_path).open("rb") as video:
            fingerprint = file_digest(video, "sha256").hexdigest()
        report.supportFootPractice = SupportFootPracticeMeasurement(
            distanceTorsoLengths=distance,
            kickingFoot=contact.foot,
            videoFingerprint=fingerprint,
        )
    return report


def _contact_only(frames: list[FrameObservation], contact: ShotContact, detail: str) -> ShootingContactResponse:
    return ShootingContactResponse(contactTimeSeconds=round(contact.time, 3),
                                   kickingFoot=contact.foot if contact.foot_verified else None, detail=detail,
                                   ballFlight=observe_ball_flight(frames, contact))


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
