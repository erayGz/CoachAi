from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from enum import IntEnum
from math import acos, atan2, degrees, dist, log
from typing import Literal

from .contact_tracking import (
    FEET, Foot, Player, ball_fits_pose, contact_context_regions, contact_stance_verified, foot_ball_distance, visible_ball,
)
from .contact_tracking import approach_velocity as _approach_velocity, dot as _dot, offset as _offset, project as _project
from .contact_tracking import joint_center as _joint_center, players_in as _players, same_player as _same_player
from .contact_tracking import merge_ball_observations as merge_reception_observations
from .contact_tracking import similar_ball_size as _similar_ball_size
from .models import FirstTouchStance
from .pass_ground_motion import gentle_ground_flight, match_gentle_contact
from .shot_vision import Ball, FrameObservation, InferenceRegion, Point


class ReceptionEvidence(IntEnum):
    INCOMING_TRACK_MISSING = 0
    RECEIVER_OR_APPROACH_UNCLEAR = 1
    FIRST_CONTACT_UNCLEAR = 2
    BALL_RESPONSE_UNCLEAR = 3


_EVIDENCE_FEEDBACK = {
    ReceptionEvidence.INCOMING_TRACK_MISSING: (
        "I couldn't track the ball as it came in. Start recording before it reaches the player and keep it in the frame."
    ),
    ReceptionEvidence.RECEIVER_OR_APPROACH_UNCLEAR: (
        "I could see a moving ball, but couldn't connect it to one receiving foot. "
        "Keep the player and both feet visible as the ball arrives."
    ),
    ReceptionEvidence.FIRST_CONTACT_UNCLEAR: (
        "I couldn't separate the first touch from later touches. Start the clip while the ball is still approaching."
    ),
    ReceptionEvidence.BALL_RESPONSE_UNCLEAR: (
        "I found a possible touch, but couldn't verify the ball's response. "
        "Keep the receiving foot and the ball visible for a moment after contact."
    ),
}


class FirstTouchError(Exception):
    """The clip does not show one identifiable reception."""

    def __init__(self, evidence: ReceptionEvidence = ReceptionEvidence.INCOMING_TRACK_MISSING, *, ambiguous: bool = False):
        self.evidence = evidence
        self.ambiguous = ambiguous
        super().__init__("More than one reception was possible. Trim the clip to one first touch."
                         if ambiguous else _EVIDENCE_FEEDBACK[evidence])


@dataclass(frozen=True)
class Reception:
    contact: FrameObservation
    follow_up: FrameObservation
    foot: Foot
    outcome: Literal["controlled", "directed", "redirected", "got_away", "unclear"]
    stance: FirstTouchStance
    speed_reduction: float
    separation: float | None = None
    motion_evidence: float = 0.0
    ball_rose_after_contact: bool = False


@dataclass(frozen=True)
class ReceiverSearch:
    player: Player
    time: float
    region: InferenceRegion


@dataclass(frozen=True)
class ReceptionCandidate:
    score: float
    reception: Reception
    player: Player
    ball: Ball
    verified_departure: tuple[tuple[int, Ball], ...] = ()


def receiver_searches(frames: list[FrameObservation]) -> tuple[ReceiverSearch, ...]:
    times = [frame.time for frame in frames]
    players = {frame.index: _players(frame) for frame in frames}
    candidates = []
    for index, frame in enumerate(frames):
        before = frames[bisect_left(times, frame.time - 0.24, 0, index):index]
        for ball in frame.balls:
            if ball.blurred or ball.motion_only or ball.confidence < 0.25 or ball.radius <= 0:
                continue
            incoming = _incoming_velocity(before, frame.time, ball)
            if incoming is None:
                continue
            speed = dist(incoming, (0, 0))
            for player in players[frame.index]:
                if speed < max(0.075, 0.55 * player.torso):
                    continue
                for foot in FEET:
                    gap = _foot_distance(player, ball, foot)
                    if gap > ball.radius + 0.18 * player.torso:
                        continue
                    if _was_approaching(before, players, player, ball, frame.time, incoming, foot):
                        candidates.append((ball.confidence - 0.3 * gap / ball.radius, frame, player, ball))
    selections: list[ReceiverSearch] = []
    for _, frame, player, ball in sorted(candidates, key=lambda item: -item[0]):
        if any(abs(frame.time - existing.time) < 0.55 and _same_player([player], existing.player) is not None
               for existing in selections):
            continue
        top = min(point[1] for point in player.pose.joints[:13] if point is not None)
        bottom = ball.center[1] + ball.radius
        width = min(0.70, max(0.24, 4.5 * player.torso, (bottom - top + 0.06) / 0.90))
        height = min(frame.image_size[1], 0.9 * width)
        center = ((3 * player.hip[0] + ball.center[0]) / 4, (top + bottom) / 2 + 0.05 * height)
        region = InferenceRegion(center, max(0.0, frame.time - 0.55), frame.time + 0.52,
                                 width_fraction=width, ball_threshold=0.14)
        selections.append(ReceiverSearch(player, frame.time, region))
        if len(selections) == 2:
            break
    return tuple(selections)


