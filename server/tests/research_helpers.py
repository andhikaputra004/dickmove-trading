"""Shared set-up of the Q6-Q10 tests: frozen protocols on the synthetic random walk, and finished studies."""
from test_lab_api import attempt, draft, frozen, ok, synthetic


def study(client, path, body, key="s1"):
    return ok(client.post(path, json=dict(body, idempotency_key=key)))
