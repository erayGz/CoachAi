from math import dist, log1p

from .contact_tracking import FEET, dot, foot_ball_distance, joint_center, offset, scale, similar_ball_size, visible_ball
from .shot_detection import Flight, ShotContact, _near_spare
from .shot_vision import Ball, FrameObservation, Point


# Pairwise ranker fitted by scripts/train_pass_ground_contact.py.
CONTACT_WEIGHTS = (0.534638, 0.259001, 0.749683)


def gentle_ground_flight(
    anchor: FrameObservation, ball: Ball, incoming: Point, spares: list[Ball], following: list[FrameObservation],
) -> Flight | None:
    """Track gradual acceleration on the same visible ball over several frames."""
    radius = ball.radius
    observed = []
    previous = ball
    last_time = anchor.time
    for frame in following:
        gap = frame.time - last_time
        if gap > 0.085 or frame.time - anchor.time > 0.22:
            break
        options = [sample for sample in frame.balls
                   if visible_ball(sample) and similar_ball_size(ball, sample)
                   and dist(previous.center, sample.center) <= 1.4 * radius
                   and not _near_spare(sample, spares, incoming, frame.time - anchor.time)]
        if len(options) > 1:
            return None
        if not options:
            continue
        sample = options[0]
        if not observed and (dist(previous.center, sample.center) < 0.42 * radius or gap > 0.07):
            return None
        observed.append((frame.time, sample))
        previous, last_time = sample, frame.time
        travel = offset(sample.center, ball.center)
        length = dist(travel, (0.0, 0.0))
        if len(observed) < 3 or length < 1.4 * radius:
            continue
        direction = scale(travel, 1 / length)
        speed = length / (last_time - anchor.time)
        if (abs(travel[1]) > 0.8 * radius or speed > 48 * radius
                or speed < max(0.07, 2 * abs(dot(direction, incoming)))):
            return None
        positions = [ball.center, *(sample.center for _, sample in observed)]
        if any(dot(offset(right, left), direction) < 0.15 * radius for left, right in zip(positions, positions[1:])):
            return None
        return Flight(anchor.time, observed[0][0], ball, direction, "tracked", tuple(observed))
    return None


def contact_features(
    gap: float, radius: float, before_step: float, after_step: float,
) -> tuple[float, float, float]:
    return (-log1p(min(4.0, gap / radius)), _signed_log(before_step), _signed_log(after_step))


def _signed_log(step: float) -> float:
    return (-1 if step < 0 else 1) * log1p(min(4.0, abs(step)))


def match_gentle_contact(
    poses: list[FrameObservation], flight: Flight,
) -> tuple[float, ShotContact] | None:
    """Accept an observed foot on the ball only while the same foot is driving through it."""
    balls = {flight.start: flight.ball, **dict(flight.outgoing)}
    candidates = []
    for before, frame, after in zip(poses, poses[1:], poses[2:]):
        if not flight.start <= frame.time <= flight.end:
            continue
        ball = balls.get(frame.time)
        before_gap, after_gap = frame.time - before.time, after.time - frame.time
        if ball is None or min(before_gap, after_gap) <= 0 or max(before_gap, after_gap) > 0.07:
            continue
        hips = [joint_center(sample, 23, 24) for sample in (before, frame, after)]
        if any(hip is None for hip in hips):
            continue
        for foot, (ankle, _, toe) in FEET.items():
            gap = foot_ball_distance(frame, ball, foot)
            if gap > 1.15 * ball.radius:
                continue
            motion = []
            for joint in (ankle, toe):
                points = [sample.joint(joint) for sample in (before, frame, after)]
                if any(point is None for point in points):
                    continue
                start, middle, end = [offset(point, hip) for point, hip in zip(points, hips)]
                into = dot(offset(middle, start), flight.direction) * 0.04 / before_gap / ball.radius
                through = dot(offset(end, middle), flight.direction) * 0.04 / after_gap / ball.radius
                motion.append((into, through))
            if not motion:
                continue
            into, through = (sum(axis) / len(motion) for axis in zip(*motion))
            if min(into, through) < 0.23:
                continue
            features = contact_features(gap, ball.radius, into, through)
            score = sum(weight * value for weight, value in zip(CONTACT_WEIGHTS, features))
            candidates.append((-score, ShotContact(frame.time, foot, frame, ball, flight.direction)))
    candidates.sort(key=lambda candidate: candidate[0])
    if not candidates or any(alt[0] - candidates[0][0] < 0.16 and alt[1].foot != candidates[0][1].foot
                             for alt in candidates[1:]):
        return None
    return candidates[0]
