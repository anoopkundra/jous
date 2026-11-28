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
class CustomerDirectDispatchAuthorizationRequest:
    """Purpose- and connection-bound E1C request; never returns a secret reference."""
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
    provider_connection_id: UUID
    credential_version: int
    transmission_authorization_id: UUID
    transmission_authorization_version: int
    pricing_version_id: str
    request_sha256: bytes = field(repr=False)
    context_sha256: bytes = field(repr=False)
    admission_evidence_sha256: bytes = field(repr=False)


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

# This is a separate CUSTOMER_DIRECT branch. The JOUS/JOUS_BORNE statement
# above remains the unchanged authority for Jous-funded dispatch.
_AUTHORIZE_CUSTOMER_DIRECT_SQL = text("""SELECT TRUE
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
JOIN public.route_pricing_versions p
  ON p.pricing_version_id=d.pricing_version_id AND p.route_id=d.selected_route_id
 AND p.route_version=d.selected_route_version AND p.service_tier=d.service_tier
 AND p.currency=d.currency AND p.billing_basis=d.billing_basis
JOIN public.provider_connections c
  ON c.id=:provider_connection_id AND c.organization_id=t.organization_id
JOIN public.provider_data_transmission_authorizations x
  ON x.id=:transmission_authorization_id AND x.organization_id=t.organization_id
 AND x.connection_id=c.id
WHERE t.id=:task_id AND t.organization_id=:organization_id
  AND t.project_id=:project_id AND t.actor_user_id=:actor_user_id
  AND t.dispatch_claim_id=:dispatch_claim_id
  AND t.dispatch_deadline_at > pg_catalog.statement_timestamp()
  AND d.funding_authority_id=:funding_authority_id
  AND d.funding_authority_version=:funding_authority_version
  AND d.funding_authority_digest=:funding_authority_digest
  AND d.selected_route_id=:route_id AND d.selected_route_version=:route_version
  AND d.selected_route_id='openai.gpt-6-2-sol.customer-direct.v1'
  AND d.logical_model_id='jous.text.general.v1'
  AND t.logical_model_id='jous.text.general.v1'
  AND t.underlying_provider='openai'
  AND a.scope='ORGANIZATION' AND a.organization_id=t.organization_id
  AND a.supplier_id='openai' AND a.account_owner='CUSTOMER'
  AND a.cost_bearer='CUSTOMER_DIRECT'
  AND a.effective_at<=pg_catalog.statement_timestamp()
  AND a.credential_authority_ref=( 'customer-provider-connection:' || c.id::text || ':v' || c.credential_version::text)
  AND c.provider_id='openai' AND c.authorization_type='API_KEY'
  AND c.status='ACTIVE' AND c.credential_version=:credential_version
  AND x.provider_id='openai' AND x.authorization_version=:transmission_authorization_version
  AND x.allow_input_count AND x.revoked_at IS NULL
  AND x.policy_version='jous.openai.data-transmission.v1'
  AND d.pricing_version_id=:pricing_version_id
  AND p.pricing_status='approved' AND p.source_type='provider_published'
  AND p.currency='USD' AND p.billing_basis='openai_input_cached_output_reference_v1'
  AND p.input_price_per_1m=2.000000000000
  AND p.cached_input_price_per_1m=0.100000000000
  AND p.output_price_per_1m=10.000000000000
  AND NOT p.provider_fee_applicable AND NOT p.gateway_fee_applicable
  AND p.effective_from<=pg_catalog.statement_timestamp()
  AND pg_catalog.statement_timestamp()<p.valid_until
  AND NOT EXISTS (SELECT 1 FROM public.route_pricing_revocations r
                  WHERE r.pricing_version_id=p.pricing_version_id)
  AND t.token_bound_method='OPENAI_RESPONSES_INPUT_COUNT_V1'
  AND t.token_bound_evidence->>'connection_id'=c.id::text
  AND t.token_bound_evidence->>'credential_version'=c.credential_version::text
  AND t.token_bound_evidence->>'transmission_authorization_id'=x.id::text
  AND t.token_bound_evidence->>'transmission_authorization_version'=x.authorization_version::text
  AND t.token_bound_evidence->>'route_id'=d.selected_route_id
  AND t.token_bound_evidence->>'route_version'=d.selected_route_version::text
  AND t.token_bound_evidence->>'provider_model_id'='gpt-6.2-sol'
  AND t.token_bound_evidence->>'logical_capability'='jous.text.general.v1'
  AND t.token_bound_evidence->>'request_sha256'=encode(:request_sha256,'hex')
  AND t.token_bound_evidence->>'context_sha256'=encode(:context_sha256,'hex')
  AND t.request_sha256=:request_sha256 AND t.context_sha256=:context_sha256
  AND t.token_bound_evidence->>'provider_count' ~ '^(0|[1-9][0-9]{0,4})$'
  AND (t.token_bound_evidence->>'provider_count')::integer<=31744
  AND t.request_parameters::jsonb->'admission_authority'->>'context_sha256'=encode(:context_sha256,'hex')
  AND t.request_parameters::jsonb->'admission_authority'->'context_bound'->>'value'=
      t.token_bound_evidence->>'provider_count'
  AND t.request_parameters::jsonb->'admission_authority'->'context_bound'->>'unit'='input_tokens'
  AND d.snapshot_sha256=pg_catalog.sha256(pg_catalog.convert_to(d.decision_snapshot,'UTF8'))
  AND d.decision_snapshot::jsonb->>'admission_evidence_sha256'=encode(:admission_evidence_sha256,'hex')
  AND t.request_parameters::jsonb->'admission_authority'->>'evidence_sha256'=encode(:admission_evidence_sha256,'hex')
  AND t.token_bound_evidence->>'request_sha256'=encode(:request_sha256,'hex')
  AND t.token_bound_evidence->>'context_sha256'=encode(:context_sha256,'hex')""")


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


