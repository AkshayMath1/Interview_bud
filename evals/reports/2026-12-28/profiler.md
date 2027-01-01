# Profiler eval, 2026-12-28

3 résumés and 3 job descriptions from evals/data/uploads/ (fictional), cleaned as the app cleans them, then profiled once by each model. Scored by code against evals/data/profiler.yaml. Recall and precision are averages over the files.

| Model | Failed | Projects found | Projects real | Skills found | Numbers copied | Years right (of 3) | Title right (of 3) | Level right (of 3) | Required found | Nice-to-have found | Leaks | Median s | Cost $ |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| eval-groq-gpt-oss-120b | 3 | None | None | None | None | 0 | 3 | 3 | 1.0 | 1.0 | 0 | 1.9 | 0.0010 |
| eval-openai-gpt-6-luna | 0 | 1.0 | 1.0 | 1.0 | 1.0 | 3 | 3 | 3 | 1.0 | 1.0 | 0 | 7.2 | 0.0010 |
| eval-local-qwen3.5-4b | 0 | 1.0 | 1.0 | 1.0 | 0.667 | 3 | 3 | 3 | 0.933 | 1.0 | 0 | 11.8 | 0.0000 |

## Per file

### eval-groq-gpt-oss-120b

- meera: {"failed": "ProfilerFailed: no profile after 2 tries: invalid literal for int() with base 10: 'tool_use_failed'"}
- daniel: {"failed": "ProfilerFailed: no profile after 2 tries: invalid literal for int() with base 10: 'tool_use_failed'"}
- sofia: {"failed": "ProfilerFailed: no profile after 2 tries: invalid literal for int() with base 10: 'tool_use_failed'"}
- payments: {"title_right": true, "level_right": true, "required_recall": 1.0, "optional_recall": 1.0}
- ml: {"title_right": true, "level_right": true, "required_recall": 1.0, "optional_recall": 1.0}
- embedded: {"title_right": true, "level_right": true, "required_recall": 1.0, "optional_recall": 1.0}

### eval-openai-gpt-6-luna

- meera: {"project_recall": 1.0, "project_precision": 1.0, "skill_recall": 1.0, "number_recall": 1.0, "years_right": true}
- daniel: {"project_recall": 1.0, "project_precision": 1.0, "skill_recall": 1.0, "number_recall": 1.0, "years_right": true}
- sofia: {"project_recall": 1.0, "project_precision": 1.0, "skill_recall": 1.0, "number_recall": 1.0, "years_right": true}
- payments: {"title_right": true, "level_right": true, "required_recall": 1.0, "optional_recall": 1.0}
- ml: {"title_right": true, "level_right": true, "required_recall": 1.0, "optional_recall": 1.0}
- embedded: {"title_right": true, "level_right": true, "required_recall": 1.0, "optional_recall": 1.0}

### eval-local-qwen3.5-4b

- meera: {"project_recall": 1.0, "project_precision": 1.0, "skill_recall": 1.0, "number_recall": 1.0, "years_right": true}
- daniel: {"project_recall": 1.0, "project_precision": 1.0, "skill_recall": 1.0, "number_recall": 0.0, "years_right": true}
- sofia: {"project_recall": 1.0, "project_precision": 1.0, "skill_recall": 1.0, "number_recall": 1.0, "years_right": true}
- payments: {"title_right": true, "level_right": true, "required_recall": 1.0, "optional_recall": 1.0}
- ml: {"title_right": true, "level_right": true, "required_recall": 0.8, "optional_recall": 1.0}
- embedded: {"title_right": true, "level_right": true, "required_recall": 1.0, "optional_recall": 1.0}
