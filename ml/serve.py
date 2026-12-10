"""Container entry point for person 2's ML service (their code is copied in at a pinned commit, unchanged here).

Adds what the deployment needs:
* the model is read from the weights baked into the image (no download at runtime; HF_HUB_OFFLINE=1);
* the model is loaded at startup, and GET /ready answers 200 only once it is loaded (the healthcheck uses it);
* startup and per-request timings are logged.
Run with ONE worker: each worker would hold its own copy of the model.
"""

import logging
import os
import time
from contextlib import asynccontextmanager

from fastapi import Request
from fastapi.responses import JSONResponse

import main  # person 2's FastAPI app (src/ml/main.py)
from forecasting import chronos_model

log = logging.getLogger("ml.serve")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

chronos_model.MODEL_NAME = os.environ.get("CHRONOS_MODEL_DIR", "/opt/models/chronos-bolt-tiny")
app = main.app
_state = {"ready": False, "load_seconds": None}

# Since branch contract-v2 the ML code loads the model at startup and serves /ready itself; only older commits get
# them from here.
if not any(getattr(r, "path", None) == "/ready" for r in app.routes):

    @asynccontextmanager
    async def lifespan(_app):
        started = time.perf_counter()
        chronos_model.load_model()
        _state.update(ready=True, load_seconds=round(time.perf_counter() - started, 2))
        log.info("Model %s loaded in %.2f s", chronos_model.MODEL_NAME, _state["load_seconds"])
        yield

    app.router.lifespan_context = lifespan

    @app.get("/ready")
    def ready():
        if not _state["ready"]:
            return JSONResponse({"status": "loading"}, status_code=503)
        return {"status": "ready", "model_load_seconds": _state["load_seconds"]}


@app.middleware("http")
async def timing(request: Request, call_next):
    started = time.perf_counter()
    response = await call_next(request)
    if request.url.path.startswith("/ml/"):
        log.info("%s %s -> %s in %.3f s", request.method, request.url.path, response.status_code,
                 time.perf_counter() - started)
    return response
