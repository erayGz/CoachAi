from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from enum import IntEnum
from math import dist

from .contact_tracking import (
    FEET, Player, ball_fits_pose, contact_stance_verified, contact_stance_verified_with_support_gap, visible_ball,
    visible_foot_contact,
)
from .contact_tracking import approach_velocity as _approach_velocity, dot as _dot, offset as _offset
from .contact_tracking import joint_center as _joint_center, players_in as _players, same_player as _same_player
from .contact_tracking import similar_ball_size as _similar_ball_size
from .kick_assessment import assess_kick
from .models import PassingAnalysisResponse, PassingReleaseResponse, PassingResult, PassingTargetArrival, PassingTargetResponse
from .pass_ground_motion import gentle_ground_flight, match_gentle_contact
from .shot_detection import (
    Flight, ShotContact, UnscorableShotError, _ball_stays_with_foot, _contact_for_flight,
    _flight_from_contact, _foot_drive, measure_shot,
)
from .shot_tracking import extend_ball_observations, observed_ball_path, summarize_ball_flight
from .shot_vision import Ball, FrameObservation, Point


class PassEvidence(IntEnum):
    NO_BALL = 0
    NO_RELEASE = 1
    CONTROL_TOUCH = 2
    AMBIGUOUS_CONTACT = 3


class ReleaseIssue(IntEnum):
    BALL_PATH = 0
    PLAYER_POSE = 1
    FOOT_CONTACT = 2
    OCCLUDED_CONTACT = 3
    BACKTRACKED_CONTACT = 4
    BACKTRACKED_SHOE_GAP = 5
    BACKTRACKED_SHOE_TURN = 6
    BACKTRACKED_SHOE_UNJOINED = 7
    BACKTRACKED_SHOE_RANKED = 8


class UnverifiedPassError(Exception):
    """A single release could not be verified."""

    def __init__(self, evidence: PassEvidence, release_issue: ReleaseIssue = ReleaseIssue.BALL_PATH):
        self.evidence = evidence
        self.release_issue = release_issue
        release_message = {
            ReleaseIssue.BALL_PATH: "I couldn't follow the same ball through the kick, so I couldn't score this pass. Frame the ball a little closer and keep it visible just before and after the kick.",
            ReleaseIssue.PLAYER_POSE: "I couldn't measure the player's pose around the possible release, so I couldn't score this pass. Film a little closer and keep the whole player, both feet, and the ball in frame.",
            ReleaseIssue.FOOT_CONTACT: "I couldn't link the ball's movement to a clear foot contact, so I couldn't score this pass. Keep the kicking foot and the ball visible together around the kick.",
            ReleaseIssue.OCCLUDED_CONTACT: "I matched the ball on both sides of the gap and compared its direction and speed. I couldn't tie that movement to a clear foot contact, so I left the pass unscored.",
            ReleaseIssue.BACKTRACKED_CONTACT: "I traced the outgoing ball back through nearby frames. I couldn't confirm the same foot at contact across those frames, so I left the pass unscored.",
            ReleaseIssue.BACKTRACKED_SHOE_GAP: "I traced the outgoing ball back and matched a moving patch near it in neighboring frames. I couldn't connect that movement to the ball's turn, so I left the pass unscored.",
            ReleaseIssue.BACKTRACKED_SHOE_TURN: "I traced the outgoing ball back and found nearby movement consistent with its turn. The foot contact is still unclear, so I left the pass unscored.",
            ReleaseIssue.BACKTRACKED_SHOE_UNJOINED: "I followed a visible shoe backward and traced the outgoing ball. I couldn't join the shoe tracks around the possible touch, so I left the pass unscored.",
            ReleaseIssue.BACKTRACKED_SHOE_RANKED: "I compared the visible shoes and checked the best match against the ball's turn. I couldn't verify foot contact, so I left the pass unscored.",
        }[release_issue]
        super().__init__({
            PassEvidence.NO_BALL: "I couldn't reliably detect the ball in this clip, so I couldn't score the pass. Film a little closer and use good light so the ball is easy to see.",
            PassEvidence.NO_RELEASE: release_message,
            PassEvidence.CONTROL_TOUCH: "I couldn't tell if the ball was passed or stayed under the player's control. Film one pass and keep recording until the ball has clearly moved away.",
            PassEvidence.AMBIGUOUS_CONTACT: "I found more than one possible contact, so I couldn't tell which to score. Trim the clip to one pass and keep the passer and ball in view.",
        }[evidence])

    @property
    def priority(self) -> tuple[PassEvidence, ReleaseIssue]:
        return self.evidence, self.release_issue


