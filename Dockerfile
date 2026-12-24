FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PATH=/app/.venv/bin:$PATH
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 procps && rm -rf /var/lib/apt/lists/*
COPY requirements-docker.txt .
RUN python -m venv /app/.venv && pip install --no-cache-dir --only-binary=:all: --extra-index-url https://download.pytorch.org/whl/cpu -r requirements-docker.txt && pip check
COPY . .
RUN python -c "import torch, numpy, pandas, pandas_ta, xgboost, lightgbm, flask; assert torch.version.cuda is None; print(torch.from_numpy(numpy.ones(2)))"
EXPOSE 5050
CMD ["python", "backend/app.py"]
