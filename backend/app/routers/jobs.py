from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status

from app.deps import get_current_user
from app.jobs import get_job
from app.models.schemas import JobStatusResponse

router = APIRouter(prefix="/jobs", tags=["jobs"])


@router.get("/{job_id}", response_model=JobStatusResponse)
def job_status(job_id: str, user: dict = Depends(get_current_user)):
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Job not found (it may have expired).")
    return JobStatusResponse(id=job.id, status=job.status, progress=job.progress,
                             result=job.result, error=job.error)
