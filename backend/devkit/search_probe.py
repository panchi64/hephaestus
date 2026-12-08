"""Measures what a SearXNG instance returns: which engines answer, and how varied the hits are.

Point it at a dev instance's SearXNG, never the operator's: every query leaves from this
machine's IP, and engines that see too many from one address start refusing it.

    uv run python -m devkit.search_probe --url http://127.0.0.1:PORT
    uv run python -m devkit.search_probe --url ... --engines duckduckgo,bing,brave
    uv run python -m devkit.search_probe --url ... --per-engine duckduckgo,bing,mojeek
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

import httpx2

from core.serde import parse_json
from services.shapes import as_dict, as_list, as_str, dict_list

QUERIES: tuple[tuple[str, str], ...] = (
    ("fact", "boiling point of water at 3000 m altitude"),
    ("fact", "who designed the Eiffel Tower"),
    ("fact", "population of Montevideo"),
    ("current", "latest stable Python release"),
    ("current", "EU AI Act enforcement timeline"),
    ("current", "Apple M5 chip benchmarks"),
    ("tech", "rust tokio vs async-std comparison"),
    ("tech", "sqlite WAL mode concurrent writers"),
    ("tech", "solidjs createAsync suspense error boundary"),
    ("tech", "fastapi background tasks vs celery"),
    ("tech", "postgres jsonb index performance gin"),
    ("product", "best mechanical keyboard for programming 2026"),
    ("product", "framework laptop 16 review"),
    ("product", "self-hosted password manager comparison"),
    ("science", "intermittent fasting meta-analysis outcomes"),
    ("science", "CRISPR base editing clinical trials"),
    ("science", "transformer attention scaling laws paper"),
    ("howto", "how to descale an espresso machine with citric acid"),
    ("howto", "repot a monstera without damaging roots"),
    ("niche", "smolvm virtio-fs macos"),
    ("niche", "history of the Antikythera mechanism reconstruction"),
    ("local", "best ramen in Madrid"),
    ("intl", "receta tradicional de paella valenciana"),
    ("intl", "Unterschied zwischen GmbH und UG"),
)


@dataclass
class QueryReport:
    kind: str
    query: str
    results: int
    distinct_hosts: int
    top_host_share: int
    multi_engine: int
    engines: dict[str, int]
    unresponsive: list[str]
    suggestions: int
    error: str | None = None


@dataclass
class Summary:
    queries: int
    empty: int
    mean_results: float
    mean_distinct_hosts: float
    mean_multi_engine: float
    engine_hits: dict[str, int] = field(default_factory=dict)
    engine_queries: dict[str, int] = field(default_factory=dict)
    unresponsive: dict[str, int] = field(default_factory=dict)


def _host(url: str) -> str:
    host = urlsplit(url).hostname or ""
    return host.removeprefix("www.")


def run_query(
    client: httpx2.Client, base: str, kind: str, query: str, engines: str | None, top: int
) -> QueryReport:
    params: dict[str, str] = {"q": query, "format": "json"}
    if engines:
        params["engines"] = engines
    try:
        resp = client.get(f"{base}/search", params=params)
        _ = resp.raise_for_status()
        data = as_dict(parse_json(resp.content)) or {}
    except (httpx2.HTTPError, ValueError) as exc:
        return QueryReport(kind, query, 0, 0, 0, 0, {}, [], 0, error=str(exc))
    hits = dict_list(data.get("results"))[:top]
    engines_of = [[e for e in as_list(r.get("engines")) or [] if isinstance(e, str)] for r in hits]
    hosts = Counter(_host(as_str(r.get("url")) or "") for r in hits)
    unresponsive = [
        f"{pair[0]}: {pair[1]}"
        for pair in map(as_list, as_list(data.get("unresponsive_engines")) or [])
        if pair is not None and len(pair) == 2
    ]
    return QueryReport(
        kind=kind,
        query=query,
        results=len(hits),
        distinct_hosts=len(hosts),
        top_host_share=max(hosts.values(), default=0),
        multi_engine=sum(1 for names in engines_of if len(names) > 1),
        engines=dict(Counter(e for names in engines_of for e in names)),
        unresponsive=unresponsive,
        suggestions=len(as_list(data.get("suggestions")) or []),
    )


def summarize(reports: list[QueryReport]) -> Summary:
    answered = [r for r in reports if r.results]

    def mean(values: list[int]) -> float:
        return statistics.fmean(values) if values else 0.0

    hits: Counter[str] = Counter()
    present: Counter[str] = Counter()
    down: Counter[str] = Counter()
    for r in reports:
        hits.update(r.engines)
        present.update(r.engines.keys())
        down.update(u.split(":", 1)[0] for u in r.unresponsive)
    return Summary(
        queries=len(reports),
        empty=len(reports) - len(answered),
        mean_results=mean([r.results for r in reports]),
        mean_distinct_hosts=mean([r.distinct_hosts for r in answered]),
        mean_multi_engine=mean([r.multi_engine for r in answered]),
        engine_hits=dict(hits.most_common()),
        engine_queries=dict(present.most_common()),
        unresponsive=dict(down.most_common()),
    )


def probe(
    base: str, engines: str | None, delay_s: float, top: int, limit: int | None
) -> tuple[list[QueryReport], Summary]:
    reports: list[QueryReport] = []
    with httpx2.Client(timeout=20.0, follow_redirects=False) as client:
        for i, (kind, query) in enumerate(QUERIES[:limit]):
            if i:
                time.sleep(delay_s)
            reports.append(run_query(client, base, kind, query, engines, top))
            print(f"  [{i + 1}/{len(QUERIES[:limit])}] {query}", file=sys.stderr)
    return reports, summarize(reports)


def _print_summary(label: str, s: Summary) -> None:
    print(f"\n## {label}")
    print(
        f"queries {s.queries}, empty {s.empty}, mean results {s.mean_results:.1f}, "
        + f"mean distinct hosts {s.mean_distinct_hosts:.1f}, "
        + f"mean multi-engine hits {s.mean_multi_engine:.1f}"
    )
    print(f"engine hits (results): {s.engine_hits}")
    print(f"engine reach (queries answered): {s.engine_queries}")
    print(f"unresponsive (queries): {s.unresponsive}")


class _Args(argparse.Namespace):
    url: str = ""
    engines: str | None = None
    per_engine: str | None = None
    delay: float = 2.0
    top: int = 10
    limit: int | None = None
    json: bool = False


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure a SearXNG instance's engines.")
    _ = parser.add_argument("--url", required=True, help="SearXNG base URL")
    _ = parser.add_argument("--engines", help="comma-separated engines to request")
    _ = parser.add_argument(
        "--per-engine", help="comma-separated engines, each probed alone over the query set"
    )
    _ = parser.add_argument("--delay", type=float, default=2.0, help="seconds between queries")
    _ = parser.add_argument("--top", type=int, default=10, help="hits counted per query")
    _ = parser.add_argument("--limit", type=int, help="run only the first N queries")
    _ = parser.add_argument("--json", action="store_true", help="print the raw reports as JSON")
    args = parser.parse_args(namespace=_Args())
    base = args.url.rstrip("/")

    runs: list[tuple[str, str | None]]
    if args.per_engine:
        runs = [(name, name) for name in args.per_engine.split(",")]
    else:
        runs = [(args.engines or "instance defaults", args.engines)]

    output: dict[str, object] = {}
    for label, engines in runs:
        print(f"probing {label}", file=sys.stderr)
        reports, summary = probe(base, engines, args.delay, args.top, args.limit)
        output[label] = {"summary": asdict(summary), "queries": [asdict(r) for r in reports]}
        if not args.json:
            _print_summary(label, summary)
    if args.json:
        print(json.dumps(output, indent=1))


if __name__ == "__main__":
    main()
