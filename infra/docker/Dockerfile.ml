FROM python:3.12-slim

# Install uv
COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

# Install curl for healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Reuse the backend's dependency set — the ML service shares the same venv
# (mlflow, numpy, scikit-learn are already in pyproject.toml)
COPY backend/pyproject.toml .
COPY backend/uv.lock* .

ENV UV_PROJECT_ENVIRONMENT=/opt/venv
# Install core deps + the 'ml' optional group (mlflow, scikit-learn, xgboost…)
RUN uv sync --no-dev --extra ml

# Copy source (overridden at runtime by the volume mount in dev)
COPY backend/ .

ENV PATH="/opt/venv/bin:$PATH"
ENV PYTHONPATH="/app"

EXPOSE 8001

CMD ["uvicorn", "ml.main:app", "--host", "0.0.0.0", "--port", "8001"]
