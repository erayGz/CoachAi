from math import dist, radians, sin
from statistics import median
from typing import Literal

from .contact_tracking import FEET, dot, foot_ball_distance, offset, project, scale, similar_ball_size, visible_ball
from .models import ShotBallFlight, ShotMeasurements
from .shot_detection import MAX_TRACK_GAP, ShotContact
from .shot_tracking import observed_ball_path
from .shot_vision import Ball, FrameObservation, Point


KickType = Literal["ground_pass_like", "shot_like", "uncertain"]
MAX_GROUND_PASS_VERTICAL_TRAVEL = 0.8

# Logistic regression fitted by scripts/train_shot_action.py on samples/shot-action-training.json.
AIRBORNE_SHOT_COEFFICIENTS = (-3.311821, 2.081780, 2.557238)
AIRBORNE_SHOT_THRESHOLD = 0.05


def projected_ball_rise(flight: ShotBallFlight) -> float:
    return flight.projectedTravelBallDiameters * sin(radians(flight.imageDirectionDegrees))


def assess_kick(flight: ShotBallFlight | None, measurements: ShotMeasurements | None) -> KickType:
    """Use projected motion as conservative evidence, not as ground speed or a measured trajectory in 3D."""
    if flight is None:
        return "uncertain"

    travel = flight.projectedTravelBallDiameters
    projected_speed = travel / flight.observedSeconds
    projected_rise = projected_ball_rise(flight)
    swing = measurements.preContactSwingTorsoLengths if measurements else None
    if projected_speed >= 25 and projected_rise >= 1.25 and swing is not None and swing >= 0.9:
        return "shot_like"
    if projected_speed <= 24 and abs(projected_rise) <= MAX_GROUND_PASS_VERTICAL_TRAVEL:
        return "ground_pass_like"
    return "uncertain"


def has_airborne_shot_evidence(
    frames: list[FrameObservation],
    contact: ShotContact,
    flight: ShotBallFlight | None,
    measurements: ShotMeasurements,
) -> bool:
    """Recognize a rising strike from pose and image evidence when projected speed is inconclusive."""
    swing = measurements.preContactSwingTorsoLengths
    finish = measurements.followThroughTorsoLengths
    if (flight is None or flight.sampleCount < 5 or contact.evidence != "tracked" or not contact.foot_verified
            or contact.ball.radius <= 0 or swing is None or finish is None or finish < 0.55):
        return False
    intercept, rise_weight, swing_weight = AIRBORNE_SHOT_COEFFICIENTS
    upward_direction = sin(radians(flight.imageDirectionDegrees))
    margin = intercept + rise_weight * upward_direction + swing_weight * min(2.0, swing)
    if upward_direction <= 0 or margin < AIRBORNE_SHOT_THRESHOLD:
        return False

    path = observed_ball_path(frames, contact)
    if len(path) < 5 or path[0][0] > contact.time + MAX_TRACK_GAP:
        return False
    balls = [ball for _, ball in path]
    points_up = sum(after.center[1] < before.center[1] for before, after in zip(balls, balls[1:]))
    rise = contact.ball.center[1] - balls[-1].center[1]
    # Require a connected track whose ball rises and appears smaller as it leaves the player.
    return (rise >= 3 * contact.ball.radius and points_up >= 0.8 * (len(path) - 1)
            and median(ball.radius for ball in balls[-3:]) <= 0.8 * median(ball.radius for ball in balls[:3]))


def has_fast_short_release(
    contact: ShotContact, measurements: ShotMeasurements, *, frames: list[FrameObservation] | None = None,
) -> bool:
    """Use a short, tracked release plus a visible follow-through when no longer trajectory can be measured."""
    if (contact.evidence != "tracked" or not contact.foot_verified or contact.ball.radius <= 0
            or measurements.followThroughTorsoLengths is None or measurements.followThroughTorsoLengths < 1):
        return False
    observed = [(time, ball) for time, ball in contact.outgoing_ball
                if 0 < time - contact.time <= MAX_TRACK_GAP and not ball.motion_only]
    release_time = contact.time
    if len(observed) == 1 and frames:
        same_frame = [ball for time, ball in contact.outgoing_ball if time == contact.time and visible_ball(ball)]
        if len(same_frame) == 1:
            preceding_release = _release_before_contact_frame(contact, frames, same_frame[0], observed[0])
            if preceding_release is not None:
                release_time = preceding_release
                observed.insert(0, (contact.time, same_frame[0]))
    if len(observed) < 2 or observed[-1][1].blurred:
        return False

    first_time, first = observed[0]
    last_time, last = observed[-1]
    if last_time <= first_time:
        return False
    projected_speed = dist(contact.ball.center, last.center) / (2 * contact.ball.radius * (last_time - release_time))
    if projected_speed < 45:
        return False

    first_step = offset(first.center, contact.ball.center)
    # Keep the shot tied to the ball at the foot when two outgoing samples are all we have.
    for time, ball in observed[1:]:
        expected = project(contact.ball.center, first_step, (time - release_time) / (first_time - release_time))
        if dist(ball.center, expected) > short_release_tolerance(contact.ball, ball.center):
            return False
    return True


def _release_before_contact_frame(
    contact: ShotContact, frames: list[FrameObservation], first: Ball, later: tuple[float, Ball],
) -> float | None:
    origin = contact.ball
    later_time, last = later
    origin_offset = offset(first.center, origin.center)
    if (not visible_ball(last) or not similar_ball_size(origin, first) or not similar_ball_size(origin, last)
            or dist(first.center, origin.center) < 1.25 * origin.radius):
        return None

    velocity = scale(offset(last.center, first.center), 1 / (later_time - contact.time))
    speed_squared = dot(velocity, velocity)
    if speed_squared <= 0:
        return None
    delay = dot(origin_offset, velocity) / speed_squared
    if delay <= 0 or dist(origin.center, project(first.center, velocity, -delay)) > max(0.008, 0.85 * origin.radius):
        return None
    release_time = contact.time - delay
    # The earlier image must still show the same ball near the foot before the estimated release.
    for frame in reversed(frames):
        if frame.time >= contact.time:
            continue
        if frame.time < contact.time - MAX_TRACK_GAP:
            break
        origins = [ball for ball in frame.balls if visible_ball(ball) and similar_ball_size(origin, ball)
                   and dist(ball.center, origin.center) <= origin.radius]
        if origins:
            return release_time if len(origins) == 1 and frame.time <= release_time < contact.time else None
    return None


def short_release_tolerance(ball: Ball, position: Point) -> float:
    return max(1.75 * ball.radius, 0.28 * dist(ball.center, position))


def has_short_release_foot_evidence(contact: ShotContact) -> bool:
    """Require a visible leg and a distinct active foot for the short-release scoring path."""
    knee = 25 if contact.foot == "left" else 26
    ankle, _, _ = FEET[contact.foot]
    if contact.frame.joint(knee) is None or contact.frame.joint(ankle) is None:
        return False
    other = "right" if contact.foot == "left" else "left"
    gap = foot_ball_distance(contact.frame, contact.ball, contact.foot)
    other_gap = foot_ball_distance(contact.frame, contact.ball, other)
    return gap + 0.25 * contact.ball.radius < other_gap
