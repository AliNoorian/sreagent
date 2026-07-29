FROM python:3.12-alpine

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN addgroup -S -g 65532 sreagent \
    && adduser -S -D -H -u 65532 -G sreagent sreagent

WORKDIR /app
COPY agent.py /app/agent.py

USER 65532:65532
ENTRYPOINT ["python", "/app/agent.py"]
