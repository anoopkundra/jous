"""Organization-owned, revocable permission to send task content to OpenAI."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select

from .identity import AccessDenied, RequestIdentity
from .models import ProviderConnection, ProviderDataTransmissionAuthorization
from .permissions import Action, PermissionService
from .projects import ProjectService

OPENAI_INPUT_COUNT = "OPENAI_INPUT_COUNT"
OPENAI_RESPONSES_EXECUTION = "OPENAI_RESPONSES_EXECUTION"
SUPPORTED_PURPOSES = frozenset({OPENAI_INPUT_COUNT, OPENAI_RESPONSES_EXECUTION})
POLICY_VERSION = "jous.openai.data-transmission.v1"


def require_transmission_authorization(grant, *, organization_id: UUID,
                                       connection, purpose: str) -> None:
    """Fail closed on tenant, connection, provider, lifecycle, or purpose mismatch."""
    purposes = getattr(grant, "purposes", ())
    if (grant is None or type(organization_id) is not UUID
            or type(getattr(grant, "id", None)) is not UUID
            or type(getattr(connection, "id", None)) is not UUID
            or getattr(grant, "organization_id", None) != organization_id
            or getattr(grant, "connection_id", None) != getattr(connection, "id", None)
            or getattr(grant, "provider_id", None) != "openai"
            or getattr(connection, "organization_id", None) != organization_id
            or getattr(connection, "provider_id", None) != "openai"
            or getattr(connection, "authorization_type", None) != "API_KEY"
            or getattr(connection, "status", None) != "ACTIVE"
            or getattr(grant, "revoked_at", None) is not None
            or type(getattr(grant, "authorization_version", None)) is not int
            or grant.authorization_version < 1
            or getattr(grant, "policy_version", None) != POLICY_VERSION
            or not purposes or not set(purposes) <= SUPPORTED_PURPOSES
            or purpose not in purposes):
        raise ValueError("Provider data transmission authorization denied")


class ProviderDataTransmissionService:
    """CRUD for safe authorization metadata; no credentials or provider calls."""
    def __init__(self, access):
        self.access = access
        self.session = access.session
        self.permissions = PermissionService(access)
        self.projects = ProjectService(access)

    async def _org(self, identity, action):
        scope = await self.projects.organization(identity)
        await self.permissions.authorize(scope, action)
        return scope

    async def create(self, identity: RequestIdentity, connection_id: UUID, purposes):
        scope = await self._org(identity, Action.CREATE_PROVIDER_TRANSMISSION_AUTHORIZATION)
        purposes = frozenset(purposes)
        if not purposes or not purposes <= SUPPORTED_PURPOSES:
            raise AccessDenied()
        connection = await self.session.scalar(select(ProviderConnection).where(
            ProviderConnection.id == connection_id,
            ProviderConnection.organization_id == scope.organization_id,
        ).with_for_update())
        if (connection is None or connection.status != "ACTIVE" or connection.provider_id != "openai"
                or connection.authorization_type != "API_KEY"):
            raise AccessDenied()
        previous = await self.session.scalar(select(ProviderDataTransmissionAuthorization.authorization_version)
            .where(ProviderDataTransmissionAuthorization.organization_id == scope.organization_id,
                   ProviderDataTransmissionAuthorization.connection_id == connection_id)
            .order_by(ProviderDataTransmissionAuthorization.authorization_version.desc()).limit(1))
        active = (await self.session.scalars(select(ProviderDataTransmissionAuthorization).where(
            ProviderDataTransmissionAuthorization.organization_id == scope.organization_id,
            ProviderDataTransmissionAuthorization.connection_id == connection_id,
            ProviderDataTransmissionAuthorization.revoked_at.is_(None),
        ).with_for_update())).all()
        now = datetime.now(timezone.utc)
        for prior in active:
            prior.revoked_at = now
            prior.revoked_by_user_id = identity.user_id
        row = ProviderDataTransmissionAuthorization(
            id=uuid4(), organization_id=scope.organization_id, connection_id=connection_id,
            provider_id="openai", authorization_version=(previous or 0) + 1,
            allow_input_count=OPENAI_INPUT_COUNT in purposes,
            allow_responses_execution=OPENAI_RESPONSES_EXECUTION in purposes,
            policy_version=POLICY_VERSION, created_by_user_id=identity.user_id,
        )
        self.session.add(row)
        await self.session.flush()
        return self.dto(row)

    async def list(self, identity: RequestIdentity, connection_id: UUID):
        scope = await self._org(identity, Action.LIST_PROVIDER_TRANSMISSION_AUTHORIZATIONS)
        connection = await self.session.scalar(select(ProviderConnection.id).where(
            ProviderConnection.id == connection_id,
            ProviderConnection.organization_id == scope.organization_id,
        ))
        if connection is None:
            raise AccessDenied()
        rows = (await self.session.scalars(select(ProviderDataTransmissionAuthorization).where(
            ProviderDataTransmissionAuthorization.organization_id == scope.organization_id,
            ProviderDataTransmissionAuthorization.connection_id == connection_id,
        ).order_by(ProviderDataTransmissionAuthorization.authorization_version.desc()))).all()
        return [self.dto(row) for row in rows]

    async def revoke(self, identity: RequestIdentity, authorization_id: UUID):
        scope = await self._org(identity, Action.REVOKE_PROVIDER_TRANSMISSION_AUTHORIZATION)
        row = await self.session.scalar(select(ProviderDataTransmissionAuthorization).where(
            ProviderDataTransmissionAuthorization.id == authorization_id,
            ProviderDataTransmissionAuthorization.organization_id == scope.organization_id,
        ).with_for_update())
        if row is None:
            raise AccessDenied()
        if row.revoked_at is None:
            row.revoked_at = datetime.now(timezone.utc)
            row.revoked_by_user_id = identity.user_id
            await self.session.flush()
        return self.dto(row)

    @staticmethod
    def dto(row):
        return {"id": row.id, "connection_id": row.connection_id,
                "provider_id": row.provider_id, "authorization_version": row.authorization_version,
                "purposes": sorted(row.purposes), "policy_version": row.policy_version,
                "created_at": row.created_at, "revoked_at": row.revoked_at}
