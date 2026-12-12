from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from math import dist
from typing import Literal

from .shot_vision import Ball, FrameObservation, InferenceRegion, Point


Foot = Literal["left", "right"]
FEET: dict[Foot, tuple[int, int, int]] = {"left": (27, 29, 31), "right": (28, 30, 32)}
MAX_TRACK_GAP = 0.14
STANCE_TORSO_JOINTS = (11, 12, 23, 24)
STANCE_WINDOW = 0.10


def offset(point: Point, origin: Point) -> Point:
    return (point[0] - origin[0], point[1] - origin[1])


def scale(point: Point, factor: float) -> Point:
    return (point[0] * factor, point[1] * factor)


def project(origin: Point, vector: Point, factor: float) -> Point:
    return (origin[0] + vector[0] * factor, origin[1] + vector[1] * factor)


def dot(first: Point, second: Point) -> float:
    return first[0] * second[0] + first[1] * second[1]


def joint_center(frame: FrameObservation, left: int, right: int) -> Point | None:
    first, second = frame.joint(left), frame.joint(right)
    if first is None or second is None:
        return first if second is None else second
    return ((first[0] + second[0]) / 2, (first[1] + second[1]) / 2)


def visible_ball(ball: Ball) -> bool:
    return ball.radius > 0 and not ball.blurred and not ball.motion_only


def similar_ball_size(reference: Ball, other: Ball) -> bool:
    return reference.radius > 0 and 0.5 * reference.radius <= other.radius <= 2 * reference.radius


def approach_velocity(preceding: list[FrameObservation], time: float, ball: Ball) -> Point | None:
    samples = [(time, ball)]
    for frame in reversed(preceding):
        last_time, last_ball = samples[-1]
        if last_time - frame.time > MAX_TRACK_GAP:
            break
        nearest = min(
            (candidate for candidate in frame.balls if not candidate.blurred and similar_ball_size(ball, candidate)),
            key=lambda candidate: dist(candidate.center, last_ball.center),
            default=None,
        )
        if nearest is not None and dist(nearest.center, last_ball.center) <= max(1.4 * ball.radius, 0.025):
            samples.append((frame.time, nearest))

    start, first = samples[-1]
    if len(samples) < 3 or time - start < 0.07:
        return None
    velocity = scale(offset(ball.center, first.center), 1 / (time - start))
    if any(dist(item.center, project(ball.center, velocity, t - time)) > max(ball.radius, 0.008)
           for t, item in samples):
        return None
    return velocity


def ball_fits_pose(ball: Ball, torso: float) -> bool:
    # A true contact places the ball and the player's foot at approximately the same depth.
    return 0 < ball.radius <= 0.60 * torso


def foot_ball_distance(frame: FrameObservation, ball: Ball, foot: Foot) -> float:
    ankle, _, toe = FEET[foot]
    return min((dist(point, ball.center) for index in (ankle, toe)
                if (point := frame.joint(index)) is not None), default=float("inf"))


def visible_foot_contact(frame: FrameObservation, ball: Ball, foot: Foot, torso: float) -> bool:
    matches = [item for item in frame.balls if visible_ball(item) and ball_fits_pose(item, torso)
               and similar_ball_size(ball, item) and dist(ball.center, item.center) <= max(ball.radius, 0.008)]
    return len(matches) == 1 and foot_ball_distance(frame, matches[0], foot) <= matches[0].radius + 0.06 * torso


@dataclass(frozen=True)
class Player:
    pose: FrameObservation
    hip: Point
    torso: float

    def near_feet(self, ball: Ball) -> bool:
        return self.foot_distance(ball) <= ball.radius + 0.16 * self.torso

    def foot_distance(self, ball: Ball) -> float:
        return min(foot_ball_distance(self.pose, ball, foot) for foot in FEET)


def players_in(frame: FrameObservation) -> list[Player]:
    return [player for joints in frame.alternate_poses or (frame.joints,)
            if (player := _player(replace(frame, joints=joints))) is not None]


def _player(pose: FrameObservation) -> Player | None:
    hip, shoulder = joint_center(pose, 23, 24), joint_center(pose, 11, 12)
    if hip is not None and shoulder is not None and (torso := dist(hip, shoulder)) >= 0.027:
        return Player(pose, hip, torso)
    return None


def same_player(players: list[Player], reference: Player, other: Player | None = None) -> Player | None:
    matches = [player for player in players if dist(player.hip, reference.hip) <= max(0.055, 0.60 * reference.torso)
               and (other is None or dist(player.hip, reference.hip) + 0.025 < dist(player.hip, other.hip))
               and 0.65 <= player.torso / reference.torso <= 1.55]
    return matches[0] if len(matches) == 1 else None


def contact_stance_verified(
    frames: list[FrameObservation], contact: FrameObservation, stance_joints: tuple[int, ...],
) -> bool:
    """Check that the scored landmarks agree with the same player just before and after contact."""
    player = _player(contact)
    if player is None:
        return False
    before = after = None
    for frame in frames:
        delta = frame.time - contact.time
        if delta < -STANCE_WINDOW:
            continue
        if delta > STANCE_WINDOW:
            break
        if delta < 0:
            before = frame
        elif delta > 0:
            after = frame
            break
    if before is None or after is None:
        return False
    earlier = same_player(players_in(before), player)
    later = same_player(players_in(after), player)
    if earlier is None or later is None:
        return False
    return _stance_fits_between(earlier.pose, contact, later.pose, (*STANCE_TORSO_JOINTS, *stance_joints), player.torso)


