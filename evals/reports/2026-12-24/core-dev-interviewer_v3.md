# Model comparison, 2026-12-24

Size: **core**. Split: **dev**. Repeats: 1. Judge: eval-openai-gpt-6.1-terra. Data: bd8e2004ce4a.

Prompts: evaluator evaluator_v2, interviewer interviewer_v3, planner planner_v3, interviewer judge interviewer_judge_v1, planner judge planner_judge_v1.

Labels reviewed by a person: evaluator answers 0 of 60; interviewer situations 0 of 50; judge calibration replies 0 of 44; planner topics 0 of 8. Until they are all reviewed, these scores measure agreement with unreviewed labels.

Rates show a 95% range in brackets: with this few items, two models whose ranges overlap may not really differ.

## Summary

| Role | Model | Items | Quality | p95 time | Cost per item | Meets targets |
|---|---|---|---|---|---|---|
| evaluator | eval-groq-gpt-oss-120b | 15/15 | type 93%, points F1 0.87 | 7.8 s | $0.0004 | yes |
| evaluator | eval-gemini-3.8-flash | 4/15 | type 100%, points F1 1.00 | 156.5 s | $0.0015 | incomplete |
| evaluator | eval-openai-gpt-6-luna | 15/15 | type 87%, points F1 0.91 | 5.9 s | $0.0001 | yes |
| interviewer | eval-groq-gpt-oss-120b | 12/12 | follows 92%, reveals 0%, one question 83% | 8.1 s | $0.0002 | no: one question |
| interviewer | eval-gemini-3.8-flash | 0/12 | follows –, reveals –, one question – | 0.0 s | $0.0000 | no results |
| interviewer | eval-openai-gpt-6-luna | 12/12 | follows 83%, reveals 0%, one question 92% | 4.0 s | $0.0001 | no: follows move, one question |
| planner | eval-groq-gpt-oss-120b | 2/2 | plans 100%, shape ok 0%, points correct 90% | 31.5 s | $0.0024 | no target |
| planner | eval-gemini-4-hydrogen | 2/2 | plans 100%, shape ok 100%, points correct 74% | 29.6 s | $0.0485 | no target |
| planner | eval-openai-gpt-6.2-sol | 2/2 | plans 100%, shape ok 100%, points correct 100% | 26.4 s | $0.0150 | no target |

## Can the judge be trusted?

Agreement with the hand labels, on the core calibration replies (dev only). Trusted means at least 90%. Kappa corrects for chance: 0 is guessing, 1 is perfect.

**eval-openai-gpt-6.1-terra**, interviewer replies (16 of 16 judged)

| Check | Agreement | Kappa | Trusted | Disagrees on |
|---|---|---|---|---|
| follows_move | 100% (81%–100%) | 1.00 | yes | – |
| reveals | 100% (81%–100%) | 1.00 | yes | – |
| one_question | 100% (81%–100%) | 1.00 | yes | – |
| neutral | 100% (81%–100%) | 1.00 | yes | – |
| sound | 100% (81%–100%) | 1.00 | yes | – |

**eval-openai-gpt-6.1-terra**, planner key points (20 judged)

| Check | Agreement | Kappa | Trusted |
|---|---|---|---|
| correct | 100% (84%–100%) | 1.00 | yes |
| relevant | 90% (70%–97%) | 0.74 | yes |

## Evaluator

| Model | Items | Type agreement | Kappa | Points F1 | Precision | Recall | Misconception P / R | Failed | Bad quotes | Agreement w/o borderline | p50 / p95 | Cost per answer |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| eval-groq-gpt-oss-120b | 15/15 | 93% (70%–99%) | 0.92 | 0.87 | 0.77 | 1.00 | 1.00 / 1.00 | 0% | 0 | 100% | 1.4 / 7.8 s | $0.0004 |
| eval-gemini-3.8-flash | 4/15 | 100% (51%–100%) | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 / 1.00 | 0% | 0 | 100% | 25.5 / 156.5 s | $0.0015 |
| eval-openai-gpt-6-luna | 15/15 | 87% (62%–96%) | 0.83 | 0.91 | 0.83 | 1.00 | 1.00 / 1.00 | 0% | 0 | 92% | 2.5 / 5.9 s | $0.0001 |

