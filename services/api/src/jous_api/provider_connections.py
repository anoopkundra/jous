"""OpenAI-first, organization-scoped connection lifecycle (execution excluded)."""
from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import select, text

from .credential_authority import CredentialAuthorityUnavailable
from .identity import AccessDenied, RequestIdentity
from .models import ProviderConnection
from .permissions import Action, PermissionService
from .projects import ProjectService


PROVIDER_ID = "openai"
AUTHORIZATION_TYPE = "API_KEY"


def after_commit(session, callback):
    """Register cloud cleanup that must happen only after metadata commits."""
    session.info.setdefault("jous_after_commit", []).append(callback)


def after_rollback(session, callback):
    session.info.setdefault("jous_after_rollback", []).append(callback)


def discard_after_rollback(session, callback):
    callbacks = session.info.get("jous_after_rollback", [])
    if callback in callbacks:
        callbacks.remove(callback)


class ProviderConnectionService:
    def __init__(self, access, authority, logger):
        self.access = access
        self.session = access.session
        self.authority = authority
        self.logger = logger
        self.permissions = PermissionService(access)
        self.projects = ProjectService(access)

    async def _organization(self, identity):
        scope = await self.projects.organization(identity)
        return scope

    async def authorize(self, identity, action):
        org = await self._organization(identity)
        await self.permissions.authorize(org, action)
        return org

    @staticmethod
    def dto(connection):
        # secret_handle is an internal opaque routing token and never leaves here.
        return {
            "id": connection.id,
            "provider_id": connection.provider_id,
            "authorization_type": connection.authorization_type,
            "status": connection.status,
            "validation_status": connection.validation_status,
            "display_label": connection.display_label,
            "created_at": connection.created_at,
            "updated_at": connection.updated_at,
            "last_validated_at": connection.last_validated_at,
            "revoked_at": connection.revoked_at,
        }

    async def list(self, identity):
        org = await self.authorize(identity, Action.LIST_PROVIDER_CONNECTIONS)
        rows = (await self.session.scalars(select(ProviderConnection).where(
            ProviderConnection.organization_id == org.organization_id,
        ).order_by(ProviderConnection.created_at.desc(), ProviderConnection.id))).all()
        return [self.dto(row) for row in rows]

    async def create(self, identity, secret: str, display_label: str | None, request_id="not-captured"):
        org = await self.authorize(identity, Action.CREATE_PROVIDER_CONNECTION)
        connection_id, handle = uuid4(), uuid4()
        try:
            version = await self.authority.store(handle, secret)
        except CredentialAuthorityUnavailable:
            raise
        except Exception:
            raise CredentialAuthorityUnavailable("Credential authority unavailable") from None
        async def clean_uncommitted_secret():
            try:
                await self.authority.revoke(handle, version)
            except Exception:
                self.logger.warning("", extra={"event": "request_failed", "status_code": 503})
        rollback_cleanup = clean_uncommitted_secret
        after_rollback(self.session, rollback_cleanup)
        row = ProviderConnection(
            id=connection_id, organization_id=org.organization_id, provider_id=PROVIDER_ID,
            authorization_type=AUTHORIZATION_TYPE, status="ACTIVE", validation_status="NOT_VALIDATED",
            credential_version=version, secret_handle=handle, display_label=display_label,
            created_by_user_id=identity.user_id,
        )
        self.session.add(row)
        try:
            await self.session.flush()
            await self._audit(org.organization_id, connection_id, version, identity.user_id,
                              "CONNECT", "SUCCEEDED", request_id=request_id)
        except Exception:
            # Compensate the external write; failure remains bounded and secret-free.
            try:
                await self.authority.revoke(handle, version)
            except Exception:
                pass
            discard_after_rollback(self.session, rollback_cleanup)
            raise
        return self.dto(row)

    async def replace(self, identity, connection_id: UUID, secret: str, request_id="not-captured"):
        org = await self.authorize(identity, Action.ROTATE_PROVIDER_CONNECTION)
        row = await self._owned(org.organization_id, connection_id)
        if row.status == "REVOKED":
            raise AccessDenied()
        old_version = row.credential_version
        try:
            new_version = await self.authority.replace(row.secret_handle, secret)
        except CredentialAuthorityUnavailable:
            raise
        except Exception:
            raise CredentialAuthorityUnavailable("Credential authority unavailable") from None
        if new_version <= old_version:
            # Never retire a version already referenced by durable metadata.
            # A non-monotonic authority result is a fail-closed operational fault.
            raise CredentialAuthorityUnavailable("Credential authority unavailable")
        async def clean_uncommitted_version():
            try:
                await self.authority.retire(row.secret_handle, new_version)
            except Exception:
                self.logger.warning("", extra={"event": "request_failed", "status_code": 503})
        after_rollback(self.session, clean_uncommitted_version)
        row.credential_version = new_version
        row.status = "ACTIVE"
        row.validation_status = "NOT_VALIDATED"
        row.last_validated_at = None
        row.updated_at = datetime.now(timezone.utc)
        await self.session.flush()
        await self._audit(org.organization_id, row.id, new_version, identity.user_id,
                          "ROTATE", "SUCCEEDED", request_id=request_id)

        async def retire_old_version():
            try:
                await self.authority.retire(row.secret_handle, old_version)
            except Exception:
                # Metadata already selects the new version. No exception text or
                # secret-bearing value is passed to logging or the HTTP response.
                self.logger.warning("", extra={"event": "request_failed", "status_code": 503})

        after_commit(self.session, retire_old_version)
        return self.dto(row)

    async def revoke(self, identity, connection_id: UUID, request_id: str):
        org = await self.authorize(identity, Action.REVOKE_PROVIDER_CONNECTION)
        row = await self._owned(org.organization_id, connection_id)
        if row.status != "REVOKED":
            row.status = "REVOKED"
            row.revoked_at = datetime.now(timezone.utc)
            row.updated_at = row.revoked_at
            await self.session.flush()
        version = row.credential_version
        handle = row.secret_handle
        result_category = "SUCCEEDED"

        async def retire_current_version():
            try:
                await self.authority.revoke(handle, version)
            except Exception:
                # Durable REVOKED state is authoritative; retrying disconnect is safe.
                self.logger.warning("", extra={"event": "request_failed", "status_code": 503})

        after_commit(self.session, retire_current_version)
        await self._audit(org.organization_id, row.id, version, identity.user_id,
                          "REVOKE", result_category, request_id=request_id)
        return self.dto(row)

    async def _owned(self, organization_id: UUID, connection_id: UUID):
        row = await self.session.scalar(select(ProviderConnection).where(
            ProviderConnection.id == connection_id,
            ProviderConnection.organization_id == organization_id,
        ).with_for_update())
        if row is None:
            raise AccessDenied()
        return row

    async def _audit(self, organization_id, connection_id, version, actor, operation,
                     result_category, request_id=""):
        # No ORM returning, request body, credential, digest, external resource, or
        # provider response is persisted in this append-only lifecycle record.
        await self.session.execute(text("""INSERT INTO public.provider_connection_events
          (id,organization_id,connection_id,credential_version,actor_user_id,operation,result_category,request_id)
          VALUES (:id,:organization_id,:connection_id,:version,:actor,:operation,:result,:request_id)"""), {
            "id": uuid4(), "organization_id": organization_id, "connection_id": connection_id,
            "version": version, "actor": actor, "operation": operation,
            "result": result_category, "request_id": request_id or "not-captured",
        })
