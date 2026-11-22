from contextlib import asynccontextmanager

from fastapi import FastAPI, Query
from sqlalchemy import desc, func, select

from app.celery_app import celery_app
from app.db import SessionLocal, init_db
from app.models import Document, DocumentVersion, IngestionFailure, TextChunk
from app.semantic_diff.router import router as semantic_diff_router


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Complyr - RBI Compliance Operating System",
    version="0.2.0",
    description="RBI Ingestion Agent and Semantic Differentiator Agent.",
    lifespan=lifespan,
)

app.include_router(semantic_diff_router)


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/crawl")
def start_crawl():
    task = celery_app.send_task("app.tasks.crawl_rbi_task")
    return {"task_id": task.id, "status": "queued"}


@app.get("/documents")
def list_documents(limit: int = Query(default=50, ge=1, le=200)):
    with SessionLocal() as session:
        docs = session.scalars(select(Document).order_by(desc(Document.first_seen_at)).limit(limit)).all()
        result = []
        for doc in docs:
            version = session.scalar(
                select(DocumentVersion).where(DocumentVersion.document_id == doc.id).order_by(desc(DocumentVersion.fetched_at)).limit(1)
            )
            result.append({
                "id": doc.id,
                "title": doc.title,
                "source_url": doc.source_url,
                "source_page_url": doc.source_page_url,
                "source_name": doc.source_name,
                "version_id": version.id if version else None,
                "sha256": version.sha256 if version else None,
                "publication_date": version.publication_date.isoformat() if version and version.publication_date else None,
                "fetched_at": version.fetched_at.isoformat() if version else None,
                "page_count": version.page_count if version else None,
                "extraction_method": version.extraction_method if version else None,
            })
        return {"documents": result}


@app.get("/search")
def search_documents(q: str = Query(min_length=2), limit: int = Query(default=10, ge=1, le=50)):
    with SessionLocal() as session:
        query = func.plainto_tsquery("english", q)
        rank = func.ts_rank(TextChunk.search_vector, query)
        rows = session.execute(
            select(TextChunk, DocumentVersion, Document, rank.label("rank"))
            .join(DocumentVersion, TextChunk.version_id == DocumentVersion.id)
            .join(Document, DocumentVersion.document_id == Document.id)
            .where(TextChunk.search_vector.op("@@")(query))
            .order_by(desc(rank))
            .limit(limit)
        ).all()
        return {
            "query": q,
            "results": [
                {
                    "title": doc.title,
                    "document_id": doc.id,
                    "version_id": version.id,
                    "source_url": doc.source_url,
                    "page_number": chunk.page_number,
                    "section_heading": chunk.section_heading,
                    "char_start": chunk.char_start,
                    "char_end": chunk.char_end,
                    "text": chunk.content,
                    "sha256": version.sha256,
                    "rank": float(score),
                }
                for chunk, version, doc, score in rows
            ],
        }


@app.get("/failures")
def list_failures(limit: int = Query(default=50, ge=1, le=200)):
    with SessionLocal() as session:
        failures = session.scalars(
            select(IngestionFailure).where(IngestionFailure.resolved_at.is_(None)).order_by(desc(IngestionFailure.created_at)).limit(limit)
        ).all()
        return {"failures": [
            {"id": failure.id, "source_url": failure.source_url, "source_name": failure.source_name,
             "error": failure.error, "created_at": failure.created_at.isoformat()}
            for failure in failures
        ]}
