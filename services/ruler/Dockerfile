FROM python:3.12-slim AS base
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
RUN adduser --system --no-create-home sreagent
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
USER sreagent
CMD ["python", "-m", "ruler"]
