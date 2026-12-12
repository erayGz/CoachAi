# CoachAI

CoachAI is a mobile-first football coaching app for individual practice. Upload a short video in **Shooting Lab**, **Pass Lab**, or **First Touch Lab** to get feedback and, where the clip supports it, a technique score. Use **Training Sessions** to put the feedback into practice. Video analysis runs on the local CPU with no paid inference service or API key.

## What the labs analyze

| Lab | What CoachAI looks for | Feedback and scoring |
| --- | --- | --- |
| Shooting | The kicking foot, the ball leaving that foot, and the player's stance around the strike | Support-foot placement, torso tilt, follow-through, and initial ball-flight evidence. A complete technique preview requires all three technique measurements. |
| Passing | The last touch that sends the ball away, the initial path, and the passer's stance | A verified short ground pass with a traceable stance can get a technique score. A verified receiver or marked target adds a bounded outcome bonus. Solo practice works with or without a marked target. |
| First Touch | A moving ball approaching a player's foot, contact, and the ball's path immediately afterward | Receiving foot, contact time, and observed ball control. The stance preview uses the receiver's pose at contact when nearby frames support the measurement. |

The labs share ball and foot tracking across neighboring frames. Local crops can help inspect small balls and brief occlusions. The results can show frame previews to explain verified or estimated contact. A clip with incomplete evidence can still get a specific observation or filming tip. Contact estimates and unverified stance evidence yield no technique score.

For recording, use a **1–15 second** clip up to **100 MB**. Keep the whole player, both feet, and the ball visible around the action. In First Touch Lab, include the incoming ball and what happens just after contact. [API and measurement definitions](backend/README.md)

## Practice after analysis

Open **Training Sessions** from the lab menu or the link below the analysis feedback. Choose a Shooting, Passing, or Mixed weekly schedule. Shooting and Passing each offer five sessions with increasing difficulty. Setting the match day reserves that day and the following day. Completion follows the session when it moves to another weekday.

Each session previews **45 active minutes**, including warm-up, drills, and cool-down. Three five-minute water breaks run separately and show instructions for the next drill. Every drill has written instructions. Video uploads are optional. [Drill references and difficulty criteria](docs/TRAINING_REFERENCES.md)

A measured support-foot observation from a shot can become the current week's focus and serve as the baseline for an optional comparison. The journal stores completed sessions, active practice time, and optional player notes. Training progress, comparisons, result history, and progression are stored in the browser. The backend deletes temporary video uploads after processing. [Individual player development scope](docs/MVP_SCOPE.md)

## Run locally

From the project root on Windows:

```powershell
npm.cmd install
python -m venv backend\.venv
.\backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
.\backend\.venv\Scripts\python.exe backend\scripts\setup_pose_model.py
npm.cmd run dev
```

On macOS or Linux, install the frontend with `npm install` and follow the [Python environment setup](backend/README.md#setup). Start both servers with `npm run dev`.

Open the [web app](http://127.0.0.1:5173/) and [FastAPI documentation](http://127.0.0.1:8000/docs). The frontend reads `VITE_API_BASE_URL` and defaults to `http://127.0.0.1:8000`. Restart the development command after editing Python code.

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Check the local backend |
| `POST /analyze/shooting` | Assess one strike |
| `POST /analyze/passing` | Assess one pass, with an optional marked target |
| `POST /analyze/first-touch` | Assess one reception |

## Evaluation

The backend test suite passed **125 tests**, and the production frontend build completed. The clip benchmarks below measure behavior on recorded cases. Technique thresholds remain provisional and need independent coach review.

| Benchmark | Recorded result |
| --- | --- |
| Shooting contact regression | 10/10 detected. Every estimate fell inside the reviewed interval and all kicking feet matched. |
| Original shooting holdouts | 2/4 raw shots detected, 0/2 false detections on trimmed pre-strike controls, and 0/1 on a mirrored left-foot shot. |
| Pass Lab seven-clip regression | 3/5 verified reference contacts overall, including 1/3 pass contacts. 2/3 clips labeled pass, 0/2 recognized as shots, one technique score, and 0/7 incorrectly scored by the benchmark rules. |
| Pass shoe-ranking experiment | 36/36 correct pair comparisons across two separate recordings for both centered and shifted crops. The active ranker left end-to-end pass metrics unchanged on the seven clips. |

The current focus is verifying the correct foot and last contact under occlusion, distinguishing lifted passes from shots, and checking each technique category against independent reviews. [Pass Lab case-by-case report](docs/PASS_LAB_EVALUATION.md) · [Evaluation sets and annotations](docs/DATA_USED.md)

Run the backend tests and frontend build on Windows:

```powershell
Push-Location backend
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
Pop-Location
npm.cmd run build
```

## Project references

- [Technologies and model responsibilities](docs/TECHNOLOGIES.md)
- [Backend API and scoring rules](backend/README.md)
- [External data and footage sources](docs/EXTERNAL_DATA_SOURCES.md)
- [Dataset intake, evaluation setup, and coach review workflow](samples/README.md)
- [Scope and planned extensions](docs/MVP_SCOPE.md)
