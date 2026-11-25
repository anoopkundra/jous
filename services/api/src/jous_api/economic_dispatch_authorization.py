"""Narrow processor-backed authorization for one persisted dispatch claim."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.engine import make_url

from . import economic_processor_transport
from .config import Settings


@dataclass(frozen=True)
class DispatchAuthorizationRequest:
    task_id: UUID
    organization_id: UUID
    project_id: UUID
    actor_user_id: UUID
    dispatch_claim_id: UUID = field(repr=False)
    funding_authority_id: UUID
    funding_authority_version: int
    funding_authority_digest: bytes = field(repr=False)
    route_id: str
    route_version: int
    supplier_id: str
    underlying_provider: str


@dataclass(frozen=True)
class DispatchAuthorization:
    authorized: bool
    reason: str
    credential_authority_ref: str | None = field(default=None, repr=False)
    route_id: str | None = None
    route_version: int | None = None
    supplier_id: str | None = None
    underlying_provider: str | None = None

    def resolver_binding(self) -> dict[str, Any]:
        if not self.authorized or not self.credential_authority_ref:
            raise ValueError("Dispatch authorization is denied")
        return {
            "credential_authority_ref": self.credential_authority_ref,
            "route_id": self.route_id,
            "route_version": self.route_version,
            "supplier_id": self.supplier_id,
            "underlying_provider": self.underlying_provider,
        }


_ROLE_AUTHORITY_SQL = text("""SELECT
  session_user='jous_economic_processor' AND current_user='jous_economic_processor'
  AND r.rolcanlogin AND NOT r.rolsuper AND NOT r.rolbypassrls
  AND NOT r.rolcreatedb AND NOT r.rolcreaterole AND NOT r.rolreplication
  AND NOT r.rolinherit
  AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.member=r.oid)
  AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m
    JOIN pg_catalog.pg_roles member_role ON member_role.oid=m.member
    WHERE m.roleid=r.oid AND
      (member_role.rolname<>'postgres' OR m.inherit_option OR m.set_option))
  FROM pg_catalog.pg_roles r WHERE r.rolname=current_user""")

_SET_CLAIM_SQL = text(
    "SELECT pg_catalog.set_config('jous.dispatch_claim_id', :claim_id, true)"
)

_AUTHORIZE_SQL = text("""SELECT
  a.credential_authority_ref,a.route_id,a.route_version,a.supplier_id
FROM public.tasks t
JOIN public.route_decisions d
  ON d.task_id=t.id AND d.organization_id=t.organization_id
 AND d.project_id=t.project_id AND d.actor_user_id=t.actor_user_id
 AND d.dispatch_claim_id=t.dispatch_claim_id
JOIN public.supplier_funding_authorities a
  ON a.funding_authority_id=d.funding_authority_id
 AND a.authority_version=d.funding_authority_version
 AND a.authority_digest=d.funding_authority_digest
 AND a.route_id=d.selected_route_id AND a.route_version=d.selected_route_version
WHERE t.id=:task_id AND t.organization_id=:organization_id
  AND t.project_id=:project_id AND t.actor_user_id=:actor_user_id
  AND t.dispatch_claim_id=:dispatch_claim_id
  AND t.dispatch_deadline_at > pg_catalog.statement_timestamp()
  AND d.funding_authority_id=:funding_authority_id
  AND d.funding_authority_version=:funding_authority_version
  AND d.funding_authority_digest=:funding_authority_digest
  AND d.selected_route_id=:route_id AND d.selected_route_version=:route_version
  AND a.supplier_id=:supplier_id
  AND a.account_owner='JOUS'
  AND a.cost_bearer='JOUS_BORNE'
  AND (a.scope='JOUS_GLOBAL' OR
       (a.scope='ORGANIZATION' AND a.organization_id=:organization_id))
  AND a.effective_at <= pg_catalog.statement_timestamp()
  AND a.credential_authority_ref IS NOT NULL
  AND pg_catalog.length(pg_catalog.btrim(a.credential_authority_ref)) > 0""")


def _valid_request(request: DispatchAuthorizationRequest) -> bool:
    if not isinstance(request, DispatchAuthorizationRequest):
        return False
    if any(not isinstance(getattr(request, name), UUID) for name in (
        "task_id", "organization_id", "project_id", "actor_user_id",
        "dispatch_claim_id", "funding_authority_id",
    )):
        return False
    if type(request.funding_authority_version) is not int or request.funding_authority_version < 1:
        return False
    if type(request.route_version) is not int or request.route_version < 1:
        return False
    if type(request.funding_authority_digest) is not bytes or len(request.funding_authority_digest) != 32:
        return False
    return all(type(getattr(request, name)) is str and 0 < len(getattr(request, name).strip()) <= 255
               for name in ("route_id", "supplier_id", "underlying_provider"))


class EconomicDispatchAuthorizer:
    """Owns a separate processor pool and exposes only one authorization operation."""

    def __init__(self, settings: Settings):
        self._engine: AsyncEngine | None = None
        self._timeout = settings.database_timeout_seconds
        self._configuration_valid = False
        if settings.economic_processor_database_url is None:
            return
        try:
            connect_args = economic_processor_transport.connection_arguments(settings)
            url = make_url(settings.economic_processor_database_url.get_secret_value()).set(
                drivername="postgresql+asyncpg"
            )
            self._engine = create_async_engine(
                url, pool_size=1, max_overflow=0, pool_timeout=self._timeout,
                pool_pre_ping=True, connect_args=connect_args, echo=False,
                hide_parameters=True,
            )
            self._configuration_valid = True
        except Exception:
            # Keep startup and diagnostics free of credential-bearing config values.
            self._engine = None

    async def authorize(self, request: DispatchAuthorizationRequest) -> DispatchAuthorization:
        if not self._configuration_valid or self._engine is None or not _valid_request(request):
            return DispatchAuthorization(False, "processor_unavailable")
        params = {
            "task_id": request.task_id,
            "organization_id": request.organization_id,
            "project_id": request.project_id,
            "actor_user_id": request.actor_user_id,
            "dispatch_claim_id": request.dispatch_claim_id,
            "funding_authority_id": request.funding_authority_id,
            "funding_authority_version": request.funding_authority_version,
            "funding_authority_digest": request.funding_authority_digest,
            "route_id": request.route_id,
            "route_version": request.route_version,
            "supplier_id": request.supplier_id,
        }
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    if await connection.scalar(_ROLE_AUTHORITY_SQL) is not True:
                        return DispatchAuthorization(False, "processor_unavailable")
                    await connection.execute(_SET_CLAIM_SQL, {
                        "claim_id": str(request.dispatch_claim_id),
                    })
                    row = (await connection.execute(_AUTHORIZE_SQL, params)).mappings().one_or_none()
                    if row is None:
                        return DispatchAuthorization(False, "authority_denied")
                    if (row["route_id"] != request.route_id or
                        row["route_version"] != request.route_version or
                        row["supplier_id"] != request.supplier_id):
                        return DispatchAuthorization(False, "authority_denied")
                    reference = row["credential_authority_ref"]
                    if not isinstance(reference, str) or not reference.strip():
                        return DispatchAuthorization(False, "authority_denied")
                    return DispatchAuthorization(
                        True, "authorized", reference, request.route_id,
                        request.route_version, request.supplier_id,
                        request.underlying_provider,
                    )
        except Exception:
            # No SQL, URL, driver message, or credential can escape this boundary.
            return DispatchAuthorization(False, "processor_unavailable")

    async def dispose(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
