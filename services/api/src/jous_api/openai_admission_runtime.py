"""Server-side OpenAI context count orchestration; never persists credentials."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib

from .openai_input_count import (
    OpenAIInputCountAdmissionAuthority, OpenAIInputCountPreflightAuthorizer,
    OpenAIResponsesTextRequest,
)
from .openai_responses_credentials import OpenAIInputCountCredentialResolver
from .task_context import assemble
from .task_context import canonical


class SQLOpenAIInputCountCredentialResolver(OpenAIInputCountCredentialResolver):
    """Re-read org-owned connection and grant before each count-side secret use."""
    def __init__(self, store, principal, project_id, authority):
        super().__init__(authority)
        self._store, self._principal, self._project_id = store, principal, project_id

    async def _current(self, authorization, *, connection, transmission_authorization):
        from .provider_data_transmission import OPENAI_INPUT_COUNT, require_transmission_authorization
        async with self._store.unit(self._principal, self._project_id, execute=True) as unit:
            current_connection, current_grant = await unit.openai_connection_binding(
                authorization.organization_id, connection_id=authorization.connection_id,
                authorization_id=authorization.transmission_authorization_id)
            if (current_connection is None or current_grant is None
                    or current_connection.credential_version != authorization.credential_version
                    or current_grant.authorization_version != authorization.transmission_authorization_version
                    or current_grant.policy_version != authorization.transmission_policy_version):
                raise ValueError("OpenAI input count authorization denied")
            require_transmission_authorization(current_grant,
                organization_id=authorization.organization_id, connection=current_connection,
                purpose=OPENAI_INPUT_COUNT)
            if (current_connection.secret_handle != connection.secret_handle
                    or current_connection.credential_version != connection.credential_version
                    or (transmission_authorization is not None
                        and current_grant.id != transmission_authorization.id)):
                raise ValueError("OpenAI input count authorization denied")
            return current_connection, current_grant

    async def resolve_for_openai_input_count(self, authorization, *, connection, now):
        current_connection, _ = await self._current(
            authorization, connection=connection, transmission_authorization=None)
        return await super().resolve_for_openai_input_count(
            authorization, connection=current_connection, now=now)

    async def revalidate_openai_input_count(self, authorization, *, connection,
                                            transmission_authorization, now):
        return await self._current(authorization, connection=connection,
                                   transmission_authorization=transmission_authorization)


class OpenAIAdmissionRuntime:
    """Selects no route; it only produces exact OpenAI admission evidence."""
    def __init__(self, *, secret_authority, count_client, preflight_authorizer,
                 clock=lambda: datetime.now(timezone.utc)):
        self._secret_authority = secret_authority
        self._count_client = count_client
        self._preflight = preflight_authorizer
        self._clock = clock

    async def admit_if_candidate(self, *, store, principal, project_id, data):
        from .openai_route_qualification import OPENAI_ROUTE_QUALIFICATION
        from .provider_data_transmission import OPENAI_INPUT_COUNT

        async with store.unit(principal, project_id, execute=True) as unit:
            if await unit.existing(data.client_request_id) is not None:
                return None
            package, context_sha256, system, user = assemble(
                unit.project, data.prompt, data.task_context, actor_id=unit.actor,
                captured_at=self._clock(), request_id=data.client_request_id)
            candidate = await unit.openai_route_candidate(unit.project.organization_id, self._clock())
            if candidate is None:
                return None
            connection, grant, _, _ = candidate
            if OPENAI_INPUT_COUNT not in grant.purposes:
                return None
            organization_id = unit.project.organization_id
        request = OpenAIResponsesTextRequest(
            OPENAI_ROUTE_QUALIFICATION.provider_model_id, system, user,
            OPENAI_ROUTE_QUALIFICATION.output_allowance,
            OPENAI_ROUTE_QUALIFICATION.request_format_id)
        count_route = OPENAI_ROUTE_QUALIFICATION.input_count_route()
        authorization = self._preflight.issue(
            organization_id=organization_id, connection=connection, request=request,
            route=count_route, transmission_authorization=grant,
            context_sha256=context_sha256, now=self._clock())
        resolver = SQLOpenAIInputCountCredentialResolver(
            store, principal, project_id, self._secret_authority)
        authority = OpenAIInputCountAdmissionAuthority(
            client=self._count_client, credential_resolver=resolver,
            preflight_authorizer=self._preflight, clock=self._clock)
        return await authority.admit(
            organization_id=organization_id, connection=connection,
            authorization=authorization, transmission_authorization=grant,
            request=request, route=count_route, context_sha256=context_sha256)


def verify_persisted_openai_admission(task, *, system: str, user: str, context_sha256: bytes):
    """Rebuild route/request evidence immediately before a Responses call."""
    from .openai_route_qualification import OPENAI_ROUTE_QUALIFICATION
    from .openai_input_count import OpenAIResponsesTextRequest, _compatibility
    route = OPENAI_ROUTE_QUALIFICATION
    request = OpenAIResponsesTextRequest(route.provider_model_id, system, user,
        route.output_allowance, route.request_format_id)
    params = task.request_parameters
    generic = params.get("admission_authority") if isinstance(params, dict) else None
    evidence = task.token_bound_evidence
    if type(generic) is not dict or type(evidence) is not dict:
        raise ValueError("OpenAI admission evidence unavailable")
    unsigned = dict(generic)
    digest_hex = unsigned.pop("evidence_sha256", None)
    if (not isinstance(digest_hex, str) or len(digest_hex) != 64
            or hashlib.sha256(canonical(unsigned)).hexdigest() != digest_hex
            or generic.get("compatibility") != _compatibility(route.input_count_route())
            or generic.get("authority_id") != "openai_responses_input_count"
            or generic.get("authority_type") != "PROVIDER_COUNT"
            or generic.get("authority_version") != 1
            or generic.get("context_sha256") != context_sha256.hex()
            or evidence.get("request_sha256") != request.request_sha256.hex()
            or evidence.get("context_sha256") != context_sha256.hex()
            or evidence.get("provider_model_id") != route.provider_model_id
            or evidence.get("route_id") != route.route_id
            or evidence.get("route_version") != route.route_version
            or evidence.get("request_format_id") != route.request_format_id
            or evidence.get("verification_status") != "VERIFIED"
            or task.context_sha256 != context_sha256
            or task.logical_model_id != route.logical_capability
            or task.underlying_provider != "openai"):
        raise ValueError("OpenAI admission evidence unavailable")
    provenance = generic.get("evidence_provenance")
    bound = generic.get("context_bound")
    if (not isinstance(provenance, dict) or not isinstance(bound, dict)
            or provenance.get("request_sha256") != request.request_sha256.hex()
            or provenance.get("provider_count") != bound.get("value")
            or type(bound.get("value")) is not int
            or not 0 <= bound["value"] <= route.maximum_input_count
            or bound.get("unit") != "input_tokens"
            or bound.get("output_allowance") != route.output_allowance
            or bound.get("context_capacity") != route.context_capacity
            or evidence.get("provider_count") != bound.get("value")
            or evidence.get("connection_id") != provenance.get("connection_id")
            or evidence.get("credential_version") != provenance.get("credential_version")
            or evidence.get("transmission_authorization_id") != provenance.get("transmission_authorization_id")
            or evidence.get("transmission_authorization_version") != provenance.get("transmission_authorization_version")):
        raise ValueError("OpenAI admission evidence unavailable")
    return request, bytes.fromhex(digest_hex), provenance
