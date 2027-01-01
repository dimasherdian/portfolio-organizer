"""PDC-9 — Import Package (Transfer Masuk).

Facade publik (backward-compatible) dan endpoint FastAPI async untuk mengimpor
arsip `.portfolioorg`. Logika inti berada di subfolder `importer/`.
"""

import asyncio

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.transfer.importer.domain import PackageInvalidError, to_error_payload
from app.transfer.importer.job_adapter import create_job
from app.transfer.importer.stage_fs import stage_package
from app.transfer.importer.swap_fs import swap_in
from app.transfer.importer.use_case import JOB_TYPE, run_import
from app.transfer.importer.verify_fs import verify_package

router = APIRouter(prefix="/transfer", tags=["transfer"])
_background_tasks: set[asyncio.Task[None]] = set()
_PACKAGE_SUFFIX = ".portfolioorg"


class ImportPackageIn(BaseModel):
    package_path: str


@router.post("/import", status_code=202)
async def import_package_endpoint(payload: ImportPackageIn):
    package_path = payload.package_path.strip()
    if (
        not package_path
        or "\x00" in package_path
        or not package_path.lower().endswith(_PACKAGE_SUFFIX)
    ):
        return JSONResponse(
            status_code=400,
            content=to_error_payload(
                PackageInvalidError(
                    "Path package harus berakhiran .portfolioorg.",
                    {"package_path": payload.package_path},
                )
            ),
        )

    job_id = create_job(JOB_TYPE)
    task = asyncio.create_task(run_import(job_id, package_path))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return {"job_id": job_id}


__all__ = [
    "ImportPackageIn",
    "router",
    "stage_package",
    "swap_in",
    "verify_package",
]
