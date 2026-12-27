# Generation eval (grounded planner), 2026-12-27

Judge: eval-openai-gpt-6.1-terra, 100% agreement with the labels: trusted.

## Topics and their passages

| Topic | grounded | best score | passages | expected |
|---|---|---|---|---|
| Python asyncio | yes | 8.09 | 6 | yes |
| Kubernetes deployments and services | yes | 7.23 | 6 | yes |
| Neural networks | yes | 4.77 | 5 | yes |
| Transformers and tokenizers | yes | 6.12 | 6 | yes |
| FastAPI | yes | 7.53 | 6 | yes |
| RTOS threads, mutexes and semaphores | yes | 2.41 | 6 | yes |
| Logic synthesis with Yosys | yes | 7.37 | 6 | yes |
| Redis caching | yes | -1.94 | 1 | no |

## Per planner (grounded topics only, except the last column)

| Model | plans | failed | shape problems | key points cited | made-up ids | cited points supported | judge said yes, quote not found | citations on ungrounded topics | median s | cost $ |
|---|---|---|---|---|---|---|---|---|---|---|
| eval-groq-gpt-oss-120b | 7 | 1 | 32 | 80 of 210 (38%) | 0 | 30 of 80 (38%) | 0 | 0 | 44.012 | 0.0483 |
| eval-gemini-4-hydrogen | 0 | 0 | 0 | - | 0 | - | 0 | 0 | - | 0.0000 |
| eval-openai-gpt-6.2-sol | 8 | 0 | 0 | 60 of 216 (28%) | 0 | 38 of 60 (63%) | 0 | 0 | 21.078 | 0.1880 |

Not run yet: {'eval-gemini-4-hydrogen': 8}
