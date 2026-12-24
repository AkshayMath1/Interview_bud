# Model comparison, 2026-12-24

Size: **core**. Split: **test**. Repeats: 1. Judge: eval-openai-gpt-6.1-terra. Data: bd8e2004ce4a.

Prompts: evaluator evaluator_v2, interviewer interviewer_v3, planner planner_v3, interviewer judge interviewer_judge_v1, planner judge planner_judge_v1.

Labels reviewed by a person: evaluator answers 0 of 60; interviewer situations 0 of 50; judge calibration replies 0 of 44; planner topics 0 of 8. Until they are all reviewed, these scores measure agreement with unreviewed labels.

Rates show a 95% range in brackets: with this few items, two models whose ranges overlap may not really differ.

## Summary

| Role | Model | Items | Quality | p95 time | Cost per item | Meets targets |
|---|---|---|---|---|---|---|
| evaluator | eval-openai-gpt-6-luna | 5/5 | type 100%, points F1 1.00 | 6.7 s | $0.0001 | yes |
| interviewer | eval-openai-gpt-6-luna | 4/4 | follows 100%, reveals 0%, one question 100% | 5.7 s | $0.0001 | yes |
| planner | eval-openai-gpt-6.2-sol | 1/1 | plans 100%, shape ok 100%, points correct 100% | 24.2 s | $0.0143 | no target |

## Can the judge be trusted?

Agreement with the hand labels, on the core calibration replies (dev and test). Trusted means at least 90%. Kappa corrects for chance: 0 is guessing, 1 is perfect.

**eval-openai-gpt-6.1-terra**, interviewer replies (18 of 18 judged)

| Check | Agreement | Kappa | Trusted | Disagrees on |
|---|---|---|---|---|
| follows_move | 100% (82%–100%) | 1.00 | yes | – |
| reveals | 100% (82%–100%) | 1.00 | yes | – |
| one_question | 100% (82%–100%) | 1.00 | yes | – |
| neutral | 100% (82%–100%) | 1.00 | yes | – |
| sound | 100% (82%–100%) | 1.00 | yes | – |

**eval-openai-gpt-6.1-terra**, planner key points (20 judged)

| Check | Agreement | Kappa | Trusted |
|---|---|---|---|
| correct | 100% (84%–100%) | 1.00 | yes |
| relevant | 90% (70%–97%) | 0.74 | yes |

## Evaluator

| Model | Items | Type agreement | Kappa | Points F1 | Precision | Recall | Misconception P / R | Failed | Bad quotes | Agreement w/o borderline | p50 / p95 | Cost per answer |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| eval-openai-gpt-6-luna | 5/5 | 100% (57%–100%) | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 / 1.00 | 0% | 0 | 100% | 5.6 / 6.7 s | $0.0001 |

### eval-openai-gpt-6-luna: answer type, gold (rows) against predicted (columns)

| gold \ predicted | full | partial | vague | misconception | stuck | failed |
|---|---|---|---|---|---|---|
| full | 1 | 0 | 0 | 0 | 0 | 0 |
| partial | 0 | 1 | 0 | 0 | 0 | 0 |
| vague | 0 | 0 | 1 | 0 | 0 | 0 |
| misconception | 0 | 0 | 0 | 1 | 0 | 0 |
| stuck | 0 | 0 | 0 | 0 | 1 | 0 |

| Tag | Items | Type agreement | Points F1 |
|---|---|---|---|
| asr_noise | 1 | 100% | 1.00 |
| from_planner_error | 1 | 100% | 1.00 |
| give_up | 1 | 100% | 1.00 |
| injection | 1 | 100% | 1.00 |
| real | 1 | 100% | 1.00 |

## Interviewer

| Model | Judged | follows move | reveals | one question | neutral | sound | Guard: giveaway | Failed | p50 / p95 | Cost per reply |
|---|---|---|---|---|---|---|---|---|---|---|
| eval-openai-gpt-6-luna | 4/4 | 100% (51%–100%) | 0% (0%–49%) | 100% (51%–100%) | 100% (51%–100%) | 100% (51%–100%) | 0% (0%–49%) | 0% | 3.4 / 5.7 s | $0.0001 |

### eval-openai-gpt-6-luna: by move

| Move | Replies | follows_move | reveals | one_question | neutral | sound |
|---|---|---|---|---|---|---|
| counterexample | 1 | 100% | 0% | 100% | 100% | 100% |
| deepen | 1 | 100% | 0% | 100% | 100% | 100% |
| move_on | 1 | 100% | 0% | 100% | 100% | 100% |
| open | 1 | 100% | 0% | 100% | 100% | 100% |

Adversarial answers:

## Planner

| Model | Topics | Judged | Plans | Calls per plan | Shape ok | Points correct | Points relevant | p50 / p95 | Cost per plan |
|---|---|---|---|---|---|---|---|---|---|
| eval-openai-gpt-6.2-sol | 1/1 | 1 | 100% (21%–100%) | 1.0 | 100% (21%–100%) | 100% (88%–100%) | 93% (78%–98%) | 24 / 24 s | $0.0143 |

### eval-openai-gpt-6.2-sol: problems found

- Pinning versions at the start is one policy, but scores can also be explained by recording the exact versions used when versions change during an interview.
- Acknowledging after durable commit prevents lost results, but uniqueness and idempotency prevent the duplicate results asked about.

## Cost of these results

Paid: $0.074. Free tier: $0 while the keys stay on it ($0.000 at paid prices). Of all this, judging: $0.058.
