"""Frontend-backend integration: every REST call in the React code must hit a route the backend serves
with that HTTP method. Catches renamed or mistyped endpoints without needing a browser."""

import re
from pathlib import Path

import pytest

FRONTEND_SRC = Path(__file__).resolve().parents[2] / "frontend" / "src"
CALL = re.compile(r"""api\.(get|post|put|patch|del)(?:<[^>(]*>)?\(\s*([`"])(/[^`"]*)\2""")
METHOD = {"get": "get", "post": "post", "put": "put", "patch": "patch", "del": "delete"}


def frontend_calls() -> list[tuple[str, str, str]]:
    calls = []
    for f in sorted(FRONTEND_SRC.rglob("*.ts*")):
        for m in CALL.finditer(f.read_text(encoding="utf-8")):
            path = re.sub(r"\$\{[^}]+\}", "{param}", m.group(3))
            calls.append((f.name, METHOD[m.group(1)], path))
    return calls


@pytest.mark.skipif(not FRONTEND_SRC.exists(), reason="frontend sources not present")
def test_every_frontend_call_matches_a_backend_route(client):
    spec = client.get("/openapi.json").json()
    routes = []
    for path, ops in spec["paths"].items():
        if not path.startswith("/api/v1"):
            continue
        pattern = re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", path[len("/api/v1"):]) + "$")
        routes.append((pattern, set(ops)))

    calls = frontend_calls()
    assert len(calls) > 30, "the call pattern no longer matches the frontend code"
    missing = [
        (file, method.upper(), path)
        for file, method, path in calls
        if not any(p.match(path.replace("{param}", "1")) and method in ops for p, ops in routes)
    ]
    assert missing == []
