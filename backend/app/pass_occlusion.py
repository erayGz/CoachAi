from dataclasses import dataclass, replace
from math import dist

from .contact_tracking import (
    FEET, Foot, Player, ball_fits_pose, dot, foot_ball_distance, offset, players_in, project, same_player, scale,
    visible_ball,
)
from .pass_foot_tracking import FootPatchMatch
from .pass_shoe_ranking import RankedShoe
from .pass_temporal_contact import verify_pass_contact
from .shot_detection import ShotContact
from .shot_vision import Ball, FrameObservation, Point


BallSample = tuple[FrameObservation, Ball]
MAX_OCCLUSION_SECONDS = 0.145


@dataclass(frozen=True)
class OcclusionReview:
    before: BallSample
    after: BallSample
    arrival: Point
    departure: Point
    crossover: float
    contact: tuple[ShotContact, Player] | None = None
    swing_foot: Foot | None = None
    aligned_frames: tuple[int, ...] = ()
    tracked_frames: tuple[int, ...] = ()
    tracked_contact_frames: tuple[int, ...] = ()
    estimated_window: tuple[FrameObservation, FrameObservation] | None = None
    backtracked_frames: tuple[int, ...] = ()
    foot_patch_matches: tuple[FootPatchMatch, ...] = ()
    foot_patch_turn_aligned: bool = False
    follow_through_matches: tuple[FootPatchMatch, ...] = ()
    foot_tracks_joined: bool = False
    shoe_ranking: tuple[RankedShoe, ...] = ()
    ranked_shoe_turn_aligned: bool = False


def review_pass_ball_occlusion(
    frames: list[FrameObservation], window: tuple[float, float] | None = None, foot: Foot | None = None,
) -> OcclusionReview | None:
    """Find a short gap with measured, compatible ball motion on both sides."""
    frames = frames if window is None else [
        frame for frame in frames if window[0] - 0.12 <= frame.time <= window[1] + 0.34
    ]
    visible = [tuple(ball for ball in frame.balls if visible_ball(ball) and ball.confidence >= 0.18)
               for frame in frames]
    bridges = []
    for i, before in enumerate(frames):
        if not visible[i] or i + 2 >= len(frames):
            continue
        for j in range(i + 2, len(frames)):
            after = frames[j]
            gap = after.time - before.time
            if gap > MAX_OCCLUSION_SECONDS:
                break
            if not visible[j] or (window and (after.time < window[0] or before.time > window[1])):
                continue
            for entry in visible[i]:
                for exit in visible[j]:
                    motion = _bridge_motion(frames, visible, i, j, entry, exit, window)
                    if motion is not None:
                        cost, arrival, departure, crossover = motion
                        bridges.append((cost, i, j, entry, exit, arrival, departure, crossover))
    if not bridges:
        return None

    bridges.sort(key=lambda bridge: bridge[0])
    best_cost, first, last, entry, exit, arrival, departure, crossover = bridges[0]
    # Competing balls crossing the gap make even the link itself uncertain.
    if any(cost <= best_cost + 0.25 and (
        i == first and dist(other_entry.center, entry.center) > entry.radius
        or j == last and dist(other_exit.center, exit.center) > exit.radius
    ) for cost, i, j, other_entry, other_exit, *_ in bridges[1:]):
        return None

    change = _supported_velocity_change(arrival, departure, entry.radius)
    swing_at_contact = swing_at_exit = None
    if change is not None:
        contact_point = project(entry.center, arrival, crossover - frames[first].time)
        swing_at_contact = separate_pass_feet(frames, Ball(contact_point, entry.radius), crossover, change)
        swing_at_exit = separate_pass_feet(frames, exit, frames[last].time, change)
    swing_foot = swing_at_contact or swing_at_exit
    if swing_at_contact is not None and swing_at_exit not in (None, swing_at_contact):
        swing_foot = None

    aligned = ()
    contact = None
    if swing_foot is not None and (foot is None or foot == swing_foot):
        aligned = _aligned_foot_frames(frames[first + 1:last], swing_foot, (frames[first], entry),
                                       (frames[last], exit), arrival, departure)
    if len(aligned) == 1 and change is not None and swing_foot is not None:
        candidate, owner = aligned[0]
        if window is None or window[0] <= candidate.time <= window[1]:
            matched = verify_pass_contact(frames, candidate.index, swing_foot, frames[last].time)
            if (matched is not None
                    and same_player([matched[1]], owner) is not None
                    and _foot_follows_ball_change(frames[:last], matched[0], matched[1], change)
                    and dist(matched[0].ball.center, entry.center) <= 1.15 * entry.radius
                    and any(abs(when - frames[last].time) <= 0.045 and dist(ball.center, exit.center) <= 1.5 * exit.radius
                            for when, ball in matched[0].outgoing_ball)):
                contact = matched
    return OcclusionReview(
        (frames[first], entry), (frames[last], exit), arrival, departure, crossover, contact, swing_foot,
        tuple(frame.index for frame, _ in aligned),
    )


