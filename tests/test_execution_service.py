"""In-memory lifecycle tests. No SQL, provider sockets or operational admission."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4
import unittest
from unittest.mock import AsyncMock, patch
from fastapi import HTTPException
from jous_api.identity import AccessDenied
from jous_api.task_api import SubmitTask
from jous_api.task_context import validate_claim
from jous_api.execution_service import ExecutionService, OperationBudget
from jous_api.economic_dispatch_authorization import DispatchAuthorization
from jous_supply.contracts import Outcome
from jous_supply.registry import HF_ROUTE, admission_compatibility_id
from jous_supply.token_budget import count


class Store:
    def __init__(self):
        self.project=SimpleNamespace(id=uuid4(),organization_id=uuid4(),name='My First Project',description='Context')
        self.actor=uuid4(); self.rows={}; self.outcomes={}; self.depth=0; self.calls=0
        self.events=[];self.candidate_calls=0
        self.decision=None
        self.funding_authority={"funding_authority_id":uuid4(),"authority_version":1,
            "authority_digest":b"f"*32,"scope":"JOUS_GLOBAL","organization_id":None,
            "supplier_id":HF_ROUTE.supplier_id,"route_id":HF_ROUTE.route_id,"route_version":1,
            "credential_authority_ref":"ACCOUNT_A"}
        self.denied=set(); self.uncertain=False; self.fail_finalize=False
        self.dispatch_price_versions=(); self.dispatch_price_events=(); self.commercial_price_dispatch_calls=0
        self.lock=asyncio.Lock()

    @asynccontextmanager
    async def unit(self,principal,project_id,*,execute=False):
        async with self.lock:
            self.calls+=1
            if project_id!=self.project.id or principal!='mapped' or self.calls in self.denied:
                raise AccessDenied()
            self.depth+=1
            try:
                yield self
                if self.uncertain and self.rows: raise RuntimeError('Commit outcome uncertain')
            finally:self.depth-=1

    async def existing(self,key):
        return next((t for t in self.rows.values() if t.client_request_id==key and t.actor_user_id==self.actor),None)
    async def claim(self,values):
        validate_claim(values)
        old=await self.existing(values['client_request_id'])
        if old:return old,False
        row=SimpleNamespace(**values,created_at=datetime.now(timezone.utc));self.rows[row.id]=row
        return row,True
    async def task(self,key):
        if key not in self.rows:raise HTTPException(404)
        return self.rows[key]
    async def outcome(self,task):return self.outcomes.get(task.id)
    async def server_route_candidates(self,logical_model_id,organization_id,at):
        self.events.append("evaluate")
        self.candidate_calls+=1
        from decimal import Decimal
        from jous_api.server_route_selection import RouteCandidate
        from jous_api.route_economics import PricingVersion, RouteVersion
        route=RouteVersion(route_id=HF_ROUTE.route_id,version=1,logical_model_id=HF_ROUTE.logical_model_id,
            logical_model_version=1,supplier_id=HF_ROUTE.supplier_id,
            supplier_native_model_id=HF_ROUTE.supplier_native_model_id,underlying_provider=HF_ROUTE.underlying_provider,
            route_kind="gateway",gateway_id="hugging_face_inference_providers",provider_selection="pinned",
            service_tier="standard",capabilities=("text_generation",),context_capacity=32768,
            operational_enabled=True,admission_authorized=True,token_authority_status="verified",
            route_authority_id="unit-test-route-authority",
            admission_compatibility_id=admission_compatibility_id(HF_ROUTE))
        pricing=PricingVersion(pricing_version_id="price-v1",route_id=HF_ROUTE.route_id,route_version=1,
            service_tier="standard",currency="USD",input_price_per_1m=Decimal("0.08"),
            output_price_per_1m=Decimal("0.28"),provider_request_fee=None,gateway_request_fee=None,
            fee_basis_verified=True,source_type="manual_review",source_evidence_id="unit-test-evidence",
            reviewed_at=at,effective_from=at.replace(year=at.year-1),valid_until=at.replace(year=at.year+1),
            status="approved",provider_fee_applicable=False,gateway_fee_applicable=False)
        return (RouteCandidate(HF_ROUTE,route,pricing,self.funding_authority),)
    async def route_economic_inputs(self,route_id,route_version,organization_id,at):
        return None,[]
    async def persist_route_decision(self,task,selection):
        self.events.append("persist")
        if self.decision is not None:return
        funding=selection.candidate.funding_binding
        self.decision={"task_id":task.id,"organization_id":task.organization_id,
            "project_id":task.project_id,"actor_user_id":task.actor_user_id,
            "dispatch_claim_id":task.dispatch_claim_id,"logical_model_id":task.logical_model_id,
            "logical_model_version":selection.decision.logical_model_version,
            "selected_route_id":selection.decision.selected_route_id,
            "selected_route_version":selection.decision.selected_route_version,
            "pricing_version_id":selection.decision.selected_pricing_version_id,
            "pricing_authority_id":selection.decision.selected_pricing_version_id,
            "pricing_route_id":selection.decision.selected_route_id,"pricing_route_version":1,
            "pricing_status":"approved","pricing_is_revoked":False,
            "admission_evidence_sha256":selection.decision.admission_evidence_sha256.hex(),
            "funding_authority_id":funding["funding_authority_id"],
            "funding_authority_version":funding["authority_version"],
            "funding_authority_digest":funding["authority_digest"]}
    async def dispatch_context(self,task):
        if callable(self.decision): return self.decision(task),self.funding_authority
        return self.decision,self.funding_authority
    async def customer_commercial_price_dispatch_inputs(self,authority_id,authority_version,organization_id):
        self.commercial_price_dispatch_calls+=1
        self.events.append("commercial_price_dispatch")
        return self.dispatch_price_versions,self.dispatch_price_events
    async def finalize(self,task,outcome):
        if self.fail_finalize:raise RuntimeError('Finalization unavailable')
        if task.id in self.outcomes:raise RuntimeError('Duplicate terminal outcome')
        from dataclasses import asdict
        row=SimpleNamespace(**asdict(outcome),id=uuid4(),recorded_at=datetime.now(timezone.utc))
        self.outcomes[task.id]=row;return row


def data(**changes):
    values=dict(prompt='Summarize this project',task_context=None,
        logical_model_id=HF_ROUTE.logical_model_id,route_id=HF_ROUTE.route_id,client_request_id=uuid4())
    values.update(changes)
    return SubmitTask.model_validate(values)


def fake_economic_components():
    from jous_api.economic_dispatch_authorization import DispatchAuthorization
    from jous_supply.contracts import ResolvedSupplierCredential
    class Authorizer:
        async def authorize(self,request):
            return DispatchAuthorization(True,"authorized","ACCOUNT_A",request.route_id,
                request.route_version,request.supplier_id,request.underlying_provider)
    class Resolver:
        async def resolve(self,binding):
            return ResolvedSupplierCredential("ACCOUNT_A",HF_ROUTE.supplier_id,
                HF_ROUTE.underlying_provider,"fake-only-secret")
    return Resolver(),Authorizer()


async def auto_execution_fixture(*, deny_dispatch_authority=False,
                                 commercial_authority_available=True):
    """Build server-owned AUTO fixtures; all collaborators are in-memory fakes."""
    from jous_api.authorized_supply_universe import (
        AuthorizedSupplyUniverse, CurrentSupplyEvidence, SupplyRouteBinding,
    )
    from jous_api.customer_supply_policy import (
        CommercialEligibilityEvidence, CommercialEligibilityStatus,
        CustomerSupplyPolicy, PolicyStatus, SupplyAuthority, SupplyCandidate,
        evaluate_customer_supply,
    )
    from jous_api.server_route_selection import RouteSelectionMode, ServerRouteSelector
    from jous_api.customer_commercial_price_authority import (
        CommercialAuthorityKind, CommercialEvidenceType,
        CustomerCommercialPriceVersion, PriceIdentity,
    )
    store = Store()
    events = store.events
    raw = await store.server_route_candidates(
        HF_ROUTE.logical_model_id, store.project.organization_id, datetime.now(timezone.utc))
    candidate = replace(raw[0], supply_authority=SupplyAuthority.JOUS_QUALIFIED,
                        capability_id="text_generation")
    identity = SupplyCandidate(str(store.project.organization_id), str(store.project.id),
                               "text_generation", HF_ROUTE.logical_model_id,
                               HF_ROUTE.supplier_id, SupplyAuthority.JOUS_QUALIFIED)
    binding = SupplyRouteBinding(identity, HF_ROUTE.route_id, 1)
    policy = CustomerSupplyPolicy("policy-1", 1, identity.organization_id,
        identity.project_id, identity.capability_id, PolicyStatus.ACTIVE,
        (SupplyAuthority.JOUS_QUALIFIED,))
    commercial = CommercialEligibilityEvidence.for_candidate(
        identity, evidence_id="commercial-1", authority_id="commercial-authority",
        version=1, status=CommercialEligibilityStatus.ELIGIBLE)
    eligibility = evaluate_customer_supply(identity, policy, commercial)
    evidence = CurrentSupplyEvidence("authority-source", 1, eligibility.candidate_sha256,
                                     policy, commercial, eligibility)
    initial_source = SimpleNamespace(resolve_current=lambda current: evidence if current == identity else None)
    universe = AuthorizedSupplyUniverse.build((binding,), initial_source)
    source_calls = []
    def resolve_current(current):
        source_calls.append(current)
        events.append("current_authority")
        if deny_dispatch_authority and len(source_calls) > 1:
            return None
        return evidence if current == identity else None
    current_source = SimpleNamespace(resolve_current=resolve_current)

    async def candidate_source(unit, model_id, organization_id, at):
        rows = await unit.server_route_candidates(model_id, organization_id, at)
        return (replace(rows[0], supply_authority=SupplyAuthority.JOUS_QUALIFIED,
                        capability_id="text_generation"),)
    async def universe_source(*args):
        return universe
    async def commercial_price_source(unit, selected_candidate, member, at):
        from decimal import Decimal
        events.append("commercial_price")
        if not commercial_authority_available:
            return (), ()
        route = selected_candidate.route
        version = CustomerCommercialPriceVersion(
            identity=PriceIdentity(
                authority_id="execution-test-jous-offer", version=1,
                organization_id=member.organization_id, project_id=member.project_id,
                logical_model_id=member.logical_model_id,
                logical_model_version=route.logical_model_version,
                supplier_id=member.supplier_id, route_id=member.route_id,
                route_version=member.route_version,
                supply_authority=member.supply_authority.value,
                authority_kind=CommercialAuthorityKind.JOUS_CUSTOMER_OFFER,
            ),
            service_tier=route.service_tier,
            billing_basis="token_linear_customer_price_v1",
            currency="USD",
            input_rate_per_million=Decimal("0.08"),
            output_rate_per_million=Decimal("0.28"),
            cached_input_rate_per_million=None,
            request_fee_usd=None,
            request_fee_applicable=False,
            fee_basis_verified=True,
            source_id="execution-test-commercial-source",
            source_version="fixture-v1",
            evidence_reference="execution-test-approved-offer",
            evidence_digest="a" * 64,
            evidence_type=CommercialEvidenceType.JOUS_APPROVED_OFFER,
            approved=True,
            approved_by="server-owned-test-fixture",
            approved_at=at - timedelta(days=2),
            effective_from=at - timedelta(days=1),
            created_at=at - timedelta(days=1),
            valid_until=at + timedelta(days=1),
        )
        store.dispatch_price_versions = (version,)
        return (version,), ()
    selector = ServerRouteSelector(candidate_source, mode=RouteSelectionMode.AUTO,
        authorized_universe_source=universe_source, supply_authority_source=current_source,
        commercial_price_source=commercial_price_source)

    async def persist(task, selection):
        from jous_api.server_route_selection import decision_insert_values
        from jous_api.auto_dispatch_continuity import validate_provenance
        values = decision_insert_values(task, selection)
        snapshot = __import__("json").loads(values["decision_snapshot"])
        envelope, member = validate_provenance(task.request_parameters, snapshot)
        store.decision = {
            "task_id": task.id, "organization_id": task.organization_id,
            "project_id": task.project_id, "actor_user_id": task.actor_user_id,
            "dispatch_claim_id": task.dispatch_claim_id,
            "logical_model_id": values["logical_model_id"],
            "logical_model_version": values["logical_model_version"],
            "service_tier": values["service_tier"], "decided_at": values["decided_at"],
            "input_token_bound": values["input_token_bound"],
            "output_allowance": values["output_allowance"],
            "selected_route_id": values["selected_route_id"],
            "selected_route_version": values["selected_route_version"],
            "pricing_version_id": values["pricing_version_id"],
            "pricing_authority_id": values["pricing_version_id"],
            "pricing_route_id": values["selected_route_id"],
            "pricing_route_version": values["selected_route_version"],
            "pricing_status": "approved", "pricing_is_revoked": False,
            "funding_authority_id": values["funding_authority_id"],
            "funding_authority_version": values["funding_authority_version"],
            "funding_authority_digest": values["funding_authority_digest"],
            "decision_snapshot": values["decision_snapshot"],
            "snapshot_sha256": values["snapshot_sha256"],
            "customer_price_authority_id": values["customer_price_authority_id"],
            "customer_price_authority_version": values["customer_price_authority_version"],
            "customer_price_authority_digest": values["customer_price_authority_digest"],
            "customer_effective_cost_usd": values["customer_effective_cost_usd"],
            "auto_continuity": envelope, "auto_member": member,
        }
        events.append("persist")
    store.persist_route_decision = persist
    async def dispatch_context(task):
        events.append("reload")
        return store.decision, store.funding_authority
    store.dispatch_context = dispatch_context

    class Authorizer:
        async def authorize(self, request):
            events.append("e1c")
            return DispatchAuthorization(True, "authorized", "ACCOUNT_A", request.route_id,
                request.route_version, request.supplier_id, request.underlying_provider)
    class Resolver:
        async def resolve(self, authority):
            events.append("credential")
            from jous_supply.contracts import ResolvedSupplierCredential
            return ResolvedSupplierCredential("ACCOUNT_A", HF_ROUTE.supplier_id,
                HF_ROUTE.underlying_provider, "fake-only-secret")
    async def execute(request, credential=None):
        events.append("provider")
        return Outcome("succeeded", response_text="synthetic", usage_status="unavailable",
                       credential_authority_ref=credential.credential_authority_ref)
    def admission(route):
        events.append("admission")
    service = ExecutionService(store, SimpleNamespace(execute=AsyncMock(side_effect=execute)),
        route_selector=selector, credential_resolver=Resolver(), economic_authorizer=Authorizer(),
        admission=admission)
    return service, store, events, source_calls


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store=Store()
        async def execute(request,credential=None):
            self.assertEqual(self.store.depth,0)
            return Outcome('succeeded',response_text='Actual mock result',usage={'input_tokens':7},usage_status='partial',
                           credential_authority_ref='ACCOUNT_A')
        self.adapter=SimpleNamespace(execute=AsyncMock(side_effect=execute))
        resolver,authorizer=fake_economic_components()
        self.service=ExecutionService(self.store,self.adapter,credential_resolver=resolver,
            economic_authorizer=authorizer,admission=lambda route:None)

    async def test_success_returns_persisted_result_without_db_during_io(self):
        result=await self.service.submit('mapped',self.store.project.id,data())
        self.assertEqual(result['execution']['response_text'],'Actual mock result')
        self.assertEqual(len(self.store.rows),1);self.assertEqual(len(self.store.outcomes),1)
        self.assertNotIn('organization_id',result);self.assertNotIn('provider_response_id',result['execution'])
        self.assertEqual(self.store.commercial_price_dispatch_calls, 0)

    async def test_auto_dispatch_revalidates_once_before_e1c_credentials_and_provider(self):
        service, store, events, source_calls = await auto_execution_fixture()
        from jous_api import auto_dispatch_continuity
        original_final_check = auto_dispatch_continuity.assert_final_dispatch_identity
        def final_check(*args, **kwargs):
            events.append("final_identity")
            return original_final_check(*args, **kwargs)
        with patch.object(auto_dispatch_continuity, "assert_final_dispatch_identity", final_check):
            result = await service.submit('mapped', store.project.id, data())
        self.assertEqual(result['execution']['response_text'], 'synthetic')
        dispatch_check = events.index('current_authority', events.index('persist') + 1)
        price_check = events.index('commercial_price_dispatch')
        admission_check = events.index('admission', events.index('persist') + 1)
        self.assertLess(dispatch_check, price_check)
        self.assertLess(price_check, events.index('e1c'))
        self.assertLess(price_check, admission_check)
        self.assertLess(admission_check, events.index('e1c'))
        self.assertLess(dispatch_check, events.index('e1c'))
        self.assertLess(events.index('e1c'), events.index('credential'))
        self.assertLess(events.index('credential'), events.index('final_identity'))
        self.assertLess(events.index('final_identity'), events.index('provider'))
        self.assertEqual(len(source_calls), 2)  # selection validation plus one dispatch revalidation
        self.assertEqual(sum(event == 'current_authority' for event in events[dispatch_check:]), 1)
        self.assertEqual(store.commercial_price_dispatch_calls, 1)
        self.assertEqual(events.count("commercial_price"), 1)
        self.assertNotIn("evaluate", events[events.index("persist") + 1:])
        self.assertLess(events.index('commercial_price'), events.index('persist'))

    async def test_missing_exact_dispatch_authority_denies_without_fallback(self):
        service, store, events, _ = await auto_execution_fixture()
        persisted_context = store.dispatch_context
        async def missing_price(task):
            decision, authority = await persisted_context(task)
            store.dispatch_price_versions = ()
            return decision, authority
        store.dispatch_context = missing_price
        result = await service.submit('mapped', store.project.id, data())
        self.assertEqual(result['execution']['status'], 'known_error')
        self.assertEqual(store.commercial_price_dispatch_calls, 1)
        self.assertNotIn('admission', events[events.index('persist') + 1:])
        self.assertNotIn('e1c', events)
        self.assertNotIn('credential', events)
        self.assertNotIn('provider', events)

    async def test_auto_without_commercial_price_authority_fails_before_e1c_credentials_and_provider(self):
        service, store, events, _ = await auto_execution_fixture(
            commercial_authority_available=False)
        with self.assertRaises(HTTPException) as caught:
            await service.submit('mapped', store.project.id, data())
        self.assertEqual(caught.exception.status_code, 503)
        self.assertIn('commercial_price', events)
        self.assertNotIn('persist', events)
        self.assertNotIn('e1c', events)
        self.assertNotIn('credential', events)
        self.assertNotIn('provider', events)

    async def test_dispatch_price_authority_revocation_denies_before_e1c_credentials_and_provider(self):
        from jous_api.customer_commercial_price_authority import PriceAuthorityEvent, PriceEventKind
        service, store, events, _ = await auto_execution_fixture()
        persisted_context = store.dispatch_context
        async def revoked_context(task):
            decision, authority = await persisted_context(task)
            price = store.dispatch_price_versions[0]
            store.dispatch_price_events = (PriceAuthorityEvent(
                "dispatch-revocation", PriceEventKind.REVOKED,
                price.identity.authority_id, price.identity.version, price.authority_digest,
                datetime.now(timezone.utc) - timedelta(seconds=1), "fixture-revocation", "e" * 64),)
            return decision, authority
        store.dispatch_context = revoked_context
        result = await service.submit('mapped', store.project.id, data())
        self.assertEqual(result['execution']['status'], 'known_error')
        self.assertEqual(store.commercial_price_dispatch_calls, 1)
        self.assertNotIn('e1c', events)
        self.assertNotIn('credential', events)
        self.assertNotIn('provider', events)

    async def test_dispatch_never_substitutes_newer_price_or_reranks(self):
        from dataclasses import replace
        service, store, events, _ = await auto_execution_fixture()
        persisted_context = store.dispatch_context
        async def alternate_only(task):
            decision, authority = await persisted_context(task)
            exact = store.dispatch_price_versions[0]
            alternate = replace(
                exact,
                identity=replace(exact.identity, authority_id="newer-cheaper-offer", version=2),
                input_rate_per_million=exact.input_rate_per_million / 2,
                authority_digest=None,
            )
            store.dispatch_price_versions = (alternate,)
            return decision, authority
        store.dispatch_context = alternate_only
        result = await service.submit('mapped', store.project.id, data())
        self.assertEqual(result['execution']['status'], 'known_error')
        self.assertEqual(store.commercial_price_dispatch_calls, 1)
        self.assertEqual(sum(event == 'evaluate' for event in events), 2)  # setup plus selection; none at dispatch
        self.assertNotIn('evaluate', events[events.index('persist') + 1:])
        self.assertNotIn('e1c', events)
        self.assertNotIn('credential', events)
        self.assertNotIn('provider', events)

    async def test_auto_currentness_failure_stops_before_e1c_credential_and_provider(self):
        service, store, events, source_calls = await auto_execution_fixture(deny_dispatch_authority=True)
        result = await service.submit('mapped', store.project.id, data())
        self.assertEqual(result['execution']['status'], 'known_error')
        self.assertEqual(len(source_calls), 2)
        self.assertNotIn('e1c', events)
        self.assertNotIn('credential', events)
        self.assertNotIn('provider', events)

    async def test_auto_marker_without_persisted_envelope_denies_before_e1c(self):
        service, store, events, _ = await auto_execution_fixture()
        persisted = store.dispatch_context
        async def missing_envelope(task):
            decision, authority = await persisted(task)
            decision = dict(decision)
            decision.pop('auto_continuity')
            return decision, authority
        store.dispatch_context = missing_envelope
        result = await service.submit('mapped', store.project.id, data())
        self.assertEqual(result['execution']['status'], 'known_error')
        self.assertNotIn('e1c', events)
        self.assertNotIn('credential', events)
        self.assertNotIn('provider', events)

    async def test_duplicate_request_cannot_cross_auto_non_auto_boundary(self):
        service, store, _, _ = await auto_execution_fixture()
        request = data()
        await service.submit('mapped', store.project.id, request)
        legacy_service = ExecutionService(store, self.adapter, credential_resolver=self.service.credential_resolver,
            economic_authorizer=self.service.economic_authorizer, admission=lambda route: None)
        with self.assertRaises(HTTPException) as caught:
            await legacy_service.submit('mapped', store.project.id, request)
        self.assertEqual(caught.exception.status_code, 409)

    async def test_client_task_dto_cannot_supply_auto_provenance(self):
        with self.assertRaises(ValueError):
            SubmitTask.model_validate({**data().model_dump(), 'selection_mode': 'AUTO'})

    async def test_post_execution_economics_runs_after_finalization_and_transaction_close(self):
        usage_event_id=uuid4();events=[]
        class FinalizingStore(Store):
            async def finalize(inner,task,outcome):
                row=await super(FinalizingStore,inner).finalize(task,outcome)
                events.append("finalized")
                return usage_event_id
        store=FinalizingStore();self.store=store
        async def execute(request,credential=None):
            events.append("supplier")
            return Outcome('succeeded',response_text='result',usage_status='unavailable',
                           credential_authority_ref=credential.credential_authority_ref)
        adapter=SimpleNamespace(execute=AsyncMock(side_effect=execute))
        processor=SimpleNamespace(process_usage_event_economics=AsyncMock())
        async def process(event_id):
            events.append("economics")
            self.assertEqual(event_id,usage_event_id)
            self.assertEqual(store.depth,0)
            self.assertEqual(len(store.outcomes),1)
            return SimpleNamespace(status="processed")
        processor.process_usage_event_economics.side_effect=process
        resolver,authorizer=fake_economic_components()
        service=ExecutionService(store,adapter,credential_resolver=resolver,
            economic_authorizer=authorizer,economic_processor=processor,admission=lambda route:None)
        result=await service.submit('mapped',store.project.id,data())
        self.assertEqual(result['execution']['status'],'succeeded')
        self.assertEqual(events,["supplier","finalized","economics"])
        processor.process_usage_event_economics.assert_awaited_once_with(usage_event_id)

    async def test_post_execution_economic_failure_preserves_success_without_redispatch(self):
        usage_event_id=uuid4()
        class FinalizingStore(Store):
            async def finalize(inner,task,outcome):
                await super(FinalizingStore,inner).finalize(task,outcome)
                return usage_event_id
        store=FinalizingStore();self.store=store
        adapter=SimpleNamespace(execute=AsyncMock(return_value=Outcome(
            'succeeded',response_text='result',usage_status='unavailable',
            credential_authority_ref="ACCOUNT_A")))
        processor=SimpleNamespace(process_usage_event_economics=AsyncMock(
            side_effect=RuntimeError("private processor failure")))
        resolver,authorizer=fake_economic_components()
        service=ExecutionService(store,adapter,credential_resolver=resolver,
            economic_authorizer=authorizer,economic_processor=processor,admission=lambda route:None)
        result=await service.submit('mapped',store.project.id,data())
        self.assertEqual(result['execution']['status'],'succeeded')
        self.assertEqual(len(store.outcomes),1)
        adapter.execute.assert_awaited_once()
        processor.process_usage_event_economics.assert_awaited_once_with(usage_event_id)

    async def test_real_route_denied_before_claim(self):
        self.service=ExecutionService(self.store,self.adapter)
        with self.assertRaises(HTTPException) as e:await self.service.submit('mapped',self.store.project.id,data())
        self.assertEqual(e.exception.status_code,503);self.assertFalse(self.store.rows)
        self.adapter.execute.assert_not_awaited()

    async def test_duplicate_same_key_never_redispatches(self):
        request=data();a=await self.service.submit('mapped',self.store.project.id,request)
        b=await self.service.submit('mapped',self.store.project.id,request)
        c=await self.service.submit('mapped',self.store.project.id,data(
            prompt=request.prompt,task_context=request.task_context,
            logical_model_id=request.logical_model_id,route_id="client-route-changed",
            client_request_id=request.client_request_id))
        self.assertEqual(a,b);self.assertEqual(a,c);self.adapter.execute.assert_awaited_once()
        self.assertEqual(self.store.candidate_calls,1)

    async def test_client_route_id_is_not_selection_authority(self):
        result=await self.service.submit('mapped',self.store.project.id,data(route_id="client-forced-route"))
        task=next(iter(self.store.rows.values()))
        self.assertEqual(task.request_parameters["route_id"],HF_ROUTE.route_id)
        self.assertEqual(self.store.decision["selected_route_id"],HF_ROUTE.route_id)
        self.assertEqual(result["supplier"],HF_ROUTE.supplier_id)

    async def test_client_route_id_cannot_select_registered_adapter(self):
        from jous_api.supplier_dispatch import AdapterRegistration, SupplierAdapterRegistry
        from jous_supply.contracts import Outcome
        selected=SimpleNamespace(execute=AsyncMock(return_value=Outcome(
            'succeeded',response_text='selected',credential_authority_ref='ACCOUNT_A')))
        unselected=SimpleNamespace(execute=AsyncMock())
        registry=SupplierAdapterRegistry((
            AdapterRegistration(HF_ROUTE.route_id,HF_ROUTE.supplier_id,HF_ROUTE.underlying_provider,selected),
            AdapterRegistration('client-forced-route','other-supplier','OtherProvider',unselected),
        ))
        resolver,authorizer=fake_economic_components()
        self.service=ExecutionService(self.store,adapter_registry=registry,credential_resolver=resolver,
            economic_authorizer=authorizer,admission=lambda route:None)
        await self.service.submit('mapped',self.store.project.id,data(route_id='client-forced-route'))
        selected.execute.assert_awaited_once()
        unselected.execute.assert_not_awaited()

    async def test_no_eligible_route_stops_before_task_authority_or_dispatch(self):
        from dataclasses import replace
        from jous_api.server_route_selection import ServerRouteSelector, _route_version
        resolver=SimpleNamespace(resolve=AsyncMock())
        authorizer=SimpleNamespace(authorize=AsyncMock())
        async def blocked_qwen(unit,model_id,organization_id,at):
            candidates=await self.store.server_route_candidates(model_id,organization_id,at)
            return (replace(candidates[0],route=_route_version(HF_ROUTE)),)
        self.service=ExecutionService(self.store,self.adapter,route_selector=ServerRouteSelector(blocked_qwen),
            credential_resolver=resolver,economic_authorizer=authorizer,admission=lambda route:None)
        with self.assertRaises(HTTPException) as error:
            await self.service.submit('mapped',self.store.project.id,data(route_id=HF_ROUTE.route_id))
        self.assertEqual(error.exception.status_code,503)
        self.assertFalse(self.store.rows)
        authorizer.authorize.assert_not_awaited();resolver.resolve.assert_not_awaited()
        self.adapter.execute.assert_not_awaited()
        self.assertFalse(HF_ROUTE.real_execution_eligible)
        self.assertEqual(_route_version(HF_ROUTE).token_authority_status,"unresolved")

    async def test_decision_is_persisted_before_authorization_credentials_and_adapter(self):
        from jous_api.economic_dispatch_authorization import DispatchAuthorization
        from jous_supply.contracts import ResolvedSupplierCredential
        events=self.store.events
        class Authorizer:
            async def authorize(inner,request):
                events.append("authorization")
                self.assertEqual(self.store.decision["funding_authority_id"],request.funding_authority_id)
                return DispatchAuthorization(True,"authorized","ACCOUNT_A",request.route_id,
                    request.route_version,request.supplier_id,request.underlying_provider)
        class Resolver:
            async def resolve(inner,binding):
                events.append("credential")
                return ResolvedSupplierCredential("ACCOUNT_A",HF_ROUTE.supplier_id,
                    HF_ROUTE.underlying_provider,"fake-only-secret")
        async def adapter(request,credential):
            events.append("adapter")
            return Outcome('succeeded',response_text='fixture',credential_authority_ref=credential.credential_authority_ref)
        class AdapterRegistry:
            def resolve(inner,route):
                events.append("adapter_resolved")
                self.assertEqual((route.route_id,route.supplier_id,route.underlying_provider),
                    (HF_ROUTE.route_id,HF_ROUTE.supplier_id,HF_ROUTE.underlying_provider))
                return SimpleNamespace(execute=AsyncMock(side_effect=adapter))
        self.adapter.execute.side_effect=adapter
        self.service=ExecutionService(self.store,adapter_registry=AdapterRegistry(),credential_resolver=Resolver(),
            economic_authorizer=Authorizer(),admission=lambda route:None)
        await self.service.submit('mapped',self.store.project.id,data())
        self.assertEqual(events,["evaluate","persist","authorization","adapter_resolved","credential","adapter"])
        self.assertEqual(self.store.decision["pricing_version_id"],"price-v1")
        self.assertEqual(self.store.decision["funding_authority_version"],1)
        self.assertEqual(self.store.decision["funding_authority_digest"],b"f"*32)

    async def test_different_request_same_key_conflicts(self):
        request=data();await self.service.submit('mapped',self.store.project.id,request)
        request.prompt='Different request'
        with self.assertRaises(HTTPException) as e:await self.service.submit('mapped',self.store.project.id,request)
        self.assertEqual(e.exception.status_code,409);self.adapter.execute.assert_awaited_once()

    async def test_concurrent_duplicate_one_dispatch(self):
        request=data()
        await asyncio.gather(*(self.service.submit('mapped',self.store.project.id,request) for _ in range(2)))
        self.adapter.execute.assert_awaited_once()

    async def test_uncertain_commit_never_dispatches(self):
        self.store.uncertain=True
        with self.assertRaises(RuntimeError):await self.service.submit('mapped',self.store.project.id,data())
        self.adapter.execute.assert_not_awaited()

    async def test_revocation_each_phase(self):
        for phase in (1,2,3):
            self.setUp();self.store.denied={phase}
            with self.assertRaises(AccessDenied):await self.service.submit('mapped',self.store.project.id,data())
            self.assertEqual(self.adapter.execute.await_count,1 if phase==3 else 0)
            self.assertFalse(self.store.outcomes)

    async def test_finalization_failure_not_redispatched(self):
        request=data();self.store.fail_finalize=True
        with self.assertRaises(RuntimeError):await self.service.submit('mapped',self.store.project.id,request)
        result=await self.service.submit('mapped',self.store.project.id,request)
        self.assertEqual(result['status'],'claimed');self.adapter.execute.assert_awaited_once()

    async def test_timeout_and_lost_response_never_retry(self):
        for error in (TimeoutError(),OSError()):
            self.setUp();self.adapter.execute.side_effect=error;request=data()
            result=await self.service.submit('mapped',self.store.project.id,request)
            self.assertEqual(result['status'],'unknown')
            await self.service.submit('mapped',self.store.project.id,request)
            self.adapter.execute.assert_awaited_once()

    async def test_crash_after_claim_derived_unknown(self):
        self.adapter.execute.side_effect=asyncio.CancelledError()
        request=data()
        with self.assertRaises(asyncio.CancelledError):await self.service.submit('mapped',self.store.project.id,request)
        task=next(iter(self.store.rows.values()));task.dispatch_deadline_at=datetime.now(timezone.utc)-timedelta(seconds=1)
        result=await self.service.submit('mapped',self.store.project.id,request)
        self.assertEqual(result['status'],'unknown');self.assertIsNone(result['execution'])
        self.adapter.execute.assert_awaited_once()

    async def test_cross_project_and_unknown_identity(self):
        for principal,project in [('mapped',uuid4()),('unknown',self.store.project.id)]:
            with self.assertRaises(AccessDenied):await self.service.submit(principal,project,data())
        self.adapter.execute.assert_not_awaited()

    async def test_deadline_hierarchy_and_finalization_reserve(self):
        now=datetime.now(timezone.utc);ticks=[now]
        self.service.clock=lambda:ticks[0];self.service.monotonic=lambda:0
        original=self.store.task
        async def preflight(key):
            task=await original(key)
            if self.store.calls==2:ticks[0]=now+timedelta(seconds=25)
            return task
        self.store.task=preflight
        async def execute(request,credential=None):
            self.assertEqual(request.deadline,now+timedelta(seconds=35))
            ticks[0]=request.deadline
            raise TimeoutError()
        self.adapter.execute.side_effect=execute
        result=await self.service.submit('mapped',self.store.project.id,data())
        self.assertEqual(result['status'],'unknown');self.assertEqual(len(self.store.outcomes),1)
        budget=OperationBudget(lambda:now,lambda:0)
        self.assertEqual(self.service.remaining(budget),5)

    async def test_late_preflight_prevents_dispatch(self):
        now=datetime.now(timezone.utc);ticks=[now];self.service.clock=lambda:ticks[0];self.service.monotonic=lambda:0
        original=self.store.task
        async def late(key):
            task=await original(key)
            if self.store.calls==2:ticks[0]=now+timedelta(seconds=35)
            return task
        self.store.task=late
        result=await self.service.submit('mapped',self.store.project.id,data())
        self.assertEqual(result['execution']['error_code'],'not_dispatched');self.adapter.execute.assert_not_awaited()

    async def test_full_initial_supplier_budget_never_exceeds_twenty(self):
        now=datetime.now(timezone.utc);self.service.clock=lambda:now;self.service.monotonic=lambda:0
        async def execute(request,credential=None):
            self.assertEqual((request.deadline-now).total_seconds(),20)
            return Outcome('succeeded',response_text='Result',credential_authority_ref='ACCOUNT_A')
        self.adapter.execute.side_effect=execute
        await self.service.submit('mapped',self.store.project.id,data())

    async def test_persisted_decision_and_funding_authority_drive_fake_dispatch(self):
        from jous_supply.contracts import ResolvedSupplierCredential
        authority_id=uuid4(); digest=b'a'*32
        self.store.funding_authority={"funding_authority_id":authority_id,"authority_version":1,
            "authority_digest":digest,"scope":"JOUS_GLOBAL","organization_id":None,
            "supplier_id":HF_ROUTE.supplier_id,"route_id":HF_ROUTE.route_id,"route_version":1,
            "credential_authority_ref":"ACCOUNT_A","cost_bearer":"JOUS_BORNE"}
        def decision(task):
            return {"task_id":task.id,"organization_id":task.organization_id,"project_id":task.project_id,
                "actor_user_id":task.actor_user_id,"dispatch_claim_id":task.dispatch_claim_id,
                "logical_model_id":task.logical_model_id,"selected_route_id":HF_ROUTE.route_id,
                "selected_route_version":1,"pricing_version_id":"price-v1","pricing_authority_id":"price-v1",
                "pricing_route_id":HF_ROUTE.route_id,"pricing_route_version":1,"pricing_status":"approved",
                "pricing_is_revoked":False,"funding_authority_id":authority_id,"funding_authority_version":1,
                "funding_authority_digest":digest}
        self.store.decision=decision
        credential=ResolvedSupplierCredential("ACCOUNT_A",HF_ROUTE.supplier_id,HF_ROUTE.underlying_provider,"fake-secret-v1")
        call_order=[]
        async def resolve(binding):
            call_order.append("credential")
            self.assertEqual(binding["credential_authority_ref"],"ACCOUNT_A")
            return credential
        resolver=SimpleNamespace(resolve=AsyncMock(side_effect=resolve))
        async def authorize(request):
            call_order.append("authorization")
            return DispatchAuthorization(True,"authorized","ACCOUNT_A",HF_ROUTE.route_id,1,
                HF_ROUTE.supplier_id,HF_ROUTE.underlying_provider)
        authorizer=SimpleNamespace(authorize=AsyncMock(return_value=DispatchAuthorization(
            True,"authorized","ACCOUNT_A",HF_ROUTE.route_id,1,HF_ROUTE.supplier_id,
            HF_ROUTE.underlying_provider)))
        authorizer.authorize.side_effect=authorize
        async def dispatch(request,received):
            self.assertEqual(self.store.depth,0)
            self.assertEqual(request.route_id,HF_ROUTE.route_id)
            self.assertIs(received,credential)
            return Outcome('succeeded',response_text='mock',credential_authority_ref=received.credential_authority_ref)
        self.adapter.execute.side_effect=dispatch
        logged=[]
        logger=SimpleNamespace(warning=lambda *args,**kwargs:logged.append((args,kwargs)))
        self.service=ExecutionService(self.store,self.adapter,credential_resolver=resolver,
            economic_authorizer=authorizer,admission=lambda route:None,logger=logger)
        result=await self.service.submit('mapped',self.store.project.id,data())
        self.adapter.execute.assert_awaited_once()
        self.assertEqual(resolver.resolve.await_count,1)
        authorizer.authorize.assert_awaited_once()
        self.assertEqual(call_order,["authorization","credential"])
        execution=next(iter(self.store.outcomes.values()))
        self.assertEqual(execution.credential_authority_ref,'ACCOUNT_A')
        self.assertEqual(result['execution']['status'],'succeeded')
        self.assertNotIn(credential.secret,repr(self.store.rows))
        self.assertNotIn(credential.secret,repr(self.store.outcomes))
        self.assertNotIn(credential.secret,repr(result))
        self.assertNotIn(credential.secret,repr(logged))

    async def test_funding_resolver_mismatch_fails_before_adapter(self):
        from jous_supply.contracts import ResolvedSupplierCredential
        authority_id=uuid4(); digest=b'b'*32
        self.store.funding_authority={"funding_authority_id":authority_id,"authority_version":1,
            "authority_digest":digest,"scope":"JOUS_GLOBAL","organization_id":None,
            "supplier_id":HF_ROUTE.supplier_id,"route_id":HF_ROUTE.route_id,"route_version":1,
            "credential_authority_ref":"ACCOUNT_A","cost_bearer":"JOUS_BORNE"}
        def decision(task):
            return {"task_id":task.id,"organization_id":task.organization_id,"project_id":task.project_id,
                "actor_user_id":task.actor_user_id,"dispatch_claim_id":task.dispatch_claim_id,
                "logical_model_id":task.logical_model_id,"selected_route_id":HF_ROUTE.route_id,
                "selected_route_version":1,"pricing_version_id":"price-v1","pricing_authority_id":"price-v1",
                "pricing_route_id":HF_ROUTE.route_id,"pricing_route_version":1,"pricing_status":"approved",
                "pricing_is_revoked":False,"funding_authority_id":authority_id,"funding_authority_version":1,
                "funding_authority_digest":digest}
        self.store.decision=decision
        resolver=SimpleNamespace(resolve=AsyncMock(return_value=ResolvedSupplierCredential(
            "ACCOUNT_B",HF_ROUTE.supplier_id,HF_ROUTE.underlying_provider,"fake-secret-v2")))
        authorizer=SimpleNamespace(authorize=AsyncMock(return_value=DispatchAuthorization(
            True,"authorized","ACCOUNT_A",HF_ROUTE.route_id,1,HF_ROUTE.supplier_id,
            HF_ROUTE.underlying_provider)))
        self.service=ExecutionService(self.store,self.adapter,credential_resolver=resolver,
            economic_authorizer=authorizer,admission=lambda route:None)
        result=await self.service.submit('mapped',self.store.project.id,data())
        self.adapter.execute.assert_not_awaited()
        self.assertEqual(result['execution']['error_code'],'not_dispatched')
        self.assertIsNone(result['execution'].get('credential_authority_ref'))

    async def test_processor_denial_never_resolves_credential(self):
        authority_id=uuid4(); digest=b'z'*32
        self.store.funding_authority={"funding_authority_id":authority_id,"authority_version":1,
            "authority_digest":digest,"scope":"JOUS_GLOBAL","organization_id":None,
            "supplier_id":HF_ROUTE.supplier_id,"route_id":HF_ROUTE.route_id,"route_version":1,
            "credential_authority_ref":"ACCOUNT_A","cost_bearer":"JOUS_BORNE"}
        self.store.decision=lambda task: {"task_id":task.id,"organization_id":task.organization_id,
            "project_id":task.project_id,"actor_user_id":task.actor_user_id,
            "dispatch_claim_id":task.dispatch_claim_id,"logical_model_id":task.logical_model_id,
            "selected_route_id":HF_ROUTE.route_id,"selected_route_version":1,
            "pricing_version_id":"price-v1","pricing_authority_id":"price-v1",
            "pricing_route_id":HF_ROUTE.route_id,"pricing_route_version":1,
            "pricing_status":"approved","pricing_is_revoked":False,
            "funding_authority_id":authority_id,"funding_authority_version":1,
            "funding_authority_digest":digest}
        resolver=SimpleNamespace(resolve=AsyncMock())
        denied=DispatchAuthorization(False,"authority_denied")
        authorizer=SimpleNamespace(authorize=AsyncMock(return_value=denied))
        self.service=ExecutionService(self.store,self.adapter,credential_resolver=resolver,
            economic_authorizer=authorizer,admission=lambda route:None)
        result=await self.service.submit('mapped',self.store.project.id,data())
        authorizer.authorize.assert_awaited_once()
        resolver.resolve.assert_not_awaited()
        self.adapter.execute.assert_not_awaited()
        self.assertEqual(result['execution']['error_code'],'not_dispatched')
        self.assertIsNotNone(self.store.decision)

    async def test_processor_unavailable_never_resolves_or_selects_adapter(self):
        from jous_api.supplier_dispatch import AdapterRegistration, SupplierAdapterRegistry
        resolver=SimpleNamespace(resolve=AsyncMock())
        adapter=SimpleNamespace(execute=AsyncMock())
        authorizer=SimpleNamespace(authorize=AsyncMock(side_effect=OSError('processor unavailable')))
        registry=SupplierAdapterRegistry((AdapterRegistration(
            HF_ROUTE.route_id,HF_ROUTE.supplier_id,HF_ROUTE.underlying_provider,adapter),))
        self.service=ExecutionService(self.store,adapter_registry=registry,credential_resolver=resolver,
            economic_authorizer=authorizer,admission=lambda route:None)
        result=await self.service.submit('mapped',self.store.project.id,data())
        authorizer.authorize.assert_awaited_once()
        resolver.resolve.assert_not_awaited()
        adapter.execute.assert_not_awaited()
        self.assertEqual(result['execution']['error_code'],'not_dispatched')

    async def test_unregistered_selected_adapter_fails_after_authorization_before_credentials(self):
        from jous_api.supplier_dispatch import SupplierAdapterRegistry
        resolver=SimpleNamespace(resolve=AsyncMock())
        authorizer=SimpleNamespace(authorize=AsyncMock(return_value=DispatchAuthorization(
            True,'authorized','ACCOUNT_A',HF_ROUTE.route_id,1,HF_ROUTE.supplier_id,
            HF_ROUTE.underlying_provider)))
        self.service=ExecutionService(self.store,adapter_registry=SupplierAdapterRegistry(),
            credential_resolver=resolver,economic_authorizer=authorizer,admission=lambda route:None)
        result=await self.service.submit('mapped',self.store.project.id,data())
        authorizer.authorize.assert_awaited_once()
        resolver.resolve.assert_not_awaited()
        self.assertEqual(result['execution']['error_code'],'not_dispatched')

    async def test_adapter_failure_and_timeout_never_select_fallback(self):
        from jous_api.supplier_dispatch import AdapterRegistration, SupplierAdapterRegistry
        from jous_supply.contracts import Outcome
        for failure in (RuntimeError('ambiguous adapter failure'),TimeoutError()):
            self.setUp()
            selected=SimpleNamespace(execute=AsyncMock(side_effect=failure))
            fallback=SimpleNamespace(execute=AsyncMock(return_value=Outcome(
                'succeeded',response_text='must not run',credential_authority_ref='ACCOUNT_A')))
            registry=SupplierAdapterRegistry((
                AdapterRegistration(HF_ROUTE.route_id,HF_ROUTE.supplier_id,HF_ROUTE.underlying_provider,selected),
                AdapterRegistration('other-route','other-supplier','OtherProvider',fallback),
            ))
            resolver,authorizer=fake_economic_components()
            self.service=ExecutionService(self.store,adapter_registry=registry,credential_resolver=resolver,
                economic_authorizer=authorizer,admission=lambda route:None)
            result=await self.service.submit('mapped',self.store.project.id,data())
            self.assertEqual(result['status'],'unknown')
            selected.execute.assert_awaited_once()
            fallback.execute.assert_not_awaited()
            await self.service.submit('mapped',self.store.project.id,data(
                client_request_id=next(iter(self.store.rows.values())).client_request_id))
            selected.execute.assert_awaited_once()
            fallback.execute.assert_not_awaited()

    async def test_adapter_provenance_mismatch_does_not_persist_execution(self):
        from jous_supply.contracts import ResolvedSupplierCredential
        authority_id=uuid4(); digest=b'c'*32
        self.store.funding_authority={"funding_authority_id":authority_id,"authority_version":1,
            "authority_digest":digest,"scope":"JOUS_GLOBAL","organization_id":None,
            "supplier_id":HF_ROUTE.supplier_id,"route_id":HF_ROUTE.route_id,"route_version":1,
            "credential_authority_ref":"ACCOUNT_A","cost_bearer":"JOUS_BORNE"}
        def decision(task):
            return {"task_id":task.id,"organization_id":task.organization_id,"project_id":task.project_id,
                "actor_user_id":task.actor_user_id,"dispatch_claim_id":task.dispatch_claim_id,
                "logical_model_id":task.logical_model_id,"selected_route_id":HF_ROUTE.route_id,
                "selected_route_version":1,"pricing_version_id":"price-v1","pricing_authority_id":"price-v1",
                "pricing_route_id":HF_ROUTE.route_id,"pricing_route_version":1,"pricing_status":"approved",
                "pricing_is_revoked":False,"funding_authority_id":authority_id,"funding_authority_version":1,
                "funding_authority_digest":digest}
        self.store.decision=decision
        resolver=SimpleNamespace(resolve=AsyncMock(return_value=ResolvedSupplierCredential(
            "ACCOUNT_A",HF_ROUTE.supplier_id,HF_ROUTE.underlying_provider,"fake-secret-v1")))
        authorizer=SimpleNamespace(authorize=AsyncMock(return_value=DispatchAuthorization(
            True,"authorized","ACCOUNT_A",HF_ROUTE.route_id,1,HF_ROUTE.supplier_id,
            HF_ROUTE.underlying_provider)))
        self.adapter.execute.side_effect=None
        self.adapter.execute.return_value=Outcome('succeeded',response_text='mock',credential_authority_ref='ACCOUNT_B')
        self.service=ExecutionService(self.store,self.adapter,credential_resolver=resolver,
            economic_authorizer=authorizer,admission=lambda route:None)
        with self.assertRaises(HTTPException):
            await self.service.submit('mapped',self.store.project.id,data())
        self.assertEqual(self.adapter.execute.await_count,1)
        self.assertFalse(self.store.outcomes)

    async def test_dispatch_wall_rollback_cannot_extend_monotonic_supplier_allowance(self):
        from unittest.mock import patch
        now=datetime.now(timezone.utc)
        wall=[now];mono=[0.0];after_preflight=[False];post_clock_calls=[0]
        def clock():
            stamp=wall[0]
            if after_preflight[0]:
                post_clock_calls[0]+=1
                # Roll back after the final evidence deadline was formed, before
                # the actual timeout is entered. The old datetime subtraction
                # would authorize 20 seconds here instead of the reserved 10.
                if post_clock_calls[0]==3:wall[0]=now-timedelta(seconds=100)
            return stamp
        self.service.clock=clock;self.service.monotonic=lambda:mono[0]
        original_task=self.store.task
        async def preflight(key):
            task=await original_task(key)
            if self.store.calls==2:wall[0]=now+timedelta(seconds=25);mono[0]=25
            return task
        self.store.task=preflight
        original_unit=self.store.unit
        @asynccontextmanager
        async def unit(*args,**kwargs):
            async with original_unit(*args,**kwargs) as value:
                is_preflight=self.store.calls==2
                yield value
            if is_preflight:after_preflight[0]=True
        self.store.unit=unit
        allowances=[];real_timeout=asyncio.timeout
        def observed_timeout(seconds):
            allowances.append(seconds)
            return real_timeout(seconds) # Actual asyncio timeout, not a fake timer.
        async def execute(request,credential=None):
            self.assertEqual(self.store.depth,0)
            self.assertLess(clock(),now) # Actual dispatch sees wall-clock rollback.
            self.assertGreater((request.deadline-clock()).total_seconds(),20)
            self.assertEqual(allowances,[40,10])
            self.assertLessEqual(allowances[-1],20)
            self.assertLessEqual(allowances[-1],40-mono[0]-5)
            mono[0]+=allowances[-1] # Deterministic supplier timeout, no sleep.
            raise TimeoutError()
        self.adapter.execute.side_effect=execute
        with patch('jous_api.execution_service.asyncio.timeout',side_effect=observed_timeout):
            result=await self.service.submit('mapped',self.store.project.id,data())
        self.adapter.execute.assert_awaited_once()
        self.assertEqual(allowances,[40,10])
        self.assertEqual(result['status'],'unknown')
        self.assertEqual(40-mono[0],5) # Finalization/readback reserve protected.
        self.assertEqual(len(self.store.outcomes),1)


class SQLStoreTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_unit_lookup_claim_conflict_retrieval_and_terminal_insert(self):
        from unittest.mock import MagicMock,patch
        from sqlalchemy.dialects.postgresql import dialect
        from jous_api.task_service import SQLUnit
        from jous_api.task_models import Task
        store=Store();resolver,authorizer=fake_economic_components()
        service=ExecutionService(store,SimpleNamespace(execute=AsyncMock(return_value=Outcome('succeeded',response_text='x',credential_authority_ref='ACCOUNT_A'))),
            credential_resolver=resolver,economic_authorizer=authorizer,admission=lambda route:None)
        await service.submit('mapped',store.project.id,data())
        task=next(iter(store.rows.values()));values={k:v for k,v in vars(task).items() if k!='created_at'}
        empty_decision=SimpleNamespace(mappings=lambda:SimpleNamespace(one_or_none=lambda:None))
        inserted_event=SimpleNamespace(scalar_one_or_none=lambda:uuid4())
        async def refresh(row):row.recorded_at=datetime.now(timezone.utc)
        session=SimpleNamespace(scalar=AsyncMock(),add=MagicMock(),flush=AsyncMock(),
            refresh=AsyncMock(side_effect=refresh),execute=AsyncMock(side_effect=[empty_decision,inserted_event]))
        unit=SQLUnit(session,store.project,store.actor)
        session.scalar.return_value=task
        await unit.existing(task.client_request_id)
        stmt=session.scalar.call_args.args[0];compiled=stmt.compile(dialect=dialect())
        for column in ('organization_id','project_id','actor_user_id','client_request_id'):self.assertIn(column,str(compiled))
        self.assertIn(task.client_request_id,compiled.params.values())
        session.scalar.side_effect=[task.id,task]
        claimed,creator=await unit.claim(values);self.assertIs(claimed,task);self.assertTrue(creator)
        sql=str(session.scalar.call_args_list[-2].args[0].compile(dialect=dialect()))
        self.assertIn('INSERT INTO public.tasks',sql);self.assertIn('ON CONFLICT ON CONSTRAINT uq_tasks_request DO NOTHING',sql)
        session.scalar.side_effect=[None,task]
        self.assertEqual(await unit.claim(values),(task,False))
        session.scalar.side_effect=None;session.scalar.return_value=None
        with self.assertRaises(HTTPException):await unit.task(uuid4())
        await unit.finalize(task,Outcome('known_error',error_code='not_dispatched'))
        row=session.add.call_args.args[0]
        self.assertEqual(row.task_id,task.id);self.assertEqual(row.dispatch_claim_id,task.dispatch_claim_id)
        self.assertEqual(row.actor_user_id,store.actor);session.flush.assert_awaited_once();session.refresh.assert_awaited_once()
        self.assertIn('public.route_decisions',str(session.execute.call_args_list[0].args[0]))
        self.assertIn('usage_events',str(session.execute.call_args_list[1].args[0]))
        self.assertFalse(any(name in SQLUnit.__dict__ for name in ('update','delete','retry')))

    async def test_summary_pages_exact_progression_and_large_detail_exclusion(self):
        from jous_api.task_service import SQLUnit,dto
        from unittest.mock import MagicMock
        from sqlalchemy.dialects.postgresql import dialect
        now=datetime.now(timezone.utc);project=SimpleNamespace(id=uuid4(),organization_id=uuid4())
        rows=[SimpleNamespace(id=uuid4(),project_id=project.id,created_at=now+timedelta(seconds=i),dispatch_deadline_at=now+timedelta(seconds=40),prompt='p'*8192,logical_model_id='m',supplier_id='s',supplier_native_model_id='n') for i in range(5)]
        outcome=SimpleNamespace(id=uuid4(),status='succeeded',response_text='x'*65536,reported_model_id=None,reported_provider_id=None,finish_reason=None,usage=None,usage_status='unavailable',error_code=None,recorded_at=now)
        session=SimpleNamespace(scalars=AsyncMock(),scalar=AsyncMock(return_value=outcome))
        unit=SQLUnit(session,project,uuid4());seen=[]
        for offset in (0,2,4):
            session.scalars.return_value=SimpleNamespace(all=lambda:rows[offset:offset+3])
            if offset:unit.task=AsyncMock(return_value=rows[offset-1])
            page=await unit.page(2,rows[offset-1].id if offset else None)
            seen.extend(t['id'] for t in page['tasks'])
            self.assertEqual(page['next_cursor'],str(rows[offset+1].id) if offset<4 else None)
            self.assertTrue(all(set(t)=={'id','project_id','prompt_preview','status','created_at'} for t in page['tasks']))
            self.assertLess(len(str(page)),2000)
            sql=str(session.scalars.call_args.args[0].compile(dialect=dialect()))
            self.assertIn('ORDER BY public.tasks.created_at, public.tasks.id',sql)
            if offset:self.assertIn('(public.tasks.created_at, public.tasks.id) >',sql)
        self.assertEqual(seen,[str(r.id) for r in rows]);self.assertEqual(len(dto(rows[0],outcome)['execution']['response_text']),65536)

    async def test_store_transaction_exit_precedes_next_unit(self):
        from unittest.mock import patch
        from jous_api.task_service import SQLTaskStore
        events=[];session=object();project=SimpleNamespace(id=uuid4())
        @asynccontextmanager
        async def transaction():
            events.append('begin');yield session;events.append('commit-release')
        access=SimpleNamespace(resolve=AsyncMock(return_value=SimpleNamespace(user_id=uuid4())))
        with patch('jous_api.task_service.AccessService',return_value=access),patch('jous_api.task_service.authorize_project',AsyncMock(return_value=project)):
            store=SQLTaskStore(SimpleNamespace(scoped_transaction=transaction))
            for _ in range(2):
                async with store.unit('principal',project.id,execute=True):events.append('work')
        self.assertEqual(events,['begin','work','commit-release']*2)

    async def test_task_deadlines_do_not_change_foundation_auth_budget(self):
        from pathlib import Path
        root=Path(__file__).resolve().parents[1]
        bridge=(root/'apps/web/src/lib/task-api.ts').read_text()
        self.assertIn('},45000)',bridge)
        service=(root/'services/api/src/jous_api/execution_service.py').read_text()
        self.assertIn('asyncio.timeout(40)',service);self.assertIn('min(20,remaining-5)',service)
        import subprocess
        for path in ('apps/web/src/lib/security.ts','apps/web/src/lib/supabase/server.ts','apps/web/src/lib/supabase/session.ts'):
            self.assertEqual((root/path).read_text(),subprocess.check_output(['git','show','HEAD:'+path],cwd=root).decode().replace('\r\n','\n'))

    async def test_monotonic_budget_cannot_increase_after_wall_clock_rollback(self):
        now=datetime.now(timezone.utc);wall=[now];mono=[0.0]
        budget=OperationBudget(lambda:wall[0],lambda:mono[0])
        self.assertEqual(budget.remaining(lambda:wall[0],lambda:mono[0]),40)
        wall[0]-=timedelta(seconds=100);mono[0]=10
        self.assertEqual(budget.remaining(lambda:wall[0],lambda:mono[0]),30)
        wall[0]=now+timedelta(seconds=38);mono[0]=11
        self.assertEqual(budget.remaining(lambda:wall[0],lambda:mono[0]),2)
        wall[0]=now;mono[0]=12
        self.assertEqual(budget.remaining(lambda:wall[0],lambda:mono[0]),2)
