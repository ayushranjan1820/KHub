FROM python:3.15-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

# Install dependencies first for layer caching; provider extras are chosen at build time.
ARG EXTRAS="anthropic,openai,observability"
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir ".[${EXTRAS}]"

USER nobody
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
