# MinerU Docker Workspace

This repository is the Docker-first workspace for the customized MinerU deployment.
It now includes:

- a vendored `MinerU/` source tree inside this repository
- a cached Linux GPU MinerU image built directly from that local source
- the FastAPI task service with persistent task results
- a custom batch-task web UI for PDF conversion

## Repository Layout

- `Dockerfile`: multi-stage MinerU image build
- `compose.yaml`: local service orchestration
- `MinerU/`: vendored MinerU source used by Docker builds
- `frontend/`: custom web UI
- `docs/WEB_UI_DESIGN.md`: web product and interaction design
- `docker-output/`: persisted parse results
- `client_example.py`: small API test client

## Build

Build the reusable model base once:

```powershell
docker build `
  -t mineru-model-base:cached `
  --target mineru-model-base `
  --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple `
  -f .\Dockerfile .
```

Then build the application images:

```powershell
cd .\frontend
npm install
npm run build
cd ..
docker compose build
```

The default Python mirror during build is Tsinghua. To switch mirrors:

```powershell
$env:PIP_INDEX_URL = "https://mirrors.aliyun.com/pypi/simple"
docker compose build
```

If you want to force a different prebuilt model base:

```powershell
$env:MODEL_BASE_IMAGE = "mineru-model-base:cached"
docker compose build
```

## Start Services

Start the API and the new web UI:

```powershell
docker compose up -d mineru-api mineru-web
```

URLs:

- API docs: `http://127.0.0.1:8000/docs`
- Web UI: `http://127.0.0.1:8080`

Optional OpenAI-compatible server:

```powershell
docker compose --profile openai-server up -d mineru-openai-server
```

## Web UI Features

- create one task with multiple PDFs
- upload completes, then task starts automatically
- task-level and file-level progress
- preview markdown, JSON, and images
- download one task as a ZIP
- output level selection:
  - `Standard`: markdown and related images
  - `Complete`: standard output plus intermediate JSON files

## Result Storage

API task results are persisted under:

`C:\Users\lihaiyang\Desktop\mineru-server\docker-output\tasks`

Each async task keeps:

- uploaded source files
- generated result files
- task status metadata
- a full task ZIP archive

## API Smoke Test

You can still send a direct API request:

```powershell
python .\client_example.py C:\path\to\file.pdf --backend hybrid-auto-engine
```

To force the non-VLM path:

```powershell
python .\client_example.py C:\path\to\file.pdf --backend pipeline
```

If your machine has `http_proxy` or `https_proxy` configured, local requests to
`127.0.0.1` may be misrouted and show `502`. For command-line tests, disable
proxy inheritance explicitly.
