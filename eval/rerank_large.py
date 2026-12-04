"""Does a larger labelled split change M8's decision? (M38, FR-11)

M8 fitted on 24 labelled questions and, after the document-held-out split, 14 of them could
train. Both objectives scored 0.90 held-out while dense-only scored 1.00, so nothing was
adopted. The lever that report named is **more labels, not more features**, so this appends a
third labelled set (`golden_set_v7.jsonl`, 43 questions written against the same frozen corpus)
and fits twice:

- `v1`: the M8 fit, recomputed here so both arms are scored by the same code;
- `v1+v7`: the same code on 67 labelled questions.

Both fits are scored on the **same** held-out questions - the ones whose evidence lives in the
six documents neither fit ever saw - so the difference between the columns is the labels and
nothing else. The M8 adoption rule is applied unchanged and printed rather than assumed:
adopt a learned model iff its held-out recall@10 >= the blend AND >= the best single retriever.

Run:  python -m eval.rerank_large     (writes models/rerank-v2.json, results/rerank-large.*)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from atlas.config import SETTINGS  # noqa: E402
from atlas.retrieval import HybridIndex  # noqa: E402
from eval import rerank_train as m8  # noqa: E402
from eval.rerank_train import FEATURES  # noqa: E402
from eval.run_eval import RESULTS, build_store, provenance  # noqa: E402

MODEL_PATH = ROOT / "models" / "rerank-v2.json"
ARMS = {
    "v1": ("golden_set.jsonl",),
    "v1+v7": ("golden_set.jsonl", "golden_set_v7.jsonl"),
}


def load(names: tuple[str, ...]) -> list[dict]:
    """Every answerable question in these sets; an unanswerable row carries no labels."""
    rows = []
    for name in names:
        text = (ROOT / "eval" / name).read_text(encoding="utf-8")
        rows += [json.loads(line) for line in text.splitlines() if line]
    return [row for row in rows if row["answerable"]]


def split(queries: list[dict], train_docs: set[str], held_docs: set[str]) -> tuple[list, list, int]:
    """(train, held-out, excluded) by document; a question spanning both sides is excluded."""
    train = [row for row in queries if set(row["relevant_doc_ids"]) <= train_docs]
    held = [row for row in queries if set(row["relevant_doc_ids"]) <= held_docs]
    return train, held, len(queries) - len(train) - len(held)


def main() -> int:
    train_docs, held_docs = m8.split_documents()
    store = build_store(SETTINGS.default_tenant)
    try:
        blend_index = HybridIndex(store, settings=m8.STAGE2)
        # One held-out set for both arms: everything with evidence only in the held documents.
        heldout_queries = split(load(("golden_set.jsonl", "golden_set_v7.jsonl")),
                                train_docs, held_docs)[1]
        arms: dict[str, dict] = {}
        for arm, names in ARMS.items():
            train_queries, _, excluded = split(load(names), train_docs, held_docs)
            groups = m8.grouped_rows(blend_index, train_queries)
            fitted = {"pointwise": m8.fit_pointwise(groups), "pairwise": m8.fit_pairwise(groups)}
            models = {
                name: {
                    "name": f"logreg-{name}-{arm}",
                    "objective": name,
                    "features": list(FEATURES),
                    "weights": [round(float(value), 6) for value in weights],
                    "trained_on": {
                        "sets": list(names),
                        "documents": sorted(train_docs),
                        "queries": len(train_queries),
                        "pairs": int(sum(len(labels) for _, labels in groups)),
                    },
                }
                for name, weights in fitted.items()
            }
            indexes = {name: m8.learned_index(store, model) for name, model in models.items()}
            arms[arm] = {
                "train_queries": len(train_queries),
                "excluded_queries": excluded,
                "weights": {name: model["weights"] for name, model in models.items()},
                "scores": {
                    "learned pointwise": m8.evaluate(indexes["pointwise"], heldout_queries),
                    "learned pairwise": m8.evaluate(indexes["pairwise"], heldout_queries),
                },
                "_models": models,
            }
        reference = {
            "dense only": m8.evaluate(
                m8._ForcedMode(HybridIndex(store, settings=m8.STAGE2), "dense"), heldout_queries
            ),
            "sparse only": m8.evaluate(
                m8._ForcedMode(HybridIndex(store, settings=m8.STAGE2), "sparse"), heldout_queries
            ),
            "blend (MVP)": m8.evaluate(blend_index, heldout_queries),
        }
    finally:
        store.close()

    single = max(reference["dense only"]["recall_at_10"], reference["sparse only"]["recall_at_10"])
    blend = reference["blend (MVP)"]["recall_at_10"]
    for block in arms.values():
        block["passing"] = [
            name
            for name in ("pairwise", "pointwise")
            if block["scores"][f"learned {name}"]["recall_at_10"] >= blend
            and block["scores"][f"learned {name}"]["recall_at_10"] >= single
        ]
    larger = arms["v1+v7"]
    adopted = larger["passing"][0] if larger["passing"] else None
    chosen = adopted or "pairwise"
    models = larger["_models"]
    models[chosen]["adopted"] = bool(adopted)
    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    MODEL_PATH.write_text(json.dumps(models[chosen], indent=2), encoding="utf-8")

    for block in arms.values():
        block.pop("_models")
    if adopted:
        reason = (
            f"learned {adopted} scores "
            f"{larger['scores'][f'learned {adopted}']['recall_at_10']:.4f} held-out on "
            f"{larger['scores'][f'learned {adopted}']['n']} questions against blend {blend:.4f} "
            f"and best single {single:.4f}, with more labels than M8 had; these are the weights "
            f"models/rerank-v2.json holds, and wiring them in is a separate, measured change."
        )
    else:
        reason = (
            f"with {larger['train_queries']} labelled questions to fit on instead of "
            f"{arms['v1']['train_queries']}, no learned variant beat both the blend ({blend:.4f}) "
            f"and the best single retriever ({single:.4f}) on the held-out questions; labels are "
            "not the missing lever, and the MVP blend stays."
        )

    payload = {
        "provenance": provenance(),
        "method": (__doc__ or "").strip(),
        "split": {
            "train_docs": len(train_docs),
            "heldout_docs": len(held_docs),
            "heldout_doc_ids": sorted(held_docs),
            "heldout_queries": len(heldout_queries),
        },
        "reference": reference,
        "arms": arms,
        "adopted": adopted,
        "verdict": f"adopted {adopted}" if adopted else "not adopted",
        "decision_reason": reason,
    }
    (RESULTS / "rerank-large.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")

    lines = [
        "# A larger labelled split for the reranker — does it change the decision? (M38)",
        "",
        f"Command: `python -m eval.rerank_large` · commit `{provenance()['commit']}` · "
        f"platform: {provenance()['platform']}",
        "",
        f"Split: {len(train_docs)} documents to train on, {len(held_docs)} held out "
        f"(`{', '.join(sorted(held_docs))}`). Held-out questions, the same set for both arms: "
        f"**{len(heldout_queries)}**.",
        "",
        "## Held-out retrieval, both fits on the same questions",
        "",
        "| configuration | recall@10 | p@5 capped | n |",
        "|---|---|---|---|",
    ]
    for name, block in reference.items():
        lines.append(
            f"| {name} | {block['recall_at_10']:.4f} | {block['precision_capped_at_5']:.4f} "
            f"| {block['n']} |"
        )
    for arm, block in arms.items():
        for name in ("pointwise", "pairwise"):
            block_score = block["scores"][f"learned {name}"]
            lines.append(
                f"| learned {name}, fit on {arm} ({block['train_queries']} questions) "
                f"| {block_score['recall_at_10']:.4f} | {block_score['precision_capped_at_5']:.4f} "
                f"| {block_score['n']} |"
            )
    lines += [
        "",
        "## Learned weights with the larger split (v1+v7)",
        "",
        "| feature | pointwise | pairwise |",
        "|---|---|---|",
    ]
    for position, name in enumerate(FEATURES):
        lines.append(
            f"| {name} | {larger['weights']['pointwise'][position]:+.4f} "
            f"| {larger['weights']['pairwise'][position]:+.4f} |"
        )
    lines += [
        "",
        f"Decision: **{payload['verdict']}**. {reason}",
        "",
        "## Interpretation",
        "",
        f"- M8's fit used {arms['v1']['train_queries']} questions; the larger split uses "
        f"{larger['train_queries']} ({larger['excluded_queries']} excluded for spanning both "
        "sides of the document split).",
        f"- The bar does not move: 0.90 was not the target, the best single retriever "
        f"({single:.4f}) was, and a tie counts as a pass because the rule is `>=`.",
        f"- n={len(heldout_queries)} held-out questions, so one question is worth "
        f"{1.0 / max(1, len(heldout_queries)):.3f} recall@10 - a wider set than M8's 10, which "
        "is why this run can separate two configurations that M8's could not.",
        "- Fitting still excludes every question whose evidence crosses the document split, so the "
        "held-out number remains out-of-document rather than out-of-question.",
        "- Training on v1+v7 does **not** consume a decision set: v2 and v3 are untouched here, "
        "and this report decides on held-out documents only (ADR-0007's rule).",
        "",
    ]
    (RESULTS / "rerank-large.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
