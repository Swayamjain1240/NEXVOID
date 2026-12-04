# A larger labelled split for the reranker — does it change the decision? (M38)

Command: `python -m eval.rerank_large` · commit `3d29903` · platform: Windows-11-10.0.26300-SP0

Split: 12 documents to train on, 6 held out (`backlog-and-attempts, course-withdrawal, grading-system, library-rules, placement-policy, supplementary-exams`). Held-out questions, the same set for both arms: **22**.

## Held-out retrieval, both fits on the same questions

| configuration | recall@10 | p@5 capped | n |
|---|---|---|---|
| dense only | 1.0000 | 0.9545 | 22 |
| sparse only | 0.9545 | 0.9091 | 22 |
| blend (MVP) | 0.9545 | 0.9545 | 22 |
| learned pointwise, fit on v1 (14 questions) | 0.9545 | 0.9545 | 22 |
| learned pairwise, fit on v1 (14 questions) | 0.9545 | 0.9545 | 22 |
| learned pointwise, fit on v1+v7 (39 questions) | 0.9545 | 0.9545 | 22 |
| learned pairwise, fit on v1+v7 (39 questions) | 0.9545 | 0.9545 | 22 |

## Learned weights with the larger split (v1+v7)

| feature | pointwise | pairwise |
|---|---|---|
| cosine | +1.8928 | +1.2100 |
| bm25 | +4.7209 | +2.2637 |
| rrf | -1.2976 | +1.2686 |
| coverage | +1.9581 | +1.2003 |
| bigram | +0.8350 | +0.3559 |
| title | +4.5538 | +0.9281 |
| section | +0.2884 | +0.1551 |
| length | -3.2155 | -0.7711 |

Decision: **not adopted**. with 39 labelled questions to fit on instead of 14, no learned variant beat both the blend (0.9545) and the best single retriever (1.0000) on the held-out questions; labels are not the missing lever, and the MVP blend stays.

## Interpretation

- M8's fit used 14 questions; the larger split uses 39 (0 excluded for spanning both sides of the document split).
- The bar does not move: 0.90 was not the target, the best single retriever (1.0000) was, and a tie counts as a pass because the rule is `>=`.
- n=22 held-out questions, so one question is worth 0.045 recall@10 - a wider set than M8's 10, which is why this run can separate two configurations that M8's could not.
- Fitting still excludes every question whose evidence crosses the document split, so the held-out number remains out-of-document rather than out-of-question.
- Training on v1+v7 does **not** consume a decision set: v2 and v3 are untouched here, and this report decides on held-out documents only (ADR-0007's rule).