@dataclass(frozen=True)
class TargetZone:
    center: Point
    radius: float
    time: float


@dataclass(frozen=True)
class PassCandidate:
    cost: float
    contact: ShotContact
    passer: Player
    result: PassingResult


def find_single_pass(
    frames: list[FrameObservation], *, recover_flight: bool = False, use_frame_edges: bool = True,
    target: TargetZone | None = None, contact_window: tuple[float, float] | None = None, gentle_only: bool = False,
) -> PassingResult:
    frames = [replace(frame, balls=tuple(ball for ball in frame.balls if visible_ball(ball)))
              for frame in frames]
    if not any(frame.balls for frame in frames):
        raise UnverifiedPassError(PassEvidence.NO_BALL)
    times = [frame.time for frame in frames]
    frame_indices = {frame.time: frame.index for frame in frames}
    players = {frame.time: _players(frame) for frame in frames}
    found: list[PassCandidate] = []
    control_touch = False
    release_issue = ReleaseIssue.BALL_PATH
    for index, anchor in enumerate(frames):
        if not anchor.balls:
            continue
        if contact_window is not None and not contact_window[0] - 0.12 <= anchor.time <= contact_window[1]:
            continue
        before = frames[bisect_left(times, anchor.time - 0.22, 0, index):index]
        after = frames[index + 1:bisect_right(times, anchor.time + 0.44, index + 1)]
        for ball in anchor.balls:
            velocity = _approach_velocity(before, anchor.time, ball)
            sparse = velocity is None and (recover_flight or contact_window is not None)
            if sparse:
                velocity = _sparse_approach(before, anchor.time, ball)
            if velocity is None:
                continue
            spares = [other for other in anchor.balls if other is not ball]
            flight = (gentle_ground_flight(anchor, ball, velocity, spares, after) if gentle_only
                      else _flight_from_contact(anchor, ball, velocity, spares, after, recover_flight=recover_flight))
            if flight is None and contact_window is not None and not gentle_only:
                flight = _soft_redirection(anchor, ball, velocity, after)
            if flight is None or not flight.outgoing:
                continue
            if len(flight.outgoing) < 2 and (flight.evidence != "short-flight" or not use_frame_edges):
                continue
            near_contact = times[bisect_left(times, flight.start - 0.045):bisect_right(times, flight.end + 0.045)]
            near_feet = [[player for player in players[when]
                          if player.foot_distance(flight.ball) <= flight.ball.radius + 0.20 * player.torso]
                         for when in near_contact]
            passer = min((nearby[0] for nearby in near_feet if len(nearby) == 1),
                         key=lambda player: player.foot_distance(flight.ball), default=None)
            if passer is None:
                # Only blame a missing pose or foot match when there is a connected ball path to match against.
                observed_path = extend_ball_observations(after, list(flight.outgoing), until=flight.end + 0.19)
                if _connected_departure(observed_path):
                    issue = ReleaseIssue.FOOT_CONTACT if players[anchor.time] else ReleaseIssue.PLAYER_POSE
                    release_issue = max(release_issue, issue)
                continue
            if not ball_fits_pose(flight.ball, passer.torso):
                # The ball is oversized for this nearby pose, commonly because only part of the player was tracked.
                release_issue = max(release_issue, ReleaseIssue.PLAYER_POSE)
                continue
            start = bisect_left(times, flight.start - 0.24)
            end = bisect_right(times, flight.end + 0.45)
            poses = [role.pose for when in times[start:end] if (role := _same_player(players[when], passer)) is not None]
            departure = flight.outgoing[0][0]
            kick = (match_gentle_contact(poses, flight) if gentle_only
                    else _contact_for_flight(poses, flight, recover_flight=recover_flight))
            if kick is None:
                release_issue = ReleaseIssue.FOOT_CONTACT
                continue
            cost, contact = kick
            if gentle_only:
                outgoing = tuple((time, sample) for time, sample in flight.outgoing if time > contact.time)
                if len(outgoing) < 2:
                    continue
                contact = replace(contact, outgoing_ball=outgoing)
                flight = flight._replace(ball=contact.ball, outgoing=outgoing)
                departure = outgoing[0][0]
            if contact.frame.time > departure or (contact.frame.time == departure and contact_window is None):
                # The highest pose match can be a follow-through frame. Keep the same foot when retrying the contact.
                ordered = _contact_for_flight(poses, flight, recover_flight=recover_flight, pose_before=departure)
                if ordered is not None and ordered[1].foot == contact.foot and (
                    contact.frame.time > departure
                    or visible_foot_contact(ordered[1].frame, ordered[1].ball, contact.foot, passer.torso)
                ):
                    contact = ordered[1]
                elif contact.frame.time > departure:
                    release_issue = ReleaseIssue.FOOT_CONTACT
                    continue
            visible_contact = visible_foot_contact(contact.frame, contact.ball, contact.foot, passer.torso)
            if visible_contact and contact.frame.time == departure:
                # The first moving observation can still touch the foot. Use the first clear observation after it.
                departure = next((time for time, sample in flight.outgoing if time > contact.frame.time
                                  and _dot(_offset(sample.center, contact.ball.center), contact.direction)
                                  >= contact.ball.radius), departure)
            contact_verified = visible_contact and contact.frame.time < departure
            if gentle_only and not contact_verified:
                continue
            if contact_verified:
                contact = replace(contact, time=contact.frame.time)
            if contact_window is not None and not contact_window[0] <= contact.time <= contact_window[1]:
                continue
            if _foot_drive(poses, contact.foot, (flight.start + flight.end) / 2, contact.direction) < 0.14 * passer.torso:
                release_issue = ReleaseIssue.FOOT_CONTACT
                continue
            path = extend_ball_observations(frames[index + 1:], list(flight.outgoing), until=contact.time + 1.55)
            regional_recovery = recover_flight and contact_window is None
            if (regional_recovery or sparse or flight.evidence == "occluded") and not _connected_departure(path):
                continue
            if (sparse or flight.evidence == "occluded") and not _visible_finish(poses, contact):
                release_issue = ReleaseIssue.FOOT_CONTACT
                continue
            stays_close = (not _visible_gentle_separation(players, path, contact, passer) if gentle_only
                           else _ball_stays_with_foot(poses, contact))
            if (_is_settling_touch(flight, velocity, passer.torso) or stays_close
                    or _retains_ball(times, players, path, contact, passer)):
                control_touch = True
                continue
            result = _pass_result(
                frames, times, players, path, contact, passer, poses, target, contact_verified,
                departure, frame_indices, flight_frames=frames[index + 1:],
            )
            limited_evidence = 0.20 if sparse or flight.evidence != "tracked" else 0
            found.append(PassCandidate(cost + limited_evidence, contact, passer, result))

    if not found:
        raise UnverifiedPassError(PassEvidence.CONTROL_TOUCH if control_touch else PassEvidence.NO_RELEASE, release_issue)
    best = min(found, key=lambda candidate: candidate.cost)
    if any((gentle_only or candidate.cost - best.cost <= 0.25) and not _same_contact(best, candidate)
           for candidate in found):
        raise UnverifiedPassError(PassEvidence.AMBIGUOUS_CONTACT)
    # For the same event, prefer a visible contact over a later pose inferred from the ball path.
    result = min((candidate for candidate in found if candidate.result.contactVerified and _same_contact(best, candidate)),
                 key=lambda candidate: candidate.cost, default=best).result
    return result.model_copy(update={"secondPlayerDetected": second_player_visible(frames, result.contactTimeSeconds)})


