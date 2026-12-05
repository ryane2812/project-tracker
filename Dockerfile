FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DATA_DIR=/data \
    HOME=/tmp

WORKDIR /srv
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app app
COPY wsgi.py .

# Unraid's default user is nobody:users (99:100). Override with `user:` in compose if needed.
RUN mkdir -p /data && chown 99:100 /data
USER 99:100
VOLUME /data
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=3)"

# One worker with threads: SQLite is the only store. Long timeout because the chat waits on Ollama.
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "8", "--timeout", "330", "wsgi:application"]