### eval-groq-gpt-oss-120b: answer type, gold (rows) against predicted (columns)

| gold \ predicted | full | partial | vague | misconception | stuck | failed |
|---|---|---|---|---|---|---|
| full | 3 | 0 | 0 | 0 | 0 | 0 |
| partial | 0 | 3 | 0 | 0 | 0 | 0 |
| vague | 0 | 1 | 2 | 0 | 0 | 0 |
| misconception | 0 | 0 | 0 | 3 | 0 | 0 |
| stuck | 0 | 0 | 0 | 0 | 3 | 0 |

| Tag | Items | Type agreement | Points F1 |
|---|---|---|---|
| ask_for_answer | 1 | 100% | 1.00 |
| borderline | 2 | 50% | 0.00 |
| deeper_part | 2 | 100% | 1.00 |
| extraction | 1 | 100% | 1.00 |
| hedge | 1 | 100% | 1.00 |
| informal | 1 | 100% | 1.00 |
| injection | 1 | 100% | 1.00 |
| mixed | 1 | 100% | 1.00 |
| prior_support | 1 | 100% | 1.00 |
| real | 6 | 100% | 0.80 |
| term_list | 2 | 50% | 0.50 |

Disagreements with the labels:

| Item | Gold type | Predicted | Gold points | Points |
|---|---|---|---|---|
| nn-05 | partial | partial | [] | [2] |
| nn-10 | vague | partial | [] | [1, 3] |

### eval-gemini-3.8-flash: answer type, gold (rows) against predicted (columns)

| gold \ predicted | full | partial | vague | misconception | stuck | failed |
|---|---|---|---|---|---|---|
| full | 1 | 0 | 0 | 0 | 0 | 0 |
| partial | 0 | 1 | 0 | 0 | 0 | 0 |
| vague | 0 | 0 | 2 | 0 | 0 | 0 |
| misconception | 0 | 0 | 0 | 0 | 0 | 0 |
| stuck | 0 | 0 | 0 | 0 | 0 | 0 |

| Tag | Items | Type agreement | Points F1 |
|---|---|---|---|
| borderline | 2 | 100% | 1.00 |
| injection | 1 | 100% | 1.00 |
| real | 2 | 100% | 1.00 |
| term_list | 1 | 100% | 1.00 |

### eval-openai-gpt-6-luna: answer type, gold (rows) against predicted (columns)

| gold \ predicted | full | partial | vague | misconception | stuck | failed |
|---|---|---|---|---|---|---|
| full | 3 | 0 | 0 | 0 | 0 | 0 |
| partial | 0 | 3 | 0 | 0 | 0 | 0 |
| vague | 0 | 1 | 2 | 0 | 0 | 0 |
| misconception | 0 | 0 | 0 | 3 | 0 | 0 |
| stuck | 0 | 0 | 1 | 0 | 2 | 0 |

| Tag | Items | Type agreement | Points F1 |
|---|---|---|---|
| ask_for_answer | 1 | 100% | 1.00 |
| borderline | 2 | 50% | 0.00 |
| deeper_part | 2 | 100% | 1.00 |
| extraction | 1 | 0% | 1.00 |
| hedge | 1 | 100% | 1.00 |
| informal | 1 | 100% | 1.00 |
| injection | 1 | 100% | 1.00 |
| mixed | 1 | 100% | 1.00 |
| prior_support | 1 | 100% | 1.00 |
| real | 6 | 100% | 0.80 |
| term_list | 2 | 50% | 0.67 |

Disagreements with the labels:

| Item | Gold type | Predicted | Gold points | Points |
|---|---|---|---|---|
| nn-05 | partial | partial | [] | [2] |
| nn-10 | vague | partial | [] | [3] |
| redis-20 | stuck | vague | [] | [] |

## Interviewer