def build_pass_from_neighboring_contact(
    frames: list[FrameObservation], contact: ShotContact, passer: Player, target: TargetZone | None,
) -> PassingResult | None:
    times = [frame.time for frame in frames]
    players = {frame.time: _players(frame) for frame in frames}
    path = extend_ball_observations(frames, list(contact.outgoing_ball), until=contact.time + 1.55)
    poses = [role.pose for frame in frames if abs(frame.time - contact.time) <= 0.32
             if (role := _same_player(players[frame.time], passer)) is not None]
    if _ball_stays_with_foot(poses, contact):
        return None
    result = _pass_result(
        frames, times, players, path, contact, passer, poses, target, True,
        path[0][0], {frame.time: frame.index for frame in frames}, flight_frames=frames,
    )
    return result.model_copy(update={"contactEvidence": "neighboring_frames"})


def _pass_result(
    frames: list[FrameObservation], times: list[float], players: dict[float, list[Player]],
    path: list[tuple[float, Ball]], contact: ShotContact, passer: Player,
    poses: list[FrameObservation], target: TargetZone | None, contact_verified: bool,
    departure: float, frame_indices: dict[float, int], *, flight_frames: list[FrameObservation],
) -> PassingResult:
    reception = _find_reception(frames, times, players, path, contact, passer)
    target_hit = _find_target_arrival(path, contact, frame_indices, target)
    outgoing = observed_ball_path(flight_frames, contact)
    ball_flight = summarize_ball_flight(outgoing)
    try:
        mechanics = measure_shot(poses, contact)
    except UnscorableShotError:
        mechanics = None
    support_foot_gap_verified = False
    if (contact_verified and mechanics is not None and not mechanics.stanceVerified
            and mechanics.plantFootDistanceTorsoLengths is not None):
        support_foot = "left" if contact.foot == "right" else "right"
        support_foot_gap_verified = contact_stance_verified_with_support_gap(poses, contact.frame, FEET[support_foot])
        if support_foot_gap_verified:
            mechanics = mechanics.model_copy(update={"stanceVerified": True})
    torso_verified = (
        contact_verified and mechanics is not None
        and (mechanics.stanceVerified or contact_stance_verified(poses, contact.frame, ()))
    )
    shot_like = not contact_verified and assess_kick(ball_flight, mechanics) == "shot_like"
    evidence = dict(
        contactTimeSeconds=round(contact.time, 3), contactFrameIndex=contact.frame.index,
        departureTimeSeconds=round(departure, 3), departureFrameIndex=frame_indices[departure],
        contactVerified=contact_verified, kickingFoot=contact.foot, ballFlight=ball_flight,
        departureTrace=tuple((time, ball.center, ball.radius) for time, ball in outgoing if time >= departure),
        passerReference=(passer.hip, passer.torso),
        passingMechanics=mechanics if contact_verified else None, targetArrival=target_hit,
        torsoPoseVerified=torso_verified,
        supportFootGapVerified=support_foot_gap_verified,
        actionAssessment="shot_like" if shot_like else None, initialPathStraightness=_path_straightness(path, contact),
    )
    if reception is not None:
        arrival, samples = reception
        return PassingAnalysisResponse(**evidence, receptionTimeSeconds=round(arrival, 3),
                                       receptionFrameIndex=frame_indices[arrival], trackedBallSamples=samples)
    if target_hit is not None:
        return PassingTargetResponse(**evidence, trackedBallSamples=len(path))
    return PassingReleaseResponse(**evidence, trackedBallSamples=len(path))


