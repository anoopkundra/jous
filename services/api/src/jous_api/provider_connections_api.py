"""Authenticated customer connection lifecycle; no execution or secret read route."""
from datetime import datetime
import json
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from .credential_authority import CredentialAuthorityUnavailable
from .dependencies import get_access_service, get_request_identity
from .permissions import Action
from .provider_connections import ProviderConnectionService


router = APIRouter(prefix="/api/providers/openai/connections")


class ConnectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    credential: SecretStr
    display_label: str | None = Field(default=None, max_length=120)

    @field_validator("credential", mode="before")
    @classmethod
    def safe_credential_shape(cls, value):
        if (not isinstance(value, str) or not value or len(value) > 8192
                or any(ord(character) < 33 or ord(character) > 126 for character in value)):
            raise ValueError("Invalid credential")
        return value

    @field_validator("display_label", mode="before")
    @classmethod
    def safe_label(cls, value):
        if value is None:
            return None
        if (not isinstance(value, str) or not value.strip() or len(value) > 120
                or any(ord(character) < 32 or ord(character) == 127 for character in value)):
            raise ValueError("Invalid display label")
        return value.strip()


class ReplaceCredentialInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    credential: SecretStr

    @field_validator("credential", mode="before")
    @classmethod
    def safe_credential_shape(cls, value):
        return ConnectionInput.safe_credential_shape(value)


class ConnectionResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: UUID
    provider_id: Literal["openai"]
    authorization_type: Literal["API_KEY"]
    status: Literal["ACTIVE", "INVALID", "REVOKED"]
    validation_status: Literal["NOT_VALIDATED", "VALIDATION_FAILED"]
    display_label: str | None
    created_at: datetime
    updated_at: datetime
    last_validated_at: datetime | None
    revoked_at: datetime | None


class ConnectionList(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    connections: list[ConnectionResponse]


def connection_service(request: Request, access=Depends(get_access_service)):
    return ProviderConnectionService(
        access, request.app.state.provider_credential_authority, request.app.state.logger)


async def body(request: Request, model):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON required")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 16384:
            raise HTTPException(413, "Request too large")
        raw.extend(chunk)
    try:
        return model.model_validate_json(bytes(raw))
    except ValueError:
        # Pydantic errors may echo the secret-bearing input; never serialize them.
        raise HTTPException(422, "Invalid provider connection input") from None


def no_query(request: Request):
    if request.query_params:
        raise HTTPException(422, "Invalid query")


@router.get("", response_model=ConnectionList)
async def list_connections(request: Request, identity=Depends(get_request_identity),
                           service=Depends(connection_service)):
    no_query(request)
    return {"connections": await service.list(identity)}


@router.post("", response_model=ConnectionResponse, status_code=201)
async def create_connection(request: Request, identity=Depends(get_request_identity),
                            service=Depends(connection_service)):
    no_query(request)
    await service.authorize(identity, Action.CREATE_PROVIDER_CONNECTION)
    data = await body(request, ConnectionInput)
    try:
        result = await service.create(identity, data.credential.get_secret_value(), data.display_label,
                                      getattr(request.state, "request_id", "not-captured"))
    except CredentialAuthorityUnavailable:
        raise HTTPException(503, "Provider connection unavailable") from None
    return result


@router.put("/{connection_id}/credential", response_model=ConnectionResponse)
async def replace_credential(connection_id: UUID, request: Request,
                             identity=Depends(get_request_identity),
                             service=Depends(connection_service)):
    no_query(request)
    await service.authorize(identity, Action.ROTATE_PROVIDER_CONNECTION)
    data = await body(request, ReplaceCredentialInput)
    try:
        return await service.replace(identity, connection_id, data.credential.get_secret_value(),
                                     getattr(request.state, "request_id", "not-captured"))
    except CredentialAuthorityUnavailable:
        raise HTTPException(503, "Provider connection unavailable") from None


@router.post("/{connection_id}/revoke", response_model=ConnectionResponse)
async def revoke_connection(connection_id: UUID, request: Request,
                            identity=Depends(get_request_identity),
                            service=Depends(connection_service)):
    no_query(request)
    await service.authorize(identity, Action.REVOKE_PROVIDER_CONNECTION)
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 1024:
            raise HTTPException(413, "Request too large")
        raw.extend(chunk)
    if raw:
        if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
            raise HTTPException(415, "JSON required")
        try:
            empty = json.loads(bytes(raw)) == {}
        except ValueError:
            empty = False
        if not empty:
            raise HTTPException(422, "Invalid provider connection input")
    try:
        return await service.revoke(identity, connection_id,
                                    getattr(request.state, "request_id", "not-captured"))
    except CredentialAuthorityUnavailable:
        raise HTTPException(503, "Provider connection unavailable") from None
