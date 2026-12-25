FROM python:3.11-slim

WORKDIR /app
COPY . .

RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir .

ENV PYTHONUNBUFFERED=1
CMD ["python", "-c", "from common.config import get_settings; from common.db import RawDocumentORM, get_session_factory; from ingestion.storage import LocalObjectStore; from parsing.chunker import parse_and_store_document; s=get_settings(); sf=get_session_factory(s.database_url); store=LocalObjectStore(s.raw_store_dir); sess=sf(); [parse_and_store_document(sess, store, d) for d in sess.query(RawDocumentORM).filter_by(is_current=True).all()]"]
