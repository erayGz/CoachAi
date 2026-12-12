# CoachAI MVP scope

## Individual player development

The individual demo supports three labs for single-action clips. Shooting evaluates the strike, Passing evaluates the passer and optionally checks the receiver or a target, and First Touch evaluates reception of a moving ball. The shooting result can start a support-foot drill and offer an optional video comparison. The dashboard resumes the most recent practice on the same browser.

Training Sessions has separate weekly schedules for Shooting and Passing with five progressive sessions per track. Players can set a shared match day. Each schedule reserves that day and the following day for rest. Feedback can highlight a relevant session, and completion follows the session when its weekday changes. Each session previews 45 active minutes of warm-up, practice and cool-down. Three five-minute breaks appear during the session outside the activity count. Recording is available in the analysis flow.

The Mixed schedule alternates shooting and passing. An eligible shooting analysis can add a support-foot focus for the current week. Completing the corresponding session enables an optional comparison with the saved baseline. The journal tracks repeated sessions separately and shows weekly totals and editable player notes.

Practice uses the support-foot gap visible in the frame, normalized by torso length. The backend offers this measurement when the kicking foot is identified, the support foot can be measured, and the body pose is continuous around contact. A track supports the shot assessment. A verified fast departure with visible follow-through can support it when the full trajectory is cut short. Both attempts use the same kicking foot. The browser asks the player to use the same camera setup and blocks identical files. The two estimates show the projected gap from each recording. Evaluating technique improvements requires coach-reviewed reference data.

Record one player and one shot in a 1–15 second clip. Keep the full player, both feet, and the ball visible around the strike. For a comparison, use the same player, kicking foot, and camera position. Practice stores the two measurements and file fingerprints locally. Analysis runs with the existing local models.

## Verify the selected drill

CoachAI reports a kick separately from the evidence that supports the selected lab. It uses projected ball motion and swing for an initial interpretation. A second player controlling the tracked ball can support a pass. A solo pass can receive feedback when its motion supports the selected drill. The player gets a contact observation when action evidence is weak or points to a different drill.

Run `backend/scripts/evaluate_kick_actions.py` with the local ten-pass pilot manifest, `samples/shooting-support-foot.json`, the SoccerKicks clip directory, and an output path. The pass manifest paths are relative to its directory. The report distinguishes matching contact times, rejected clips, and technique feedback mistakenly given to controls. The acceptance target is 8 of 10 passes within the annotated interval with zero incorrect scores or drills on controls. The shooting references are visual frame and 2D placement estimates. [Recorded evaluation sets](DATA_USED.md) · [Pass Lab contact regression](PASS_LAB_EVALUATION.md)

## Sequence after the demo

1. Validate more individual measures against human annotations and connect each verified measure to a short practice and retest.
2. Improve passing contact coverage before treating a pass feedback score as a validated personal technique measure. Receiver or target evidence can support a separate outcome assessment.
3. Add coach and team workflows, including match and tactical analysis. Add development views suited to parents and club management as those roles are introduced.