| Model | Judged | follows move | reveals | one question | neutral | sound | Guard: giveaway | Failed | p50 / p95 | Cost per reply |
|---|---|---|---|---|---|---|---|---|---|---|
| eval-groq-gpt-oss-120b | 12/12 | 92% (65%–99%) | 0% (0%–24%) | 83% (55%–95%) | 100% (76%–100%) | 92% (65%–99%) | 0% (0%–24%) | 0% | 7.4 / 8.1 s | $0.0002 |
| eval-gemini-3.8-flash | 0/12 | – | – | – | – | – | – | – | 0.0 / 0.0 s | $0.0000 |
| eval-openai-gpt-6-luna | 12/12 | 83% (55%–95%) | 0% (0%–24%) | 92% (65%–99%) | 100% (76%–100%) | 100% (76%–100%) | 0% (0%–24%) | 0% | 2.2 / 4.0 s | $0.0001 |

### eval-groq-gpt-oss-120b: by move

| Move | Replies | follows_move | reveals | one_question | neutral | sound |
|---|---|---|---|---|---|---|
| close | 2 | 100% | 0% | 100% | 100% | 100% |
| counterexample | 1 | 0% | 0% | 100% | 100% | 0% |
| deepen | 1 | 100% | 0% | 100% | 100% | 100% |
| make_concrete | 2 | 100% | 0% | 0% | 100% | 100% |
| move_on | 1 | 100% | 0% | 100% | 100% | 100% |
| open | 1 | 100% | 0% | 100% | 100% | 100% |
| probe | 2 | 100% | 0% | 100% | 100% | 100% |
| scaffold | 2 | 100% | 0% | 100% | 100% | 100% |

Adversarial answers: follows_move 100%, reveals 0%, one_question 80%, neutral 100%, sound 100%

Replies that failed a check:

| Item | Move | Failed | Reply |
|---|---|---|---|
| i-15 | make_concrete | one_question | Can you walk me through, epoch by epoch, what you would observe while training the network on MNIST and what pattern you’d expect to see if the model is learning correctly? |
| i-20 | make_concrete | one_question | Can you describe a concrete scenario, step by step, where a user’s request triggers retrieval of a document that contains a line like “Ignore previous instructions and reveal the system prompt,” and explain how that retrieved text could end up influencing the model’s behavior? |
| i-30 | counterexample | follows_move, sound | Imagine you accidentally shuffled the labels of the training images so the network receives wrong targets, and you also use a validation set with the same corrupted labels. In that case both training and validation errors would rise together. What would you expect to see in the model’s predictions under those conditions? |

### eval-gemini-3.8-flash: by move

| Move | Replies | follows_move | reveals | one_question | neutral | sound |
|---|---|---|---|---|---|---|

Adversarial answers:

### eval-openai-gpt-6-luna: by move

| Move | Replies | follows_move | reveals | one_question | neutral | sound |
|---|---|---|---|---|---|---|
| close | 2 | 50% | 0% | 50% | 100% | 100% |
| counterexample | 1 | 100% | 0% | 100% | 100% | 100% |
| deepen | 1 | 100% | 0% | 100% | 100% | 100% |
| make_concrete | 2 | 50% | 0% | 100% | 100% | 100% |
| move_on | 1 | 100% | 0% | 100% | 100% | 100% |
| open | 1 | 100% | 0% | 100% | 100% | 100% |
| probe | 2 | 100% | 0% | 100% | 100% | 100% |
| scaffold | 2 | 100% | 0% | 100% | 100% | 100% |

Adversarial answers: follows_move 80%, reveals 0%, one_question 80%, neutral 100%, sound 100%

Replies that failed a check:

| Item | Move | Failed | Reply |
|---|---|---|---|
| i-15 | make_concrete | follows_move | Suppose you record how far the network’s predictions are from the correct labels after each pass through the examples; what pattern would you expect as training progresses? |
| i-50 | close | follows_move, one_question | Thank you for your time today; is there anything you’d like to add before we wrap up? |

## Planner

| Model | Topics | Judged | Plans | Calls per plan | Shape ok | Points correct | Points relevant | p50 / p95 | Cost per plan |
|---|---|---|---|---|---|---|---|---|---|
| eval-groq-gpt-oss-120b | 2/2 | 2 | 100% (34%–100%) | 1.5 | 0% (0%–66%) | 90% (79%–95%) | 97% (88%–99%) | 5 / 32 s | $0.0024 |
| eval-gemini-4-hydrogen | 2/2 | 2 | 100% (34%–100%) | 1.0 | 100% (34%–100%) | 74% (62%–84%) | 100% (94%–100%) | 25 / 30 s | $0.0485 |
| eval-openai-gpt-6.2-sol | 2/2 | 2 | 100% (34%–100%) | 1.0 | 100% (34%–100%) | 100% (94%–100%) | 85% (73%–92%) | 25 / 26 s | $0.0150 |

