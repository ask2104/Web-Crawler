"""Evaluate keyword and semantic rankings on the reviewed query set."""
import argparse
import hashlib
import json
import pickle
import platform
import statistics
import time
from datetime import datetime, timezone
from math import log2
from pathlib import Path

from database import canonical_page_key, get_all_pages, search_fts5
from search import search

ROOT = Path(__file__).resolve().parent


def precision_at_k(ranked_ids, relevant, k=5):
    return sum(item in relevant for item in ranked_ids[:k]) / k


def ndcg_at_k(ranked_ids, relevant, k=10):
    grades = relevant if isinstance(relevant, dict) else {item: 1 for item in relevant}
    dcg = sum((2 ** grades[item] - 1) / log2(rank + 2)
              for rank, item in enumerate(ranked_ids[:k]) if item in grades)
    ideal_grades = sorted(grades.values(), reverse=True)[:k]
    ideal = sum((2 ** grade - 1) / log2(rank + 2) for rank, grade in enumerate(ideal_grades))
    return dcg / ideal if ideal else 0.0


def evaluate(name, queries, ranker):
    p_values, ndcg_values, reciprocal_ranks, times, details = [], [], [], [], []
    for case in queries:
        start = time.perf_counter()
        ranked = ranker(case["query"])
        elapsed_ms = (time.perf_counter() - start) * 1000
        times.append(elapsed_ms)
        ranked_ids = list(dict.fromkeys(canonical_page_key(url) for url in ranked))
        grades = case["relevant"] if isinstance(case["relevant"], dict) else {item: 1 for item in case["relevant"]}
        relevant = set(grades)
        first_relevant = next((rank for rank, item in enumerate(ranked_ids, 1) if item in relevant), None)
        p_values.append(precision_at_k(ranked_ids, relevant))
        ndcg_values.append(ndcg_at_k(ranked_ids, grades))
        reciprocal_ranks.append(1 / first_relevant if first_relevant and first_relevant <= 10 else 0.0)
        details.append({"query": case["query"], "relevant_grades": grades,
                        "top_5_ids": ranked_ids[:5],
                        "first_relevant_rank": first_relevant, "precision_at_5": p_values[-1],
                        "ndcg_at_10": ndcg_values[-1], "mrr_at_10": reciprocal_ranks[-1],
                        "query_ms": elapsed_ms})
    ordered_times = sorted(times)
    p95_ms = ordered_times[max(0, int(0.95 * len(ordered_times) + 0.999999) - 1)]
    return {"method": name, "queries": len(queries), "precision_at_5": statistics.mean(p_values),
            "ndcg_at_10": statistics.mean(ndcg_values), "mrr_at_10": statistics.mean(reciprocal_ranks),
            "mean_query_ms": statistics.mean(times), "median_query_ms": statistics.median(times),
            "p95_query_ms": p95_ms,
            "per_query": details}


def measure_warm_repeats(queries, ranker, repeats=3):
    samples = []
    for _ in range(repeats):
        for case in queries:
            start = time.perf_counter()
            ranker(case["query"])
            samples.append((time.perf_counter() - start) * 1000)
    ordered = sorted(samples)
    return {"repeats_per_query": repeats, "mean_query_ms": statistics.mean(samples),
            "median_query_ms": statistics.median(samples), "p95_query_ms": ordered[int(.95 * (len(ordered)-1))]}


