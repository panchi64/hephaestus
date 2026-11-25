"""Component benches, outside the baseline, each gated on its own live endpoints.

Three failure points are measured for each embedding consumer (long-term memory and
cross-chat search):

- **Trigger**: does the agent call the retrieval tool when the question needs it?
- **Retrieval**: do the embeddings and rank fusion return the right item, over keyword?
- **Grounding**: does the model use the recalled content in its answer?

``test_retrieval`` is the retrieval ablation and needs only the embedding endpoint;
``test_endtoend`` is the on/off agent benefit; ``report`` runs both and writes
``runs/FINDINGS.md``. ``test_anthropic_cache`` checks that a Claude thread caches across
turns.
"""
