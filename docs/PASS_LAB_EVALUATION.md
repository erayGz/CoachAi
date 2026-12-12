# Pass Lab contact and shoe tracking

## Pipeline

1. Select an outgoing ball track and work backward to find the last foot contact that explains its departure. Check for an earlier control touch, nearby stationary balls, and false matches to an adjacent foot.
2. Compare the ball's speed and direction with the moving foot in the frames before and after the likely contact. When a landmark or ball observation drops out, check a bounded local crop. Motion and appearance can connect observations across a short gap.
3. When standard tracking cannot identify the moving foot, rank shoe candidates using a local pairwise model. Inspect the leading shoe with the ball track and the neighboring foot observations. A candidate ranking alone carries no contact or technique credit.
4. Assess whether the visible release is consistent with a short ground pass. When the trajectory rises, additional frames can show that the same ball came down or bounced. CoachAI can report that path while leaving the action uncertain.
5. Score the passer's support-foot placement and torso posture only when the pass, contact, and stance checks support those measurements. Show a useful observation when a check is inconclusive. A verified receiver or target is an optional outcome bonus.

[Pass recovery](../backend/app/pass_recovery.py) · [Shoe candidate ranking](../backend/app/pass_shoe_ranking.py) · [Pass feedback and score rules](../backend/app/pass_feedback.py)

## Local model training

The active ranker fits a nonnegative pairwise logistic model on **534 comparisons from 24 clips and 13 source groups**. The expanded set adds eight clips from seven recording sources, including low and wide views, indoor footage, and different approach angles. Each pair compares a manually linked shoe with the competing candidate. Rows from the same clip share its weight, and clips from the same source share the source weight.

The nine features are luminance similarity, gradient similarity, Lab color histogram similarity, Lab median color similarity, bright region and edge density agreement, proximity to the optical flow prediction, proximity to the original shoe position, and proximity after compensating for ball displacement. The features and scripts are numeric artifacts reproducible with NumPy. [Training feature pairs](../samples/pass-shoe-ranking-training.json) · [Fit script](../backend/scripts/train_pass_shoe_ranker.py)

```powershell
.\backend\.venv\Scripts\python.exe backend/scripts/train_pass_shoe_ranker.py samples/pass-shoe-ranking-training.json
```

| Shoe identity comparison | Previous model | Expanded model |
| --- | --- | --- |
| Two separate recordings, centered crops | 35/36 | 36/36 |
| Two separate recordings, shifted crops | 34/36 | 36/36 |
| Source-held-out folds, newly added clips, centered crops | 113/140 | 116/140 |
| Source-held-out folds, newly added clips, shifted crops | 117/140 | 120/140 |
| Source-held-out folds, original clips, centered crops | 99/126 | 101/126 |

These are shoe identity comparisons. The same recordings contribute multiple pairs, so pair counts should not be read as video-level accuracy.

## Seven-clip regression

The seven clips came from distinct recording groups and were kept outside the shoe-ranking training features. P03 and P04 were inspected during development, so this set now serves as a fixed regression. The manifest records source pages, frame ranges, reviewed labels, and clip checksums. The recorded comparison used the same clip bytes before and after enabling the ranker. All frame numbers below refer to the original source recordings. [Manifest](../samples/pass-independent-evaluation.json) · [Recorded comparison](../samples/pass-independent-results.json)

| Clip | Manual reference | Active Pass Lab result | Technique score |
| --- | --- | --- | ---: |
| P03 · one-touch pass | 710–713 | No confirmed contact or pass classification | — |
| P04 · ground pass in wide view | 319–321 | Pass-like departure. Estimated contact at 320–321 | — |
| P05 · urban training pass | 151–154 | Verified contact at 152 and pass-like departure | 98 |
| S01 · rear-view shot | 201–203 | Verified contact at 202. Action uncertain | — |
| S02 · shot toward the net | 111–113 | Verified contact at 112. Action uncertain | — |
| N01 · close dribble | Control | Estimated touch at 117 | — |
| N03 · approach without a kick | Control | No verified contact | — |

The baseline and active results each had **3/5 verified contacts** within the reference, **1/3 verified pass contacts**, **2/3 pass classifications**, **0/2 shot classifications**, and **0/7 wrongly scored clips** under the benchmark rules. Both shot classifications were uncertain. One of the three passes received a technique score. The result verifies the score gate on these seven clips. The 98 remains a provisional rubric result requiring coach review.

### What the frame review found

- **P03.** The manually reviewed interval is 710–713. The ball track was recovered backward from its visible exit at 714 to frames 712, 711, and 710, with a detector gap at 713. The new model put the lifted left shoe ahead of the right support shoe, with raw ranking values of 1.275319 and 0.873702. The later shoe track and the earlier image evidence could not be connected at 711 with enough confidence to attribute the ball's turn to that foot. The lab withheld the pass label and technique score.
- **P04.** The initial 323–326 label captured the ball reappearing past the feet. Frame review moved the reference to 319–321 based on the ball's first acceleration and the left foot approaching it. A clear ball observation at 318 seeded local tracking through the reference window. The motion supports a pass and an estimated contact around 320–321. The score remains withheld.
- **P05.** The last sending touch was verified at 152. The stance and pass classification both supported a technique preview. The recorded assessment awarded 98.
- **S01 and S02.** The contact frames matched the manual references. The visible tracks and mechanics were insufficient for the Pass Lab to classify the strikes as shots.
- **N01 and N03.** Neither control received a technique score. The dribble did trigger an approximate touch, which remains a separate false-acceptance case to monitor.

Further evaluation needs unseen players and filming setups, including one-touch passes with briefly overlapped feet, lifted passes, toe pokes, and balls that pass close to a foot without a touch. Keep contact timing, action classification, pose coverage, and wrong scores separate when measuring changes.