def reception_context_regions(regions: tuple[InferenceRegion, ...]) -> tuple[InferenceRegion, ...]:
    return contact_context_regions(regions[0]) if regions else ()


def find_first_touch(
    frames: list[FrameObservation], *, target: ReceiverSearch | None = None, contextual: bool = False,
) -> Reception:
    frames = [replace(frame, balls=tuple(ball for ball in frame.balls if visible_ball(ball)))
              for frame in frames]
    times = [frame.time for frame in frames]
    players = {frame.index: _players(frame) for frame in frames}
    contacts: list[ReceptionCandidate] = []
    evidence = ReceptionEvidence.INCOMING_TRACK_MISSING
    for index, frame in enumerate(frames):
        if target is not None and abs(frame.time - target.time) > 0.24:
            continue
        before = frames[bisect_left(times, frame.time - 0.24, 0, index):index]
        after = frames[index + 1:bisect_right(times, frame.time + 0.30, index + 1)]
        for ball in frame.balls:
            incoming = _incoming_velocity(before, frame.time, ball)
            if incoming is None:
                continue
            speed = dist(incoming, (0, 0))
            if speed >= 0.085 or (contextual and _has_slow_approach(before, frame, ball, incoming)):
                evidence = max(evidence, ReceptionEvidence.RECEIVER_OR_APPROACH_UNCLEAR)
            gentle = None
            for player in players[frame.index]:
                if target is not None and _same_player([player], target.player) is None:
                    continue
                if not ball_fits_pose(ball, player.torso):
                    continue
                slow = speed < max(0.085, 0.65 * player.torso)
                strict_slow = slow and (not contextual or not _has_slow_approach(before, frame, ball, incoming))
                feet = _near_feet(player, ball)
                airborne = False
                if not feet and not slow:
                    feet = _airborne_feet(frame, after, player, ball, incoming)
                    airborne = bool(feet)
                if len(feet) != 1:
                    continue
                gap, foot = feet[0]
                if slow and gap > 0.90 * ball.radius:
                    continue
                if not _was_approaching(before, players, player, ball, frame.time, incoming, foot):
                    continue
                departure = ()
                if strict_slow:
                    history = frames[bisect_left(times, frame.time - 0.48, 0, index):index]
                    if not _has_slow_approach(history, frame, ball, incoming):
                        continue
                    if gentle is None:
                        spares = [item for item in frame.balls if item is not ball]
                        gentle = gentle_ground_flight(frame, ball, incoming, spares, after)
                    if gentle is None:
                        continue
                    poses = [role.pose for sample in [*before, frame, *after]
                             if (role := _same_player(players[sample.index], player)) is not None]
                    match = match_gentle_contact(poses, gentle)
                    if match is None or match[1].frame.index != frame.index or match[1].foot != foot:
                        continue
                    departure = tuple((later.index, item) for later, item in _track_outgoing(frame, ball, after, incoming))
                evidence = ReceptionEvidence.BALL_RESPONSE_UNCLEAR
                control = _observe_control(frame, before, after, players, player, ball, incoming, foot,
                                           prefer_ball_size=contextual)
                if control is not None:
                    if airborne:
                        control = replace(control, outcome="redirected", ball_rose_after_contact=True)
                    elif departure and control.outcome == "controlled" and dist(
                        ball.center, departure[-1][1].center,
                    ) >= 2 * ball.radius:
                        control = replace(control, outcome="directed")
                    contacts.append(ReceptionCandidate(
                        control.motion_evidence - 0.22 * gap / ball.radius, control, player, ball, departure,
                    ))
    if not contacts:
        raise FirstTouchError(evidence)

    # A later contact on the same verified departure cannot be its first reception.
    verified = [candidate for candidate in contacts if candidate.verified_departure]
    contacts = [candidate for candidate in contacts
                if not any(_continues_verified_departure(candidate, earlier) for earlier in verified)]
    best = max(contacts, key=lambda candidate: candidate.score)
    receiver = best.player
    matching = [candidate for candidate in contacts
                if candidate.player is receiver
                or _same_player(players[candidate.reception.contact.index], receiver) is candidate.player]
    if any(best.score - candidate.score < 0.28 and candidate not in matching for candidate in contacts):
        raise FirstTouchError(ambiguous=True)
    # A solo drill may show repeated receptions. Review the first supported touch of this player.
    earliest = min(candidate.reception.contact.time for candidate in matching)
    selected = max((candidate for candidate in matching if candidate.reception.contact.time <= earliest + 0.10),
                   key=lambda candidate: candidate.score)
    pose = selected.player.pose
    joints = tuple(index for index in (25, 26, 27, 28) if pose.joint(index) is not None)
    if not contact_stance_verified(frames, pose, joints):
        return replace(selected.reception, stance=FirstTouchStance(
            feedback="I verified the touch, but couldn't confirm your stance across the frames around it.",
        ))
    return selected.reception


