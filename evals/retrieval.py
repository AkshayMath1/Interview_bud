"""The retrieval eval: does search find the passage that answers a question?

Runs inside the knowledge container, where the models are:
  docker compose run --rm --build knowledge-tools python -m evals.retrieval

Scored by code, against gold labels written in advance (evals/data/retrieval.yaml): each
answerable question names the page and section that answer it. Free: no model is called
through the gateway, only the two local models.

It answers three questions:
1. How good is each method (vector, keyword, hybrid, hybrid + reranker)? hit@1, hit@5,
   MRR and recall@20 on the answerable questions.
2. Which score tells "the docs cover this" from "they don't" better: the best cosine
   similarity, or the best reranker score? Measured as AUC on all questions.
3. Where should the cut-off (MIN_SCORE in mcp_servers/knowledge/server.py) be? Chosen on
   dev: halfway between the highest unanswerable score and the next answerable score
   above it, so no dev question gets fake grounding and a small wobble doesn't flip it.
   Then checked once on test.
"""

import json
import statistics
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml
from sqlalchemy import create_engine

from mcp_servers.knowledge.search import CANDIDATES, METHODS, Encoders, Hit, Method, search
from mcp_servers.knowledge.server import MIN_SCORE
from mcp_servers.knowledge.settings import KnowledgeSettings

DATA = Path(__file__).parent / "data" / "retrieval.yaml"
REPORTS = Path(__file__).parent / "reports"
TOP = 5  # hit@5: the planner gets six passages, so the answer must be in about the top five.


@dataclass(frozen=True)
class Gold:
    source: str
    path: str
    heading: str | None = None  # Part of the chunk's heading path; None: anywhere on the page.

    def matches(self, hit: Hit) -> bool:
        return (
            hit.source == self.source
            and hit.path == self.path
            and (self.heading is None or self.heading.lower() in hit.heading.lower())
        )


@dataclass(frozen=True)
class Query:
    id: str
    query: str
    split: str
    gold: tuple[Gold, ...] = ()  # Empty: the docs don't answer it.
    reviewed: bool = False

    @property
    def answerable(self) -> bool:
        return bool(self.gold)


@dataclass(frozen=True)
class Topic:
    topic: str
    expect_grounded: bool


@dataclass
class Result:
    query: Query
    ranks: dict[str, int | None] = field(default_factory=dict)  # Method -> first gold rank.
    seconds: dict[str, float] = field(default_factory=dict)
    best_cosine: float = 0.0
    best_rerank: float = 0.0
    top: list[dict] = field(default_factory=list)  # hybrid_rerank's top 3, to read misses.