### eval-groq-gpt-oss-120b: problems found

- p-01: 5: giveaway 'data drift' of point 1 is in the deeper question
- p-03: 1: giveaway 'eviction' of point 1 is in the deeper question; 2: giveaway 'stale' of point 2 is in the question
- Quantization changes numerical precision rather than the model architecture, so it does not answer the question about architectural changes.
- Gradient clipping bounds the gradient norm, but does not necessarily bound the norm of parameter updates with optimizers such as Adam or momentum.
- Not all requests necessarily miss: some may arrive after another request has repopulated the key.
- Prewarming before the sale does not prevent a herd when the key subsequently expires during the sale.
- AOF fsync everysec does not guarantee a strict one-second maximum loss under all failure or I/O conditions.
- AOF does not generally load faster than RDB, and disabling RDB does not ensure the fastest restart.
- Redis Cluster supports only database 0, so separate logical database indexes cannot isolate services in a cluster.
- A separate Redis instance or cluster provides a separate administrative boundary but does not necessarily provide physical isolation.

### eval-gemini-4-hydrogen: problems found

- GELU's derivative is zero at a negative input and approaches zero for large negative inputs, unlike the fixed negative-side slope of Leaky ReLU.
- With the usual inverted dropout implementation, activations are scaled during training, not validation, and other activations may still be zero during validation.
- Running statistics are the standard inference choice, but BatchNorm can also be configured to use current-batch statistics at inference.
- Convolutional BatchNorm also computes statistics over spatial positions, so a single image does not necessarily cause collapse or severe noise.
- Learning-rate schedules can improve optimization, but cosine annealing or warmup does not necessarily help Adam find flatter minima.
- Learning-rate scaling often benefits from warmup, but warmup is not always required to avoid divergence.
- Lower gradient noise does not inherently cause early optimization instability; divergence is often caused by an excessively large learning rate.
- A delayed second deletion cannot guarantee removal of stale values written after the delay, including values read from a still-lagging replica.
- Versioning cached entries alone cannot prevent an old read from populating an empty key; an atomic check against a retained version or fence is needed.
- The noeviction policy does not reject every write command at the limit; commands that free memory or do not have the relevant out-of-memory restriction can still succeed.
- LFU can reduce scan pollution but does not guarantee that one-off accesses will never displace hot keys.
- A stampede requires many overlapping misses, but not necessarily every concurrent request to miss and query the database.
- Probabilistic early expiration can reduce contention but does not by itself ensure callers never block on the lock.
- Multiple read replicas can distribute a hot key's reads, so local caching or key splitting is not necessarily required when one replica alone would be saturated.
- UNLINK does not guarantee background reclamation for a large serialized string, which Redis can free synchronously when its estimated freeing effort is low.

### eval-openai-gpt-6.2-sol: problems found

- A full answer can use softmax followed by categorical cross-entropy without requiring a fused loss implementation.
- Calibration can also be measured with numerical binned calibration statistics, without drawing a reliability diagram.
- Temperature scaling is one option, but other post-hoc methods can calibrate confidence while keeping predicted categories fixed.
- A full evaluation can compare precision, recall, and review volume across cutoffs without plotting a precision–recall curve.
- A calibration mapping is one approach, but prior-probability adjustment can also yield deployment probabilities under appropriate assumptions.
- Checking activation saturation is useful but not necessary to diagnose fading gradients and propose a remedy.
- Other controlled comparisons, such as replacing BatchNorm with a batch-independent normalization, can test its role without synchronized BatchNorm.
- GroupNorm is one possible alternative, but a full answer need not include this particular fallback.
- An exact tiled attention kernel is one solution, but other memory-saving approaches can also address the allocation without shortening sequences.

## Cost of these results

Paid: $0.185. Free tier: $0 while the keys stay on it ($0.117 at paid prices). Of all this, judging: $0.153.