def review_tracked_pass_contact(
    frames: list[FrameObservation], review: OcclusionReview, track: tuple[tuple[int, Ball], ...],
    window: tuple[float, float],
) -> OcclusionReview:
    """Use short image matches to narrow the contact, with real detections required for confirmation."""
    first, entry = review.before
    last, exit = review.after
    swing = review.swing_foot
    change = _supported_velocity_change(review.arrival, review.departure, entry.radius)
    if review.contact is not None or len(track) < 2 or swing is None or change is None:
        return review

    travel = offset(exit.center, entry.center)
    span = dist(exit.center, entry.center)
    if span < entry.radius:
        return review
    direction = scale(travel, 1 / span)
    positions = [0.0]
    for _, ball in track:
        step = offset(ball.center, entry.center)
        ahead = dot(step, direction)
        if (ahead < positions[-1] - 0.35 * entry.radius or ahead > span + 0.35 * entry.radius
                or dist(ball.center, project(entry.center, direction, ahead)) > 1.25 * entry.radius):
            return review
        positions.append(ahead)

    by_index = {frame.index: frame for frame in frames}
    opposite: Foot = "left" if swing == "right" else "right"
    candidates = []
    for index, ball in track:
        frame = by_index.get(index)
        if frame is None:
            continue
        players = players_in(frame)
        near = [role for role in players if role.near_feet(ball)]
        if len(near) != 1:
            continue
        player = near[0]
        if not ball_fits_pose(ball, player.torso) or _foot_points(player.pose) is None:
            continue
        reach = ball.radius + 0.06 * player.torso
        if (foot_ball_distance(player.pose, ball, swing) <= reach
                and foot_ball_distance(player.pose, ball, opposite) > reach
                and dot(offset(exit.center, ball.center), review.departure) > 0):
            candidates.append((frame, player, ball))

    contact = None
    if len(candidates) == 1:
        frame, player, ball = candidates[0]
        if window[0] <= frame.time <= window[1]:
            matched = verify_pass_contact(frames, frame.index, swing, last.time)
            if (matched is not None and same_player([matched[1]], player) is not None
                    and _foot_follows_ball_change(frames, matched[0], matched[1], change)
                    and dist(matched[0].ball.center, ball.center) <= entry.radius
                    and any(abs(when - last.time) <= 0.045 and dist(out.center, exit.center) <= 1.5 * exit.radius
                            for when, out in matched[0].outgoing_ball)):
                contact = matched
    estimated = None
    if contact is None and candidates:
        start, owner, _ = candidates[0]
        end, _, _ = candidates[-1]
        continuous = end.index - start.index + 1 == len(candidates)
        same_passer = all(same_player([role], owner) is not None for _, role, _ in candidates)
        if (continuous and same_passer and end.time - start.time <= 0.045
                and window[0] <= start.time <= end.time <= window[1]
                and _tracked_acceleration_at_contact(by_index, track, review, start.index, end.index)):
            estimated = (start, end)
    return replace(review, contact=contact, tracked_frames=tuple(index for index, _ in track),
                   tracked_contact_frames=tuple(frame.index for frame, _, _ in candidates),
                   estimated_window=estimated)


def _tracked_acceleration_at_contact(
    frames: dict[int, FrameObservation], track: tuple[tuple[int, Ball], ...], review: OcclusionReview,
    first: int, last: int,
) -> bool:
    # Acceleration must be visible in the short track where the foot is near the ball.
    exit_speed = dist(review.departure, (0.0, 0.0))
    for (prior_index, prior), (index, ball) in zip(track, track[1:]):
        if not (first <= prior_index <= last and index == prior_index + 1 and index in frames and prior_index in frames):
            continue
        elapsed = frames[index].time - frames[prior_index].time
        if not 0 < elapsed <= 0.045:
            continue
        step = offset(ball.center, prior.center)
        travel = dist(ball.center, prior.center)
        speed = travel / elapsed
        if (travel >= 0.45 * ball.radius and 0.6 * exit_speed <= speed <= 1.8 * exit_speed
                and dot(step, review.departure) >= 0.80 * travel * exit_speed
                and _supported_velocity_change(review.arrival, scale(step, 1 / elapsed), ball.radius) is not None):
            return True
    return False


