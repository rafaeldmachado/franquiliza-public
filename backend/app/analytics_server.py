import os
import secrets
from datetime import date
from fastapi import FastAPI, Header, HTTPException, Query
from .analytics import dashboard, snapshot
from .bi.contracts import ReportRequest
from .bi.engine import dashboard as retail_dashboard, AnalyticsBusy
from .db import Store, Session
from sqlalchemy import select
import asyncio
import logging
from contextlib import asynccontextmanager


async def rebuild():
    while True:
        try:
            with Session() as db:
                stores = [(s.tenant_id, s.id) for s in db.scalars(select(Store))]
            for tenant, store in stores:
                try:
                    await asyncio.to_thread(snapshot, tenant, store, force=True)
                except Exception:
                    logging.warning(
                        "Analytics store refresh failed; continuing other stores"
                    )
        except Exception:
            logging.exception("Analytics refresh failed")
        await asyncio.sleep(180)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(rebuild())
    yield
    task.cancel()


app = FastAPI(docs_url=None, redoc_url=None, lifespan=lifespan)


@app.get("/metrics")
def metrics(
    tenant_id: str,
    store_id: str,
    start: date,
    end: date,
    seller: str | None = None,
    x_internal_key: str = Header(default=""),
):
    expected = os.environ.get("INTERNAL_API_KEY", "")
    if not expected or not secrets.compare_digest(expected, x_internal_key):
        raise HTTPException(403)
    return dashboard(tenant_id, store_id, start, end, seller)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/report")
def report(request: ReportRequest, x_internal_key: str = Header(default="")):
    expected = os.environ.get("INTERNAL_API_KEY", "")
    if not expected or not secrets.compare_digest(expected, x_internal_key):
        raise HTTPException(403)
    try:
        return retail_dashboard(request)
    except ValueError:
        raise HTTPException(422, "Consulta analítica inválida") from None
    except AnalyticsBusy:
        raise HTTPException(
            503, "Consulta ocupada", headers={"Retry-After": "5"}
        ) from None
    except Exception:
        logging.warning("Retail analytics query failed")
        raise HTTPException(503, "Consulta analítica indisponível") from None


@app.post("/refresh")
def refresh(
    tenant_id: str = Query(min_length=1, max_length=200),
    store_id: str = Query(min_length=1, max_length=200),
    x_internal_key: str = Header(default=""),
):
    """Trusted bulk-load lifecycle hook; ordinary BFF requests keep their short budget."""
    expected = os.environ.get("INTERNAL_API_KEY", "")
    if not expected or not secrets.compare_digest(expected, x_internal_key):
        raise HTTPException(403)
    from .bi.snapshot import filename, writer

    try:
        with writer:
            path = filename(tenant_id, store_id)
            before = path.stat().st_mtime_ns if path.exists() else None
            snapshot(tenant_id, store_id, force=True)
            if not path.exists() or path.stat().st_mtime_ns == before:
                raise RuntimeError("Snapshot was not published")
    except Exception:
        raise HTTPException(503, "Carga analítica indisponível") from None
    return {"status": "ready"}
