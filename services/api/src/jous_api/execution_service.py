"""Single dispatch ownership; no retries, no recovery redispatch, no I/O in DB scope."""
import time
import asyncio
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
from .server_route_selection import ServerRouteSelector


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
                 admission_authority=None, monotonic=time.monotonic):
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
        try:
            async with self.store.unit(principal, project_id, execute=True) as unit:
                old = await unit.existing(data.client_request_id)
                if old is not None:
                    old_route_id = (old.request_parameters.get("route_id")
                                    if isinstance(old.request_parameters, dict) else None)
                    digest = request_hash(data, selected_route_id=old_route_id)
                    if old.request_sha256 != digest: raise HTTPException(409,'Request key already used')
                    return SubmissionResult(dto(old, await unit.outcome(old), now=self.clock()),200)
                package, context_hash, system, user = assemble(unit.project, data.prompt, data.task_context, actor_id=unit.actor, captured_at=self.clock(), request_id=data.client_request_id)
                from jous_supply.registry import HF_ROUTE
                admission_result = self.admission_authority.admit(system, user, context_hash, HF_ROUTE)
                n = admission_result.bound_value
                evidence = admission_result.legacy_evidence
                manifest_hash = admission_result.tokenizer_manifest_sha256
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
                )
                if selected is None:
                    # No fabricated task/selected decision and no downstream
                    # authorization, credential lookup, or supplier dispatch.
                    raise RouteUnavailable('No economically eligible route')
                route = selected.candidate.dispatch_route
                self.admission(route)
                digest = request_hash(data, selected_route_id=route.route_id)
                parameters = {'schema_version':1,'route_id':route.route_id,'catalog_digest':catalog_digest(),
                    'route_snapshot':asdict(route),'limits':{'context_capacity':32768,'output_allowance':1024,'safety_margin':3277},
                    'execution':{'stream':False,'max_tokens':1024,'temperature':0.7,'enable_thinking':False},
                    'admission_authority': admission_result.generic_evidence}
                bounded(parameters,8192); bounded(evidence,8192)
                now = self.clock()
                values = dict(id=uuid4(),organization_id=unit.project.organization_id, project_id=project_id,
                    actor_user_id=unit.actor,client_request_id=data.client_request_id,request_sha256=digest,
                    prompt=data.prompt,context_package=package,context_sha256=context_hash,
                    logical_model_id=route.logical_model_id,supplier_id=route.supplier_id,
                    supplier_native_model_id=route.supplier_native_model_id,underlying_provider=route.underlying_provider,
                    admission_version=route.admission_version,request_parameters=parameters,tokenizer_manifest_sha256=manifest_hash,
                    template_branch=BRANCH,token_bound_method='LOCAL_PROVISIONAL',token_bound_evidence=evidence,
                    input_token_upper_bound=n,output_allowance=1024,safety_margin=3277,dispatch_claim_id=uuid4(),
                    dispatch_deadline_at=min(now+timedelta(seconds=39),operation_end.wall_end))
                self.remaining(operation_end)
                task, inserted = await unit.claim(values)
                if task is None: raise HTTPException(503,'Task unavailable')
                if not inserted:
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
            async with self.store.unit(principal,project_id,execute=True) as unit:
                task = await unit.task(task_id)
                if unit.actor != task.actor_user_id: raise HTTPException(403,'Task unavailable')
                if await unit.outcome(task) is not None:
                    return SubmissionResult(dto(task, await unit.outcome(task), now=self.clock()),200)
                dispatch_context = getattr(unit, "dispatch_context", None)
                decision, authority = ((None, None) if dispatch_context is None
                                       else await dispatch_context(task))
                plan = plan_dispatch(task, decision, authority)
                self.admission(plan.route)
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
                # Resolve only after the processor has authorized the exact
                # persisted route and before any credential lookup or I/O.
                selected_adapter = self.adapter_registry.resolve(plan.route)
                credential = await self.credential_resolver.resolve(
                    authorization.resolver_binding()
                )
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
