from bisect import bisect_right
from math import dist
from statistics import median

import cv2

from .config import BALL_MODEL_PATH
from .contact_tracking import offset, project, scale, visible_ball
from .kick_assessment import MAX_GROUND_PASS_VERTICAL_TRAVEL, assess_kick, projected_ball_rise
from .models import PassingBallFollowUp, PassingResult
from .shot_vision import Ball, InferenceRegion, ShotVisionError, _observe_frame, _restore_frame_coordinates
from .video_processing import VideoTimeline


MAX_FOLLOW_UP_GAP = 0.13


def review_rising_pass(path: str, timeline: VideoTimeline, result: PassingResult) -> PassingBallFollowUp | None:
    flight = result.ballFlight
    if (not result.contactVerified or flight is None or len(result.departureTrace) < 2
            or result.outcome == "completed_pass"
            or (result.actionAssessment or assess_kick(flight, result.passingMechanics)) != "uncertain"
            or projected_ball_rise(flight) <= MAX_GROUND_PASS_VERTICAL_TRAVEL):
        return None

    trace = [(when, Ball(center, radius)) for when, center, radius in result.departureTrace]
    track = _follow_release(path, timeline, trace, until=result.contactTimeSeconds + 0.95)
    return summarize_pass_follow_up(track)


def _follow_release(
    path: str, timeline: VideoTimeline, trace: list[tuple[float, Ball]], *, until: float,
) -> list[tuple[float, Ball]]:
    start = bisect_right(timeline.frame_times, trace[-1][0] + 1e-6)
    end = bisect_right(timeline.frame_times, until)
    if start >= end:
        return trace

    capture = cv2.VideoCapture(path)
    try:
        if not capture.isOpened():
            raise ShotVisionError("OpenCV could not reopen the video for pass follow-up.")
        import mediapipe as mp

        vision = mp.tasks.vision
        options = vision.ObjectDetectorOptions(
            base_options=mp.tasks.BaseOptions(model_asset_path=str(BALL_MODEL_PATH)),
            running_mode=vision.RunningMode.IMAGE,
            score_threshold=0.22,
            max_results=6,
            category_allowlist=["sports ball"],
        )
        next_time = trace[-1][0] + 1 / 30
        with vision.ObjectDetector.create_from_options(options) as detector:
            for index, when in enumerate(timeline.frame_times[:end]):
                if not capture.grab():
                    break
                if index < start or when + 1e-6 < next_time:
                    continue
                last_time, previous = trace[-1]
                if when - last_time > MAX_FOLLOW_UP_GAP:
                    break
                ok, frame = capture.retrieve()
                if not ok:
                    break
                next_time = when + 1 / 30
                before_time, before = trace[-2]
                velocity = scale(offset(previous.center, before.center), 1 / (last_time - before_time))
                expected = project(previous.center, velocity, when - last_time)
                region = InferenceRegion(expected, when, when, width_fraction=0.22)
                height, width = frame.shape[:2]
                left, top, right, bottom = region.bounds(width, height)
                rgb = cv2.cvtColor(frame[top:bottom, left:right], cv2.COLOR_BGR2RGB)
                detections = detector.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)).detections
                local = _observe_frame(index, when, rgb.shape[:2], (), detections)
                observed = _restore_frame_coordinates(local, left, top, max(rgb.shape[:2]), width, height)
                tolerance = max(2.4 * previous.radius, 0.65 * dist(expected, previous.center))
                matches = [ball for ball in observed.balls if visible_ball(ball)
                           and 0.55 <= ball.radius / previous.radius <= 1.65
                           and dist(ball.center, expected) <= tolerance]
                if len(matches) > 1:
                    break
                if matches:
                    trace.append((when, matches[0]))
        return trace
    except (ImportError, AttributeError, OSError, RuntimeError, ValueError, cv2.error) as exc:
        raise ShotVisionError("Local pass follow-up could not complete inference.") from exc
    finally:
        capture.release()


def summarize_pass_follow_up(trace: list[tuple[float, Ball]]) -> PassingBallFollowUp | None:
    if len(trace) < 6 or any(right[0] - left[0] > MAX_FOLLOW_UP_GAP for left, right in zip(trace, trace[1:])):
        return None
    radius = median(ball.radius for _, ball in trace)
    heights = [ball.center[1] for _, ball in trace]
    high = min(range(len(trace)), key=heights.__getitem__)
    low = max(range(high, len(trace)), key=heights.__getitem__)
    if (high < 2 or low - high < 3 or trace[low][0] - trace[high][0] < 0.10
            or heights[0] - heights[high] < radius or heights[low] - heights[high] < 1.25 * radius):
        return None
    descent = heights[high:low + 1]
    if sum(right >= left - 0.20 * radius for left, right in zip(descent, descent[1:])) < 0.8 * (low - high):
        return None
    next_heights = [ball.center[1] for when, ball in trace[low + 1:] if when - trace[low][0] <= 0.18]
    bounce = len(next_heights) >= 2 and max(next_heights[:2]) <= heights[low] - 0.8 * radius
    return PassingBallFollowUp(
        motion="possible_bounce" if bounce else "descent",
        sampleCount=len(trace), observedSeconds=round(trace[-1][0] - trace[0][0], 3),
    )