def write_report(path, results):
    lines = ["# Academic Search Benchmark", "", f"Run: {results['run_timestamp_utc']}", "",
             "## Summary", "", f"- Corpus rows: {results['corpus_pages']}",
             f"- Queries: {results['benchmark_queries']}",
             f"- Query set SHA-256: `{results['query_set_sha256']}`", "",
             "| Method | P@5 | nDCG@10 | MRR@10 | Mean ms | Median ms | P95 ms |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for key in ("keyword", "fts5", "semantic"):
        metric = results.get(key)
        if metric:
            lines.append(f"| {key.title()} | {metric['precision_at_5']:.3f} | {metric['ndcg_at_10']:.3f} | "
                         f"{metric['mrr_at_10']:.3f} | {metric['mean_query_ms']:.3f} | "
                         f"{metric['median_query_ms']:.3f} | {metric['p95_query_ms']:.3f} |")
    lines += ["", "## Per-query timings", "",
              "Latency surrounds the ranking call only; it excludes Flask rendering and database lookup.", ""]
    for key in ("keyword", "fts5", "semantic"):
        metric = results.get(key)
        if not metric:
            continue
        lines += [f"### {key.title()}", "", "| Query | First relevant rank | P@5 | nDCG@10 | MRR@10 | ms |",
                  "|---|---:|---:|---:|---:|---:|"]
        for row in metric["per_query"]:
            rank = row["first_relevant_rank"] or "—"
            lines.append(f"| {row['query']} | {rank} | {row['precision_at_5']:.2f} | "
                         f"{row['ndcg_at_10']:.3f} | {row['mrr_at_10']:.3f} | {row['query_ms']:.2f} |")
        lines.append("")
    lines += ["## Reproducibility", "", f"- Python: `{results['python_version']}`",
              f"- Platform: `{results['platform']}`", f"- Semantic model: `{results['semantic_model']}`",
              f"- Semantic model load: {results.get('semantic_model_load_ms') if results.get('semantic_model_load_ms') is not None else 'not measured'} ms",
              f"- Repeated-query warm median: {results.get('semantic_warm_repeats', {}).get('median_query_ms', 'not measured')} ms",
              f"- Query-vector cache stats: `{results.get('semantic_query_cache', 'not measured')}`",
              f"- Corpus rows / queries: {results['corpus_pages']} / {results['benchmark_queries']}",
              "- Labels are in `academic_queries.json`; review them before comparing ranking changes.",
              "- Relevance grades: 3 = directly relevant, 2 = strongly related, 1 = partially relevant. Expanded labels were inferred from titles/abstract text by one reviewer and need independent human review.",
              "- Corpus pages and query-set hash must remain unchanged when attributing score changes to a ranker.", ""]
    lines += ["## Performance follow-ups", "",
              "- Compare warm median and p95 query latency separately from model load time.",
              "- Profile query embedding separately from vector scoring; on a small corpus, embedding is likely the dominant cost.",
              "- Consider a bounded cache for repeated query embeddings and measure cache-hit rate.",
              "- Expand and independently review relevance labels before judging quality improvements.",
              "- Repeat at larger corpus sizes before choosing a vector database or other retrieval infrastructure.",
              "- This 30-row run is not a large-corpus scalability benchmark; compare at 1k, 10k, and 100k pages.", ""]
    Path(path).write_text("\n".join(lines), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--queries", default=str(ROOT / "benchmarks" / "academic_queries.json"))
    parser.add_argument("--output", default=str(ROOT / "benchmarks" / "latest_results.json"))
    parser.add_argument("--report", default=str(ROOT / "benchmarks" / "latest_report.md"))
    parser.add_argument("--keyword-only", action="store_true", help="skip model loading")
    args = parser.parse_args()

    query_path = Path(args.queries)
    query_bytes = query_path.read_bytes()
    cases = json.loads(query_bytes)
    pages = get_all_pages()
    url_by_id = {canonical_page_key(url): url for url, _, _ in pages}
    missing = sorted({doc for case in cases for doc in case["relevant"] if doc not in url_by_id})
    if missing:
        raise SystemExit(f"Benchmark labels not present in search.db: {', '.join(missing)}")

    with (ROOT / "storage" / "index.pkl").open("rb") as stream:
        keyword_index = pickle.load(stream)
    results = {"run_timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "python_version": platform.python_version(), "platform": platform.platform(),
               "semantic_model": "sentence-transformers/all-MiniLM-L6-v2",
               "query_set_sha256": hashlib.sha256(query_bytes).hexdigest(),
               "corpus_pages": len(pages), "benchmark_queries": len(cases),
               "keyword": evaluate("keyword", cases, lambda q: search(q, keyword_index, limit=100)),
               "fts5": evaluate("fts5", cases, lambda q: search_fts5(q, limit=100)),
               "semantic": None, "semantic_error": None, "semantic_model_load_ms": None}
    if not args.keyword_only:
        try:
            from semantic import search_semantic, get_model
            model_start = time.perf_counter()
            get_model()
            results["semantic_model_load_ms"] = (time.perf_counter() - model_start) * 1000
            with (ROOT / "storage" / "semantic.pkl").open("rb") as stream:
                vectors, urls = pickle.load(stream)
            ranker = lambda q: search_semantic(q, vectors, urls, top_k=100)
            results["semantic"] = evaluate("semantic", cases, ranker)
            results["semantic_warm_repeats"] = measure_warm_repeats(cases, ranker)
            from semantic import query_cache_info
            results["semantic_query_cache"] = query_cache_info()
        except Exception as exc:
            results["semantic_error"] = f"{type(exc).__name__}: {exc}"

    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    Path(args.output).write_text(json.dumps(results, indent=2), encoding="utf-8")
    write_report(args.report, results)
    print(json.dumps(results, indent=2))
    if results["semantic_error"]:
        print("\nSemantic evaluation needs the model cached or network access. Keyword evaluation completed.")


if __name__ == "__main__":
    main()
