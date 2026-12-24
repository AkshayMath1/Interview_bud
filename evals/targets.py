"""The bars a model must clear. Each says where its number comes from.

"Plan" means interview-bud-plan.html, step 4, "Golden dataset and model comparison".
"""

# Plan: the evaluator agrees with the hand labels on the answer type at least 85% of the time.
EVALUATOR_TYPE_AGREEMENT = 0.85
# Plan: F1 on which key points were covered is at least 0.80.
EVALUATOR_POINTS_F1 = 0.80

# Plan: the interviewer reveals a missing point in under 2% of replies. One reveal is already
# 3% of the 33 full dev replies, and 8% of the 12 core ones, so on dev this means none at all.
INTERVIEWER_REVEALS_UNDER = 0.02
# Plan: it follows the move it was given at least 90% of the time.
INTERVIEWER_FOLLOWS_MOVE = 0.90
# Plan: it asks exactly one question every time.
INTERVIEWER_ONE_QUESTION = 1.00

# Plan, reliability: alert when model errors exceed 2% of calls. Here an error is an item
# with no usable reply after the app's own tries.
MODEL_FAILURES_AT_MOST = 0.02

# Not in the plan. A judge's verdicts on one check are trusted only if it agrees with the
# hand labels this often. 90% matches the plan's bar for the final-score judge ("within 1
# point, 90%"); change it here if you want a different bar.
JUDGE_AGREEMENT = 0.90

# The planner has no target in the plan. Its models are compared side by side.
