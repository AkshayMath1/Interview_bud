# Retrieval eval, 2026-12-27

Questions: 35 dev, 15 test. Labels reviewed by a person: 0 of 50.

## 1. Methods (answerable questions)

**dev**

| Method | hit@1 | hit@5 | MRR@10 | recall@20 | median ms |
|---|---|---|---|---|---|
| vector | 64% | 93% | 0.75 | 100% | 18 |
| keyword | 25% | 54% | 0.37 | 82% | 33 |
| hybrid | 50% | 82% | 0.66 | 100% | 52 |
| hybrid_rerank | 71% | 100% | 0.82 | 100% | 751 |

**test**

| Method | hit@1 | hit@5 | MRR@10 | recall@20 | median ms |
|---|---|---|---|---|---|
| vector | 58% | 100% | 0.76 | 100% | 17 |
| keyword | 25% | 50% | 0.37 | 83% | 30 |
| hybrid | 67% | 92% | 0.76 | 100% | 46 |
| hybrid_rerank | 67% | 100% | 0.81 | 100% | 744 |

**all**

| Method | hit@1 | hit@5 | MRR@10 | recall@20 | median ms |
|---|---|---|---|---|---|
| vector | 62% | 95% | 0.75 | 100% | 18 |
| keyword | 25% | 52% | 0.37 | 82% | 33 |
| hybrid | 55% | 85% | 0.69 | 100% | 51 |
| hybrid_rerank | 70% | 100% | 0.81 | 100% | 748 |

## 2. Which score separates covered from not covered (dev, AUC)

best cosine: 0.96; best reranker score: 1.00. Using **best_rerank**.

## 3. The cut-off

Chosen on dev: **-2.473** (best_rerank). In use in server.py: -2.47.

| Split | fake grounding (unanswerable let through) | lost grounding (answerable cut) |
|---|---|---|
| dev | 0 of 7 | 0 of 28 |
| test | 1 of 3 | 1 of 12 |

## 4. The planner's topics at this cut-off

| Topic | best score | grounded | expected |
|---|---|---|---|
| Python asyncio | 8.09 | yes | yes |
| Kubernetes deployments and services | 7.23 | yes | yes |
| Neural networks | 4.77 | yes | yes |
| Transformers and tokenizers | 6.12 | yes | yes |
| FastAPI | 7.53 | yes | yes |
| RTOS threads, mutexes and semaphores | 2.41 | yes | yes |
| Logic synthesis with Yosys | 7.37 | yes | yes |
| Redis caching | -1.94 | yes | no |

## 5. Answerable questions not in the reranked top 5
