# A dependency-only image for the restricted synthetic focused-test executor.
# Build with a context containing only this Dockerfile and the hash lock.
# Keep the base digest aligned with the trusted backend Python base.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
ARG SOURCE_SHA
LABEL org.opencontainers.image.source="https://github.com/madhurprayag1-cpu/qa-intelligence-hub" \
      org.opencontainers.image.revision="${SOURCE_SHA}"
# Apply Debian security fixes released after the pinned base was built,
# matching the existing backend image. Python wheel pins and hashes stay fixed.
RUN apt-get update && \
    apt-get upgrade -y --no-install-recommends && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

COPY autosdlc-sandbox.requirements.lock /tmp/requirements.lock
RUN python -m pip --disable-pip-version-check install --no-cache-dir --only-binary=:all: \
        --require-hashes --no-deps -r /tmp/requirements.lock && \
    python -m pip check && \
    rm -f /tmp/requirements.lock && \
    python -m pip uninstall -y pip
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
USER 65534:65534
WORKDIR /tmp
ENTRYPOINT ["python"]
