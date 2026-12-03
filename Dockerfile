# syntax=docker/dockerfile:1
# One image, three roles (api, worker, dashboard). The same image runs on a laptop,
# in QA, in internal production and in a client's environment; only env vars differ.

FROM python:3.12-slim AS build
# The C++ compiler lives only in this stage; the runtime image gets compiled wheels.
RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
COPY research ./research
COPY native ./native
RUN pip install --no-cache-dir --upgrade pip \
 && pip wheel --no-cache-dir --wheel-dir /wheels ".[dashboard]" ./native

FROM python:3.12-slim AS runtime
ARG GIT_SHA=unknown
ARG VERSION=0.1.0
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GIT_SHA=${GIT_SHA} \
    IMAGE_TAG=qrp:${VERSION} \
    QRP_HOME=/data \
    ARTIFACT_ROOT=/data/artefacts
# libgomp1: the OpenMP runtime the C++ kernel links against (compiler not needed here)
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --create-home --uid 10001 qrp \
 && mkdir -p /data/artefacts && chown -R qrp:qrp /data
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels /wheels/*.whl && rm -rf /wheels
WORKDIR /app
COPY --chown=qrp:qrp configs ./configs
USER qrp
EXPOSE 8000 8501
CMD ["qrp", "api", "--host", "0.0.0.0", "--port", "8000"]
