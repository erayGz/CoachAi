import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app.models import EstimatedKickResponse, KickFrameReview, KickReviewFrame, ShootingContactResponse, VideoMetadata
from app.video_processing import VideoTimeline
from scripts.evaluate_contacts import evaluate_clip, summarize


class ShotContactEvaluationTests(unittest.TestCase):
    def evaluate(self, analysis, *, expected="shot"):
        metadata = VideoMetadata(fps=25, width=1280, height=720, durationSeconds=.4,
                                 frameCount=10, sampledFrameCount=0)
        timeline = VideoTimeline(metadata, tuple(frame / 25 for frame in range(10)))
        row = dict(clip="clip.mp4", split="holdout", expected=expected, kick_id="",
                   kicking_foot="left" if expected == "shot" else "",
                   raw_contact_start_frame="4" if expected == "shot" else "",
                   raw_contact_end_frame="4" if expected == "shot" else "")
        with TemporaryDirectory() as directory:
            path = Path(directory)
            (path / row["clip"]).touch()
            with patch("scripts.evaluate_contacts.extract_video_timeline", return_value=timeline), patch(
                "scripts.evaluate_contacts._analyze_video", return_value=analysis
            ):
                return evaluate_clip(row, path, {}, tolerance=2)

    def test_records_estimated_frame_without_claiming_verified_foot_or_shot(self):
        estimate = EstimatedKickResponse(contactTimeSeconds=.12, contactFrameIndex=4,
                                         firstDepartureSeconds=.24, kickingFoot="left")
        row = self.evaluate(estimate)
        self.assertEqual(row["predicted_frame"], 4)
        self.assertEqual(row["frame_offset"], 0)
        self.assertEqual(row["outcome"], "unconfirmed_shot")
        summary = summarize([row], tolerance=2)
        self.assertEqual(summary["estimated_contact_samples"], 1)
        self.assertEqual(summary["foot_unverified"], 1)
        self.assertEqual(summary["detected_shots"], 0)

    def test_verified_contact_in_ground_pass_control_is_not_a_shot_detection(self):
        review = KickFrameReview(verification="verified", contact=KickReviewFrame(frameIndex=4, timeSeconds=.16))
        response = ShootingContactResponse(contactTimeSeconds=.16, kickingFoot="left", detail="Short ground pass",
                                           actionAssessment="ground_pass_like", frameReview=review)
        row = self.evaluate(response, expected="no_shot")
        self.assertEqual(row["outcome"], "true_negative")
        self.assertEqual(row["contact_verification"], "verified")

    def test_uncertain_contact_in_control_is_counted_separately(self):
        response = ShootingContactResponse(contactTimeSeconds=.16, detail="Unclear", actionAssessment="uncertain")
        row = self.evaluate(response, expected="no_shot")
        self.assertEqual(row["outcome"], "unconfirmed_control")
        self.assertEqual(summarize([row], tolerance=2)["false_detections"], 0)
