# Retrieval eval: baseline

2026-12-02 02:03 UTC · 42 questions with gold sections · top-10 · embeddings `voyage-4-lite` · RRF k=60, 30 candidates per list

## Overall

| Mode | hit@1 | hit@3 | hit@5 | hit@10 | MRR | recall@10 |
|---|---|---|---|---|---|---|
| keyword | 29% | 36% | 48% | 55% | 0.357 | 54% |
| vector | 86% | 95% | 98% | 98% | 0.906 | 96% |
| hybrid (equal RRF) | 55% | 81% | 88% | 95% | 0.684 | 94% |
| hybrid (keyword 0.3) | 69% | 88% | 88% | 98% | 0.790 | 96% |
| hybrid (keyword 0.1) | 81% | 95% | 98% | 100% | 0.885 | 99% |
| vector + exact (default) | 88% | 98% | 100% | 100% | 0.929 | 99% |

## By question type (hit@5)

| Type | n | keyword | vector | hybrid (equal RRF) | hybrid (keyword 0.3) | hybrid (keyword 0.1) | vector + exact (default) |
|---|---|---|---|---|---|---|---|
| advisory | 4 | 75% | 100% | 100% | 100% | 100% | 100% |
| cross-doc | 1 | 0% | 100% | 0% | 0% | 100% | 100% |
| definition | 5 | 80% | 100% | 80% | 80% | 80% | 100% |
| exact-ref | 2 | 100% | 50% | 100% | 100% | 100% | 100% |
| lookup | 8 | 50% | 100% | 88% | 88% | 100% | 100% |
| paraphrase | 17 | 29% | 100% | 88% | 88% | 100% | 100% |
| table | 5 | 40% | 100% | 100% | 100% | 100% | 100% |

## Misses of vector + exact (default) (gold not in top 5)

- none
