import asyncio
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import cv2
from fastapi import HTTPException, UploadFile
from starlette.datastructures import Headers

from app.main import analyze_shooting
from app.kick_assessment import assess_kick, has_fast_short_release
from app.models import ShotBallFlight, VideoMetadata
from app.shot_detection import ShotContact, UnscorableShotError, _ball_stays_with_foot, _closest_foot, _unique_foot_crossing, find_single_contact, measure_shot
from app.shot_recovery import _candidate_regions, _flight_regions, _foot_regions
from app.shot_short_release import recover_short_release
from app.shot_tracking import _foot_can_reach_ball, observe_ball_flight, track_local_contact
from app.shot_vision import Ball, FrameObservation, ShotVisionError, _observe_frame
from app.video_processing import VideoTimeline, extract_video_timeline


def observations(strikes=(45,), with_ball=True, with_support_foot=True, people=1):
    frames = []
    for index in range(120):
        contact = min(strikes, key=lambda strike: abs(index - strike))
        offset = index - contact
        kick_x = 0.44 if offset < 0 else 0.535 + min(offset, 9) * 0.008
        joints = [None] * 33
        joints[11], joints[12] = (0.48, 0.18), (0.50, 0.18)
        joints[23], joints[24] = (0.46, 0.335), (0.48, 0.335)
        if with_support_foot:
            joints[25] = (0.46, 0.41)
            joints[27], joints[29], joints[31] = (0.46, 0.48), (0.45, 0.50), (0.49, 0.50)
        joints[26] = ((0.48 + kick_x) / 2, 0.41)
        joints[28], joints[32] = (kick_x, 0.49), (kick_x + 0.004, 0.49)
        balls = (Ball((0.54 + max(0, min(offset, 9)) * 0.03, 0.49), 0.012),) if with_ball else ()
        count = people if 2 <= abs(offset) <= 6 else 1
        frames.append(FrameObservation(index, index / 30, tuple(joints) if count == 1 else (), balls, count, 0.9))
    return frames


def upload() -> UploadFile:
    return UploadFile(BytesIO(b"fixture"), filename="shot.mp4", headers=Headers({"content-type": "video/mp4"}))


def one_outgoing_observation():
    frames = []
    for frame in observations():
        if frame.index <= 45:
            frames.append(frame)
            continue
        joints = list(frame.joints)
        x = 0.56 + 0.03 * min(frame.index - 46, 9)
        joints[28], joints[32] = (x, 0.49), (x + .004, 0.49)
        balls = (Ball((.68, .49), .012, blurred=True),) if frame.index == 47 else ()
        frames.append(replace(frame, joints=tuple(joints), balls=balls))
    return frames


