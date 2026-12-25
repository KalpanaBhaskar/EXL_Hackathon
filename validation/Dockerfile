FROM python:3.11-slim

WORKDIR /app
COPY . .

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

ENV PYTHONUNBUFFERED=1
CMD ["python", "-c", "import json; from common.config import get_settings; from common.db import get_session_factory; from validation.scorer import evaluate_db_against_gold_set; sf=get_session_factory(get_settings().database_url); print(json.dumps(evaluate_db_against_gold_set(sf()), indent=2))"]
