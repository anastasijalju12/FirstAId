# Origin of this code

`src/ml`, `README.md`, `CHANGES_FOR_REVIEW.md` and `.gitignore` in this folder were copied on 10.12.2026 from person 2's ML repository:

- **Repository:** https://github.com/minaOstojic1000/AI-powered-healthcare-inventory-and-procurement
- **Author:** person 2 of the team (GitHub `minaOstojic1000`): the forecasting service, the adaptive safety stock and the decision engine.
- **Branch:** `contract-v2`, commit `e32cef2cde0048241b1bd9b343f5f94ca2c8b92c`.
  - That branch is their `main` (`e30ee09`) plus two commits made on the backend side for contract 2.0.
  - `CHANGES_FOR_REVIEW.md` describes every change.
  - Copied without `src/ml/simulation_results.json`, which is an output of their Digital Twin script.
- **License:** the repository has no license file. The code is used here as part of the same team project.

**FirstAId is now the main source of this code.** Changes are made here, in `ml-service/`. The upstream repository is no longer read by the build. To compare with it, diff `src/ml` against that commit.

Not from upstream (FirstAId's deployment files):

- `Dockerfile`, `.dockerignore`, `UPSTREAM.md`;
- `docker/` (entry point, pinned dependencies, model fetch, offline inputs);
- `vendor/README.md`.

Changed here since the copy: `README.md` (how it runs in FirstAId, current status).