class ShotDetectionTests(unittest.TestCase):
    def test_short_flight_favors_foot_swinging_through_ball_over_nearby_plant(self):
        source = observations()[43:48]
        ball = Ball((0.54, 0.49), 0.025)
        swinging = (0.43, 0.48, 0.56, 0.63, 0.66)
        planted = (0.48, 0.54, 0.54, 0.542, 0.56)
        for foot, ankle, toe, plant_ankle, plant_toe in (("left", 27, 31, 28, 32), ("right", 28, 32, 27, 31)):
            with self.subTest(foot=foot):
                frames = []
                for frame, swing, plant in zip(source, swinging, planted):
                    joints = list(frame.joints)
                    joints[ankle], joints[toe] = (swing - 0.004, 0.49), (swing, 0.49)
                    joints[plant_ankle], joints[plant_toe] = (plant - 0.004, 0.49), (plant, 0.49)
                    frames.append(replace(frame, joints=tuple(joints)))
                match = _closest_foot(frames, frames[2].time, frames[3].time, ball, (1.0, 0.0), "short-flight")
                self.assertIsNotNone(match)
                self.assertEqual(match[1].foot, foot)
                self.assertEqual(match[1].frame.index, 45)

    def test_distinguishes_ground_touch_from_ball_that_leaves_the_foot(self):
        frames = observations()
        strike = frames[45]
        contact = ShotContact(strike.time, "right", strike, Ball((0.54, 0.49), 0.02), (1, 0))
        controlled = []
        for frame in frames[47:50]:
            center = (0.54 + 0.014 * (frame.index - 45), 0.49)
            joints = list(frame.joints)
            joints[28] = joints[32] = (center[0] - 0.014, center[1])
            controlled.append(replace(frame, joints=tuple(joints), balls=(Ball(center, 0.02),)))
        self.assertTrue(_ball_stays_with_foot(controlled, contact))
        self.assertFalse(_ball_stays_with_foot(frames[46:53], contact))

    def test_detects_contact_and_returns_three_measurements(self):
        frames = observations()
        shot = find_single_contact(frames)
        measured = measure_shot(frames, shot)
        self.assertEqual(measured.kickingFoot, "right")
        self.assertAlmostEqual(measured.contactTimeSeconds, 1.5, delta=0.04)
        self.assertAlmostEqual(measured.plantFootDistanceTorsoLengths, 0.45, delta=0.02)
        self.assertGreater(measured.torsoTiltDegrees, 0)
        self.assertGreater(measured.followThroughTorsoLengths, 0.30)
        self.assertGreater(measured.preContactSwingTorsoLengths, 0.5)

    def test_measures_the_confirmed_ball_path_and_limits_short_tracks(self):
        frames = observations()
        contact = find_single_contact(frames)
        flight = observe_ball_flight(frames, contact)
        self.assertGreaterEqual(flight.sampleCount, 3)
        self.assertAlmostEqual(flight.imageDirectionDegrees, 0)
        self.assertGreater(flight.projectedTravelBallDiameters, 3)
        self.assertIsNone(observe_ball_flight(frames[:47], replace(contact, outgoing_ball=contact.outgoing_ball[:1])))

    def test_follow_through_uses_body_motion_independent_of_ball_direction(self):
        frames = observations()
        contact = find_single_contact(frames)
        measured = measure_shot(frames, contact)
        unchanged_pose = measure_shot(frames, replace(contact, direction=(0, 1)))
        self.assertEqual(measured, unchanged_pose)
        self.assertGreater(measured.followThroughTorsoLengths, 0)

    def test_leaves_obscured_support_foot_unmeasured(self):
        frames = observations(with_support_foot=False)
        measured = measure_shot(frames, find_single_contact(frames))
        self.assertIsNone(measured.plantFootDistanceTorsoLengths)
        self.assertIsNotNone(measured.followThroughTorsoLengths)

    def test_rejects_shot_without_a_ball(self):
        with self.assertRaisesRegex(UnscorableShotError, "ball was not detected"):
            find_single_contact(observations(with_ball=False))

    def test_accepts_ball_already_rolling_before_contact(self):
        frames = observations()
        for index in range(45):
            frame = frames[index]
            frames[index] = replace(frame, balls=(Ball((0.54 + (index - 45) * 0.003, 0.49), 0.012),))
        self.assertAlmostEqual(find_single_contact(frames).time, 1.5, delta=0.04)

    def test_accepts_one_departure_sample_when_ball_clearly_exits(self):
        for exit_x, expected_exit in ((0.96, True), (0.82, False)):
            with self.subTest(exit_x=exit_x):
                frames = observations()
                for index, frame in enumerate(frames):
                    joints = tuple((point[0] + 0.13, point[1]) if point is not None else None for point in frame.joints)
                    balls = ()
                    if index <= 46:
                        balls = (Ball((0.67 if index < 46 else exit_x, 0.49), 0.012),)
                    frames[index] = replace(frame, joints=joints, balls=balls)
                if expected_exit:
                    contact = find_single_contact(frames)
                    self.assertTrue(contact.limited_ball_track)
                    self.assertAlmostEqual(contact.time, 1.5, delta=0.04)
                    self.assertIsNotNone(measure_shot(frames, contact).followThroughTorsoLengths)
                    for index, frame in enumerate(frames):
                        joints = list(frame.joints)
                        joints[28] = joints[32] = (0.67, 0.49)
                        frames[index] = replace(frame, joints=tuple(joints))
                with self.assertRaisesRegex(UnscorableShotError, "could not verify"):
                    find_single_contact(frames)

    def test_ignores_two_balls_that_never_move(self):
        balls = (Ball((0.54, 0.49), 0.012), Ball((0.80, 0.49), 0.012))
        frames = [replace(frame, balls=balls) for frame in observations()]
        with self.assertRaisesRegex(UnscorableShotError, "could not verify how the ball moved"):
            find_single_contact(frames)

    def test_selects_the_last_contact_between_two_balls(self):
        frames = []
        first = observations(strikes=(30,))
        second = observations(strikes=(90,))
        for earlier, later in zip(first, second):
            other = later.balls[0]
            second_ball = replace(other, center=(other.center[0] - 0.24, other.center[1]))
            joints = earlier.joints
            if earlier.index >= 60:
                joints = tuple((point[0] - 0.24, point[1]) if point else None for point in later.joints)
            frames.append(replace(earlier, joints=joints, balls=(*earlier.balls, second_ball)))
        hit = find_single_contact(frames)
        self.assertAlmostEqual(hit.time, 3, delta=0.04)
        self.assertAlmostEqual(hit.ball.center[0], 0.30, delta=0.02)

    def test_local_recovery_can_link_a_consistent_flight_after_missing_frames(self):
        flight = {47: (0.575, 0.49), 50: (0.621, 0.526), 51: (0.637, 0.533)}
        frames = [replace(frame, balls=(Ball(flight[frame.index], 0.012, 0.12),) if frame.index in flight else ())
                  if frame.index >= 45 else frame for frame in observations()]
        with self.assertRaises(UnscorableShotError):
            find_single_contact(frames)
        hit = find_single_contact(frames, recover_flight=True)
        self.assertAlmostEqual(hit.time, 1.5, delta=0.06)
        self.assertEqual(hit.foot, "right")
        self.assertTrue(hit.limited_ball_track)
        self.assertIsNone(measure_shot(frames, hit).followThroughTorsoLengths)

        # A candidate flying nearby cannot validate contact if the original ball is still visible at rest.
        with_static_ball = [replace(frame, balls=(Ball((0.54, 0.49), 0.012), *frame.balls)) if frame.index >= 45 else frame
                            for frame in frames]
        with self.assertRaises(UnscorableShotError):
            find_single_contact(with_static_ball, recover_flight=True)

    def test_links_motion_after_a_detection_gap_without_adopting_a_spare_ball(self):
        spare = Ball((0.82, 0.53), 0.012)
        frames = []
        for frame in observations()[33:57]:
            balls = (spare,)
            if frame.index <= 43:
                balls += frame.balls
            elif frame.index >= 47:
                balls += (replace(frame.balls[0], confidence=0, motion_only=True),)
            frames.append(replace(frame, balls=balls))
        contact = track_local_contact(frames, 1.5)
        self.assertIsNotNone(contact)
        self.assertAlmostEqual(contact.time, 1.5, delta=0.04)
        self.assertEqual(contact.foot, "right")
        self.assertEqual(contact.ball.center, (0.54, 0.49))
        self.assertTrue(contact.limited_ball_track)
        without_seed = [replace(frame, balls=tuple(ball for ball in frame.balls
                                                 if ball.motion_only or ball == spare)) for frame in frames]
        self.assertIsNone(track_local_contact(without_seed, 1.5))

    def test_motion_recovery_skips_flights_for_balls_outside_kicking_reach(self):
        background_ball = Ball((0.18, 0.18), 0.012, confidence=0.9)
        frames = [replace(frame, balls=(background_ball,)) for frame in observations()[33:57]]
        with patch("app.shot_tracking.flight_tracks") as flights:
            self.assertIsNone(track_local_contact(frames, 1.5))
        flights.assert_not_called()

    def test_motion_recovery_keeps_a_possible_between_frame_contact(self):
        ball = Ball((0.54, 0.49), 0.012)
        frames = []
        for frame, x in zip(observations(with_support_foot=False)[45:47], (0.45, 0.63)):
            joints = list(frame.joints)
            joints[28] = joints[32] = (x, 0.49)
            frames.append(replace(frame, joints=tuple(joints)))
        self.assertTrue(all(not _foot_can_reach_ball([frame], ball) for frame in frames))
        self.assertTrue(_foot_can_reach_ball(frames, ball))

    def test_outgoing_ball_seeds_a_shooter_crop_when_wide_pose_is_missing(self):
        frames = [replace(frame, joints=(), person_count=0) for frame in observations()[48:54]]
        regions = _flight_regions(frames)
        self.assertTrue(any(region.start < 1.5 < region.end for region, _ in regions))

    def test_local_crossing_retains_contact_time_and_uses_nearby_complete_pose(self):
        frames = observations()[44:47]
        exact = frames[1]
        joints = list(exact.joints)
        joints[29] = joints[31] = None
        frames[1] = replace(exact, joints=tuple(joints))
        crossing = ShotContact(1.498, "right", frames[1], exact.balls[0], (1, 0), "occluded")
        with patch("app.shot_detection._interpolated_foot", side_effect=[None, (0.1, crossing)]):
            _, hit = _unique_foot_crossing(frames, 1.48, 1.52, crossing.ball, crossing.direction)
        self.assertEqual(hit.time, crossing.time)
        self.assertEqual(hit.frame.index, 44)
        self.assertIsNotNone(measure_shot(frames, hit).plantFootDistanceTorsoLengths)

    def test_foot_motion_seeds_a_rescan_without_a_top_candidate(self):
        frames = observations(with_ball=False)
        self.assertEqual(_candidate_regions(frames), [])
        regions = _foot_regions(frames)
        self.assertTrue(any(region.start < 1.5 < region.end for region, _ in regions))
        with self.assertRaises(UnscorableShotError):
            find_single_contact(frames, recover_flight=True)

    def test_merges_two_pose_estimates_over_the_same_feet(self):
        def pose(offset):
            return [SimpleNamespace(x=0.45 + offset, y=0.60, visibility=0.9) for _ in range(33)]

        same_feet = _observe_frame(0, 0, (500, 700), [pose(0), pose(0.015)], [])
        separate_feet = _observe_frame(0, 0, (500, 700), [pose(0), pose(0.2)], [])
        self.assertEqual(same_feet.person_count, 1)
        self.assertEqual(separate_feet.person_count, 2)

    def test_rejects_two_strikes_or_two_players(self):
        cases = [(observations(strikes=(30, 90)), "More than one possible strike"),
                 (observations(people=2), "More than one player")]
        for frames, message in cases:
            with self.subTest(message=message), self.assertRaisesRegex(UnscorableShotError, message):
                find_single_contact(frames)