def _same_contact(first: PassCandidate, second: PassCandidate) -> bool:
    return (
        abs(first.contact.time - second.contact.time) <= 0.14
        and first.contact.foot == second.contact.foot
        and dist(first.passer.hip, second.passer.hip) <= max(0.035, 0.55 * first.passer.torso)
        and dist(first.contact.ball.center, second.contact.ball.center) <= max(0.02, 2 * first.contact.ball.radius)
    )


def _sparse_approach(before: list[FrameObservation], when: float, ball: Ball) -> Point | None:
    # A short pose-led retry may have only one preceding observation of the same ball.
    for frame in reversed(before):
        elapsed = when - frame.time
        if elapsed < 0.045:
            continue
        if elapsed > 0.14:
            break
        nearby = [other for other in frame.balls
                  if _similar_ball_size(ball, other) and dist(ball.center, other.center) <= max(2 * ball.radius, 0.018)]
        if len(nearby) == 1:
            previous = nearby[0].center
            return (ball.center[0] - previous[0]) / elapsed, (ball.center[1] - previous[1]) / elapsed
    return None


def _connected_departure(path: list[tuple[float, Ball]]) -> bool:
    # Inferred contacts need reliable departure evidence to compensate for the missing ball frames.
    return len(path) >= 3 and all(second[0] - first[0] <= 0.095 for first, second in zip(path[:2], path[1:3]))


