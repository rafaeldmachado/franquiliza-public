# syntax=docker/dockerfile:1.14
FROM python:3.13-slim AS ci-deps
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock

FROM ci-deps
# Private runner checkouts can have owner-only modes.
COPY --chmod=u=rwX,go=rX app app
COPY --chmod=u=rwX,go=rX fixtures fixtures
COPY --chmod=644 alembic.ini .
COPY --chmod=u=rwX,go=rX migrations migrations
RUN useradd -m app && mkdir -p /tmp/analytics && chown app:app /tmp/analytics
USER app
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]
