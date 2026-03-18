# Repository Notes

## Goal
This repository is the Docker-first workspace for the customized MinerU deployment.
Primary concerns:
- run the Linux MinerU API and web UI locally through Docker
- keep the Docker build cache stable, especially the model base layer
- provide a usable batch-task web frontend for PDF conversion

## Layout
- `Dockerfile`: multi-stage image build for MinerU
- `compose.yaml`: local service orchestration
- `frontend/`: custom web UI
- `docs/`: project docs for the custom deployment
- `docker-output/`: persisted task results from the API container

## Working Rules
- Prefer keeping model download and Python dependency install out of the hot rebuild path.
- Treat `mineru-model-base:cached` as the reusable base image and `mineru-source:stable` as the final app image.
- When editing files manually, use `apply_patch`.
- Keep frontend output compatible with the current FastAPI task endpoints:
  - `/file_parse_async`
  - `/file_parse_status/{task_id}`
  - `/file_parse_result/{task_id}`
  - `/file_parse_download/{task_id}`
  - `/file_parse_files/{task_id}`
  - `/file_parse_file/{task_id}`

## UX Rules
- Design for batch PDF workflows, not single-file forms.
- Prefer clear task state, file-level progress, and result preview over decorative controls.
- Keep result organization aligned with the API output: one folder per PDF.
