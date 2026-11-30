"""岩样移交清单与试验室接样接口。

与通用模块路由分开：通用资源按“字段列表 + 状态动作”工作，而移交要
围绕一件实物（delivery_id）关联来源孔、岩样记录、袋标版本和受理结果。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.services import handover

router = APIRouter(prefix="/api/handover", tags=["岩样移交"])


class ManifestRequest(BaseModel):
    request_key: str
    delivery_ids: list[str] = Field(default_factory=list)
    boreholes: list[str] = Field(default_factory=list)
    created_by: str = ""


class AcceptanceRequest(BaseModel):
    manifest_no: str
    delivery_id: str
    scanned_label: str
    borehole: str = ""
    reviewer: str = ""
    note: str = ""


class ReviewRequest(BaseModel):
    reviewer: str = ""
    note: str = ""
    confirmed: bool = True


@router.get("/deliveries", response_model=dict)
def list_deliveries(
    borehole: str = Query(default=""),
    rock_sample_no: str = Query(default=""),
    label_no: str = Query(default=""),
    delivery_id: str = Query(default=""),
    status: str = Query(default=""),
    keyword: str = Query(default=""),
) -> dict[str, Any]:
    items = handover.list_deliveries(
        borehole=borehole.strip(),
        rock_sample_no=rock_sample_no.strip(),
        label_no=label_no.strip(),
        delivery_id=delivery_id.strip(),
        status=status.strip(),
        keyword=keyword.strip(),
    )
    return {"items": items, "total": len(items)}


@router.get("/deliveries/{delivery_id}", response_model=dict)
def get_delivery(delivery_id: str) -> dict[str, Any]:
    delivery = handover.get_delivery(delivery_id)
    if delivery is None:
        raise HTTPException(status_code=404, detail=f"交付件 {delivery_id} 不存在")
    return delivery


@router.get("/deliveries/{delivery_id}/trace", response_model=dict)
def trace_delivery(delivery_id: str) -> dict[str, Any]:
    trace = handover.delivery_trace(delivery_id)
    if trace is None:
        raise HTTPException(status_code=404, detail=f"交付件 {delivery_id} 不存在")
    return trace


@router.post("/manifests", response_model=dict)
def create_manifest(payload: ManifestRequest) -> dict[str, Any]:
    try:
        manifest, reused = handover.create_manifest(
            request_key=payload.request_key,
            delivery_ids=payload.delivery_ids,
            boreholes=payload.boreholes,
            created_by=payload.created_by,
        )
    except handover.HandoverError as error:
        raise HTTPException(
            status_code=409, detail={"code": error.code, "message": error.message, **error.detail}
        ) from error
    return {**manifest, "reused": reused}


@router.get("/manifests", response_model=dict)
def list_manifests(limit: int = Query(default=50, ge=1, le=200)) -> dict[str, Any]:
    items = handover.list_manifests(limit=limit)
    return {"items": items, "total": len(items)}


@router.get("/manifests/{manifest_no}", response_model=dict)
def get_manifest(manifest_no: str) -> dict[str, Any]:
    manifest = handover.get_manifest(manifest_no)
    if manifest is None:
        raise HTTPException(status_code=404, detail=f"移交清单 {manifest_no} 不存在")
    return manifest


@router.get("/manifests/{manifest_no}/export")
def export_manifest(manifest_no: str) -> Response:
    content = handover.manifest_csv(manifest_no)
    if content is None:
        raise HTTPException(status_code=404, detail=f"移交清单 {manifest_no} 不存在")
    return Response(
        content=content.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="handover-{manifest_no}.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/acceptances", response_model=dict)
def accept_sample(payload: AcceptanceRequest) -> dict[str, Any]:
    return handover.accept(
        manifest_no=payload.manifest_no.strip(),
        delivery_id=payload.delivery_id.strip(),
        scanned_label=payload.scanned_label.strip(),
        borehole=payload.borehole.strip(),
        reviewer=payload.reviewer.strip(),
        note=payload.note.strip(),
    )


@router.get("/acceptances/{acceptance_id}", response_model=dict)
def get_acceptance(acceptance_id: str) -> dict[str, Any]:
    acceptance = handover.get_acceptance(acceptance_id)
    if acceptance is None:
        raise HTTPException(status_code=404, detail=f"受理记录 {acceptance_id} 不存在")
    return acceptance


@router.post("/acceptances/{acceptance_id}/review", response_model=dict)
def review_acceptance(acceptance_id: str, payload: ReviewRequest) -> dict[str, Any]:
    if not payload.confirmed:
        raise HTTPException(status_code=400, detail="未确认原袋标，复核未登记")
    acceptance = handover.review_acceptance(
        acceptance_id,
        reviewer=payload.reviewer.strip(),
        note=payload.note.strip(),
    )
    if acceptance is None:
        raise HTTPException(status_code=404, detail=f"受理记录 {acceptance_id} 不存在")
    return acceptance


@router.get("/attempts", response_model=dict)
def list_attempts(
    delivery_id: str = Query(default=""),
    manifest_no: str = Query(default=""),
) -> dict[str, Any]:
    items = handover.attempts(
        delivery_id=delivery_id.strip(), manifest_no=manifest_no.strip()
    )
    return {"items": items, "total": len(items)}
