from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import desc, select

from app.db import SessionLocal
from app.semantic_diff.engine import execute_semantic_diff
from app.semantic_diff.models import SemanticDiffJob

router = APIRouter(prefix="/diff", tags=["Semantic Differentiator"])


@router.post("/compare")
def compare_document_versions(
    base_version_id: int = Query(..., description="ID of the base DocumentVersion"),
    new_version_id: int = Query(..., description="ID of the new/amended DocumentVersion"),
):
    with SessionLocal() as session:
        try:
            job = execute_semantic_diff(session, base_version_id, new_version_id)
            return {
                "job_id": job.id,
                "base_version_id": job.base_version_id,
                "new_version_id": job.new_version_id,
                "status": job.status,
                "model_used": job.model_used,
                "total_changes_detected": job.total_changes_detected,
                "created_at": job.created_at.isoformat() if job.created_at else None,
            }
        except ValueError as err:
            raise HTTPException(status_code=404, detail=str(err))
        except Exception as err:
            raise HTTPException(status_code=500, detail=f"Comparison failed: {err}")


@router.get("/jobs")
def list_diff_jobs(limit: int = Query(default=20, ge=1, le=100)):
    with SessionLocal() as session:
        jobs = session.scalars(select(SemanticDiffJob).order_by(desc(SemanticDiffJob.created_at)).limit(limit)).all()
        return {
            "jobs": [
                {
                    "id": job.id,
                    "base_version_id": job.base_version_id,
                    "new_version_id": job.new_version_id,
                    "status": job.status,
                    "total_changes_detected": job.total_changes_detected,
                    "model_used": job.model_used,
                    "created_at": job.created_at.isoformat() if job.created_at else None,
                    "completed_at": job.completed_at.isoformat() if job.completed_at else None,
                }
                for job in jobs
            ]
        }


@router.get("/jobs/{job_id}")
def get_diff_job_results(job_id: int):
    with SessionLocal() as session:
        job = session.get(SemanticDiffJob, job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Diff job not found")

        return {
            "job_id": job.id,
            "base_version_id": job.base_version_id,
            "new_version_id": job.new_version_id,
            "status": job.status,
            "model_used": job.model_used,
            "total_changes_detected": job.total_changes_detected,
            "created_at": job.created_at.isoformat() if job.created_at else None,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
            "changes": [
                {
                    "id": item.id,
                    "change_category": item.change_category,
                    "modality_shift": item.modality_shift,
                    "clause_reference": item.clause_reference,
                    "title": item.title,
                    "summary": item.summary,
                    "details": item.details,
                    "base_text_span": item.base_text_span,
                    "base_page": item.base_page,
                    "base_char_start": item.base_char_start,
                    "base_char_end": item.base_char_end,
                    "new_text_span": item.new_text_span,
                    "new_page": item.new_page,
                    "new_char_start": item.new_char_start,
                    "new_char_end": item.new_char_end,
                    "confidence_score": item.confidence_score,
                    "requires_human_review": item.requires_human_review,
                }
                for item in job.items
            ],
        }
