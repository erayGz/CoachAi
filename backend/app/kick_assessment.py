from math import dist, radians, sin
from typing import Literal

from .models import ShotBallFlight, ShotMeasurements
from .shot_detection import MAX_TRACK_GAP, ShotContact


KickType = Literal["ground_pass_like", "shot_like", "uncertain"]


def assess_kick(flight: ShotBallFlight | None, measurements: ShotMeasurements | None) -> KickType:
    """Use projected motion as conservative evidence, not as ground speed or a measured trajectory in 3D."""
    if flight is None:
        return "uncertain"

    travel = flight.projectedTravelBallDiameters
    projected_speed = travel / flight.observedSeconds
    projected_rise = travel * sin(radians(flight.imageDirectionDegrees))
    swing = measurements.preContactSwingTorsoLengths if measurements else None
    if projected_speed >= 25 and projected_rise >= 1.25 and swing is not None and swing >= 0.9:
        return "shot_like"
    if projected_speed <= 24 and abs(projected_rise) <= 0.8:
        return "ground_pass_like"
    return "uncertain"


def has_fast_short_release(contact: ShotContact, measurements: ShotMeasurements) -> bool:
    """Use a short, tracked release plus a visible follow-through when no longer trajectory can be measured."""
    if (contact.evidence != "tracked" or not contact.foot_verified or contact.ball.radius <= 0
            or measurements.followThroughTorsoLengths is None or measurements.followThroughTorsoLengths < 1):
        return False
    observed = [(time, ball) for time, ball in contact.outgoing_ball
                if 0 < time - contact.time <= MAX_TRACK_GAP and not ball.motion_only]
    if len(observed) < 2 or observed[-1][1].blurred:
        return False

    last_time, last = observed[-1]
    projected_speed = dist(contact.ball.center, last.center) / (2 * contact.ball.radius * (last_time - contact.time))
    return projected_speed >= 45
