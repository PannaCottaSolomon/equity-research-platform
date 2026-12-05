# One image for every backend service (each container runs a different command).
# In production each service, and each model, gets its own image built in CI and pushed to ECR.
# Build from the repository root:  docker build -f infra/Dockerfile -t alphanorm-backend .
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend backend
COPY models models
COPY tests tests

WORKDIR /app/backend
RUN useradd --create-home platform && chown -R platform /app
USER platform
