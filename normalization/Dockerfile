FROM python:3.11-slim

WORKDIR /app
COPY . .

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

ENV PYTHONUNBUFFERED=1
CMD ["python", "-c", "from common.config import get_settings; from common.db import get_session_factory; from normalization.service_mapper import run_normalization; sf=get_session_factory(get_settings().database_url); print(run_normalization(sf()))"]