def review_backtracked_pass(
    frames: list[FrameObservation], review: OcclusionReview, path: list[BallSample], window: tuple[float, float],
) -> OcclusionReview:
    """Test backwards-linked ball observations against a continuous, uniquely identified foot track."""
    last, exit = review.after
    indices = tuple(frame.index for frame, _ in path)
    change = _supported_velocity_change(review.arrival, review.departure, exit.radius)
    if len(path) < 2 or change is None:
        return review
    candidates = []
    for frame, ball in path:
        if not window[0] <= frame.time <= window[1]:
            continue
        foot = separate_pass_feet(frames, ball, frame.time, change)
        matches = [role for role in players_in(frame) if role.near_feet(ball)]
        if foot is None or len(matches) != 1:
            continue
        player = matches[0]
        other: Foot = "left" if foot == "right" else "right"
        reach = ball.radius + 0.06 * player.torso
        if (_foot_points(player.pose) is not None
                and foot_ball_distance(player.pose, ball, foot) <= reach
                and foot_ball_distance(player.pose, ball, other) > reach):
            candidates.append((frame, ball, player, foot))
    contact = None
    if len(candidates) == 1:
        frame, ball, player, foot = candidates[0]
        matched = verify_pass_contact(frames, frame.index, foot, last.time)
        if (matched is not None and same_player([matched[1]], player) is not None
                and dist(matched[0].ball.center, ball.center) <= ball.radius
                and any(abs(when - last.time) <= 0.045 and dist(out.center, exit.center) <= 1.5 * exit.radius
                        for when, out in matched[0].outgoing_ball)):
            contact = matched
    return replace(review, backtracked_frames=indices, contact=contact)


def _aligned_foot_frames(
    frames: list[FrameObservation], foot: Foot, before: BallSample, after: BallSample, arrival: Point, departure: Point,
) -> tuple[tuple[FrameObservation, Player], ...]:
    """Check whether both sides of the gap place the ball at the moving foot on the same frame."""
    first, entry = before
    last, exit = after
    radius = max(entry.radius, exit.radius)
    support: Foot = "left" if foot == "right" else "right"
    aligned = []
    for frame in frames:
        incoming = project(entry.center, arrival, frame.time - first.time)
        outgoing = project(exit.center, departure, frame.time - last.time)
        # A nearby foot alone cannot resolve a disagreement between the two ball paths.
        if dist(incoming, outgoing) > 0.95 * radius:
            continue
        balls = (Ball(incoming, radius), Ball(outgoing, radius))
        players = players_in(frame)
        for player in players:
            if not ball_fits_pose(balls[0], player.torso) or _foot_points(player.pose) is None:
                continue
            reach = radius + 0.06 * player.torso
            if (all(foot_ball_distance(player.pose, ball, foot) <= reach for ball in balls)
                    and all(foot_ball_distance(player.pose, ball, support) > reach for ball in balls)
                    and not any(other is not player and other.near_feet(ball) for ball in balls for other in players)):
                aligned.append((frame, player))
    return tuple(aligned)


def separate_pass_feet(
    frames: list[FrameObservation], ball: Ball, when: float, direction: Point,
) -> Foot | None:
    """Distinguish a moving foot from its steadier counterpart without confirming contact."""
    candidates = []
    for frame in frames:
        if abs(frame.time - when) > 0.035:
            continue
        for player in players_in(frame):
            if ball_fits_pose(ball, player.torso) and player.near_feet(ball):
                candidates.append((abs(frame.time - when), player))
    if not candidates:
        return None

    _, player = min(candidates, key=lambda match: match[0])
    if any(same_player([candidate], player) is None for _, candidate in candidates):
        return None
    poses = []
    for frame in frames:
        if -0.13 <= frame.time - player.pose.time <= 0.085:
            match = same_player(players_in(frame), player)
            if match is not None and (feet := _foot_points(match.pose)) is not None:
                poses.append((frame.time, feet))
    earlier = next((feet for time, feet in poses if time <= player.pose.time - 0.045), None)
    contact = _foot_points(player.pose)
    later = next((feet for time, feet in poses if time > player.pose.time), None)
    if earlier is None or contact is None or later is None:
        return None
    # A landmark swap between adjacent frames can masquerade as a fast swing.
    if sum(dist(start, end) for start, end in zip(contact, later)) > 0.80 * player.torso:
        return None

    left_to_right = [offset(new, old) for old, new in zip(earlier, contact)]
    moving = []
    for side, swing, support in (("left", left_to_right[:2], left_to_right[2:]),
                                 ("right", left_to_right[2:], left_to_right[:2])):
        ahead = min(dot(delta, direction) for delta in swing)
        support_travel = max(dist(delta, (0.0, 0.0)) for delta in support)
        if (ahead >= max(0.35 * ball.radius, 0.13 * player.torso)
                and support_travel <= 0.65 * ahead
                and foot_ball_distance(player.pose, ball, side) <= ball.radius + 0.16 * player.torso):
            moving.append(side)
    return moving[0] if len(moving) == 1 else None


