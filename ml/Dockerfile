# ML service (person 2's forecasting service and decision engine, contract 2.0) for docker compose.
# Every input is fetched and verified beforehand by `python vendor.py` (pinned wheels with hashes, the model at a
# pinned revision checked by SHA-256, the ML code at a pinned commit), so this build needs no network:
#   docker build --network=none -t firstaid-ml ml
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    CHRONOS_MODEL_DIR=/opt/models/chronos-bolt-tiny \
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1

COPY requirements.lock.txt /tmp/requirements.lock.txt
# The wheels are bind-mounted for this step only, so they do not stay in an image layer.
RUN --mount=type=bind,source=vendor/wheels,target=/tmp/wheels \
    pip install --no-cache-dir --no-index --find-links /tmp/wheels --require-hashes -r /tmp/requirements.lock.txt

# Model weights (amazon/chronos-bolt-tiny, Apache License 2.0) with its model card and pinned revision.
COPY vendor/model/chronos-bolt-tiny ${CHRONOS_MODEL_DIR}
RUN mkdir -p /licenses/chronos-bolt-tiny \
 && cp ${CHRONOS_MODEL_DIR}/README.md /licenses/chronos-bolt-tiny/MODEL_CARD.md \
 && cp ${CHRONOS_MODEL_DIR}/REVISION /licenses/chronos-bolt-tiny/REVISION

# Person 2's code at the pinned commit; serve.py adds request timing (and, for older commits, startup loading and /ready).
COPY vendor/ml-src/src/ml /opt/ml
COPY vendor/ml-src/PINNED_COMMIT /opt/ml/PINNED_COMMIT
COPY serve.py /opt/ml/serve.py
WORKDIR /opt/ml

RUN useradd --system --uid 10001 ml
USER ml
EXPOSE 8001
HEALTHCHECK --interval=10s --timeout=5s --start-period=120s --retries=12 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8001/ready', timeout=4).status == 200 else 1)"
# One worker: each worker would load its own copy of the model.
CMD ["uvicorn", "serve:app", "--host", "0.0.0.0", "--port", "8001", "--workers", "1"]
