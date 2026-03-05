FROM python:3.11-slim
WORKDIR /app
COPY pyproject.toml README.md /app/
COPY api /app/api
COPY worker /app/worker
COPY sim /app/sim
COPY db /app/db
RUN pip install --no-cache-dir -e .
CMD ["uvicorn", "api.app.main:app", "--host", "0.0.0.0", "--port", "8000"]
