FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ATLAS_DATA_DIR=/data MALLOC_ARENA_MAX=2
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates fonts-dejavu-core && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN --mount=type=secret,id=build_ca,target=/run/secrets/build_ca if [ -f /run/secrets/build_ca ]; then export PIP_CERT=/run/secrets/build_ca; fi && pip install --no-cache-dir -r requirements.txt
COPY *.py /app/
RUN mkdir -p /data && python -m compileall -q /app
CMD ["python", "-u", "/app/cloud_main.py"]