def contact_stance_verified_with_support_gap(
    frames: list[FrameObservation], contact: FrameObservation, support_joints: tuple[int, ...],
) -> bool:
    """Verify a fully observed contact pose when one support landmark drops out beside it."""
    player = _player(contact)
    if player is None:
        return False
    track = {frame.index: match.pose for frame in frames
             if 0 < abs(frame.time - contact.time) <= STANCE_WINDOW
             and (match := same_player(players_in(frame), player)) is not None}
    before, after = track.get(contact.index - 1), track.get(contact.index + 1)
    if before is None or after is None:
        return False

    joints = (*STANCE_TORSO_JOINTS, *support_joints)
    missing = [(frame, joint) for frame in (before, after) for joint in joints if frame.joint(joint) is None]
    if len(missing) != 1 or missing[0][1] not in support_joints:
        return False
    gap_frame, gap_joint = missing[0]
    earlier = track.get(contact.index - 2) if gap_frame.index < contact.index else before
    later = track.get(contact.index + 2) if gap_frame.index > contact.index else after
    if earlier is None or later is None or not earlier.time < min(contact.time, gap_frame.time):
        return False
    if max(contact.time, gap_frame.time) >= later.time:
        return False
    # Keep the landmarks that did register on the incomplete frame as a cross-check.
    observed_joints = tuple(joint for joint in joints if joint != gap_joint)
    return (_stance_fits_between(earlier, contact, later, joints, player.torso)
            and _stance_fits_between(earlier, gap_frame, later, observed_joints, player.torso))


def _stance_fits_between(
    earlier: FrameObservation, pose: FrameObservation, later: FrameObservation, joints: tuple[int, ...], torso: float,
) -> bool:
    weight = (pose.time - earlier.time) / (later.time - earlier.time)
    for index in joints:
        start, observed, end = earlier.joint(index), pose.joint(index), later.joint(index)
        if start is None or observed is None or end is None:
            return False
        expected = project(start, offset(end, start), weight)
        # A local pose glitch can move a joint even when the player and ball tracks remain valid.
        if dist(observed, expected) > 0.18 * torso or dist(start, end) > 0.70 * torso:
            return False
    return True


def merge_ball_observations(
    primary: list[FrameObservation], secondary: list[FrameObservation],
) -> list[FrameObservation]:
    """Merge detections in the same coordinate system while keeping the primary player's pose."""
    secondary_balls = {frame.index: frame.balls for frame in secondary}
    merged = []
    for frame in primary:
        balls = []
        candidates = sorted((*frame.balls, *secondary_balls.get(frame.index, ())),
                            key=lambda ball: (ball.blurred or ball.motion_only, -ball.confidence))
        for ball in candidates:
            if all(dist(ball.center, existing.center) > max(ball.radius, existing.radius) for existing in balls):
                balls.append(ball)
        merged.append(replace(frame, balls=tuple(balls)))
    return merged


def contact_context_regions(base: InferenceRegion) -> tuple[InferenceRegion, ...]:
    x, y = base.center
    # The wider view includes more of the ball path. The higher view keeps more of the receiver's pose.
    return (
        replace(base, center=(x, y - 0.02), width_fraction=0.54, keep_crop_coordinates=False, native_frame_rate=True),
        replace(base, center=(x, y - 0.06), width_fraction=0.30, keep_crop_coordinates=False, native_frame_rate=True),
    )


def ball_search_regions(frames: list[FrameObservation]) -> tuple[InferenceRegion, ...]:
    # Rank regions with several nearby observations of a similarly sized ball.
    # Give more weight to motion so a ball sitting off to the side is less likely to drive the retry.
    times = [frame.time for frame in frames]
    best = None
    for frame in frames:
        window = frames[bisect_left(times, frame.time - 0.72):bisect_right(times, frame.time + 0.72)]
        for ball in frame.balls:
            if ball.blurred:
                continue
            support = []
            for sample in window:
                nearby = [
                    candidate for candidate in sample.balls
                    if not candidate.blurred and 0.50 <= candidate.radius / ball.radius <= 2.1
                    and dist(candidate.center, ball.center) <= 0.115
                ]
                if nearby:
                    support.append(max(nearby, key=lambda candidate: candidate.confidence))
            if len(support) < 3:
                continue
            travel = max(dist(candidate.center, ball.center) for candidate in support)
            score = sum(candidate.confidence for candidate in support) * min(1.0, travel / 0.045)
            if score > 0 and (best is None or score > best[0]):
                best = (score, frame.time, ball.center)

    if best is None:
        return ()
    _, when, (x, y) = best
    start, end = max(0, when - 1.10), when + 1.65
    # Keep the wider context, then give the player nearest the ball more of the frame.
    return (
        InferenceRegion((x, y - 0.03), start, end, width_fraction=0.36, ball_threshold=0.15,
                        keep_crop_coordinates=True),
        InferenceRegion((x, y - 0.035), start, end, width_fraction=0.16, ball_threshold=0.12,
                        keep_crop_coordinates=True),
    )
