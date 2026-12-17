FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HEALFLOW_DB=/data/healflow.db
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && groupadd -r healflow && useradd -r -g healflow healflow && mkdir -p /data && chown healflow:healflow /data
COPY healflow ./healflow
USER healflow
EXPOSE 8080
CMD ["python","-m","uvicorn","healflow.api:create_app","--factory","--host","0.0.0.0","--port","8080","--no-proxy-headers"]
