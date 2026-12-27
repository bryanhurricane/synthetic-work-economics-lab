FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml README.md ./
COPY LICENSE NOTICE ./
COPY app.py ./app.py
COPY src/ ./src/
COPY practice/invoice_processing/ ./practice/invoice_processing/
RUN pip install --no-cache-dir ".[workbench]" \
    && useradd --uid 10001 --create-home --shell /usr/sbin/nologin swe \
    && mkdir -p /data/workbench \
    && chown -R swe:swe /data

ENV SWE_OLLAMA_BASE_URL=http://host.docker.internal:11434 \
    SWE_WORKBENCH_DIR=/data/workbench
VOLUME ["/data/workbench"]
USER 10001:10001
EXPOSE 8501
CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
