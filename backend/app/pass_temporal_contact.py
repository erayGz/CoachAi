from collections.abc import Iterable
from dataclasses import dataclass
from math import dist

from .contact_tracking import (
    FEET, Foot, Player, ball_fits_pose, dot, foot_ball_distance, offset, players_in, project, same_player, scale,
    visible_ball,
)
from .shot_detection import ShotContact
from .shot_vision import Ball, FrameObservation, Point


@dataclass(frozen=True)
class PassReleaseContact:
    contact: ShotContact
    player: Player


ReleaseObservation = tuple[FrameObservation, Ball, Player, float]


def backtrack_pass_release(
    frames: list[FrameObservation], seeds: list[tuple[float, Ball]], passer: Player, foot: Foot,
) -> PassReleaseContact | None:
    """Find the last foot contact before the tracked ball moves away from the passer."""
    first_time, first = seeds[0]
    later_time, later = next(((time, ball) for time, ball in seeds[1:]
                             if dist(ball.center, first.center) > 0.28 * first.radius), seeds[-1])
    velocity = scale(offset(later.center, first.center), 1 / (later_time - first_time))
    anchor = min(frames, key=lambda frame: abs(frame.time - first_time))
    initial = _release_candidates(anchor, first, first.center, first.radius)
    if len(initial) != 1 or abs(anchor.time - first_time) > 0.025:
        return None

    before = [frame for frame in frames if anchor.time - 0.18 <= frame.time < anchor.time]
    after = [frame for frame in frames if anchor.time < frame.time <= anchor.time + 0.29]
    reverse = _extend_release_track(reversed(before), anchor, initial[0], velocity)
    forward = _extend_release_track(after, anchor, initial[0], velocity)
    path = [*reversed(reverse), (anchor, initial[0]), *forward]
    if ball_fits_pose(initial[0], passer.torso):
        return _release_for_player(frames, path, passer, foot)

    # A regional scan can pair a nearby ball with a much smaller player in the background.
    # Reassociate only when the old player cannot be at the depth of the tracked ball.
    eligible: list[Player] = []
    for frame, ball in path:
        if abs(frame.time - anchor.time) > 0.09:
            continue
        for role in players_in(frame):
            if (ball_fits_pose(ball, role.torso) and role.near_feet(ball)
                    and not any(same_player([role], known) is not None for known in eligible)):
                eligible.append(role)
    if len(eligible) != 1:
        return None
    return _release_for_player(frames, path, eligible[0], foot)


def backtrack_pass_exit(
    frames: list[FrameObservation], anchor: FrameObservation, ball: Ball, velocity: Point,
    window: tuple[float, float],
) -> list[tuple[FrameObservation, Ball]]:
    """Trace a unique set of observations backwards from an already linked exit ball."""
    earlier = (frame for frame in reversed(frames) if window[0] <= frame.time < anchor.time
               and anchor.time - frame.time <= 0.17)
    return _extend_release_track(earlier, anchor, ball, velocity, minimum_confidence=0.18)


def _release_for_player(
    frames: list[FrameObservation], path: list[tuple[FrameObservation, Ball]], passer: Player, foot: Foot,
) -> PassReleaseContact | None:
    observed = [(frame, ball, role, role.foot_distance(ball) - ball.radius)
                for frame, ball in path if (role := same_player(players_in(frame), passer)) is not None]
    for index, (frame, ball, _, gap) in enumerate(observed):
        ahead = observed[index:index + 3]
        if len(ahead) < 3 or gap <= 0.12 * passer.torso:
            continue
        end_frame, end_ball, _, end_gap = ahead[-1]
        if (min(item[3] for item in ahead) <= 0.10 * passer.torso
                or end_gap < gap + 0.14 * passer.torso
                or end_frame.time - frame.time > 0.18
                or dist(ball.center, end_ball.center) < 0.55 * ball.radius):
            continue
        return _contact_before_release(frames, observed[:index], ahead, foot)
    return None


def _release_candidates(
    frame: FrameObservation, reference: Ball, expected: Point, limit: float, minimum_confidence: float = 0.22,
) -> list[Ball]:
    return [ball for ball in frame.balls if visible_ball(ball) and ball.confidence >= minimum_confidence
            and 0.62 * reference.radius <= ball.radius <= 1.60 * reference.radius
            and dist(ball.center, expected) <= limit]