def read_data(path: Path = DATA) -> tuple[list[Query], list[Topic]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    queries = [
        Query(
            id=q["id"],
            query=q["query"],
            split=q["split"],
            gold=tuple(Gold(**g) for g in q.get("gold", [])),
            reviewed=q.get("reviewed", False),
        )
        for q in data["queries"]
    ]
    topics = [Topic(t["topic"], t["expect_grounded"]) for t in data.get("topics", [])]
    return queries, topics


def first_rank(hits: list[Hit], gold: tuple[Gold, ...]) -> int | None:
    for rank, hit in enumerate(hits, 1):
        if any(g.matches(hit) for g in gold):
            return rank
    return None


def run_query(engine, encoders: Encoders, query: Query) -> Result:
    result = Result(query)
    for method in METHODS:
        started = time.perf_counter()
        hits = search(engine, encoders, query.query, method, CANDIDATES)
        result.seconds[method] = time.perf_counter() - started
        result.ranks[method] = first_rank(hits, query.gold) if query.answerable else None
        if method == "vector" and hits:
            result.best_cosine = hits[0].score
        if method == "hybrid_rerank" and hits:
            result.best_rerank = hits[0].score
            result.top = [
                {
                    "source": h.source,
                    "path": h.path,
                    "heading": h.heading,
                    "score": round(h.score, 2),
                }
                for h in hits[:3]
            ]
    return result


# --- Metrics ---


def method_scores(results: list[Result], method: Method) -> dict[str, float]:
    ranks = [r.ranks[method] for r in results if r.query.answerable]
    n = len(ranks)
    return {
        "hit@1": sum(1 for r in ranks if r == 1) / n,
        f"hit@{TOP}": sum(1 for r in ranks if r and r <= TOP) / n,
        "mrr@10": sum(1 / r for r in ranks if r and r <= 10) / n,
        "recall@20": sum(1 for r in ranks if r) / n,
        "median_ms": 1000 * statistics.median(r.seconds[method] for r in results),
    }


def auc(positives: list[float], negatives: list[float]) -> float:
    """The chance that a random answerable question scores above a random unanswerable one
    (ties count half). 1.0 separates them perfectly; 0.5 is no better than a coin."""
    pairs = [(p > n) + 0.5 * (p == n) for p in positives for n in negatives]
    return sum(pairs) / len(pairs)


def choose_cut_off(results: list[Result], score: str) -> float:
    """Just above the best unanswerable score: no fake grounding on these questions. Placed
    halfway to the next answerable score above it, so a small wobble doesn't flip it."""
    negatives = [getattr(r, score) for r in results if not r.query.answerable]
    highest_negative = max(negatives)
    above = sorted(getattr(r, score) for r in results if r.query.answerable)
    above = [s for s in above if s > highest_negative]
    return (highest_negative + above[0]) / 2 if above else highest_negative + 1e-6


def errors_at(results: list[Result], score: str, cut_off: float) -> dict[str, int]:
    return {
        "fake_grounding": sum(
            1 for r in results if not r.query.answerable and getattr(r, score) >= cut_off
        ),
        "lost_grounding": sum(
            1 for r in results if r.query.answerable and getattr(r, score) < cut_off
        ),
        "answerable": sum(1 for r in results if r.query.answerable),
        "unanswerable": sum(1 for r in results if not r.query.answerable),
    }


# --- Report ---


def build_report(results: list[Result], topics: list[dict]) -> dict:
    dev = [r for r in results if r.query.split == "dev"]
    test = [r for r in results if r.query.split == "test"]
    separation = {}
    for score in ("best_cosine", "best_rerank"):
        pos = [getattr(r, score) for r in dev if r.query.answerable]
        neg = [getattr(r, score) for r in dev if not r.query.answerable]
        separation[score] = auc(pos, neg)
    score = max(separation, key=separation.get)
    cut_off = choose_cut_off(dev, score)
    return {
        "date": date.today().isoformat(),
        "queries": {"dev": len(dev), "test": len(test)},
        "reviewed": f"{sum(r.query.reviewed for r in results)} of {len(results)}",
        "methods": {
            split: {m: method_scores(rs, m) for m in METHODS}
            for split, rs in (("dev", dev), ("test", test), ("all", results))
        },
        "separation_auc_dev": separation,
        "cut_off": {
            "score": score,
            "value": round(cut_off, 3),
            "in_use": MIN_SCORE,
            "dev": errors_at(dev, score, cut_off),
            "test": errors_at(test, score, cut_off),
        },
        "topics": topics,
        "misses": [
            {
                "id": r.query.id,
                "query": r.query.query,
                "gold": [g.__dict__ for g in r.query.gold],
                "ranks": r.ranks,
                "top": r.top,
            }
            for r in results
            if r.query.answerable and not (r.ranks["hybrid_rerank"] or 99) <= TOP
        ],
        "scores": [
            {
                "id": r.query.id,
                "split": r.query.split,
                "answerable": r.query.answerable,
                "best_cosine": round(r.best_cosine, 3),
                "best_rerank": round(r.best_rerank, 2),
            }
            for r in results
        ],
    }


def markdown(report: dict) -> str:
    lines = [
        f"# Retrieval eval, {report['date']}",
        "",
        f"Questions: {report['queries']['dev']} dev, {report['queries']['test']} test. "
        f"Labels reviewed by a person: {report['reviewed']}.",
        "",
        "## 1. Methods (answerable questions)",
        "",
    ]
    for split in ("dev", "test", "all"):
        lines += [
            f"**{split}**",
            "",
            f"| Method | hit@1 | hit@{TOP} | MRR@10 | recall@20 | median ms |",
            "|---|---|---|---|---|---|",
        ]
        for method, s in report["methods"][split].items():
            lines.append(
                f"| {method} | {s['hit@1']:.0%} | {s[f'hit@{TOP}']:.0%} | {s['mrr@10']:.2f} "
                f"| {s['recall@20']:.0%} | {s['median_ms']:.0f} |"
            )
        lines.append("")
    sep = report["separation_auc_dev"]
    cut = report["cut_off"]
    lines += [
        "## 2. Which score separates covered from not covered (dev, AUC)",
        "",
        f"best cosine: {sep['best_cosine']:.2f}; best reranker score: {sep['best_rerank']:.2f}. "
        f"Using **{cut['score']}**.",
        "",
        "## 3. The cut-off",
        "",
        f"Chosen on dev: **{cut['value']}** ({cut['score']}). "
        f"In use in server.py: {cut['in_use']}.",
        "",
        "| Split | fake grounding (unanswerable let through) | lost grounding (answerable cut) |",
        "|---|---|---|",
    ]
    for split in ("dev", "test"):
        e = cut[split]
        lines.append(
            f"| {split} | {e['fake_grounding']} of {e['unanswerable']} "
            f"| {e['lost_grounding']} of {e['answerable']} |"
        )
    lines += [
        "",
        "## 4. The planner's topics at this cut-off",
        "",
        "| Topic | best score | grounded | expected |",
        "|---|---|---|---|",
    ]
    for t in report["topics"]:
        lines.append(
            f"| {t['topic']} | {t['best']:.2f} | {'yes' if t['grounded'] else 'no'} "
            f"| {'yes' if t['expect_grounded'] else 'no'} |"
        )
    lines += ["", f"## 5. Answerable questions not in the reranked top {TOP}", ""]
    for m in report["misses"]:
        lines.append(f"- **{m['id']}** {m['query']} (ranks {m['ranks']})")
        for t in m["top"]:
            lines.append(f"  - got: {t['source']} {t['path']} > {t['heading']} ({t['score']})")
    return "\n".join(lines).rstrip("\n") + "\n"


def main() -> None:
    # Imported here: fastembed exists only in the knowledge image, and the functions above
    # are unit-tested on the host without it.
    from mcp_servers.knowledge.encoders import Encoders as LocalModels

    settings = KnowledgeSettings()  # type: ignore[call-arg]  # Filled from the environment.
    engine = create_engine(settings.database_url.get_secret_value())
    encoders = LocalModels()
    queries, topics = read_data()
    results = []
    for query in queries:
        result = run_query(engine, encoders, query)
        results.append(result)
        print(f"{query.id:<8} {str(result.ranks):<70} rerank {result.best_rerank:6.2f}", flush=True)
    report = build_report(results, [])
    score = report["cut_off"]["score"]
    method: Method = "vector" if score == "best_cosine" else "hybrid_rerank"
    for topic in topics:
        hits = search(engine, encoders, topic.topic, method, 1)
        best = hits[0].score if hits else float("-inf")
        report["topics"].append(
            {
                "topic": topic.topic,
                "best": best,
                "grounded": best >= report["cut_off"]["value"],
                "expect_grounded": topic.expect_grounded,
            }
        )
    folder = REPORTS / report["date"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "retrieval.json").write_text(
        json.dumps(report, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    (folder / "retrieval.md").write_text(markdown(report), encoding="utf-8", newline="\n")
    print(markdown(report))
    engine.dispose()


if __name__ == "__main__":
    main()
