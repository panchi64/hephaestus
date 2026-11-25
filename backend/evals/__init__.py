"""What measures the platform against live models. None of it runs in ``uv run pytest``.

- ``suite/`` is the evaluation suite: everyday scenarios driven through a dev instance and
  scored as Function and Voice (``python -m evals.suite.run``).
- ``drive/`` is how the suite drives the instance: the HTTP client, the recording proxy,
  the turn timeline.
- ``bench/`` holds component benches outside the baseline: whether the embeddings beat
  keyword retrieval and help an agent, and whether a Claude thread caches across turns
  (``uv run pytest evals/bench -n0``). All corpora are synthetic, never read from
  ``data/``.
"""