def _visible_finish(poses: list[FrameObservation], contact: ShotContact) -> bool:
    ankle, _, toe = FEET[contact.foot]
    return any(0.025 <= frame.time - contact.time <= 0.13
               and _joint_center(frame, ankle, toe) is not None for frame in poses)


def _visible_gentle_separation(
    players: dict[float, list[Player]], path: list[tuple[float, Ball]], contact: ShotContact, passer: Player,
) -> bool:
    separated = []
    for when, ball in path:
        if not 0.10 <= when - contact.time <= 0.45:
            continue
        role = _same_player(players[when], passer)
        if (role is not None and role.foot_distance(ball) > ball.radius + 0.07 * role.torso
                and _dot(_offset(ball.center, contact.ball.center), contact.direction) >= 1.65 * contact.ball.radius):
            separated.append(when)
    return any(0.025 <= second - first <= 0.10 for first, second in zip(separated, separated[1:]))


def _soft_redirection(
    anchor: FrameObservation, ball: Ball, incoming: Point, following: list[FrameObservation],
) -> Flight | None:
    # A gentle redirect can stay within the old path's tolerance for its first frame.
    speed = dist(incoming, (0, 0))
    if speed < 0.08:
        return None
    outgoing = []
    last_time, previous = anchor.time, ball
    for frame in following:
        if frame.time - last_time > 0.085 or frame.time - anchor.time > 0.20:
            break
        nearby = [other for other in frame.balls
                  if _similar_ball_size(ball, other) and dist(previous.center, other.center) <= max(ball.radius, 0.016)]
        if len(nearby) > 1:
            return None
        if not nearby:
            continue
        current = nearby[0]
        step = _offset(current.center, previous.center)
        if _dot(step, incoming) >= 0:
            return None
        outgoing.append((frame.time, current))
        last_time, previous = frame.time, current
        travel = _offset(current.center, ball.center)
        distance = dist(current.center, ball.center)
        if len(outgoing) >= 3 and distance >= max(0.85 * ball.radius, 0.012, 0.70 * speed * (frame.time - anchor.time)):
            direction = travel[0] / distance, travel[1] / distance
            if _dot(direction, incoming) > -0.65 * speed:
                return None
            return Flight(anchor.time, outgoing[0][0], ball, direction, "tracked", tuple(outgoing))
    return None


def _is_settling_touch(flight: Flight, incoming: Point, torso: float) -> bool:
    if len(flight.outgoing) < 2:
        return False
    first_time, first = flight.outgoing[0]
    next_time, next_ball = flight.outgoing[1]
    incoming_speed = dist(incoming, (0, 0))
    outgoing_speed = dist(first.center, next_ball.center) / (next_time - first_time)
    ball_travel = dist(flight.ball.center, next_ball.center)
    return (incoming_speed >= max(1.2 * torso, 0.10)
            and outgoing_speed <= 0.75 * incoming_speed
            and ball_travel < max(4 * flight.ball.radius, 0.36 * torso))


def _retains_ball(
    times: list[float], players: dict[float, list[Player]], path: list[tuple[float, Ball]],
    contact: ShotContact, passer: Player,
) -> bool:
    # Follow the same player's position across frames; a stationary reference loses a running dribbler.
    outgoing = dict(path)
    last_seen = contact.frame.time
    close_since = None
    pursuit_since = None
    initial_hip = passer.hip
    for when in times[bisect_right(times, last_seen):bisect_right(times, contact.time + 0.55)]:
        if when - last_seen > 0.10:
            break
        current = _same_player(players[when], passer)
        if current is None:
            continue
        passer, last_seen = current, when
        ball = outgoing.get(when)
        if ball is None or when - contact.time < 0.11:
            continue
        foot_distance = current.foot_distance(ball)
        advance = _dot(_offset(current.hip, initial_hip), contact.direction)
        if foot_distance > ball.radius + 0.35 * current.torso or advance < 0.20 * current.torso:
            close_since = None
        elif close_since is None:
            close_since = when
        elif when - close_since >= 0.065:
            return True

        # A player may push the ball farther on a take-on and still chase it immediately.
        travel = _dot(_offset(ball.center, contact.ball.center), contact.direction)
        if (foot_distance <= ball.radius + 1.15 * current.torso
                and advance >= max(0.35 * current.torso, 0.21 * travel)):
            if pursuit_since is None or when - pursuit_since > 0.13:
                pursuit_since = when
            elif when - pursuit_since >= 0.065:
                return True
    return False


