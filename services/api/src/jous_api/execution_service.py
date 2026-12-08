"""Single dispatch ownership; no retries, no recovery redispatch, no I/O in DB scope."""
import time
import asyncio
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4
from dataclasses import asdict
from fastapi import HTTPException
from jous_supply.contracts import ExecutionRequest, Outcome, RouteUnavailable
from jous_supply.registry import require_real_eligibility, catalog_digest
from jous_supply.token_budget import count, BRANCH
from .admission_authority import QwenAdmissionAuthority
from .task_context import assemble, bounded
from .task_service import dto, request_hash, SubmissionResult
from .supplier_dispatch import (DispatchAuthorityError, RejectingCredentialResolver,
                                AdapterRegistration, SupplierAdapterRegistry,
                                plan_dispatch, require_credential_match)
from .economic_dispatch_authorization import DispatchAuthorizationRequest
from .server_route_selection import RouteSelectionMode, ServerRouteSelector


class OperationBudget:
    """Monotonic total budget; wall clock can only shorten it, never extend it."""
    def __init__(self, clock, monotonic):
        self.wall_end=clock()+timedelta(seconds=40)
        self.monotonic_end=monotonic()+40
        self.last=40.0

    def remaining(self, clock, monotonic):
        self.last=min(self.last,(self.wall_end-clock()).total_seconds(),self.monotonic_end-monotonic())
        return self.last


