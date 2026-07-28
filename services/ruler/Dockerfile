FROM python:3.12-slim AS base
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
RUN addgroup --gid 10001 sreagent \
    && adduser --uid 10001 --gid 10001 --disabled-password --gecos "" \
       --no-create-home sreagent
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
USER sreagent
EXPOSE 8080
CMD ["python", "-m", "ruler"]