def _continues_verified_departure(later: ReceptionCandidate, earlier: ReceptionCandidate) -> bool:
    if later.reception.contact.time - earlier.reception.contact.time <= 0.10:
        return False
    return any(index == later.reception.contact.index and _similar_ball_size(ball, later.ball)
               and dist(ball.center, later.ball.center) <= 0.5 * ball.radius
               for index, ball in earlier.verified_departure)


def _near_feet(player: Player, ball: Ball) -> list[tuple[float, Foot]]:
    return [(gap, foot) for foot in FEET if (gap := _foot_distance(player, ball, foot)) <= ball.radius + 0.11 * player.torso]


def _airborne_feet(
    frame: FrameObservation, after: list[FrameObservation], player: Player, ball: Ball, incoming: Point,
) -> list[tuple[float, Foot]]:
    speed = dist(incoming, (0.0, 0.0))
    if incoming[1] < max(0.10, 1.8 * player.torso, 0.75 * speed):
        return []
    options = []
    for foot, (_, _, toe) in FEET.items():
        other = "right" if foot == "left" else "left"
        active = player.pose.joint(toe)
        support = player.pose.joint(FEET[other][2])
        gap = _foot_distance(player, ball, foot)
        if (active is not None and support is not None and support[1] - active[1] >= 0.17 * player.torso
                and support[1] - ball.center[1] - ball.radius >= 0.15 * player.torso
                and gap <= ball.radius + min(0.24 * player.torso, 1.05 * ball.radius)):
            options.append((gap, foot))
    if len(options) != 1:
        return []
    track = _track_outgoing(frame, ball, after, (0.0, 0.0))
    raised = [sample for later, sample in track if later.time - frame.time <= 0.18]
    if (len(raised) < 3 or raised[0].center[1] > ball.center[1] - 0.08 * ball.radius
            or ball.center[1] - raised[-1].center[1] < 0.65 * ball.radius):
        return []
    return options


def _incoming_velocity(before: list[FrameObservation], when: float, ball: Ball) -> Point | None:
    direct = _approach_velocity(before, when, ball)
    if direct is not None:
        return direct
    # A descending or rebounding ball can curve over the wider observation window.
    recent = [frame for frame in before if when - frame.time <= 0.13]
    direct = _approach_velocity(recent, when, ball)
    if direct is not None:
        return direct
    # The foot can hide the ball for a frame. Bridge only a short gap on the same incoming line.
    for index in range(len(before) - 1, -1, -1):
        previous = before[index]
        gap = when - previous.time
        if gap > 0.10:
            break
        for other in previous.balls:
            if not _similar_ball_size(ball, other):
                continue
            velocity = _approach_velocity(before[:index], previous.time, other)
            if velocity is not None and dist(_project(other.center, velocity, gap), ball.center) <= max(ball.radius, 0.009):
                return velocity
    return _sparse_incoming(before, when, ball)


