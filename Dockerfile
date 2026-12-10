# RedZone cloud server: the brain, run once for every subscriber.
#   docker build -t redzone-cloud .
#   docker run -p 8080:8080 -v rzdata:/data -e RZ_BASE_URL=https://redzone.example.com redzone-cloud
# See deploy/cloud.md.
FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 RZ_DATA_DIR=/data PORT=8080
WORKDIR /app
COPY requirements.txt .
# Only what the server needs: no audio, TV or adb packages.
RUN grep -E '^(fastapi|starlette|uvicorn|httpx|PyYAML|websockets)==' requirements.txt > req-cloud.txt \
 && pip install --no-cache-dir -r req-cloud.txt
COPY redzone ./redzone
RUN useradd -r -u 10001 rz && mkdir -p /data && chown rz /data
USER rz
VOLUME /data
EXPOSE 8080
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8080/healthz')"
CMD ["python", "-m", "redzone.cloud"]
