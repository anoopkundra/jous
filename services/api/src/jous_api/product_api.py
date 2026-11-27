"""Four bounded product endpoints; no onboarding or tenant selectors."""
from datetime import datetime
from typing import Literal
import unicodedata
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from .dependencies import get_access_service, get_request_identity
from .projects import ProjectService
from .project_economics import PROJECT_EXECUTION_EVIDENCE_SQL, summarize_project_economics

router = APIRouter(prefix="/api")


class CreateProject(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("name", mode="before")
    @classmethod
    def clean_name(cls, value):
        if not isinstance(value, str):
            raise ValueError("Project name required")
        if any(unicodedata.category(c).startswith("C") for c in value):
            raise ValueError("Project name contains control characters")
        value = value.strip()
        if not value:
            raise ValueError("Project name required")
        return value

    @field_validator("description")
    @classmethod
    def plain_description(cls, value):
        if value is not None and any(unicodedata.category(c).startswith("C")
                                     and c not in "\n\r\t" for c in value):
            raise ValueError("Invalid description")
        return value


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    name: str
    description: str | None
    status: str
    created_at: datetime
    updated_at: datetime


class ProjectPage(BaseModel):
    projects: list[ProjectResponse]
    next_cursor: UUID | None


class OrganizationResponse(BaseModel):
    id: UUID
    name: str


class MeResponse(BaseModel):
    user_id: UUID
    organization: OrganizationResponse


class ExecutedSupplyEvidence(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    logical_model_id: str
    supplier_id: str
    underlying_provider: str
    reported_provider_id: str | None
    route_id: str | None
    execution_count: int


class ProjectEconomicsResponse(BaseModel):
    """Allowlisted customer projection; processor rows never cross this DTO."""
    model_config = ConfigDict(extra="forbid", strict=True)
    project_id: UUID
    task_count: int
    execution_count: int
    usage_status: Literal["AVAILABLE", "PARTIAL", "UNAVAILABLE"]
    usage_event_count: int
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    economic_status: Literal[
        "NO_EXECUTION", "NO_EVIDENCE", "INCOMPLETE", "UNAVAILABLE",
        "COMPUTED", "PARTIAL",
    ]
    computed_cost_usd: str | None = Field(default=None, pattern=r"^\d+(?:\.\d+)?$")
    cost_bearer: Literal["JOUS_BORNE", "CUSTOMER_DIRECT"] | None
    receipt_count: int
    executed_supply: list[ExecutedSupplyEvidence]


async def economic_processor(request: Request):
    return request.app.state.economic_post_execution_processor


async def bounded_json(request: Request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON required")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 16384:
            raise HTTPException(413, "Request too large")
        raw.extend(chunk)
    try:
        return CreateProject.model_validate_json(bytes(raw))
    except ValueError:
        # No Pydantic input echo: descriptions can contain private project text.
        raise HTTPException(422, "Invalid project input") from None


def service(access=Depends(get_access_service)):
    return ProjectService(access)


@router.get("/me", response_model=MeResponse)
async def me(identity=Depends(get_request_identity), projects=Depends(service)):
    return await projects.me(identity)


@router.get("/projects", response_model=ProjectPage)
async def list_projects(request: Request, limit: int = Query(50, ge=1, le=100),
                        after: UUID | None = None, identity=Depends(get_request_identity),
                        projects=Depends(service)):
    if set(request.query_params) - {"limit", "after"}:
        raise HTTPException(422, "Invalid query")
    return await projects.list(identity, limit, after)


@router.post("/projects", response_model=ProjectResponse, status_code=201)
async def create_project(request: Request, identity=Depends(get_request_identity),
                         projects=Depends(service)):
    if request.query_params:
        raise HTTPException(422, "Invalid query")
    return await projects.create(identity, await bounded_json(request))


@router.get("/projects/{project_id}", response_model=ProjectResponse)
async def read_project(project_id: UUID, request: Request, identity=Depends(get_request_identity),
                       projects=Depends(service)):
    if request.query_params:
        raise HTTPException(422, "Invalid query")
    return await projects.read(identity, project_id)


@router.get("/projects/{project_id}/economics", response_model=ProjectEconomicsResponse)
async def read_project_economics(
    project_id: UUID, request: Request,
    identity=Depends(get_request_identity), projects=Depends(service),
    processor=Depends(economic_processor),
):
    if request.query_params:
        raise HTTPException(422, "Invalid query")
    # Resolve and authorize project scope through the existing customer path
    # before the separately authorized processor reads receipt economics.
    project = await projects.read(identity, project_id)
    source_rows = (await projects.session.execute(PROJECT_EXECUTION_EVIDENCE_SQL, {
        "organization_id": project.organization_id,
        "project_id": project.id,
    })).mappings().all()
    usage_event_ids = [row["usage_event_id"] for row in source_rows
                       if row["usage_event_id"] is not None]
    receipt_rows = await processor.read_project_economics(
        project.organization_id, project.id, usage_event_ids,
    )
    if receipt_rows is None:
        raise HTTPException(503, "Project economics unavailable")
    return summarize_project_economics(source_rows, receipt_rows, project.id)
