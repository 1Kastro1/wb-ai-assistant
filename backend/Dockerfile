FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client && rm -rf /var/lib/apt/lists/*
ENV PYTHONUNBUFFERED=1 WB_DATA_DIR=/data WB_CONTAINER=1 WB_SECRET_KEY_FILE=/run/secrets/wb_key
WORKDIR /app
COPY requirements.lock.txt .
# Resolve the pinned CPU wheel separately, without mixing package indexes.
RUN set -eu; \
    torch_version="$(sed -n 's/^torch==//p' requirements.lock.txt)"; \
    test -n "$torch_version"; \
    pip install --no-cache-dir --no-deps --index-url https://download.pytorch.org/whl/cpu "torch==${torch_version}+cpu"; \
    pip install --no-cache-dir -r requirements.lock.txt; \
    pip check; \
    python -c "import torch, importlib.metadata as m; assert torch.version.cuda is None; assert not any(d.metadata['Name'].lower().startswith('nvidia-') for d in m.distributions()); assert torch.ones(2).sum().item() == 2"; \
    useradd --uid 10001 --create-home assistant && mkdir /data && chown assistant /data
COPY . .
RUN chmod -R a+rX /app
USER assistant
EXPOSE 8000
CMD ["python","-m","uvicorn","app.main:app","--host","0.0.0.0","--port","8000","--no-access-log"]