def _sparse_incoming(before: list[FrameObservation], when: float, ball: Ball) -> Point | None:
    if ball.confidence < 0.25:
        return None
    observations = []
    last_time, last = when, ball
    velocity = None
    for frame in reversed(before):
        gap = last_time - frame.time
        if gap > 0.13:
            break
        expected = _project(last.center, velocity, -gap) if velocity is not None else last.center
        limit = (max(ball.radius, 0.009) * min(1.7, max(1, gap / 0.04)) if velocity is not None
                 else max(2.4 * ball.radius, 0.037) * min(2, max(1, gap / 0.04)))
        options = sorted(
            ((dist(item.center, expected), item) for item in frame.balls
             if item.confidence >= 0.18 and _similar_ball_size(ball, item)),
            key=lambda item: item[0],
        )
        if not options or options[0][0] > limit:
            continue
        if len(options) > 1 and options[1][0] - options[0][0] < 0.005:
            break
        last_time, last = frame.time, options[0][1]
        observations.append((last_time, last))
        dx, dy = _offset(ball.center, last.center)
        velocity = (dx / (when - last_time), dy / (when - last_time))
    if len(observations) < 2 or when - last_time < 0.07:
        return None
    if any(dist(item.center, _project(ball.center, velocity, t - when)) > max(ball.radius, 0.009)
           for t, item in observations):
        return None
    return velocity


def _was_approaching(
    before: list[FrameObservation], players: dict[int, list[Player]], player: Player,
    ball: Ball, when: float, velocity: Point, foot: Foot,
) -> bool:
    for frame in before:
        if not 0.09 <= when - frame.time <= 0.22:
            continue
        earlier = _same_player(players[frame.index], player)
        if earlier is None:
            continue
        expected = _project(ball.center, velocity, frame.time - when)
        for old in frame.balls:
            if (_similar_ball_size(ball, old) and dist(old.center, expected) <= max(ball.radius, 0.008)
                    and _foot_distance(earlier, old, foot) >= max(1.75 * ball.radius, 0.23 * player.torso)):
                return True
    return False


def _has_slow_approach(before: list[FrameObservation], frame: FrameObservation, ball: Ball, velocity: Point) -> bool:
    # Slow feeds still need sustained visible motion before the foot closes on the ball.
    observed = []
    for earlier in before:
        expected = _project(ball.center, velocity, earlier.time - frame.time)
        matches = [candidate for candidate in earlier.balls if candidate.confidence >= 0.35
                   and abs(log(candidate.radius / ball.radius)) <= 0.28
                   and dist(candidate.center, expected) <= 0.34 * ball.radius]
        if len(matches) == 1:
            observed.append((earlier, matches[0]))
    if len(observed) < 4:
        return False
    earliest, first_ball = observed[0]
    return frame.time - earliest.time >= 0.15 and dist(first_ball.center, ball.center) >= 0.36 * ball.radius


