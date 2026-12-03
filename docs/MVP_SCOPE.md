# CoachAI MVP scope

## Individual player development

The first demo lets a young player upload one shot, practice one skill, and compare a new attempt with the first. The Shooting Lab entry point is the existing upload screen. The result card starts a support-foot drill, then brings the player back to upload a fresh shot. The dashboard resumes the most recent practice on the same browser.

The Training Plans screen includes shooting and passing exercises. Feedback links to a drill for the observed technique focus. Players can also choose a shot-placement or passing-target exercise and track target hits themselves. Setup and practice completion are stored in the browser, and the final step opens the relevant upload screen.

Practice uses the support-foot gap visible in the frame, normalized by torso length. The backend offers this measurement when the kicking foot is identified, the support foot can be measured, and the body pose is continuous around contact. A track supports the shot assessment. A verified fast departure with visible follow-through can support it when the full trajectory is cut short. Both attempts use the same kicking foot. The browser asks the player to use the same camera setup and blocks identical files. The two estimates show the projected gap from each recording. Evaluating technique improvements requires coach-reviewed reference data.

Record one player and one shot in a 1–15 second clip. Keep the full player, both feet, and the ball visible around the strike. For a comparison, use the same player, kicking foot, and camera position. Practice stores the two measurements and file fingerprints locally. Analysis runs with the existing local models.

## Verify the selected drill

CoachAI reports a kick separately from the evidence that supports the selected lab. It uses projected ball motion and swing for an initial interpretation. A second player controlling the tracked ball can support a pass. A solo pass can receive feedback when its motion supports the selected drill. The player gets a contact observation when action evidence is weak or points to a different drill.

Run `backend/scripts/evaluate_kick_actions.py` with the local ten-pass pilot manifest, `samples/shooting-support-foot.json`, the SoccerKicks clip directory, and an output path. The pass manifest paths are relative to its directory. The report distinguishes matching contact times, rejected clips, and technique feedback mistakenly given to controls. Pass timing succeeds at 8 of 10 with zero incorrect scores or drills on controls. The shooting references are visual frame and 2D placement estimates.

## Sequence after the demo

1. Validate more individual measures against human annotations and connect each verified measure to a short practice and retest.
2. Improve passing contact coverage before treating a pass feedback score as a validated personal technique measure. Receiver or target evidence can support a separate outcome assessment.
3. Add coach and team workflows, including match and tactical analysis. Add development views suited to parents and club management as those roles are introduced.
