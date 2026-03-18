ARG MODEL_BASE_IMAGE=mineru-model-base

FROM pytorch/pytorch:2.8.0-cuda12.8-cudnn9-devel AS mineru-model-base

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1 \
    VLLM_USE_V1=0

WORKDIR /opt/MinerU

RUN apt-get update && \
    apt-get install -y \
        curl \
        fonts-noto-core \
        fonts-noto-cjk \
        fontconfig \
        git \
        libglib2.0-0 \
        libgl1 && \
    fc-cache -fv && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

RUN python -m pip install -U pip setuptools wheel && \
    python -m pip install "mineru[core]>=2.7.0,<2.8" && \
    python -m pip install "pydantic>=2.12.0,<3" "vllm>=0.11.0,<0.12" && \
    mineru-models-download -s modelscope -m all

FROM ${MODEL_BASE_IMAGE} AS mineru-source

WORKDIR /opt/MinerU

COPY MinerU /opt/MinerU

RUN python -m pip install --no-deps -e .

ENTRYPOINT ["/bin/bash", "-c", "export MINERU_MODEL_SOURCE=local && exec \"$@\"", "--"]