def _foot_points(pose: FrameObservation) -> tuple[Point, ...] | None:
    points = tuple(pose.joint(index) for index in (27, 31, 28, 32))
    return points if None not in points else None


def _bridge_motion(
    frames: list[FrameObservation], visible: list[tuple[Ball, ...]], i: int, j: int, entry: Ball, exit: Ball,
    window: tuple[float, float] | None,
) -> tuple[float, Point, Point, float] | None:
    start, end = frames[i].time, frames[j].time
    if not _similar_size(entry, exit):
        return None
    arrival = _neighbor_velocity(frames, visible, i, entry, -1)
    departure = _neighbor_velocity(frames, visible, j, exit, 1)
    if arrival is None or departure is None or dist(departure, (0.0, 0.0)) < 0.045:
        return None
    # The two observed trajectories must meet somewhere in the missing interval.
    intermediate = range(i + 1, j)
    nearest = min(
        ((dist(project(entry.center, arrival, frames[k].time - start),
               project(exit.center, departure, frames[k].time - end)), frames[k].time) for k in intermediate),
    )
    closest, crossover = nearest
    radius = max(entry.radius, exit.radius)
    if closest > 1.7 * radius or (window and not any(window[0] <= frames[k].time <= window[1] for k in intermediate)):
        return None
    bridge_velocity = scale(offset(exit.center, entry.center), 1 / (end - start))
    if any(_similar_size(entry, candidate)
           and dist(candidate.center, project(entry.center, bridge_velocity, frames[k].time - start)) <= 1.7 * radius
           for k in intermediate for candidate in visible[k]):
        return None
    return closest / radius - 0.25 * (entry.confidence + exit.confidence), arrival, departure, crossover


def _supported_velocity_change(arrival: Point, departure: Point, radius: float) -> Point | None:
    incoming, outgoing = dist(arrival, (0.0, 0.0)), dist(departure, (0.0, 0.0))
    change = offset(departure, arrival)
    magnitude = dist(change, (0.0, 0.0))
    # A kick can accelerate the ball or redirect it. A small change is often box or camera jitter.
    accelerates = outgoing >= 1.30 * incoming
    redirects = dot(arrival, departure) < 0.94 * incoming * outgoing
    if magnitude * 0.065 < 0.50 * radius or not (accelerates or redirects):
        return None
    return scale(change, 1 / magnitude)


def _foot_follows_ball_change(
    frames: list[FrameObservation], contact: ShotContact, player: Player, change_direction: Point,
) -> bool:
    ankle, _, toe = FEET[contact.foot]
    for frame in frames:
        if not 0.025 <= contact.time - frame.time <= 0.12:
            continue
        before = same_player(players_in(frame), player)
        if before is None:
            continue
        for joint in (ankle, toe):
            old, current = before.pose.joint(joint), contact.frame.joint(joint)
            if old is not None and current is not None:
                swing = offset(offset(current, player.hip), offset(old, before.hip))
                if dot(swing, change_direction) >= 0.15 * contact.ball.radius:
                    return True
    return False


def _neighbor_velocity(
    frames: list[FrameObservation], visible: list[tuple[Ball, ...]], index: int, anchor: Ball, step: int,
) -> Point | None:
    for other in range(index + step, len(frames) if step > 0 else -1, step):
        elapsed = frames[other].time - frames[index].time
        if abs(elapsed) > 0.105:
            break
        if abs(elapsed) < 0.012:
            continue
        matches = [ball for ball in visible[other] if _similar_size(anchor, ball)
                   and dist(anchor.center, ball.center) <= max(1.05 * anchor.radius, 2.2 * abs(elapsed))]
        if len(matches) > 1:
            return None
        if matches:
            return scale(offset(matches[0].center, anchor.center), 1 / elapsed)
    return None


def _similar_size(first: Ball, second: Ball) -> bool:
    return 0.65 * first.radius <= second.radius <= 1.55 * first.radius
