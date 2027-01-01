FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check -r requirements.txt
RUN useradd --uid 10001 --create-home hub && mkdir /data && chown hub /data
COPY hub ./hub
COPY seed ./seed
USER hub
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"
CMD ["uvicorn", "hub.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
