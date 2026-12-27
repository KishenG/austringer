# A plain Chrome window for sites with a bot check: see windowd.py. The base image is the pool of the compose
# example, so both run the same Chrome and share its layers.
FROM dgtlmoon/sockpuppetbrowser:0.0.5
LABEL org.opencontainers.image.title="austringer-window" \
      org.opencontainers.image.source="https://github.com/KishenG/austringer" \
      org.opencontainers.image.licenses="Apache-2.0"
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends novnc openbox python3-aiohttp tigervnc-standalone-server \
 && rm -rf /var/lib/apt/lists/*
COPY windowd.py /windowd.py
RUN mkdir -p /tmp/.X11-unix && chmod 1777 /tmp/.X11-unix
USER chrome
WORKDIR /home/chrome
EXPOSE 3000
ENTRYPOINT ["tini", "-g", "--", "/usr/bin/python3", "/windowd.py"]
CMD []
