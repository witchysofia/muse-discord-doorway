FROM python:3.12-slim
WORKDIR /app
COPY doorway ./doorway
COPY config.example.toml ./config.example.toml
RUN useradd --system --home /app doorway && mkdir -p /data && chown -R doorway:doorway /app /data
USER doorway
ENV DOORWAY_STATE_DIR=/data DOORWAY_API_HOST=0.0.0.0 DOORWAY_API_PORT=8765
EXPOSE 8765
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8765/wake', timeout=3)"
CMD ["python3", "-m", "doorway.daemon", "--config", "config.example.toml"]