class ExecutionService:
    def __init__(self, store, adapter=None, *, adapter_registry=None, credential_resolver=None, economic_authorizer=None,
                 economic_processor=None, logger=None, route_selector=None,
                 admission=require_real_eligibility,
                 clock=lambda: datetime.now(timezone.utc), counter=count,
                 admission_authority=None, monotonic=time.monotonic,
                 openai_admission_runtime=None, openai_responses_credential_resolver=None):
        # Alternate collaborators are dependency-injected in offline tests only.
        # Product composition always uses these defaults and the denied HF adapter.
        self.monotonic = monotonic
        self.store, self.admission, self.clock = store, admission, clock
        self.admission_authority = admission_authority or QwenAdmissionAuthority(counter)
        if adapter_registry is None:
            # Compatibility for existing internal callers: the injected adapter
            # is registered only for the frozen HF route identity.
            from jous_supply.registry import HF_ROUTE
            registrations = (() if adapter is None else (AdapterRegistration(
                HF_ROUTE.route_id, HF_ROUTE.supplier_id, HF_ROUTE.underlying_provider, adapter),))
            adapter_registry = SupplierAdapterRegistry(registrations)
        self.adapter_registry = adapter_registry
        self.credential_resolver = credential_resolver or RejectingCredentialResolver()
        self.economic_authorizer = economic_authorizer
        self.economic_processor = economic_processor
        self.openai_admission_runtime = openai_admission_runtime
        self.openai_responses_credential_resolver = openai_responses_credential_resolver
        self.logger = logger
        source = getattr(store, "server_route_candidates", None)
        if route_selector is not None:
            self.route_selector = route_selector
        elif source is not None:
            self.route_selector = ServerRouteSelector(
                lambda unit, model_id, organization_id, at:
                    unit.server_route_candidates(model_id, organization_id, at)
            )
        else:
            self.route_selector = ServerRouteSelector()

    async def submit(self, principal, project_id, data):
        operation_end = OperationBudget(self.clock,self.monotonic)
        try:
            async with asyncio.timeout(40):
                result = await self._submit(principal, project_id, data, operation_end)
        except TimeoutError:
            raise HTTPException(503,'Task outcome unavailable') from None
        usage_event_id = result.economic_usage_event_id
        if usage_event_id is not None and self.economic_processor is not None:
            try:
                processed = await self.economic_processor.process_usage_event_economics(usage_event_id)
                if processed.status != "processed":
                    self._log_economic_deferral(result.get("id"))
            except Exception:
                # Execution + UsageEvent are already committed. Economic work is
                # recoverable and must never change that outcome or redispatch.
                self._log_economic_deferral(result.get("id"))
        return result

    def _log_economic_deferral(self, task_id):
        if self.logger is not None:
            self.logger.warning("", extra={
                "event": "post_execution_economics_deferred",
                "task_id": task_id,
            })

    def remaining(self, operation_end):
        remaining = operation_end.remaining(self.clock,self.monotonic)
        if remaining <= 0: raise HTTPException(503,'Task outcome unavailable')
        return remaining

    async def _submit(self, principal, project_id, data, operation_end):
        self.remaining(operation_end)
        inserted = False
        openai_admission = None
        if self.openai_admission_runtime is not None:
            try:
                openai_admission = await self.openai_admission_runtime.admit_if_candidate(
                    store=self.store, principal=principal, project_id=project_id, data=data)
            except Exception:
                # Count/preflight failures are fail-closed and never leak upstream detail.
                raise HTTPException(503, 'Execution unavailable') from None
        try:
            async with self.store.unit(principal, project_id, execute=True) as unit:
                old = await unit.existing(data.client_request_id)
                if old is not None:
                    try:
                        persisted_auto = self._task_auto_mode(old.request_parameters)
                    except ValueError:
                        raise HTTPException(409,'Request key already used') from None
                    if persisted_auto is not self._auto_mode():
                        raise HTTPException(409,'Request key already used')
                    old_route_id = (old.request_parameters.get("route_id")
                                    if isinstance(old.request_parameters, dict) else None)
                    digest = request_hash(data, selected_route_id=old_route_id)
                    if old.request_sha256 != digest: raise HTTPException(409,'Request key already used')
                    return SubmissionResult(dto(old, await unit.outcome(old), now=self.clock()),200)
                package, context_hash, system, user = assemble(unit.project, data.prompt, data.task_context, actor_id=unit.actor, captured_at=self.clock(), request_id=data.client_request_id)
                from jous_supply.registry import HF_ROUTE
                if openai_admission is None:
                    admission_result = self.admission_authority.admit(system, user, context_hash, HF_ROUTE)
                    n = admission_result.bound_value
                    evidence = admission_result.legacy_evidence
                    manifest_hash = admission_result.tokenizer_manifest_sha256
                    generic_admission = admission_result.generic_evidence
                    admission_method = 'LOCAL_PROVISIONAL'
                    template_branch = BRANCH
                    output_allowance, safety_margin = 1024, 3277
                    route_admission_binding = None
                else:
                    admission_result = openai_admission
                    n = admission_result.context_admission.value
                    evidence = admission_result.persistence_evidence
                    manifest_hash = None
                    generic_admission = admission_result.generic_evidence
                    admission_method = 'OPENAI_RESPONSES_INPUT_COUNT_V1'
                    template_branch = 'responses-system-user-text-v1'
                    output_allowance, safety_margin = 1024, 0
                    provenance = generic_admission['evidence_provenance']
                    route_admission_binding = {
                        'organization_id': str(unit.project.organization_id),
                        'connection_id': provenance['connection_id'],
                        'credential_version': provenance['credential_version'],
                        'transmission_authorization_id': provenance['transmission_authorization_id'],
                        'transmission_authorization_version': provenance['transmission_authorization_version'],
                    }
                selected = await self.route_selector.select(
                    unit,
                    data.logical_model_id,
                    unit.project.organization_id,
                    decision_time=self.clock(),
                    input_token_bound=n,
                    output_allowance=1024,
                    context_admission=admission_result.context_admission,
                    economic_quantity=admission_result.economic_quantity,
                    admission_evidence_sha256=admission_result.generic_evidence_sha256,
                    openai_admission_binding=route_admission_binding,
                )
                if selected is None:
                    # No fabricated task/selected decision and no downstream
                    # authorization, credential lookup, or supplier dispatch.
                    raise RouteUnavailable('No economically eligible route')
                if (selected.mode is RouteSelectionMode.AUTO) != self._auto_mode():
                    raise RouteUnavailable("Server route-selection mode mismatch")
                route = selected.candidate.dispatch_route
                self.admission(route)
                digest = request_hash(data, selected_route_id=route.route_id)
                if route.route_id == 'openai.gpt-6-2-sol.customer-direct.v1':
                    parameters = {'schema_version':1,'route_id':route.route_id,
                        'catalog_digest':catalog_digest(route.route_id), 'route_snapshot':asdict(route),
                        'limits':{'context_capacity':32768,'output_allowance':1024,'safety_margin':0},
                        'execution':{'stream':False,'store':False,'max_output_tokens':1024},
                        'admission_authority':generic_admission}
                else:
                    parameters = {'schema_version':1,'route_id':route.route_id,'catalog_digest':catalog_digest(),
                        'route_snapshot':asdict(route),'limits':{'context_capacity':32768,'output_allowance':1024,'safety_margin':3277},
                        'execution':{'stream':False,'max_tokens':1024,'temperature':0.7,'enable_thinking':False},
                        'admission_authority': generic_admission}
                if selected.mode is RouteSelectionMode.AUTO:
                    parameters['selection_mode'] = RouteSelectionMode.AUTO.value
                bounded(parameters,8192); bounded(evidence,8192)
                now = self.clock()
                values = dict(id=uuid4(),organization_id=unit.project.organization_id, project_id=project_id,
                    actor_user_id=unit.actor,client_request_id=data.client_request_id,request_sha256=digest,
                    prompt=data.prompt,context_package=package,context_sha256=context_hash,
                    logical_model_id=route.logical_model_id,supplier_id=route.supplier_id,
                    supplier_native_model_id=route.supplier_native_model_id,underlying_provider=route.underlying_provider,
                    admission_version=route.admission_version,request_parameters=parameters,tokenizer_manifest_sha256=manifest_hash,
                    template_branch=template_branch,token_bound_method=admission_method,token_bound_evidence=evidence,
                    input_token_upper_bound=n,output_allowance=output_allowance,safety_margin=safety_margin,dispatch_claim_id=uuid4(),
                    dispatch_deadline_at=min(now+timedelta(seconds=39),operation_end.wall_end))
                self.remaining(operation_end)
                task, inserted = await unit.claim(values)
                if task is None: raise HTTPException(503,'Task unavailable')
                if not inserted:
                    try:
                        persisted_auto = self._task_auto_mode(task.request_parameters)
                    except ValueError:
                        raise HTTPException(409,'Request key already used') from None
                    if persisted_auto is not self._auto_mode():
                        raise HTTPException(409,'Request key already used')
                    persisted_route_id = (task.request_parameters.get("route_id")
                                          if isinstance(task.request_parameters, dict) else None)
                    digest = request_hash(data, selected_route_id=persisted_route_id)
                if task.request_sha256 != digest: raise HTTPException(409,'Request key already used')
                if inserted:
                    await unit.persist_route_decision(task, selected)
                task_id = task.id
            # Only successful exit (including confirmed COMMIT) grants local
            # dispatch ownership. Any exception above exits without supplier I/O.
        except RouteUnavailable:
            raise HTTPException(503,'Execution unavailable') from None
        if not inserted:
            return SubmissionResult(await self.read(principal,project_id,task_id),200)
        try:
            credential = None
            selected_adapter = None
            plan = None
            validated_commercial_price = None
            openai_auth_request = None
            openai_system = openai_user = None
            async with self.store.unit(principal,project_id,execute=True) as unit:
                task = await unit.task(task_id)
                if unit.actor != task.actor_user_id: raise HTTPException(403,'Task unavailable')
                if await unit.outcome(task) is not None:
                    return SubmissionResult(dto(task, await unit.outcome(task), now=self.clock()),200)
                dispatch_context = getattr(unit, "dispatch_context", None)
                decision, authority = ((None, None) if dispatch_context is None
                                       else await dispatch_context(task))
                task_auto = self._task_auto_mode(task.request_parameters)
                decision_auto = (decision is not None
                                 and isinstance(decision.get("auto_continuity"), dict))
                if task_auto != decision_auto or task_auto != self._auto_mode():
                    raise DispatchAuthorityError("AUTO task and decision provenance disagree")
                if (task_auto and decision["auto_continuity"].get("logical_model_version")
                        != decision.get("logical_model_version")):
                    raise DispatchAuthorityError("AUTO logical model version mismatch")
                plan = plan_dispatch(task, decision, authority)
                validated_auto_member = None
                if task_auto:
                    from .auto_dispatch_continuity import validate_dispatch_identity
                    validated_auto_member = decision.get("auto_member")
                    if validated_auto_member is None:
                        raise DispatchAuthorityError("AUTO selected member is unavailable")
                    validate_dispatch_identity(validated_auto_member, task, decision, plan.route)
                    validator = getattr(self.route_selector, "validate_dispatch_member", None)
                    if not callable(validator):
                        raise DispatchAuthorityError("AUTO current-authority source is unavailable")
                    # Revalidate supply first, then the exact selected customer price before E1C.
                    validator(validated_auto_member, decision.get("logical_model_version"))
                    from .customer_commercial_price_authority import (
                        PriceAuthorityError, validate_exact_price_authority_for_dispatch,
                    )
                    try:
                        snapshot = json.loads(decision["decision_snapshot"])
                        selected = snapshot["selected"]
                        objective = snapshot["economic_objective"]
                        if (objective.get("objective_id") !=
                                "CUSTOMER_EFFECTIVE_PRE_DISPATCH_COST_V1"
                                or type(objective.get("objective_version")) is not int
                                or objective.get("objective_version") != 1
                                or objective.get("currency") != "USD"):
                            raise PriceAuthorityError("AUTO CEPC objective is unavailable")
                        validated_commercial_price = await validate_exact_price_authority_for_dispatch(
                            unit,
                            authority_id=str(decision["customer_price_authority_id"]),
                            authority_version=decision["customer_price_authority_version"],
                            authority_digest=bytes(decision["customer_price_authority_digest"]).hex(),
                            customer_effective_cost_usd=decision["customer_effective_cost_usd"],
                            organization_id=str(task.organization_id), project_id=str(task.project_id),
                            logical_model_id=task.logical_model_id,
                            logical_model_version=decision["logical_model_version"],
                            supplier_id=validated_auto_member.supplier_id,
                            route_id=validated_auto_member.route_id,
                            route_version=validated_auto_member.route_version,
                            supply_authority=validated_auto_member.supply_authority.value,
                            service_tier=decision["service_tier"],
                            input_token_bound=decision["input_token_bound"],
                            output_allowance=decision["output_allowance"],
                            selected_at=decision["decided_at"], at=self.clock(),
                        )
                        if (selected.get("route_id") != validated_commercial_price.route_id
                                or selected.get("route_version") != validated_commercial_price.route_version
                                or selected.get("customer_price_authority_id") != validated_commercial_price.authority_id
                                or selected.get("customer_price_authority_version") != validated_commercial_price.authority_version
                                or selected.get("customer_price_authority_digest") != validated_commercial_price.authority_digest):
                            raise PriceAuthorityError("selected snapshot price identity mismatch")
                        evaluations = snapshot.get("candidate_evaluations")
                        if not isinstance(evaluations, list):
                            raise PriceAuthorityError("AUTO candidate evidence is malformed")
                        matched = [item for item in evaluations if isinstance(item, dict)
                                   and item.get("route_id") == validated_commercial_price.route_id
                                   and item.get("route_version") == validated_commercial_price.route_version
                                   and item.get("supplier_id") == validated_commercial_price.supplier_id]
                        auto_cepc = matched[0].get("auto_cepc") if len(matched) == 1 else None
                        if (not isinstance(auto_cepc, dict)
                                or auto_cepc.get("authorized_member_digest") !=
                                   decision["auto_continuity"].get("authorized_member_sha256")
                                or auto_cepc.get("price_authority_id") != validated_commercial_price.authority_id
                                or auto_cepc.get("price_authority_version") != validated_commercial_price.authority_version
                                or auto_cepc.get("price_authority_digest") != validated_commercial_price.authority_digest
                                or auto_cepc.get("authority_kind") != validated_commercial_price.authority_kind
                                or auto_cepc.get("customer_effective_cost_usd") != selected.get("customer_effective_cost_usd")):
                            raise PriceAuthorityError("AUTO candidate price evidence mismatch")
                    except (PriceAuthorityError, KeyError, TypeError, ValueError, AttributeError):
                        raise DispatchAuthorityError("Customer commercial-price authority is unavailable") from None
                self.admission(plan.route)
                if plan.route.route_id == 'openai.gpt-6-2-sol.customer-direct.v1':
                    if decision is None or self.openai_responses_credential_resolver is None:
                        raise DispatchAuthorityError("OpenAI execution authority is unavailable")
                    from .task_context import validate_package
                    from .openai_admission_runtime import verify_persisted_openai_admission
                    from .economic_dispatch_authorization import CustomerDirectDispatchAuthorizationRequest
                    from .provider_data_transmission import OPENAI_RESPONSES_EXECUTION, require_transmission_authorization
                    from uuid import UUID
                    context_digest, openai_system, openai_user = validate_package(task.context_package)
                    request_spec, admission_digest, provenance = verify_persisted_openai_admission(
                        task, system=openai_system, user=openai_user, context_sha256=context_digest)
                    if (decision.get("selected_route_id") != plan.route.route_id
                            or decision.get("selected_route_version") != 1
                            or decision.get("pricing_version_id") is None
                            or bytes.fromhex(task.request_parameters["admission_authority"]["evidence_sha256"]) != admission_digest):
                        raise DispatchAuthorityError("OpenAI dispatch evidence mismatch")
                    openai_connection, openai_grant = await unit.openai_connection_binding(
                        task.organization_id,
                        connection_id=UUID(provenance["connection_id"]),
                        authorization_id=UUID(provenance["transmission_authorization_id"]))
                    if openai_connection is None or openai_grant is None:
                        raise DispatchAuthorityError("OpenAI connection authorization unavailable")
                    if (openai_connection.credential_version != provenance["credential_version"]
                            or openai_grant.authorization_version != provenance["transmission_authorization_version"]):
                        raise DispatchAuthorityError("OpenAI credential binding changed")
                    require_transmission_authorization(openai_grant,
                        organization_id=task.organization_id, connection=openai_connection,
                        purpose=OPENAI_RESPONSES_EXECUTION)
                    expected_ref = f"customer-provider-connection:{openai_connection.id}:v{openai_connection.credential_version}"
                    if plan.funding_authority is None or plan.funding_authority.get("credential_authority_ref") != expected_ref:
                        raise DispatchAuthorityError("OpenAI funding binding unavailable")
                    openai_auth_request = CustomerDirectDispatchAuthorizationRequest(
                        task_id=task.id, organization_id=task.organization_id,
                        project_id=task.project_id, actor_user_id=task.actor_user_id,
                        dispatch_claim_id=task.dispatch_claim_id,
                        funding_authority_id=decision["funding_authority_id"],
                        funding_authority_version=decision["funding_authority_version"],
                        funding_authority_digest=bytes(decision["funding_authority_digest"]),
                        route_id=plan.route.route_id, route_version=1,
                        provider_connection_id=openai_connection.id,
                        credential_version=openai_connection.credential_version,
                        transmission_authorization_id=openai_grant.id,
                        transmission_authorization_version=openai_grant.authorization_version,
                        pricing_version_id=decision["pricing_version_id"],
                        request_sha256=request_spec.request_sha256,
                        context_sha256=context_digest,
                        admission_evidence_sha256=admission_digest)
                if self.clock() >= task.dispatch_deadline_at: raise RouteUnavailable()
                remaining = self.remaining(operation_end)
                # Five seconds is reserved for authorized finalization and readback.
                # Do not start with less than one second of supplier budget.
                if remaining < 6: raise RouteUnavailable()
                supplier_end = self.monotonic() + min(20,remaining-5)
                deadline = min(task.dispatch_deadline_at, self.clock()+timedelta(seconds=min(20,remaining-5)))
            # Resolve only after the authorized database transaction is closed.
            if plan.funding_authority is not None:
                if self.economic_authorizer is None or decision is None:
                    raise DispatchAuthorityError("Economic funding authorization is unavailable")
                try:
                    if plan.route.route_id == 'openai.gpt-6-2-sol.customer-direct.v1':
                        authorization = await self.economic_authorizer.authorize_customer_direct(
                            openai_auth_request)
                    else:
                        authorization = await self.economic_authorizer.authorize(
                            DispatchAuthorizationRequest(
                                task_id=task.id,
                                organization_id=task.organization_id,
                                project_id=task.project_id,
                                actor_user_id=task.actor_user_id,
                                dispatch_claim_id=task.dispatch_claim_id,
                                funding_authority_id=decision["funding_authority_id"],
                                funding_authority_version=decision["funding_authority_version"],
                                funding_authority_digest=bytes(decision["funding_authority_digest"]),
                                route_id=plan.route.route_id,
                                route_version=decision["selected_route_version"],
                                supplier_id=plan.route.supplier_id,
                                underlying_provider=plan.route.underlying_provider,
                            )
                        )
                except Exception:
                    # Processor transport failure is an authorization denial;
                    # it must never expose credentials or begin supplier I/O.
                    raise DispatchAuthorityError("Economic funding authorization is unavailable") from None
                if (not authorization.authorized or
                    authorization.credential_authority_ref !=
                        plan.funding_authority.get("credential_authority_ref") or
                    authorization.route_id != plan.route.route_id or
                    authorization.route_version != decision["selected_route_version"] or
                    authorization.supplier_id != plan.route.supplier_id or
                    authorization.underlying_provider != plan.route.underlying_provider):
                    raise DispatchAuthorityError("Economic funding authorization denied")
                selected_adapter = self.adapter_registry.resolve(plan.route)
                if plan.route.route_id == 'openai.gpt-6-2-sol.customer-direct.v1':
                    from .openai_responses_credentials import OpenAIResponsesExecutionAuthorization
                    from .provider_data_transmission import OPENAI_RESPONSES_EXECUTION, require_transmission_authorization
                    from uuid import UUID
                    # Reload the connection/grant after E1C, then repeat E1C immediately
                    # before Jous Secret Manager access to close the rotation/revocation race.
                    async with self.store.unit(principal,project_id,execute=True) as unit:
                        fresh_connection, fresh_grant = await unit.openai_connection_binding(
                            task.organization_id, connection_id=openai_auth_request.provider_connection_id,
                            authorization_id=openai_auth_request.transmission_authorization_id)
                        if (fresh_connection is None or fresh_grant is None
                                or fresh_connection.credential_version != openai_auth_request.credential_version
                                or fresh_grant.authorization_version != openai_auth_request.transmission_authorization_version):
                            raise DispatchAuthorityError("OpenAI execution binding changed")
                        require_transmission_authorization(fresh_grant,
                            organization_id=task.organization_id, connection=fresh_connection,
                            purpose=OPENAI_RESPONSES_EXECUTION)
                    authorization = await self.economic_authorizer.authorize_customer_direct(openai_auth_request)
                    if (not authorization.authorized
                            or authorization.credential_authority_ref != plan.funding_authority.get("credential_authority_ref")):
                        raise DispatchAuthorityError("Customer-direct execution authorization denied")
                    issued = self.clock()
                    expires = min(issued + timedelta(seconds=15), task.dispatch_deadline_at)
                    secret_authorization = OpenAIResponsesExecutionAuthorization(
                        organization_id=task.organization_id, task_id=task.id,
                        dispatch_claim_id=task.dispatch_claim_id,
                        connection_id=openai_auth_request.provider_connection_id,
                        provider_id="openai", authorization_type="API_KEY",
                        credential_version=openai_auth_request.credential_version,
                        transmission_authorization_id=openai_auth_request.transmission_authorization_id,
                        transmission_authorization_version=openai_auth_request.transmission_authorization_version,
                        policy_version="jous.openai.data-transmission.v1",
                        route_id=plan.route.route_id, route_version=1,
                        model_id=plan.route.supplier_native_model_id,
                        request_sha256=openai_auth_request.request_sha256,
                        context_sha256=openai_auth_request.context_sha256,
                        admission_evidence_sha256=openai_auth_request.admission_evidence_sha256,
                        credential_authority_ref=authorization.credential_authority_ref,
                        issued_at=issued, expires_at=expires)
                    credential = await self.openai_responses_credential_resolver.resolve_for_openai_responses(
                        secret_authorization, fresh_connection)
                    # Re-read the connection and grant after credential resolution. A
                    # revocation or rotation during that operation must still stop send.
                    async with self.store.unit(principal,project_id,execute=True) as unit:
                        send_connection, send_grant = await unit.openai_connection_binding(
                            task.organization_id, connection_id=openai_auth_request.provider_connection_id,
                            authorization_id=openai_auth_request.transmission_authorization_id)
                        if (send_connection is None or send_grant is None
                                or send_connection.credential_version != openai_auth_request.credential_version
                                or send_grant.authorization_version != openai_auth_request.transmission_authorization_version):
                            raise DispatchAuthorityError("OpenAI execution binding changed")
                        require_transmission_authorization(send_grant,
                            organization_id=task.organization_id, connection=send_connection,
                            purpose=OPENAI_RESPONSES_EXECUTION)
                    # Final processor authorization is the last check before the fixed HTTP call.
                    final_authorization = await self.economic_authorizer.authorize_customer_direct(openai_auth_request)
                    if (not final_authorization.authorized
                            or final_authorization.credential_authority_ref != credential.credential_authority_ref
                            or self.clock() >= task.dispatch_deadline_at):
                        raise DispatchAuthorityError("Customer-direct execution authorization denied")
                else:
                    credential = await self.credential_resolver.resolve(authorization.resolver_binding())
                require_credential_match(plan, credential)
            else:
                # No adapter can dispatch without the frozen processor-backed
                # authorization boundary, including legacy task records.
                raise DispatchAuthorityError("Economic funding authorization is unavailable")
        except (RouteUnavailable, DispatchAuthorityError, ValueError):
            result, usage_event_id = await self._finalize(principal,project_id,task_id,
                Outcome('known_error',error_code='not_dispatched'),operation_end)
            return SubmissionResult(result,201,economic_usage_event_id=usage_event_id)
        # No store/session/connection scope exists across supplier I/O.
        remaining = self.remaining(operation_end)
        supplier_timeout = min(20,remaining-5,supplier_end-self.monotonic())
        if supplier_timeout < 1:
            result, usage_event_id = await self._finalize(principal,project_id,task_id,
                Outcome('known_error',error_code='not_dispatched'),operation_end)
            return SubmissionResult(result,201,economic_usage_event_id=usage_event_id)
        # The wall deadline is evidence only. Runtime authority is the fixed,
        # decreasing monotonic allowance, never reconstructed from this timestamp.
        deadline = min(deadline, self.clock()+timedelta(seconds=supplier_timeout))
        dispatch_started = self.clock()
        if plan.route.route_id == 'openai.gpt-6-2-sol.customer-direct.v1':
            # Use the exact server-reassembled inputs whose digest was E1C-authorized.
            system, user = openai_system, openai_user
        if validated_auto_member is not None:
            from .auto_dispatch_continuity import assert_final_dispatch_identity
            assert_final_dispatch_identity(validated_auto_member, task, decision, plan.route)
        if validated_commercial_price is not None:
            from .customer_commercial_price_authority import assert_validated_price_identity
            try:
                assert_validated_price_identity(
                    validated_commercial_price, member=validated_auto_member,
                    task=task, decision=decision, route=plan.route)
            except ValueError:
                # No currentness lookup occurs here: this is only a local
                # continuity assertion after E1C and credential resolution.
                result, usage_event_id = await self._finalize(principal,project_id,task_id,
                    Outcome('known_error',error_code='not_dispatched'),operation_end)
                return SubmissionResult(result,201,economic_usage_event_id=usage_event_id)
        request = ExecutionRequest(system,user,deadline,
            route_id=plan.route.route_id, supplier_id=plan.route.supplier_id,
            supplier_native_model_id=plan.route.supplier_native_model_id,
            underlying_provider=plan.route.underlying_provider)
        try:
            async with asyncio.timeout(supplier_timeout):
                outcome = (await selected_adapter.execute(request, credential) if credential is not None
                           else await selected_adapter.execute(request))
        except TimeoutError:
            outcome = Outcome('unknown',error_code='provider_timeout',request_started_at=dispatch_started,
                              credential_authority_ref=None if credential is None else credential.credential_authority_ref)
        except Exception:
            # Unknown adapter outcome is NEVER inferred to be non-execution.
            outcome = Outcome('unknown',error_code='transport_ambiguous',request_started_at=dispatch_started,
                              credential_authority_ref=None if credential is None else credential.credential_authority_ref)
        else:
            returned_ref = outcome.credential_authority_ref
            expected_ref = None if credential is None else credential.credential_authority_ref
            if returned_ref != expected_ref:
                # The supplier call may have happened, so retain the frozen unknown-gap
                # behavior rather than creating an Execution with false provenance.
                raise HTTPException(503,'Execution outcome unavailable') from None
        result, usage_event_id = await self._finalize(principal,project_id,task_id,outcome,operation_end)
        return SubmissionResult(result,202 if result['status']=='claimed' else 201,
                                economic_usage_event_id=usage_event_id)

    def _auto_mode(self):
        return getattr(self.route_selector, "mode", RouteSelectionMode.NON_AUTO) is RouteSelectionMode.AUTO

    @staticmethod
    def _task_auto_mode(parameters):
        if not isinstance(parameters, dict):
            raise ValueError("Task provenance is malformed")
        if "selection_mode" not in parameters:
            return False
        if parameters.get("selection_mode") != RouteSelectionMode.AUTO.value:
            raise ValueError("Task selection mode is invalid")
        return True

    async def _finalize(self,principal,project_id,task_id,outcome,operation_end):
        self.remaining(operation_end)
        async with self.store.unit(principal,project_id,execute=True) as unit:
            task = await unit.task(task_id)
            if unit.actor != task.actor_user_id: raise HTTPException(403,'Task unavailable')
            self.remaining(operation_end)
            usage_event_id = await unit.finalize(task,outcome)
        self.remaining(operation_end)
        # Never return an in-memory supplier result, even when INSERT flushed.
        result = await self.read(principal,project_id,task_id)
        return result, usage_event_id if isinstance(usage_event_id, UUID) else None

    async def read(self,principal,project_id,task_id):
        async with self.store.unit(principal,project_id) as unit:
            task = await unit.task(task_id)
            return dto(task,await unit.outcome(task),now=self.clock())

    async def page(self,principal,project_id,limit,after):
        async with self.store.unit(principal,project_id) as unit:
            return await unit.page(limit,after)

    async def options(self, principal, project_id):
        from jous_supply.registry import OPENAI_CUSTOMER_DIRECT_ROUTE, snapshot
        async with self.store.unit(principal, project_id, execute=True) as unit:
            candidate_query = getattr(unit, "openai_route_candidate", None)
            candidate = (None if candidate_query is None else
                         await candidate_query(unit.project.organization_id, self.clock()))
            if candidate is not None:
                route = snapshot(OPENAI_CUSTOMER_DIRECT_ROUTE.route_id)
                return {'routes': [{k: route[k] for k in (
                    'route_id', 'logical_model_id', 'supplier_id', 'supplier_native_model_id',
                    'real_execution_eligible', 'ineligibility_reason')}],
                    'execution_available': True}
            route = snapshot()
            return {'routes': [{k: route[k] for k in (
                'route_id', 'logical_model_id', 'supplier_id', 'supplier_native_model_id',
                'real_execution_eligible', 'ineligibility_reason')}],
                'execution_available': False}
