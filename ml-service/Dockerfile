# ML service: person 2's forecasting model and decision engine (contract 2.0), built from this folder.
#   docker compose builds it as the "ml" service (.\start.ps1 does everything).
# Inputs are pinned: the Python packages by hash (docker/requirements.lock.txt) and the model by revision and SHA-256.
# By default they are downloaded during the build (internet needed only then). If ml-service/vendor/ holds them
# (python ml-service/docker/vendor.py, for machines where HTTPS inside Docker is blocked), the build uses those
# instead and needs no network at all.
FROM python:3.12-slim

ARG MODEL_ID=amazon/chronos-bolt-tiny
ARG MODEL_REVISION=a0e552de83495b5c28c14c71c374f3e33280b340
ARG MODEL_SHA256=75068728d376d2bec670379eeef4bfb4d24c0cfe24d957451f8d19b447030a32

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    CHRONOS_MODEL_DIR=/opt/models/chronos-bolt-tiny \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1

COPY docker/requirements.lock.txt /tmp/requirements.lock.txt
# vendor/ is bind-mounted for this step only, so the wheels do not stay in an image layer.
RUN --mount=type=bind,source=vendor,target=/tmp/vendor \
    if ls /tmp/vendor/wheels/*.whl >/dev/null 2>&1; then \
      echo "Installing the pinned packages from ml-service/vendor/wheels (offline)"; \
      pip install --no-cache-dir --no-index --find-links /tmp/vendor/wheels --require-hashes -r /tmp/requirements.lock.txt; \
    else \
      pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock.txt; \
    fi

# Model weights (amazon/chronos-bolt-tiny, Apache License 2.0) with its model card and pinned revision.
COPY docker/fetch_model.py /tmp/fetch_model.py
RUN --mount=type=bind,source=vendor,target=/tmp/vendor \
    python /tmp/fetch_model.py /tmp/vendor/model/chronos-bolt-tiny "$CHRONOS_MODEL_DIR" \
      "$MODEL_ID" "$MODEL_REVISION" "$MODEL_SHA256" \
 && mkdir -p /licenses/chronos-bolt-tiny \
 && cp "$CHRONOS_MODEL_DIR/README.md" /licenses/chronos-bolt-tiny/MODEL_CARD.md \
 && cp "$CHRONOS_MODEL_DIR/REVISION" /licenses/chronos-bolt-tiny/REVISION

# The service code (src/ml) and the container entry point (request timing).
COPY src/ml /opt/ml
COPY UPSTREAM.md /opt/ml/UPSTREAM.md
COPY docker/serve.py /opt/ml/serve.py
WORKDIR /opt/ml

RUN useradd --system --uid 10001 ml
USER ml
EXPOSE 8001
HEALTHCHECK --interval=10s --timeout=5s --start-period=120s --retries=12 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8001/ready', timeout=4).status == 200 else 1)"
# One worker: each worker would load its own copy of the model.
CMD ["uvicorn", "serve:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1"]