def _extend_release_track(
    frames: Iterable[FrameObservation], anchor: FrameObservation, ball: Ball, velocity: Point, *,
    minimum_confidence: float = 0.22,
) -> list[tuple[FrameObservation, Ball]]:
    observed = []
    last_frame = motion_frame = anchor
    previous = motion_ball = ball
    for frame in frames:
        elapsed = frame.time - last_frame.time
        if abs(elapsed) > 0.10:
            break
        expected = project(previous.center, velocity, elapsed)
        candidates = _release_candidates(
            frame, ball, expected, max(1.20 * ball.radius, 0.40 * dist(expected, previous.center)), minimum_confidence,
        )
        if len(candidates) > 1:
            break
        if not candidates:
            continue
        candidate = candidates[0]
        observed.append((frame, candidate))
        if dist(candidate.center, motion_ball.center) >= 0.25 * ball.radius:
            velocity = scale(offset(candidate.center, motion_ball.center), 1 / (frame.time - motion_frame.time))
            motion_frame, motion_ball = frame, candidate
        last_frame, previous = frame, candidate
    return observed


def _contact_before_release(
    frames: list[FrameObservation], earlier: list[ReleaseObservation], departing: list[ReleaseObservation], foot: Foot,
) -> PassReleaseContact | None:
    first, ball, passer, _ = departing[0]
    last, last_ball, _, _ = departing[-1]
    motion = offset(last_ball.center, ball.center)
    distance = dist(motion, (0.0, 0.0))
    direction = scale(motion, 1 / distance)
    outgoing = tuple((frame.time, item) for frame, item, _, _ in departing)
    opposite: Foot = "left" if foot == "right" else "right"
    for frame, candidate, role, gap in reversed(earlier):
        if first.time - frame.time > 0.06:
            break
        if gap > 0.12 * role.torso:
            continue
        active = foot_ball_distance(role.pose, candidate, foot)
        other = foot_ball_distance(role.pose, candidate, opposite)
        drive = any(0.025 <= frame.time - old_frame.time <= 0.16
                    and _foot_moves_into_ball(old_role, role, foot, candidate)
                    for old_frame, _, old_role, _ in earlier)
        if (drive and active <= candidate.radius + 0.08 * role.torso and active + 0.20 * candidate.radius < other
                and dot(offset(ball.center, candidate.center), direction) >= 0.25 * candidate.radius
                and not any(other_player.hip != role.hip and other_player.near_feet(candidate)
                            for other_player in players_in(frame))):
            contact = ShotContact(frame.time, foot, role.pose, candidate, direction, outgoing_ball=outgoing)
            return PassReleaseContact(contact, role)
        # A nearby but ambiguous touch blocks confirmation of a clearer, earlier touch.
        break

    velocity = scale(motion, 1 / (last.time - first.time))
    for frame in reversed(frames):
        if frame.time >= first.time:
            continue
        if first.time - frame.time > 0.085:
            break
        role = same_player(players_in(frame), passer)
        if role is None:
            continue
        inferred = Ball(project(ball.center, velocity, frame.time - first.time), ball.radius)
        if foot_ball_distance(role.pose, inferred, foot) <= 2 * inferred.radius:
            contact = ShotContact(frame.time, foot, role.pose, inferred, direction, foot_verified=False,
                                  outgoing_ball=outgoing)
            return PassReleaseContact(contact, role)
    return None


def verify_pass_contact(
    frames: list[FrameObservation], contact_index: int, foot: Foot, departure_time: float,
) -> tuple[ShotContact, Player] | None:
    """Verify a release from visible ball and foot movement on both sides of the proposed touch."""
    frame = next((sample for sample in frames if sample.index == contact_index), None)
    if frame is None or not 0 < departure_time - frame.time <= 0.145:
        return None
    before = [sample for sample in frames if 0 < frame.time - sample.time <= 0.15]
    after = [sample for sample in frames if 0 < sample.time - frame.time <= 0.34]
    players = players_in(frame)
    matches = [
        (contact, player) for player in players
        if (contact := _verify_player_contact(player, foot, frame, before, after, departure_time)) is not None
        and not any(
            other.foot_distance(contact.ball) <= contact.ball.radius + 0.06 * other.torso
            for other in players if other is not player
        )
    ]
    return matches[0] if len(matches) == 1 else None