def _observe_control(
    frame: FrameObservation, before: list[FrameObservation], after: list[FrameObservation],
    players: dict[int, list[Player]],
    player: Player, ball: Ball, incoming: Point, foot: Foot, *, prefer_ball_size: bool = False,
) -> Reception | None:
    trail = []
    receiver = player
    for later, observed in _track_outgoing(frame, ball, after, incoming, prefer_ball_size=prefer_ball_size):
        role = _same_player(players[later.index], receiver)
        if role is not None:
            receiver = role
            trail.append((later, role, observed))
    if len(trail) < 3 or trail[-1][0].time - frame.time < 0.155:
        # A nearby foot and an immediate break from the incoming trajectory can establish
        # contact even if the clip ends before the eventual ball outcome can be observed.
        if trail:
            later, _, observed = trail[-1]
            elapsed = later.time - frame.time
            expected_travel = dist(incoming, (0, 0)) * elapsed
            predicted = _project(ball.center, incoming, elapsed)
            reversal = _dot(_offset(observed.center, ball.center), incoming) < 0
            contact_limit = ball.radius + (0.06 if reversal else 0.04) * player.torso
            if (_foot_distance(player, ball, foot) <= contact_limit and expected_travel >= ball.radius
                    and dist(observed.center, predicted) >= 0.45 * expected_travel):
                speed_reduction = 1 - dist(observed.center, ball.center) / expected_travel
                return Reception(frame, later, foot, "unclear", _measure_stance(player, foot), speed_reduction,
                                 motion_evidence=0.65)
        return None
    early = [sample for sample in trail if 0.045 <= sample[0].time - frame.time <= 0.15]
    if not early:
        return None
    sample, _, first_ball = early[-1]
    elapsed = sample.time - frame.time
    delta = _offset(first_ball.center, ball.center)
    outgoing = (delta[0] / elapsed, delta[1] / elapsed)
    initial_speed = dist(incoming, (0, 0))
    outgoing_speed = dist(outgoing, (0, 0))
    latest_incoming = _recent_velocity(before, frame, ball, incoming)
    motion_change = dist(outgoing, latest_incoming) / max(initial_speed, dist(latest_incoming, (0, 0)))
    speed_ratio = outgoing_speed / initial_speed
    forward_ratio = _dot(outgoing, incoming) / initial_speed**2
    foot_gap = _foot_distance(player, ball, foot) / ball.radius
    guided = _guides_ball(before, players, player, ball, foot, early) and sum(
        _foot_distance(role, observed, foot) <= observed.radius + 0.08 * role.torso
        for later, role, observed in trail if later.time - frame.time >= 0.17
    ) >= 2
    clear_change = motion_change >= 0.35 and (
        speed_ratio <= 0.72 or forward_ratio < 0.65 or (speed_ratio >= 1.30 and foot_gap <= 0.85)
    )
    if not clear_change and not guided:
        return None
    strength = 1.0 + min(motion_change, 1.5) * 0.35 if clear_change else 0.68

    stance = _measure_stance(player, foot)
    speed_reduction = 1 - outgoing_speed / initial_speed
    settled = [(follow, role, item, max(0.0, role.foot_distance(item) - item.radius) / role.torso)
               for follow, role, item in trail if follow.time - frame.time >= 0.12]
    if len(settled) < 2:
        # A partial report needs a particularly clear response at the point of contact.
        if not guided and outgoing_speed > 0.55 * initial_speed:
            return None
        return Reception(frame, trail[-1][0], foot, "unclear", stance, speed_reduction, motion_evidence=strength)
    follow, final_player, final_ball, separation = settled[-1]
    controlled = separation <= 0.55 and settled[-2][3] <= 0.55
    direction = _offset(final_ball.center, ball.center)
    travel = dist(final_ball.center, ball.center)
    followed = _dot(_offset(final_player.hip, player.hip), direction) >= 0.25 * travel**2
    if clear_change and forward_ratio < 0 and speed_ratio >= 1.15:
        outcome = "redirected"
    elif travel >= max(2 * ball.radius, 0.24 * player.torso) and followed and separation <= 0.70:
        outcome = "directed"
    else:
        outcome = "controlled" if controlled else "got_away"
    return Reception(frame, follow, foot, outcome, stance, speed_reduction, separation, strength)


def _track_outgoing(
    frame: FrameObservation, ball: Ball, after: list[FrameObservation], incoming: Point, *, prefer_ball_size: bool = False,
) -> list[tuple[FrameObservation, Ball]]:
    track = []
    last_frame, last_ball = frame, ball
    # A verified touch may stop or redirect the ball abruptly. Seed this retry at the contact position.
    velocity = (0.0, 0.0) if prefer_ball_size else incoming
    for later in after:
        elapsed = later.time - last_frame.time
        if elapsed > 0.10:
            break
        prediction = _project(last_ball.center, velocity, elapsed)
        gate = max(1.7 * ball.radius, 0.026)
        choices = []
        for candidate in later.balls:
            if not _similar_ball_size(ball, candidate):
                continue
            step = dist(last_ball.center, candidate.center)
            error = dist(prediction, candidate.center)
            if step > gate:
                continue
            if prefer_ball_size:
                size_change = abs(log(candidate.radius / ball.radius))
                if candidate.confidence >= 0.26 and size_change <= 0.40:
                    choices.append((error / gate + 0.72 * size_change - 0.35 * candidate.confidence, candidate))
            elif candidate.confidence >= 0.25 or error <= max(0.8 * ball.radius, 0.009):
                choices.append((error / gate - 0.15 * candidate.confidence, candidate))
        choices.sort(key=lambda item: item[0])
        if len(choices) > 1 and choices[1][0] - choices[0][0] < 0.20:
            break
        if not choices:
            continue
        observed = choices[0][1]
        dx, dy = _offset(observed.center, last_ball.center)
        velocity = (dx / elapsed, dy / elapsed)
        track.append((later, observed))
        last_frame, last_ball = later, observed
    return track


