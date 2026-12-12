# Data used in evaluation

CoachAI uses pre-trained models for pose and ball observations. Small local experiments train or calibrate specific components using numeric features. The repository contains clip identifiers, annotation references, and available checksums. Video footage stays outside Git.

| Fixture | What it measures | References |
| --- | --- | --- |
| Women’s penalties | Contact timing, kicking foot, and shot detection with a player-based holdout | [Contact manifest](../samples/shooting-evaluation.csv) |
| SoccerKicks support-foot review | Three manual contact intervals and two visual support-foot ranges in torso lengths | [Support-foot labels](../samples/shooting-support-foot.json) |
| Pass pilot | Ten labeled passes plus dribbling, juggling, and free-kick controls | [Pass manifest](../samples/passing-evaluation.json) |
| First Touch evaluation | Manual reception times, receiving feet, and controls | [First touch manifest](../samples/first-touch-evaluation.json) |
| Pass Lab seven-clip regression | Separate counts for contact timing, action label, and incorrectly awarded scores | [Pass regression report](PASS_LAB_EVALUATION.md) |
| Pass Lab shoe ranker | 534 labeled numeric pair comparisons from 24 clips and 13 source groups | [Training features](../samples/pass-shoe-ranking-training.json) |
| Cross-lab controls | A ground pass uploaded to Shooting Lab and a free kick uploaded to Pass Lab | [Evaluation runner](../backend/scripts/evaluate_kick_actions.py) |

The earlier ten-pass pilot had **4/10 passes inside the reference interval**, two at the wrong time, and four rejections. None of the five controls received a technique score or drill. All three shots in the support-foot sample matched the contact interval. The two shots with an app measurement also matched their visual distance range. The fixed sample contains related source material, so these numbers describe this benchmark. The pass contact criterion remains 8/10. Independent coach reviews and a comparable two-shot pair are still needed to evaluate personal development.

To reproduce that pilot, supply the local pilot manifest, the shot reference file, a local SoccerKicks `VideoClips` directory and an output path. The pass videos are resolved relative to the pilot manifest. The published manifest can also be used with locally provided files at its `clips/` and `controls/` paths.

```powershell
.\backend\.venv\Scripts\python.exe backend/scripts/evaluate_kick_actions.py `
  'C:/path/to/pass-pilot/manifest.json' samples/shooting-support-foot.json `
  'C:/path/to/SoccerKicks/VideoClips' 'C:/path/to/results.json'
```