def _verify_player_contact(
    player: Player, foot: Foot, frame: FrameObservation, before: list[FrameObservation],
    after: list[FrameObservation], departure_time: float,
) -> ShotContact | None:
    pose = player.pose
    opposite: Foot = "left" if foot == "right" else "right"
    origins = []
    for sample in [frame, *reversed(before)]:
        if frame.time - sample.time > 0.09:
            break
        nearby = [ball for ball in sample.balls if visible_ball(ball) and ball.confidence >= 0.22
                  and ball_fits_pose(ball, player.torso)
                  and foot_ball_distance(pose, ball, foot) <= ball.radius + 0.08 * player.torso]
        if nearby:
            origins = nearby
            break
    if len(origins) != 1:
        return None
    origin = origins[0]
    reach = origin.radius + 0.08 * player.torso
    if foot_ball_distance(pose, origin, opposite) <= reach:
        return None

    incoming = []
    for sample in reversed(before):
        observed = _balls_near(sample, origin, origin.center, 1.15 * origin.radius)
        if len(observed) > 1:
            return None
        if observed:
            incoming.append((sample, observed[0]))
    if len(incoming) < 2:
        return None
    latest, last_ball = incoming[0]
    earliest, first_ball = incoming[-1]
    observed_span = latest.time - earliest.time
    if frame.time - latest.time > 0.09 or observed_span < 0.035:
        return None
    incoming_velocity = scale(offset(last_ball.center, first_ball.center), 1 / observed_span)
    projected = project(last_ball.center, incoming_velocity, frame.time - latest.time)
    if dist(projected, origin.center) > 0.8 * origin.radius or foot_ball_distance(
        pose, Ball(projected, origin.radius), foot,
    ) > reach:
        return None

    outgoing = _departure_path(frame, origin, after, departure_time)
    if len(outgoing) < 3 or outgoing[-1][0].time - outgoing[0][0].time < 0.06:
        return None
    last_frame, last_out = outgoing[-1]
    displacement = offset(last_out.center, origin.center)
    travel = dist(last_out.center, origin.center)
    if travel < 1.15 * origin.radius:
        return None
    velocity = scale(displacement, 1 / (last_frame.time - frame.time))
    deviations = sum(
        dist(ball.center, project(last_ball.center, incoming_velocity, sample.time - latest.time))
        >= 0.65 * origin.radius for sample, ball in outgoing
    )
    if deviations < 2 or (dist(velocity, (0.0, 0.0)) < 1.30 * dist(incoming_velocity, (0.0, 0.0))
                          and dot(displacement, incoming_velocity) >= 0):
        return None

    earlier = next((role for sample, ball in incoming
                    if (role := same_player(players_in(sample), player)) is not None
                    and foot_ball_distance(role.pose, ball, foot) >= foot_ball_distance(pose, origin, foot)
                    + 0.30 * origin.radius
                    and _foot_moves_into_ball(role, player, foot, origin)), None)
    if earlier is None:
        return None
    separated = []
    for sample, ball in outgoing:
        if sample.time < departure_time - 0.005:
            continue
        role = same_player(players_in(sample), player)
        if role is not None:
            gap = (role.foot_distance(ball) - ball.radius) / role.torso
            separated.append((sample, gap))
    # Measure distance from the player, so a camera pan cannot look like the player chasing the ball.
    departure = next((sample for sample, gap in separated if gap > 0.12), None)
    if departure is None:
        return None
    gaps = [gap for sample, gap in separated if sample.time >= departure.time]
    if len(gaps) < 3 or min(gaps[-2:]) < 0.50 or gaps[-1] - gaps[0] < 0.20:
        return None
    samples = tuple((sample.time, ball) for sample, ball in outgoing if sample.time >= departure.time)
    return ShotContact(
        frame.time, foot, pose, origin, scale(displacement, 1 / travel), outgoing_ball=samples,
    )


def _foot_moves_into_ball(before: Player, player: Player, foot: Foot, ball: Ball) -> bool:
    ankle, _, toe = FEET[foot]
    hip_motion = offset(player.hip, before.hip)
    for index in (ankle, toe):
        old, current = before.pose.joint(index), player.pose.joint(index)
        if old is None or current is None:
            continue
        previous = project(old, hip_motion, 1)
        toward_ball = offset(ball.center, previous)
        if dot(offset(current, previous), toward_ball) >= max(0.25 * ball.radius * dist(previous, ball.center), 1e-8):
            return True
    return False


def _balls_near(frame: FrameObservation, reference: Ball, point: Point, limit: float) -> list[Ball]:
    return [ball for ball in frame.balls if visible_ball(ball) and ball.confidence >= 0.20
            and 0.55 <= ball.radius / reference.radius <= 1.70 and dist(ball.center, point) <= limit]


def _departure_path(
    frame: FrameObservation, origin: Ball, after: list[FrameObservation], departure_time: float,
) -> list[tuple[FrameObservation, Ball]]:
    path: list[tuple[FrameObservation, Ball]] = []
    last_frame, last_ball = frame, origin
    velocity = None
    for sample in after:
        gap = sample.time - last_frame.time
        if gap > 0.10:
            break
        if not path and sample.time < departure_time - 0.085:
            continue
        if not path and sample.time > departure_time + 0.045:
            break
        expected = project(last_ball.center, velocity, gap) if velocity is not None else last_ball.center
        limit = (max(1.05 * origin.radius, 0.32 * dist(expected, last_ball.center))
                 if velocity is not None else (3.2 if path else 4.5) * origin.radius)
        observed = _balls_near(sample, origin, expected, limit)
        if len(observed) > 1:
            break
        if not observed:
            continue
        ball = observed[0]
        step = offset(ball.center, last_ball.center)
        if velocity is not None and dot(step, velocity) < 0:
            continue
        path.append((sample, ball))
        velocity = scale(step, 1 / gap) if len(path) >= 2 else None
        last_frame, last_ball = sample, ball
    return path