class VideoTimelineTests(unittest.TestCase):
    def scan(self, presentation_times_ms, nominal_fps):
        times = iter(presentation_times_ms)
        values = {
            cv2.CAP_PROP_FPS: nominal_fps,
            cv2.CAP_PROP_FRAME_WIDTH: 1280,
            cv2.CAP_PROP_FRAME_HEIGHT: 720,
            cv2.CAP_PROP_FRAME_COUNT: 1000,
        }
        capture = Mock()

        def grab():
            time = next(times, None)
            values[cv2.CAP_PROP_POS_MSEC] = time
            return time is not None

        capture.grab.side_effect = grab
        capture.get.side_effect = values.__getitem__
        with patch("app.video_processing.cv2.VideoCapture", return_value=capture):
            timeline = extract_video_timeline("edited.mov")
        capture.release.assert_called_once_with()
        return timeline

    def test_uses_played_frames_and_variable_presentation_times(self):
        timeline = self.scan([800, 840, 880, 940, 980], nominal_fps=17)
        self.assertEqual(timeline.metadata.frameCount, 5)
        self.assertEqual(timeline.metadata.durationSeconds, 0.22)
        self.assertEqual([frame.timestampSeconds for frame in timeline.sample_frames()], [0, .04, .08, .14, .18])

    def test_uses_decoded_count_when_timestamps_are_unavailable(self):
        timeline = self.scan([0] * 30, nominal_fps=30)
        self.assertEqual(timeline.metadata.durationSeconds, 1)
        self.assertEqual(timeline.metadata.frameCount, 30)
        self.assertAlmostEqual(timeline.frame_times[-1], 29 / 30)

    def test_distinguishes_exact_duration_limit_from_an_overlong_clip(self):
        def scan(frame_count):
            return self.scan((index * 1000 / 30 for index in range(frame_count)), nominal_fps=30)

        self.assertEqual(scan(450).metadata.durationSeconds, 15)
        self.assertGreater(scan(900).metadata.durationSeconds, 15)
        self.assertLess(scan(900).metadata.frameCount, 900)


