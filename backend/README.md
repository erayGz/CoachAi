# CoachAI Backend

Shooting, Passing, and First Touch analyze a single action and produce feedback from visible player and ball motion. FastAPI accepts the upload, OpenCV decodes the clip, and two pre-trained MediaPipe models run on the local CPU. CoachAI uses a versioned, deterministic scoring rubric for the output. Analysis requires no API key or paid service. The setup script downloads model files once and verifies their SHA-256 checksums.

## Setup

From the project root on Windows:

```powershell
python -m venv backend\.venv
.\backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\backend\.venv\Scripts\python.exe backend\scripts\setup_pose_model.py
.\backend\.venv\Scripts\python.exe backend\scripts\check_pose_model.py
```

On macOS or Linux, use `python3 -m venv backend/.venv` and run the remaining commands with `backend/.venv/bin/python` and forward-slash paths. From the project root, `npm run dev` runs Vite and FastAPI. Use `npm.cmd run dev` in Windows PowerShell. For the backend alone, activate the virtual environment and run from `backend`:

```sh
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open the API documentation at [localhost:8000/docs](http://127.0.0.1:8000/docs). `GET /health` reports the backend version.

## Analyze a shot

Record one player taking one shot. Keep the full player in frame and show the ball around the strike. Choose an angle that clearly shows both. The endpoint accepts a 1–15 second video as multipart field `file`, up to 100 MB.

```powershell
curl.exe -X POST http://127.0.0.1:8000/analyze/shooting -F "file=@shot.mp4;type=video/mp4"
```

The backend samples up to 30 frames per second and keeps separate ball candidates. When multiple balls are visible, it analyzes the last contact supported by foot movement and a change in the selected ball's trajectory. If the whole-frame pass is inconclusive, the backend can search overlapping regions for a small ball and re-run inference near the likely contact. It can also crop around a foot swing or back-project an outgoing ball track to locate the kicker in a wide view. A local retry links a previously detected stationary ball to consistent motion observations near the kicking foot. Continued close control after contact can be rejected as a dribble. Limited track estimates omit the follow-through score. The measurements in `shotMeasurements` are expressed in the image plane.

| Field | Measurement |
| --- | --- |
| `contactTimeSeconds` | Estimated time of foot–ball contact near a change in the ball's trajectory |
| `kickingFoot` | Anatomical left or right foot closest to the ball in the contact window |
| `plantFootDistanceTorsoLengths` | Projected support-foot distance to the ball, divided by torso length |
| `torsoTiltDegrees` | Projected shoulder-to-hip tilt from image vertical at estimated contact |
| `preContactSwingTorsoLengths` | Projected ankle displacement from its earlier position relative to the hips to contact, divided by torso length |
| `followThroughTorsoLengths` | Projected kicking-ankle displacement relative to the hips in the first 300 ms after contact, divided by torso length |

The `shooting-technique-v4-preview` rubric returns the available subscores and can recommend a drill for the lowest measured category. The `techniqueScore` is the weighted mean of the three subscores and their minimum, with equal weight on the mean and minimum. When any subscore is unavailable, `techniqueScore` is null and feedback identifies the missing area. Preparation is reported as a measurement for calibration. Temporary videos are deleted when processing ends.

`ballFlight` describes the visible initial path of the same ball after contact. It includes the number of detected samples, observed duration, initial image direction (zero is screen right, positive turns toward screen up), and projected first-to-last travel in multiples of the first detected ball diameter. At least three unambiguous detections are needed. `overallScore`, `ballOutcomeScore`, and `level` are null in the preview pending calibration against a defined shot objective and observed outcomes. The results screen shows the technique preview and ball flight evidence. Score history and score-based rewards require a complete score.

When analysis can only report the contact, the endpoint returns `outcome: "contact_only"`, the estimated `contactTimeSeconds`, a nullable `kickingFoot`, `detail`, and nullable `ballFlight`.

| HTTP status | Meaning |
| --- | --- |
| 200 | The clip provided evidence for one strike, with technique scores when available |
| 400 / 413 | The upload could not be decoded, fell outside the duration range, or exceeded the file-size limit |
| 422 | The strike could not be verified from the available footage |
| 503 | The local models or inference runtime are unavailable |

The existing frontend displays the backend's `detail` on upload failures.

## Analyze a pass

The passing drill analyzes the player who kicks the ball. Keep the passer and ball visible around the contact and initial travel. Include the receiver and first touch if you also want to verify reception. The endpoint accepts a 1–15 second video as multipart field `file`, up to 100 MB.

```powershell
curl.exe -X POST http://127.0.0.1:8000/analyze/passing -F "file=@pass.mp4;type=video/mp4"
```

Choose **Pass Lab** from the lab selection screen. The report uses a provisional short ground-pass rubric for support-foot placement and upper-body posture. Scoring requires a verified last touch, a supported pass classification, and stance measurements verified across neighboring frames. The technique preview averages the available verified criteria. A confirmed receiver or target adds up to five points to the total, capped at 100. Coach feedback states whether a second player was detected and gives a drill based on the visible measurements.

The API accepts an optional multipart `target` field containing JSON with `x` and `y` in the range [0, 1] and `timeSeconds` for the marked frame. The target zone has a radius of 4% of the longer frame dimension. `target_reached` requires the same outgoing ball to be tracked into that zone near the selected frame. If the ball goes out of view, the target can remain unverified. `completed_pass` adds a reception time and frame index when a distinct player controls the same ball. `release_verified` reports a verified kick and departure with arrival unverified. A `422` verification response explains the missing evidence and gives a filming tip in its `detail` field.

Both labs can return `contact_estimated` after verification and regional retries fail. This means a connected ball path and the motion of a nearby foot support an approximate contact time. The rule compares image displacement with the ball's apparent diameter in the same clip. It checks that the foot moves relative to the hip and that the ball separates from the foot. The result contains an estimated frame and first visible departure time. It does not award technique scores or training rewards. The action evaluation runner counts estimated contacts and estimates on controls separately from verified timing and false scores.

When verification fails and a candidate trajectory exists, the fallback can recheck one region for up to one second at the source frame rate. The search window is not a timing tolerance for scoring. Both labs can return `frameReview` with the raw frame immediately before contact, the selected contact frame, and the first tracked departure when available. Previews are small JPEGs returned with the analysis and are not written to the training history. The review labels frame-based estimates separately from verified contacts.

## Analyze a first touch

Use a clip that shows the moving ball before it reaches the receiving foot, the player's stance at contact, and the ball immediately afterward. A pass from a teammate, a wall return, or a ball arriving through the air can provide incoming motion. The endpoint accepts the same multipart `file` field, duration range, and size limit.

```powershell
curl.exe -X POST http://127.0.0.1:8000/analyze/first-touch -F "file=@first-touch.mp4;type=video/mp4"
```

A successful response includes `receivingFoot`, `contactTimeSeconds`, and the observed ball outcome. The stance preview can describe torso lean, knee bend, and foot spacing. It scores balance and support-knee flexion when the supporting stance is consistent around contact. The response can still describe the touch when the stance score is null. A 422 response describes the evidence the app could not verify.

## Verification and current limits

Run the deterministic tests from `backend` with the project Python environment:

```sh
python -m unittest discover -s tests -v
```

The tests cover contact timing on synthetic observations, missing measurements, multiple strikes and players, single-shot response compatibility, and upload cleanup. Run `python scripts/evaluate_samples.py` from `backend` to validate the local sample index.

The technique rubric uses provisional cutoffs for image-plane measurements. The feedback gives the number of metrics included. For full-score calibration, record each drill's intended target and mark the observed ball outcome. Use blinded coach reviews to calibrate technique ratings and reserve different players for the final comparison. The [contact and coaching evaluation](../samples/README.md#shooting-contact-and-coaching-evaluation) describes the existing review workflow. Accuracy at a target, true ball speed, exact contact point, and reliable separation of shots and firm passes require additional evidence or labeled data.

Model references are [MediaPipe Pose Landmarker](https://developers.google.com/edge/mediapipe/solutions/vision/pose_landmarker?tab=Python) and [MediaPipe Object Detector](https://developers.google.com/edge/mediapipe/solutions/vision/object_detector?tab=Python).