def _valid_customer_direct_request(request: CustomerDirectDispatchAuthorizationRequest) -> bool:
    if not isinstance(request, CustomerDirectDispatchAuthorizationRequest):
        return False
    uuid_fields = ("task_id", "organization_id", "project_id", "actor_user_id", "dispatch_claim_id",
                   "funding_authority_id", "provider_connection_id", "transmission_authorization_id")
    if any(type(getattr(request, field)) is not UUID for field in uuid_fields):
        return False
    if (request.route_id != "openai.gpt-6-2-sol.customer-direct.v1" or request.route_version != 1
            or request.pricing_version_id == "" or len(request.pricing_version_id) > 255):
        return False
    if any(type(getattr(request, field)) is not int or getattr(request, field) < 1 for field in (
            "funding_authority_version", "credential_version", "transmission_authorization_version")):
        return False
    return all(type(getattr(request, field)) is bytes and len(getattr(request, field)) == 32 for field in (
        "funding_authority_digest", "request_sha256", "context_sha256", "admission_evidence_sha256"))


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

    async def authorize_customer_direct(
        self, request: CustomerDirectDispatchAuthorizationRequest,
    ) -> DispatchAuthorization:
        """Authorize the exact CUSTOMER_DIRECT decision without resolving credentials."""
        if not self._configuration_valid or self._engine is None or not _valid_customer_direct_request(request):
            return DispatchAuthorization(False, "processor_unavailable")
        params = {name: getattr(request, name) for name in (
            "task_id", "organization_id", "project_id", "actor_user_id", "dispatch_claim_id",
            "funding_authority_id", "funding_authority_version", "funding_authority_digest",
            "route_id", "route_version", "provider_connection_id", "credential_version",
            "transmission_authorization_id", "transmission_authorization_version", "pricing_version_id",
            "request_sha256", "context_sha256", "admission_evidence_sha256")}
        try:
            async with self._engine.connect() as connection:
                async with connection.begin():
                    if await connection.scalar(_ROLE_AUTHORITY_SQL) is not True:
                        return DispatchAuthorization(False, "processor_unavailable")
                    await connection.execute(_SET_CLAIM_SQL, {"claim_id": str(request.dispatch_claim_id)})
                    await connection.execute(text(
                        "SELECT pg_catalog.set_config('jous.organization_id', :organization_id, true)"),
                        {"organization_id": str(request.organization_id)})
                    allowed = await connection.scalar(_AUTHORIZE_CUSTOMER_DIRECT_SQL, params)
                    if allowed is not True:
                        return DispatchAuthorization(False, "authority_denied")
                    # Deliberately no credential authority reference: this branch
                    # authorizes economics only and cannot resolve a secret.
                    return DispatchAuthorization(True, "customer_direct_authorized",
                        None, request.route_id, request.route_version, "openai", "openai")
        except Exception:
            return DispatchAuthorization(False, "processor_unavailable")

    async def dispose(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None