class UploadTests(unittest.TestCase):
    def setUp(self):
        metadata = VideoMetadata(durationSeconds=4, fps=30, width=1280, height=720, frameCount=120, sampledFrameCount=0)
        self.timeline = VideoTimeline(metadata, tuple(index / 30 for index in range(120)))
        mocked = patch("app.main.extract_video_timeline", return_value=self.timeline)
        mocked.start()
        self.addCleanup(mocked.stop)
        assumed_shot = patch("app.main.assess_kick", return_value="shot_like")
        assumed_shot.start()
        self.addCleanup(assumed_shot.stop)

    def test_incomplete_fast_shot_retries_only_the_next_two_frames(self):
        frames = one_outgoing_observation()
        next_ball = FrameObservation(48, frames[48].time, (), (Ball((.75, .49), .012),))
        with patch("app.main.observe_video", return_value=frames), patch(
            "app.shot_short_release.observe_flipped_balls", return_value=[next_ball]
        ) as retry, patch("app.shot_recovery._recover_regions") as other_recovery:
            result = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(retry.call_args.args[2], {48, 49})
        self.assertEqual(result.shotMeasurements.kickingFoot, "right")
        self.assertEqual(result.actionAssessment, "shot_like")
        other_recovery.assert_not_called()

    def test_incomplete_fast_shot_rejects_an_unrelated_mirrored_ball(self):
        frames = one_outgoing_observation()
        unrelated = FrameObservation(48, frames[48].time, (), (Ball((.75, .64), .012),))
        with patch("app.shot_short_release.observe_flipped_balls", return_value=[unrelated]) as retry:
            self.assertIsNone(recover_short_release("shot.mp4", self.timeline, frames))
        retry.assert_called_once()

    def test_incomplete_fast_shot_can_refine_an_already_detected_contact(self):
        frames = one_outgoing_observation()
        contact = replace(find_single_contact(observations()), evidence="short-flight",
                          outgoing_ball=((frames[47].time, frames[47].balls[0]),))
        next_ball = FrameObservation(48, frames[48].time, (), (Ball((.75, .49), .012),))
        with patch("app.main.observe_video", return_value=frames), patch(
            "app.main.find_single_contact", return_value=contact
        ), patch("app.shot_short_release.observe_flipped_balls", return_value=[next_ball]) as retry:
            result = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(retry.call_args.args[2], {48, 49})
        self.assertEqual(result.shotMeasurements.kickingFoot, "right")
        self.assertEqual(result.actionAssessment, "shot_like")

    def test_ground_pass_keeps_contact_without_shot_score_or_practice(self):
        flight = ShotBallFlight(sampleCount=6, observedSeconds=0.25, imageDirectionDegrees=1,
                                projectedTravelBallDiameters=3)
        with patch("app.main.observe_video", return_value=observations()), patch("app.main.assess_kick", assess_kick), patch(
            "app.main.observe_ball_flight", return_value=flight
        ):
            result = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(result.outcome, "contact_only")
        self.assertEqual(result.actionAssessment, "ground_pass_like")
        self.assertIsNotNone(result.ballFlight)
        self.assertNotIn("techniqueScore", result.model_dump())
        self.assertNotIn("supportFootPractice", result.model_dump())

    def test_uncertain_ball_path_returns_contact_and_a_specific_reason(self):
        with patch("app.main.observe_video", return_value=observations()), patch("app.main.assess_kick", assess_kick), patch(
            "app.main.observe_ball_flight", return_value=None
        ):
            result = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(result.actionAssessment, "uncertain")
        self.assertEqual(result.outcome, "contact_only")
        self.assertIn("couldn't track the outgoing ball", result.detail)

    def test_uncertain_shot_with_a_track_reports_combined_ball_and_kick_evidence(self):
        flight = ShotBallFlight(sampleCount=6, observedSeconds=0.15, imageDirectionDegrees=0,
                                projectedTravelBallDiameters=6)
        with patch("app.main.observe_video", return_value=observations()), patch("app.main.assess_kick", assess_kick), patch(
            "app.main.observe_ball_flight", return_value=flight
        ):
            result = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(result.actionAssessment, "uncertain")
        self.assertIn("tracked the ball", result.detail)
        self.assertIn("visible kicking motion", result.detail)

    def test_slow_rising_strike_needs_both_a_kicking_motion_and_a_receding_ball(self):
        source = observations()
        contact = find_single_contact(source)
        measurements = measure_shot(source, contact).model_copy(
            update={"preContactSwingTorsoLengths": 1.05, "followThroughTorsoLengths": 0.65},
        )
        for shrinking, swing, expected in ((True, 1.05, "shot_like"), (False, 1.05, "uncertain"),
                                            (True, 0.42, "uncertain")):
            with self.subTest(shrinking=shrinking, swing=swing):
                samples = tuple(
                    (contact.time + (index + 1) / 30,
                     Ball((0.54 + index * 0.002, 0.48 - index * 0.01), 0.012 - index * 0.0008 if shrinking else 0.012))
                    for index in range(7)
                )
                frames = source[:46] + [replace(frame, balls=()) for frame in source[46:]]
                candidate = replace(contact, outgoing_ball=samples)
                assessment = measurements.model_copy(update={"preContactSwingTorsoLengths": swing})
                self.assertEqual(assess_kick(observe_ball_flight(frames, candidate), assessment), "uncertain")
                with patch("app.main.observe_video", return_value=frames), patch(
                    "app.main.find_single_contact", return_value=candidate
                ), patch("app.main.measure_shot", return_value=assessment), patch("app.main.assess_kick", assess_kick):
                    response = asyncio.run(analyze_shooting(upload()))
                self.assertEqual(response.actionAssessment, expected)
                self.assertEqual(getattr(response, "techniqueScore", None) is not None, expected == "shot_like")

    def test_unscored_kick_distinguishes_foot_and_pose_evidence(self):
        frames = observations()
        contact = find_single_contact(frames)
        for foot_verified, message in ((False, "which foot contacted"), (True, "same player's pose")):
            with self.subTest(foot_verified=foot_verified), patch("app.main.observe_video", return_value=frames), patch(
                "app.main.find_single_contact", return_value=replace(contact, foot_verified=foot_verified)
            ), patch("app.main.has_continuous_contact_pose", return_value=False):
                result = asyncio.run(analyze_shooting(upload()))
            self.assertEqual(result.actionAssessment, "uncertain")
            self.assertIn(message, result.detail)

    def test_fast_short_release_requires_two_observed_samples_and_a_visible_finish(self):
        frames = observations()
        contact = find_single_contact(frames)
        measurements = measure_shot(frames, contact).model_copy(update={"followThroughTorsoLengths": 1.3})
        first = replace(contact.ball, center=(0.68, 0.49), blurred=True)
        last = replace(contact.ball, center=(0.79, 0.48))
        fast = replace(contact, outgoing_ball=((contact.time + 0.03, first), (contact.time + 0.06, last)))
        self.assertTrue(has_fast_short_release(fast, measurements))
        self.assertFalse(has_fast_short_release(replace(fast, outgoing_ball=fast.outgoing_ball[:1]), measurements))
        self.assertFalse(has_fast_short_release(fast, measurements.model_copy(update={"followThroughTorsoLengths": None})))
        jump = replace(first, center=(0.58, 0.49))
        self.assertFalse(has_fast_short_release(
            replace(fast, outgoing_ball=((contact.time + 0.03, jump), fast.outgoing_ball[-1])), measurements,
        ))
        with patch("app.main.observe_video", return_value=frames), patch("app.main.find_single_contact", return_value=fast), patch(
            "app.main.measure_shot", return_value=measurements
        ), patch("app.main.observe_ball_flight", return_value=None), patch("app.main.assess_kick", assess_kick):
            response = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(response.actionAssessment, "shot_like")
        self.assertIsNone(response.ballFlight)
        self.assertIsNotNone(response.supportFootPractice)

    def test_short_release_can_start_in_contact_frame_when_previous_frame_shows_origin(self):
        frames = observations()
        contact = find_single_contact(frames)
        measurements = measure_shot(frames, contact).model_copy(update={"followThroughTorsoLengths": 1.3})
        first = replace(contact.ball, center=(0.61, 0.49))
        last = replace(contact.ball, center=(0.75, 0.49))
        outgoing = ((contact.time, first), (contact.time + 1 / 30, last))
        fast = replace(contact, outgoing_ball=outgoing)
        self.assertTrue(has_fast_short_release(fast, measurements, frames=frames))
        self.assertFalse(has_fast_short_release(fast, measurements, frames=[contact.frame]))

        # A slower first step would put the estimated release before the last sighting at the foot.
        impossible_first = replace(first, center=(0.67, 0.49))
        impossible = replace(fast, outgoing_ball=((contact.time, impossible_first), outgoing[1]))
        self.assertFalse(has_fast_short_release(impossible, measurements, frames=frames))

        with patch("app.main.observe_video", return_value=frames), patch(
            "app.main.find_single_contact", return_value=fast
        ), patch("app.main.measure_shot", return_value=measurements), patch(
            "app.main.observe_ball_flight", return_value=None
        ), patch("app.main.assess_kick", assess_kick):
            result = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(result.actionAssessment, "shot_like")
        self.assertEqual(result.frameReview.contact.frameIndex, contact.frame.index)

    def test_short_release_keeps_contact_without_identifying_an_unconfirmed_foot(self):
        frames = observations()
        contact = find_single_contact(frames)
        measurements = measure_shot(frames, contact).model_copy(update={"followThroughTorsoLengths": 1.3})
        observations_after_contact = ((contact.time + 0.03, replace(contact.ball, center=(0.68, 0.49), blurred=True)),
                                      (contact.time + 0.06, replace(contact.ball, center=(0.79, 0.48))))
        joints = list(contact.frame.joints)
        joints[26] = None
        uncertain = replace(contact, frame=replace(contact.frame, joints=tuple(joints)),
                            outgoing_ball=observations_after_contact)
        with patch("app.main.observe_video", return_value=frames), patch("app.main.find_single_contact", return_value=uncertain), patch(
            "app.main.measure_shot", return_value=measurements
        ), patch("app.main.observe_ball_flight", return_value=None):
            result = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(result.outcome, "contact_only")
        self.assertEqual(result.actionAssessment, "uncertain")
        self.assertIsNone(result.kickingFoot)
        self.assertIn("which foot contacted", result.detail)

    def test_missing_support_foot_keeps_a_deterministic_unscored_result(self):
        frames = observations(with_support_foot=False)
        with patch("app.main.observe_video", return_value=frames) as observe:
            first = asyncio.run(analyze_shooting(upload()))
            second = asyncio.run(analyze_shooting(upload()))
            self.assertFalse(Path(observe.call_args.args[0]).exists())

        self.assertIsNone(first.overallScore)
        self.assertIsNone(first.ballOutcomeScore)
        self.assertIsNone(first.techniqueScore)
        self.assertIsNone(second.techniqueScore)
        self.assertEqual(first.ballFlight, second.ballFlight)
        self.assertIsNotNone(first.ballFlight)
        self.assertEqual(first.technicalBreakdown, second.technicalBreakdown)
        self.assertEqual(first.aiCoachFeedback, second.aiCoachFeedback)
        self.assertEqual(first.shotMeasurements, second.shotMeasurements)
        self.assertEqual(first.videoMetadata.sampledFrameCount, len(first.sampledFrames))
        self.assertEqual(first.detectedShots, "Likely")
        self.assertEqual(first.drillValidityReport.status, "Valid")
        self.assertEqual(first.scoringVersion, "shooting-technique-v4-preview")
        self.assertEqual(first.technicalBreakdown, [])
        self.assertIn("couldn't confirm your stance", first.aiCoachFeedback)
        self.assertIn("outgoing ball was tracked", first.aiCoachFeedback)
        self.assertIsNone(first.supportFootPractice)

    def test_support_foot_practice_accepts_a_tracked_shot_with_a_verified_foot(self):
        with patch("app.main.observe_video", return_value=observations()):
            result = asyncio.run(analyze_shooting(upload()))

        practice = result.supportFootPractice
        self.assertIsNotNone(practice)
        self.assertEqual(practice.kickingFoot, "right")
        self.assertEqual(practice.distanceTorsoLengths, result.shotMeasurements.plantFootDistanceTorsoLengths)
        self.assertEqual(practice.videoFingerprint, sha256(b"fixture").hexdigest())

    def test_support_foot_practice_ignores_estimated_contact_or_unmeasured_flight(self):
        frames = observations()
        contact = find_single_contact(frames)
        for variant in (replace(contact, evidence="occluded"), replace(contact, foot_verified=False),
                        replace(contact, outgoing_ball=contact.outgoing_ball[:1])):
            with self.subTest(evidence=variant.evidence, foot_verified=variant.foot_verified, samples=len(variant.outgoing_ball)):
                with patch("app.main.observe_video", return_value=frames), patch("app.main.find_single_contact", return_value=variant):
                    result = asyncio.run(analyze_shooting(upload()))
                self.assertIsNone(getattr(result, "supportFootPractice", None))
                if not variant.foot_verified:
                    self.assertEqual(result.actionAssessment, "uncertain")

    def test_support_foot_practice_rejects_a_pose_jump_at_contact(self):
        frames = observations()
        contact = find_single_contact(frames)
        edited = [replace(frame, joints=tuple((point[0] + .24, point[1]) if point else None for point in frame.joints))
                  if frame.time > contact.time else frame for frame in frames]
        with patch("app.main.observe_video", return_value=edited), patch("app.main.find_single_contact", return_value=contact):
            result = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(result.actionAssessment, "uncertain")
        self.assertIsNotNone(result.ballFlight)
        self.assertIsNone(getattr(result, "supportFootPractice", None))

    def test_upload_uses_recovery_after_inconclusive_first_pass(self):
        initial = observations(with_ball=False)
        recovered = observations()
        contact = find_single_contact(recovered)
        measurements = measure_shot(recovered, contact)
        with patch("app.main.observe_video", return_value=initial), patch(
            "app.main.recover_shot", return_value=(recovered, contact, measurements)
        ) as retry:
            response = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(response.shotMeasurements, measurements)
        self.assertIs(retry.call_args.args[2], initial)

    def test_confirmed_shot_remains_successful_without_a_technique_score(self):
        frames = observations()
        contact = find_single_contact(frames)
        with patch("app.main.observe_video", return_value=frames), patch(
            "app.main.measure_shot", side_effect=UnscorableShotError("Feet obscured", contact=contact)
        ), patch("app.main.recover_shot", return_value=None):
            result = asyncio.run(analyze_shooting(upload()))
        self.assertEqual(result.outcome, "contact_only")
        self.assertAlmostEqual(result.contactTimeSeconds, contact.time, places=3)
        self.assertEqual(result.kickingFoot, "right")
        self.assertNotIn("overallScore", result.model_dump())

    def test_partial_report_keeps_strong_subscores_and_requests_a_clearer_recording(self):
        frames = observations()
        measurements = measure_shot(frames, find_single_contact(frames)).model_copy(
            update={"plantFootDistanceTorsoLengths": 0.42, "torsoTiltDegrees": 1, "followThroughTorsoLengths": None}
        )
        with patch("app.main.observe_video", return_value=frames), patch("app.main.measure_shot", return_value=measurements):
            result = asyncio.run(analyze_shooting(upload()))
        self.assertIsNone(result.overallScore)
        self.assertIsNone(result.model_dump()["techniqueScore"])
        self.assertEqual((len(result.technicalBreakdown), result.techniqueMetricsTotal), (2, 3))
        self.assertEqual([item.score for item in result.technicalBreakdown], [100, 100])
        self.assertEqual(result.mainFocus, "Recording Clarity")
        self.assertEqual(result.recommendedTraining, [])
        self.assertTrue(any("Partial assessment" in item for item in result.videoQualityReport.warnings))
        self.assertIn("I couldn't measure follow-through", result.aiCoachFeedback)
        self.assertIn("Keep your kicking leg and hips visible", result.mainFocusDescription)

    def test_support_foot_outlier_keeps_shot_and_ball_flight_without_a_score(self):
        frames = observations()
        contact = find_single_contact(frames)
        pose = list(contact.frame.joints)
        pose[27], pose[29], pose[31] = (0.40, 0.48), (0.39, 0.50), (0.43, 0.50)
        frame = replace(contact.frame, joints=tuple(pose))
        frames[frame.index] = frame
        with patch("app.main.observe_video", return_value=frames), patch(
            "app.main.find_single_contact", return_value=replace(contact, frame=frame),
        ):
            result = asyncio.run(analyze_shooting(upload()))

        self.assertEqual(result.actionAssessment, "shot_like")
        self.assertIsNotNone(result.ballFlight)
        self.assertIsNone(result.techniqueScore)
        self.assertIsNone(result.supportFootPractice)
        self.assertEqual(result.technicalBreakdown, [])
        self.assertIn("couldn't confirm your stance", result.aiCoachFeedback)
        self.assertIn("outgoing ball was tracked", result.aiCoachFeedback)

    def test_weakest_visible_area_drives_the_score_and_training_focus(self):
        frames = observations()
        measurements = measure_shot(frames, find_single_contact(frames)).model_copy(
            update={"plantFootDistanceTorsoLengths": 0.748, "torsoTiltDegrees": 14, "followThroughTorsoLengths": 0.7}
        )
        for finish, expected_score in ((0.7, 88), (None, None)):
            with self.subTest(finish=finish), patch("app.main.observe_video", return_value=frames), patch(
                "app.main.measure_shot",
                return_value=measurements.model_copy(update={"followThroughTorsoLengths": finish}),
            ):
                result = asyncio.run(analyze_shooting(upload()))
            self.assertEqual(result.techniqueScore, expected_score)
            self.assertEqual(result.technicalBreakdown[0].score, 82)
            self.assertEqual(result.technicalBreakdown[0].status, "Good")
            self.assertEqual(result.mainFocus, "Plant Foot Position")
            self.assertIn("planting a little closer", result.mainFocusDescription)
            self.assertEqual(result.recommendedTraining[0].name, "Marker beside ball drill")
            if finish is None:
                self.assertIn("I couldn't measure follow-through", result.aiCoachFeedback)

    def test_upload_keeps_ambiguity_error_without_retrying(self):
        with patch("app.main.observe_video", return_value=observations(people=2)), patch("app.main.recover_shot") as retry:
            with self.assertRaisesRegex(HTTPException, "More than one player"):
                asyncio.run(analyze_shooting(upload()))
        retry.assert_not_called()

    def test_unscorable_clip_and_missing_models_use_existing_error_shape(self):
        cases = [(422, {"return_value": observations(with_ball=False)}),
                 (503, {"side_effect": ShotVisionError("test model error")})]
        for status_code, options in cases:
            with self.subTest(status_code=status_code), patch("app.main.observe_video", **options) as observe:
                with patch("app.main.logger.exception"), patch(
                    "app.shot_recovery.observe_video", return_value=observations(with_ball=False)
                ), self.assertRaises(HTTPException) as error:
                    asyncio.run(analyze_shooting(upload()))
                self.assertEqual(error.exception.status_code, status_code)
                self.assertTrue(error.exception.detail)
                self.assertFalse(Path(observe.call_args.args[0]).exists())

    def test_processes_two_second_clip_but_rejects_under_one_second(self):
        frames = observations(strikes=(30,))[:60]
        metadata = VideoMetadata(durationSeconds=2, fps=30, width=1280, height=720, frameCount=60, sampledFrameCount=0)
        timeline = VideoTimeline(metadata, self.timeline.frame_times[:60])
        with patch("app.main.extract_video_timeline", return_value=timeline), patch("app.main.observe_video", return_value=frames):
            result = asyncio.run(analyze_shooting(upload()))
            self.assertEqual(result.videoMetadata.durationSeconds, 2)
        too_short = replace(timeline, metadata=metadata.model_copy(update={"durationSeconds": 0.999}))
        with patch("app.main.extract_video_timeline", return_value=too_short):
            with self.assertRaisesRegex(HTTPException, "too short"):
                asyncio.run(analyze_shooting(upload()))


if __name__ == "__main__":
    unittest.main()
