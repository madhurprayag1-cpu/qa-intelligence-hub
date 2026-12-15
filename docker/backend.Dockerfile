# Base pinned by digest for reproducible scans; Dependabot (docker ecosystem)
# bumps tag and digest together.
FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d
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
# Top-level domain packs (`import domains...`): routers, phone masking and the
# a2b3c4d5e6f7 migration import them, so the image cannot start without them.
COPY domains /app/domains

# Run as an unprivileged user (roadmap P1-6). The code stays owned by root and
# read-only to the app; only the runtime state directories (.qa/ for local
# evidence and autonomous-run state, reports/) are writable. The numeric UID
# lets orchestrators that enforce runAsNonRoot verify it without /etc/passwd.
RUN groupadd --system --gid 10001 qah && \
    useradd --system --uid 10001 --gid qah --create-home --home-dir /home/qah \
        --shell /usr/sbin/nologin qah && \
    ln -s /app/qa-engine /qa-engine && \
    ln -s /app/ai-engine /ai-engine && \
    ln -s /app/domains /domains && \
    chmod 0755 /app/entrypoint.sh && \
    mkdir -p /app/.qa /app/reports && \
    chown -R qah:qah /app/.qa /app/reports

ENV PYTHONPATH=/app:/app/qa-engine:/app/ai-engine
# The code directory is not writable by the app user, so skip .pyc writes.
ENV PYTHONDONTWRITEBYTECODE=1
# Fail closed: a container started from this image is a production deploy
# (read-only public demo policy, JWT_SECRET of 32+ characters required) unless
# the runtime explicitly sets ENVIRONMENT=development, as the local compose
# files do.
ENV ENVIRONMENT=production
EXPOSE 8000

USER 10001:10001

ENTRYPOINT ["/app/entrypoint.sh"]
