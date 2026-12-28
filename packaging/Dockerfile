FROM python:3.13.5-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NIA_TODO_HOST=auto \
    NIA_TODO_PORT=8753 \
    NIA_TODO_DATA_DIR=/data \
    NIA_TODO_DB=nia-todo.db

WORKDIR /app

# BrainDump converts browser recordings (webm/ogg) to WAV before sending them
# to a speech-to-text server, so ffmpeg has to exist in the image.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./
COPY wheelhouse ./wheelhouse
RUN pip install --no-cache-dir --no-index --find-links=wheelhouse -r requirements.txt \
    && rm -rf wheelhouse

COPY . .
RUN install -m 755 scripts/nia-todo-admin-password-reset.sh /usr/local/bin/nia-todo-admin-password-reset \
    && mkdir -p /data \
    && useradd -m -u 10001 nia-todo \
    && chown -R nia-todo:nia-todo /data

USER nia-todo
EXPOSE 8753
VOLUME ["/data"]

CMD ["./start.sh"]
