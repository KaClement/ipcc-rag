# syntax=docker/dockerfile:1.7
# IPCC RAG API: FastAPI + e5-large query embedder (CPU).
#   docker build -t ipcc-backend backend/                         # model baked in (~3.5 GB image)
#   docker build --build-arg BAKE_MODEL=0 -t ipcc-backend backend/   # CI: no model download
ARG PYTHON=3.14

FROM python:${PYTHON}-slim AS deps
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
COPY requirements.txt .
# CPU-only torch: ~200 MB instead of ~2.5 GB with CUDA
RUN pip install --extra-index-url https://download.pytorch.org/whl/cpu -r requirements.txt

FROM deps AS model
ARG BAKE_MODEL=1
ENV HF_HOME=/opt/hf
RUN mkdir -p /opt/hf && if [ "$BAKE_MODEL" = "1" ]; then \
      python -c "from transformers import AutoModel, AutoTokenizer as T; n='intfloat/multilingual-e5-large'; T.from_pretrained(n); AutoModel.from_pretrained(n)"; \
    fi

FROM python:${PYTHON}-slim AS runtime
# OS security fixes released after the base image (picked up by the weekly no-cache rebuild)
RUN apt-get update && apt-get upgrade -y --no-install-recommends && rm -rf /var/lib/apt/lists/*
RUN useradd --create-home --uid 10001 app
COPY --from=deps /opt/venv /opt/venv
# pip is not needed at runtime, and its bundled copies of urllib3, msgpack and setuptools are flagged
# by the image scan: remove it from the venv and from the system Python
RUN /opt/venv/bin/python -m pip uninstall -y -q pip && python -m pip uninstall -y -q pip \
    && rm -rf /usr/local/lib/python*/ensurepip
COPY --from=model --chown=app /opt/hf /opt/hf
ENV PATH=/opt/venv/bin:$PATH HF_HOME=/opt/hf HF_HUB_OFFLINE=1 PYTHONUNBUFFERED=1 \
    IPCC_THREADS=2 IPCC_FIGURES_DIR=/data/figures
WORKDIR /app
COPY --chown=app ipcc_rag ./ipcc_rag
COPY --chown=app app ./app
USER app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