def _recent_velocity(before: list[FrameObservation], frame: FrameObservation, ball: Ball, incoming: Point) -> Point:
    samples = []
    for earlier in reversed(before):
        offset = frame.time - earlier.time
        if offset > 0.115:
            break
        expected = _project(ball.center, incoming, -offset)
        nearby = [item for item in earlier.balls if _similar_ball_size(ball, item)
                  and dist(item.center, expected) <= max(ball.radius, 0.012)]
        if len(nearby) == 1:
            samples.append((earlier, nearby[0]))
    if len(samples) < 2 or (elapsed := samples[0][0].time - samples[-1][0].time) < 0.025:
        return incoming
    dx, dy = _offset(samples[0][1].center, samples[-1][1].center)
    return dx / elapsed, dy / elapsed


def _foot_distance(player: Player, ball: Ball, foot: Foot) -> float:
    return foot_ball_distance(player.pose, ball, foot)


def _guides_ball(before: list[FrameObservation], players: dict[int, list[Player]], player: Player,
                 ball: Ball, foot: Foot, early: list[tuple[FrameObservation, Player, Ball]]) -> bool:
    # Similar speed and heading can still be a first touch if the visible foot meets and guides the ball.
    ankle, _, toe = FEET[foot]
    landmarks = [(index, point) for index in (toe, ankle)
                 if (point := player.pose.joint(index)) is not None]
    if not landmarks:
        return False
    joint, current = min(landmarks, key=lambda item: dist(item[1], ball.center))
    if dist(current, ball.center) > 0.70 * ball.radius:
        return False
    current_reach = _offset(current, player.hip)
    for frame in reversed(before):
        if not 0.045 <= player.pose.time - frame.time <= 0.15:
            continue
        earlier = _same_player(players[frame.index], player)
        if earlier is None:
            continue
        prior = earlier.pose.joint(joint)
        if prior is None or dist(current_reach, _offset(prior, earlier.hip)) < 0.09 * player.torso:
            continue
        for _, receiver, later_ball in early:
            later_foot = receiver.pose.joint(joint)
            if later_foot is not None and dist(later_foot, later_ball.center) <= later_ball.radius + 0.14 * receiver.torso:
                return True
    return False


def _measure_stance(player: Player, foot: Foot) -> FirstTouchStance:
    pose = player.pose
    shoulder = _joint_center(pose, 11, 12)
    dx, dy = _offset(shoulder, player.hip)
    av, bv = pose.joint(27), pose.joint(28)
    receiving_knee = _knee_bend(pose, 23 if foot == "left" else 24)
    support_knee = _knee_bend(pose, 24 if foot == "left" else 23)
    score = None
    feedback = "Keep your full body and support leg visible at the touch to assess your stance."
    if av is not None and bv is not None and support_knee is not None:
        receiving, support = (av, bv) if foot == "left" else (bv, av)
        # An elevated receiving foot should not increase the player's apparent support base.
        base = (support[0],) if support[1] - receiving[1] > 0.18 * player.torso else (av[0], bv[0])
        hip_offset = abs(player.hip[0] - max(min(base), min(player.hip[0], max(base)))) / player.torso
        balance = max(0.0, 1 - max(0.0, hip_offset - 0.12) / 0.65)
        knee_room = min(1.0, support_knee / 28)
        score = round(60 * balance + 40 * knee_room)
        if balance < 0.7:
            feedback = "Bring your weight closer to your supporting foot as the ball arrives."
        elif knee_room < 0.65:
            feedback = "Keep a slight bend in your supporting knee so you can adjust as the ball arrives."
        else:
            feedback = "Your hips stayed close to your base of support, with room to bend the supporting knee."
    return FirstTouchStance(
        torsoLeanDegrees=round(degrees(atan2(abs(dx), abs(dy))), 1),
        receivingKneeBendDegrees=receiving_knee,
        oppositeKneeBendDegrees=support_knee,
        feetSpacingTorsoLengths=round(dist(av, bv) / player.torso, 2) if av is not None and bv is not None else None,
        qualityScore=score,
        feedback=feedback,
    )


def _knee_bend(pose: FrameObservation, hip_index: int) -> float | None:
    hip, knee, ankle = (pose.joint(index) for index in (hip_index, hip_index + 2, hip_index + 4))
    if hip is None or knee is None or ankle is None:
        return None
    length = dist(hip, knee) * dist(ankle, knee)
    if length <= 1e-8:
        return None
    alignment = _dot(_offset(hip, knee), _offset(ankle, knee)) / length
    return round(180 - degrees(acos(max(-1, min(1, alignment)))), 1)
