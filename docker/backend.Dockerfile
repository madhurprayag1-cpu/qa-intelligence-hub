# Base pinned by digest for reproducible scans; Dependabot (docker ecosystem)
# bumps tag and digest together.
FROM python:3.13-slim@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7
WORKDIR /app

# Pull Debian security fixes released after the base image was built.
RUN apt-get update && \
    apt-get upgrade -y --no-install-recommends && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt /app/requirements.txt
# pip is only needed at build time; removing it drops its CVEs from the image.
RUN pip install --no-cache-dir -r /app/requirements.txt && \
    pip uninstall -y pip

COPY backend /app
COPY qa-engine /app/qa-engine
COPY ai-engine /app/ai-engine

RUN ln -s /app/qa-engine /qa-engine && \
    ln -s /app/ai-engine /ai-engine && \
    chmod +x /app/entrypoint.sh

ENV PYTHONPATH=/app:/app/qa-engine:/app/ai-engine
# Fail closed: a container started from this image is a production deploy
# (read-only public demo policy, JWT_SECRET of 32+ characters required) unless
# the runtime explicitly sets ENVIRONMENT=development, as the local compose
# files do.
ENV ENVIRONMENT=production
EXPOSE 8000

ENTRYPOINT ["/app/entrypoint.sh"]
