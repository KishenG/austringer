# Austringer as a container: the MCP server over streamable HTTP, attached to a shared Chromium over CDP.
# No browser is installed here. The Chromium belongs to the pool named by AUSTRINGER_POOL; this image only
# drives it, so the image stays small and a Chromium CVE is patched in one place.
FROM python:3.12-slim

ARG GIT_REV=unknown
LABEL org.opencontainers.image.title="austringer" \
      org.opencontainers.image.source="https://github.com/KishenG/austringer" \
      org.opencontainers.image.licenses="Apache-2.0" \
      org.opencontainers.image.revision="${GIT_REV}"

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    CRAWL4AI_NO_CLOUD_NOTICE=1

# Playwright's bundled node driver needs libatomic1, which the slim image lacks (found live 18 December 2026:
# "libatomic.so.1: cannot open shared object file", every browser_session_open failed).
RUN apt-get update \
 && apt-get install -y --no-install-recommends libatomic1 \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /src
COPY pyproject.toml LICENSE NOTICE ./
COPY docs/pypi.md ./docs/
COPY austringer ./austringer
RUN pip install . && rm -rf /src

RUN useradd --uid 1000 --create-home --shell /usr/sbin/nologin austringer \
 && mkdir -p /profiles /sites /audit && chown austringer:austringer /profiles /sites /audit
USER austringer
WORKDIR /home/austringer

ENV AUSTRINGER_PROFILES=/profiles \
    AUSTRINGER_SITES=/sites \
    AUSTRINGER_AUDIT=/audit/audit.jsonl

EXPOSE 8080
ENTRYPOINT ["austringer"]
CMD ["--http", "0.0.0.0:8080"]