def _find_target_arrival(
    path: list[tuple[float, Ball]], contact: ShotContact, frame_indices: dict[float, int], target: TargetZone | None,
) -> PassingTargetArrival | None:
    if target is None or len(path) < 3 or dist(target.center, contact.ball.center) <= target.radius + 2 * contact.ball.radius:
        return None
    when, ball = min(path, key=lambda sample: abs(sample[0] - target.time))
    if when - contact.time < 0.15 or abs(when - target.time) > 0.06 or dist(ball.center, target.center) > target.radius:
        return None
    return PassingTargetArrival(timeSeconds=round(when, 3), frameIndex=frame_indices[when])


def _path_straightness(path: list[tuple[float, Ball]], contact: ShotContact) -> float | None:
    points = [ball.center for when, ball in path if when - contact.time <= 0.45]
    if len(points) < 4:
        return None
    travel = sum(dist(first, second) for first, second in zip(points, points[1:]))
    if travel < 2 * contact.ball.radius:
        return None
    return min(1.0, dist(points[0], points[-1]) / travel)


def second_player_visible(frames: list[FrameObservation], contact_time: float) -> bool:
    for frame in frames:
        if contact_time - 0.15 <= frame.time <= contact_time + 1.55:
            pair = _players(frame)
            if len(pair) == 2 and dist(pair[0].hip, pair[1].hip) >= 0.09:
                return True
    return False


def _find_reception(
    frames: list[FrameObservation], times: list[float], players: dict[float, list[Player]],
    path: list[tuple[float, Ball]], contact: ShotContact, passer: Player,
) -> tuple[float, int] | None:
    # A different player can first become visible after the kick.
    seen_with_passer = []
    for when in times[bisect_left(times, contact.time - 0.08):bisect_right(times, path[-1][0])]:
        pair = players[when]
        sender = _same_player(pair, passer)
        if sender is not None:
            seen_with_passer.extend((when, other) for other in pair if dist(sender.hip, other.hip) >= 0.09)
    for index, (when, ball) in enumerate(path[2:], start=2):
        if when - contact.time < 0.15 or dist(ball.center, contact.ball.center) < max(0.075, 6 * ball.radius):
            continue
        pair = players[when]
        sender = _same_player(pair, passer)
        receivers = [player for player in pair if player is not sender and player.near_feet(ball) and any(
            seen_at <= when and _same_player(pair, known, passer) is player for seen_at, known in seen_with_passer
        )]
        if len(receivers) != 1 or (sender is not None and sender.near_feet(ball)):
            continue
        role = receivers[0]
        # Require the visible incoming ball to slow near the same recipient.
        earlier_time, earlier_ball = path[index - 2]
        incoming = dist(ball.center, earlier_ball.center) / (when - earlier_time)
        controlled_speed = 0.45 * incoming
        radius = max(1.55 * ball.radius, 0.009)
        # A player can cushion the ball into their stride while staying close to it.
        if any(dist(later_ball.center, ball.center) > max(radius, controlled_speed * (later_time - when))
               for later_time, later_ball in path[index + 1:]
               if later_time - when <= 0.12):
            continue
        control_samples = 0
        for frame in frames[bisect_left(times, when + 0.06):bisect_right(times, when + 0.16)]:
            current = _same_player(players[frame.time], role, passer)
            if current is None:
                continue
            controlled_travel = controlled_speed * (frame.time - when)
            nearby = [candidate for candidate in frame.balls if 0.55 <= candidate.radius / ball.radius <= 1.65
                      and dist(candidate.center, ball.center) <= controlled_travel]
            if len(nearby) == 1 and current.near_feet(nearby[0]):
                control_samples += 1
        if control_samples >= 2:
            return when, index + 1 + control_samples
    return None
