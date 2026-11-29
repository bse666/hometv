FROM python:3.13-slim

ARG TARGETARCH

# ffmpeg: probing and encoding. fonts: subtitles and the channel overlay.
# VA-API drivers enable optional hardware encoding (HOMETV_HWACCEL);
# the Intel ones only exist for amd64.
RUN sed -i 's/^Components: main$/Components: main non-free non-free-firmware/' /etc/apt/sources.list.d/debian.sources \
    && apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core mesa-va-drivers \
    && if [ "$TARGETARCH" = "amd64" ]; then \
         apt-get install -y --no-install-recommends intel-media-va-driver-non-free i965-va-driver libmfx-gen1.2 \
         || apt-get install -y --no-install-recommends intel-media-va-driver i965-va-driver; \
       fi \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf /app/src

ENV HOMETV_MEDIA_DIRS=/media \
    HOMETV_DATA_DIR=/data \
    HOMETV_PORT=8410 \
    PYTHONUNBUFFERED=1

# Runs as any UID the host chooses (TrueNAS apps default to 568:568);
# /data only has to be writable for that user.
RUN mkdir -p /data /media && chmod 0777 /data
VOLUME ["/data"]
EXPOSE 8410

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"HOMETV_PORT\",\"8410\")}/health', timeout=4)"

ENTRYPOINT ["hometv"]
CMD ["serve"]
