# AI-powered-healthcare-inventory-and-procurement
## ML Decision Engine

An AI-powered decision support system for predictive inventory management and procurement optimization in healthcare institutions.

## Features

- **Demand Forecasting** – zero-shot time-series forecasting using Chronos-Bolt-Tiny.
- **Adaptive Forecast Correction** – automatic calibration based on historical prediction errors.
- **Dynamic Safety Stock** – risk-aware inventory reserves based on resource criticality and procurement lead time.
- **Predictive Risk Assessment** – shortage prediction, expiry tracking and inventory simulation using FEFO.
- **Procurement Optimization** – quantity and timing recommendations using binary search.
- **Resource Redistribution** – safe inventory redistribution across healthcare facilities using greedy optimization.
- **Digital Twin** – simulation and comparative evaluation of inventory management strategies.

## Technologies

- Python
- PyTorch
- Amazon Chronos-Bolt-Tiny
- NumPy
- FastAPI, Pydantic, Uvicorn
- Matplotlib

## Getting Started

In FirstAId this service runs as the `ml` container of `docker-compose.yml`; see [docker/README.md](docker/README.md). To run it by hand, from `src/ml`:

Install dependencies:

`pip install -r requirements.txt`

Start the ML service:

`uvicorn main:app --port 8001`

API documentation:

`http://localhost:8001/docs`

### Backend contract 2.0

The service implements the FirstAId backend contract (docs/ML_CONTRACT.md in the FirstAId repository):

- `POST /ml/forecast` answers `schema_version` 1.0 (unchanged) and 2.0. A 2.0 request carries the cutoff
  (`as_of_date`) and the planning policy. The answer is the calibrated daily forecast with its safety stock and reorder
  point; without a complete policy it is the plain forecast and a warning.
- `POST /ml/optimize` (2.0) is a thin wrapper around the decision engine. It uses the forecasts and safety stocks the
  backend sends for the location and for every donor, which come from the same morning run.
- `GET /ready` answers 200 once the model is loaded (it is loaded at startup).
- `CHRONOS_MODEL_DIR` can point to a local copy of the weights (default: the Hugging Face id).

Tests: `cd src/ml && pytest` (they use a stand-in for the model, and the real one when `CHRONOS_MODEL_DIR` is set). In Docker, see "Tests" in the FirstAId README.
What changed and why: [CHANGES_FOR_REVIEW.md](CHANGES_FOR_REVIEW.md).

Run the Digital Twin simulation:

`python -m simulation.digital_twin`

## Current Status

Developed for the FirstAId hackathon and tested with synthetic data. It is integrated with the FirstAId backend through contract 2.0 (both calls), and this copy in the FirstAId repository is now the main source (see [UPSTREAM.md](UPSTREAM.md)). The system provides recommendations rather than executing procurement decisions autonomously: a person accepts, modifies or rejects each one in FirstAId.
