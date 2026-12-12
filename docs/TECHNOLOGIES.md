# Technologies used in CoachAI

| Area | Technology | Role |
| --- | --- | --- |
| Web app | React, TypeScript, Vite, Tailwind CSS | Video selection, result screens, and guided practice |
| Browser storage | `localStorage` | Progress, training steps, and locally stored result metadata |
| API | Python, FastAPI, Pydantic, Uvicorn | Multipart uploads, validation, typed analysis responses, and the development server |
| Video | OpenCV | Decode timestamped frames, crop around contacts, and track appearance and motion |
| Pose | Google MediaPipe Tasks · Pose Landmarker Lite | Estimate body landmarks in the video |
| Ball | Google MediaPipe Tasks · EfficientDet-Lite0 | Detect the `sports ball` class |
| Local trained components | NumPy | Fit and reproduce the pairwise shoe ranker, ground-contact experiment, and shot-action model |
| Evaluation | Python `unittest` and local video runners | Check simulated cases, timing against labeled frames, and false feedback on controls |

The two Google models supply observations. CoachAI combines those observations with its own contact matching, ball tracking, measurements, and feedback rules. The lightweight Pass Lab ranker prioritizes shoe candidates during recovery. The score gate checks contact and stance evidence separately. [Pass Lab model and benchmark](PASS_LAB_EVALUATION.md) Feedback uses the available measurements and configured drills. Inference runs on the local CPU without a paid inference API. [Model setup and checksum policy](../backend/models/README.md) · [Google model documentation](https://developers.google.com/edge/mediapipe/solutions/vision/pose_landmarker)
