from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
import unittest
from unittest.mock import patch

from jous_api.authorized_supply_universe import (
    AuthorizedSupplyUniverse,
    CurrentSupplyEvidence,
    SupplyRouteBinding,
    SupplyUniverseError,
)
from jous_api.customer_supply_policy import (
    CommercialEligibilityEvidence,
    CommercialEligibilityStatus,
    CustomerSupplyPolicy,
    PolicyStatus,
    SupplyAuthority,
    SupplyCandidate,
    evaluate_customer_supply,
)
from jous_api.route_economics import PricingVersion, RouteVersion
from jous_api.customer_commercial_price_authority import (
    CommercialAuthorityKind, CommercialEvidenceType, CustomerCommercialPriceVersion, PriceIdentity,
)
from jous_api.server_route_selection import (
    RouteCandidate, RouteSelectionMode, ServerRouteSelector, _route_version,
    decision_insert_values,
)
from jous_supply.registry import HF_ROUTE, OPENAI_CUSTOMER_DIRECT_ROUTE


NOW = datetime(2026, 11, 24, 12, tzinfo=timezone.utc)


def candidate(route_id, *, cost="1", admitted=True, funding=True,
              supplier_id="hugging_face", logical_model_id=None,
              capability_id="text_generation",
              supply_authority=SupplyAuthority.JOUS_QUALIFIED,
              dispatch_route=None, route=None, provider_binding=None):
    logical_model_id = logical_model_id or HF_ROUTE.logical_model_id
    route_contract = RouteVersion(
        route_id=route_id, version=1, logical_model_id=logical_model_id,
        logical_model_version=1, supplier_id=supplier_id,
        supplier_native_model_id=HF_ROUTE.supplier_native_model_id, underlying_provider="DeepInfra",
        route_kind="gateway", gateway_id="hf-test-gateway", provider_selection="pinned",
        service_tier="standard", capabilities=("text_generation",), context_capacity=32768,
        operational_enabled=True, admission_authorized=admitted,
        token_authority_status="verified", route_authority_id="fixture-route-authority",
    )
    if route is not None:
        route_contract = route
    pricing = PricingVersion(
        pricing_version_id=f"price-{route_id}", route_id=route_contract.route_id,
        route_version=route_contract.version,
        service_tier="standard", currency="USD", input_price_per_1m=Decimal(cost),
        output_price_per_1m=Decimal("0"), provider_request_fee=None,
        gateway_request_fee=None, fee_basis_verified=True, source_type="manual_review",
        source_evidence_id=f"fixture-{route_id}", reviewed_at=NOW,
        effective_from=NOW-timedelta(days=1), valid_until=NOW+timedelta(days=1),
        status="approved", provider_fee_applicable=False, gateway_fee_applicable=False,
    )
    binding = ({"funding_authority_id": uuid4(), "authority_version": 1,
                "authority_digest": b"x"*32} if funding else None)
    dispatch = dispatch_route or SimpleNamespace(
        route_id=route_contract.route_id, supplier_id=route_contract.supplier_id,
        logical_model_id=route_contract.logical_model_id)
    return RouteCandidate(dispatch, route_contract, pricing, binding, provider_binding,
                          supply_authority, capability_id)


def authorized_universe(candidates):
    bindings = []
    values = {}
    for item in candidates:
        identity = SupplyCandidate("org-1", "project-1", item.capability_id,
                                   item.route.logical_model_id, item.route.supplier_id,
                                   item.supply_authority)
        binding = SupplyRouteBinding(identity, item.route.route_id, item.route.version)
        policy = CustomerSupplyPolicy(
            "policy-1", 1, "org-1", "project-1", item.capability_id,
            PolicyStatus.ACTIVE, (SupplyAuthority.CUSTOMER_AUTHORIZED,
                                   SupplyAuthority.JOUS_QUALIFIED))
        commercial = CommercialEligibilityEvidence.for_candidate(
            identity, evidence_id=f"commercial-{item.route.route_id}",
            authority_id="commercial-authority", version=1,
            status=CommercialEligibilityStatus.ELIGIBLE)
        decision = evaluate_customer_supply(identity, policy, commercial)
        values[identity] = CurrentSupplyEvidence(
            "trusted-test-authority", 1, decision.candidate_sha256,
            policy, commercial, decision)
        bindings.append(binding)
    source = SimpleNamespace(resolve_current=lambda identity: values.get(identity))
    universe = AuthorizedSupplyUniverse.build(bindings, source)
    return universe, source


class AutoUnit:
    project = SimpleNamespace(id="project-1")


def auto_selector(candidates, universe=None, authority_source=None, cepc_amounts=None,
                  missing_price_routes=(), ambiguous_price_routes=()):
    async def candidate_source(unit, logical_model_id, organization_id, at):
        return candidates

    async def universe_source(unit, organization_id, project_id, capability_id,
                              logical_model_id, at):
        return universe

    async def commercial_price_source(unit, item, member, at):
        kind = (CommercialAuthorityKind.CUSTOMER_PROVIDER_TERMS
                if member.supply_authority is SupplyAuthority.CUSTOMER_AUTHORIZED
                else CommercialAuthorityKind.JOUS_CUSTOMER_OFFER)
        evidence_type = (CommercialEvidenceType.CUSTOMER_ACCOUNT_TERMS
                         if kind is CommercialAuthorityKind.CUSTOMER_PROVIDER_TERMS
                         else CommercialEvidenceType.JOUS_APPROVED_OFFER)
        pricing = item.pricing
        version = CustomerCommercialPriceVersion(
            identity=PriceIdentity(
                authority_id=f"commercial-{item.route.route_id}", version=1,
                organization_id=member.organization_id, project_id=member.project_id,
                logical_model_id=member.logical_model_id,
                logical_model_version=item.route.logical_model_version,
                supplier_id=member.supplier_id, route_id=member.route_id,
                route_version=member.route_version, supply_authority=member.supply_authority.value,
                authority_kind=kind),
            service_tier=item.route.service_tier,
            billing_basis="token_linear_customer_price_v1", currency="USD",
            input_rate_per_million=(Decimal(cepc_amounts[item.route.route_id]) * Decimal(100000)
                                    if cepc_amounts and item.route.route_id in cepc_amounts
                                    else pricing.input_price_per_1m),
            cached_input_rate_per_million=None,
            output_rate_per_million=pricing.output_price_per_1m,
            request_fee_usd=None, request_fee_applicable=False, fee_basis_verified=True,
            source_id=f"source-{item.route.route_id}", source_version="v1",
            evidence_reference=f"evidence-{item.route.route_id}", evidence_digest="0"*64,
            evidence_type=evidence_type, approved=True, approved_by="server-review",
            approved_at=NOW-timedelta(days=2), effective_from=NOW-timedelta(days=1),
            created_at=NOW-timedelta(days=1), valid_until=NOW+timedelta(days=1))
        if item.route.route_id in missing_price_routes:
            return (), ()
        if item.route.route_id in ambiguous_price_routes:
            return (version, replace(version, identity=replace(
                version.identity, authority_id=f"other-{item.route.route_id}"), authority_digest=None)), ()
        return (version,), ()

    return ServerRouteSelector(
        candidate_source, mode=RouteSelectionMode.AUTO,
        authorized_universe_source=universe_source if universe is not None else None,
        supply_authority_source=authority_source,
        commercial_price_source=commercial_price_source,
    )


class ServerRouteSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def select(self, candidates, *, input_bound=10):
        async def source(unit, logical_model_id, organization_id, at):
            return candidates
        return await ServerRouteSelector(source).select(
            object(), HF_ROUTE.logical_model_id, uuid4(), decision_time=NOW,
            input_token_bound=input_bound, output_allowance=10,
        )

    async def test_lowest_eligible_cost_wins_and_client_has_no_selection_input(self):
        result = await self.select((
            candidate("route-expensive", cost="2"),
            candidate("route-ineligible-cheap", cost="0.01", admitted=False),
            candidate("route-cheap", cost="1"),
        ))
        self.assertEqual(result.decision.selected_route_id, "route-cheap")
        evals = {item.route_id: item for item in result.decision.candidate_evaluations}
        self.assertFalse(evals["route-ineligible-cheap"].eligible)
        self.assertIsNone(evals["route-ineligible-cheap"].economic_rank)
        self.assertEqual(result.decision.selected_pricing_version_id, "price-route-cheap")

    async def test_equal_cost_tie_uses_route_id(self):
        result = await self.select((candidate("z-route"), candidate("a-route")))
        self.assertEqual(result.decision.selected_route_id, "a-route")
        self.assertIn("TIE_BREAK_ROUTE_ID", result.decision.selection_rationale)

    async def test_no_eligible_or_unfunded_candidate_yields_no_selection(self):
        self.assertIsNone(await self.select((candidate("blocked", admitted=False),)))
        self.assertIsNone(await self.select((candidate("unfunded", funding=False),)))

    async def test_current_huggingface_qwen_admission_remains_closed(self):
        current = replace(candidate(HF_ROUTE.route_id), route=_route_version(HF_ROUTE),
                          dispatch_route=HF_ROUTE)
        self.assertFalse(HF_ROUTE.real_execution_eligible)
        self.assertEqual(current.route.token_authority_status, "unresolved")
        self.assertIsNone(await self.select((current,)))

    async def test_unknown_logical_model_fails_closed(self):
        async def no_candidates(*args):
            return ()
        selector = ServerRouteSelector(no_candidates)
        with self.assertRaises(ValueError):
            await selector.select(object(), "client.model", uuid4(), decision_time=NOW,
                                  input_token_bound=1)

    async def test_selected_binding_is_ready_for_existing_immutable_row(self):
        selected = await self.select((candidate("route-a"),))
        task = SimpleNamespace(id=uuid4(), organization_id=uuid4(), project_id=uuid4(),
            actor_user_id=uuid4(), dispatch_claim_id=uuid4())
        values = decision_insert_values(task, selected)
        self.assertEqual(values["task_id"], task.id)
        self.assertEqual(values["selected_route_id"], "route-a")
        self.assertEqual(values["pricing_version_id"], "price-route-a")
        self.assertEqual(values["funding_authority_id"], selected.candidate.funding_binding["funding_authority_id"])
        self.assertEqual(values["funding_authority_version"], 1)
        self.assertEqual(len(values["funding_authority_digest"]), 32)
        self.assertEqual(values["decision_snapshot"], selected.decision.canonical_json())
        self.assertEqual(values["snapshot_sha256"], bytes.fromhex(selected.decision.sha256))
        self.assertNotIn("cost_bearer", values)

    async def test_admission_evidence_digest_is_bound_into_route_snapshot(self):
        digest = b"a" * 32
        async def source(unit, logical_model_id, organization_id, at):
            return (candidate("route-a"),)
        selected = await ServerRouteSelector(source).select(
            object(), HF_ROUTE.logical_model_id, uuid4(), decision_time=NOW,
            input_token_bound=10, output_allowance=10, admission_evidence_sha256=digest)
        task = SimpleNamespace(id=uuid4(), organization_id=uuid4(), project_id=uuid4(),
            actor_user_id=uuid4(), dispatch_claim_id=uuid4(),
            request_parameters={"admission_authority": {"evidence_sha256": digest.hex()}})
        values = decision_insert_values(task, selected)
        self.assertIn(digest.hex(), values["decision_snapshot"])
        self.assertEqual(values["snapshot_sha256"], bytes.fromhex(selected.decision.sha256))
        task.request_parameters["admission_authority"]["evidence_sha256"] = "b" * 64
        with self.assertRaises(ValueError):
            decision_insert_values(task, selected)

    async def test_runtime_funding_candidate_query_uses_only_granted_non_bearer_columns(self):
        from unittest.mock import AsyncMock
        from jous_api.task_service import SQLUnit
        pricing_result = SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: []))
        funding_result = SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: []))
        session = SimpleNamespace(execute=AsyncMock(side_effect=[pricing_result, funding_result]))
        unit = SQLUnit(session, SimpleNamespace(id=uuid4()), uuid4())
        await unit.route_economic_inputs("route-a", 1, uuid4(), NOW)
        pricing_sql, funding_sql = (str(call.args[0]) for call in session.execute.call_args_list)
        self.assertIn("route_pricing_versions", pricing_sql)
        self.assertIn("supplier_funding_authorities", funding_sql)
        self.assertNotIn("cost_bearer", funding_sql)
        self.assertNotIn("account_owner", funding_sql)
        self.assertNotIn("effective_at", funding_sql)

    async def test_route_decision_insert_is_scoped_and_contains_only_authority_bindings(self):
        from unittest.mock import AsyncMock
        from jous_api.task_service import SQLUnit
        selected = await self.select((candidate("route-a"),))
        task = SimpleNamespace(id=uuid4(), organization_id=uuid4(), project_id=uuid4(),
            actor_user_id=uuid4(), dispatch_claim_id=uuid4())
        session = SimpleNamespace(execute=AsyncMock())
        unit = SQLUnit(session, SimpleNamespace(id=task.project_id), task.actor_user_id)
        await unit.persist_route_decision(task, selected)
        statement, params = session.execute.call_args.args
        sql = str(statement)
        self.assertIn("INSERT INTO public.route_decisions", sql)
        self.assertEqual(params["task_id"], task.id)
        self.assertEqual(params["organization_id"], task.organization_id)
        self.assertEqual(params["project_id"], task.project_id)
        self.assertEqual(params["actor_user_id"], task.actor_user_id)
        self.assertEqual(params["dispatch_claim_id"], task.dispatch_claim_id)
        self.assertEqual(params["selected_route_id"], "route-a")
        self.assertNotIn("cost_bearer", sql)

    async def _auto_select(self, candidates, universe_candidates=None, *,
                           authority_source=None, universe=None, selector=None,
                           **kwargs):
        if universe_candidates is not None and universe is None:
            universe, current_source = authorized_universe(universe_candidates)
            authority_source = current_source if authority_source is None else authority_source
        if selector is None:
            selector = auto_selector(candidates, universe, authority_source)
        return await selector.select(
            AutoUnit(), HF_ROUTE.logical_model_id, "org-1", decision_time=NOW,
            input_token_bound=10, output_allowance=10, **kwargs)

    async def test_auto_exact_member_is_the_only_input_to_economic_ranking(self):
        permitted = candidate("route-authorized")
        unauthorized = candidate("route-cheaper", cost="0.0001",
                                 supply_authority=SupplyAuthority.CUSTOMER_AUTHORIZED)
        universe, source = authorized_universe((permitted,))
        selector = auto_selector((permitted, unauthorized), universe, source)
        from jous_api import server_route_selection
        with patch.object(server_route_selection, "decide_routes",
                          wraps=server_route_selection.decide_routes) as ranking:
            result = await self._auto_select((permitted, unauthorized), selector=selector)
        self.assertIsNotNone(result)
        self.assertEqual([route.route_id for route in ranking.call_args.args[1]],
                         ["route-authorized"])
        self.assertEqual(result.decision.selected_route_id, "route-authorized")

    async def test_auto_ranks_only_cepc_while_persisting_distinct_supplier_estimate(self):
        direct = candidate("route-direct", cost="0.001",
                           supply_authority=SupplyAuthority.CUSTOMER_AUTHORIZED)
        jous = candidate("route-jous", cost="0.9", supply_authority=SupplyAuthority.JOUS_QUALIFIED)
        universe, source = authorized_universe((direct, jous))
        selector = auto_selector((direct, jous), universe, source,
                                 cepc_amounts={"route-direct": "0.012", "route-jous": "0.010"})
        result = await self._auto_select((direct, jous), selector=selector)
        self.assertIsNotNone(result)
        self.assertEqual(result.decision.selected_route_id, "route-jous")
        self.assertEqual(result.decision.objective.value,
                         "CUSTOMER_EFFECTIVE_PRE_DISPATCH_COST_V1")
        self.assertEqual(result.decision.customer_effective_cost_usd, Decimal("0.010"))
        self.assertNotEqual(result.decision.estimated_cost, result.decision.customer_effective_cost_usd)
        evals = {item.route_id: item for item in result.decision.candidate_evaluations}
        self.assertEqual(evals["route-direct"].ranking_cost, Decimal("0.012"))
        self.assertEqual(evals["route-jous"].ranking_cost, Decimal("0.010"))
        task = SimpleNamespace(id="task", organization_id="org-1", project_id="project-1",
            actor_user_id="actor", dispatch_claim_id="claim", request_parameters={"selection_mode": "AUTO"})
        values = decision_insert_values(task, result)
        self.assertEqual(values["estimated_cost_usd"], result.candidate.pricing and result.decision.estimated_cost)
        self.assertEqual(values["customer_effective_cost_usd"], Decimal("0.010"))
        self.assertEqual(values["customer_price_authority_id"], "commercial-route-jous")
        self.assertEqual(values["customer_price_authority_version"], 1)
        self.assertEqual(values["customer_price_authority_digest"],
                         bytes.fromhex(result.cepc_candidate.price_authority.authority_digest))
        self.assertEqual(values["pricing_version_id"], "price-route-jous")
        import json
        snapshot = json.loads(values["decision_snapshot"])
        self.assertEqual(snapshot["economic_objective"]["objective_id"],
                         "CUSTOMER_EFFECTIVE_PRE_DISPATCH_COST_V1")
        self.assertEqual(snapshot["selected"]["customer_effective_cost_usd"], "0.01")

    async def test_auto_missing_cepc_excludes_only_that_economic_candidate(self):
        missing = candidate("route-no-offer", cost="0.00001")
        priced = candidate("route-priced", cost="2")
        universe, source = authorized_universe((missing, priced))
        selector = auto_selector((missing, priced), universe, source,
                                 missing_price_routes={"route-no-offer"})
        result = await self._auto_select((missing, priced), selector=selector)
        self.assertEqual(result.decision.selected_route_id, "route-priced")
        evaluations = {item.route_id: item for item in result.decision.candidate_evaluations}
        self.assertTrue(evaluations["route-no-offer"].operational_eligible)
        self.assertFalse(evaluations["route-no-offer"].eligible)
        self.assertIn("CUSTOMER_CEPC_UNAVAILABLE", evaluations["route-no-offer"].economic_reason_codes)
        import json
        snapshot = json.loads(result.decision.canonical_json())
        self.assertEqual(snapshot["candidate_evaluations"][0]["auto_cepc"]["reason_code"],
                         "CUSTOMER_CEPC_UNAVAILABLE")
        only_missing_universe, only_missing_source = authorized_universe((missing,))
        only_missing_selector = auto_selector((missing,), only_missing_universe,
            only_missing_source, missing_price_routes={"route-no-offer"})
        self.assertIsNone(await self._auto_select((missing,), selector=only_missing_selector))

    async def test_auto_equal_scope_cepc_ambiguity_fails_closed_without_reranking(self):
        item = candidate("route-ambiguous")
        universe, source = authorized_universe((item,))
        selector = auto_selector((item,), universe, source,
                                 ambiguous_price_routes={"route-ambiguous"})
        self.assertIsNone(await self._auto_select((item,), selector=selector))

    async def test_auto_equal_cepc_uses_supplier_route_identity_not_supply_class(self):
        first = candidate("z-route", supplier_id="alpha_supplier",
                          supply_authority=SupplyAuthority.CUSTOMER_AUTHORIZED)
        second = candidate("a-route", supplier_id="zeta_supplier",
                           supply_authority=SupplyAuthority.JOUS_QUALIFIED)
        universe, source = authorized_universe((first, second))
        selector = auto_selector((second, first), universe, source,
                                 cepc_amounts={"z-route": "0.01", "a-route": "0.01"})
        result = await self._auto_select((second, first), selector=selector)
        self.assertEqual(result.decision.selected_route_id, "z-route")
        self.assertIn("TIE_BREAK_STABLE_ROUTE_IDENTITY", result.decision.selection_rationale)

    async def test_auto_64_candidate_persisted_snapshot_stays_within_bound(self):
        candidates = tuple(candidate(f"route-{index:02d}", cost="1") for index in range(64))
        universe, source = authorized_universe(candidates)
        selector = auto_selector(candidates, universe, source)
        result = await self._auto_select(candidates, selector=selector)
        task = SimpleNamespace(id="task", organization_id="org-1", project_id="project-1",
            actor_user_id="actor", dispatch_claim_id="claim", request_parameters={"selection_mode": "AUTO"})
        values = decision_insert_values(task, result)
        self.assertLessEqual(len(values["decision_snapshot"].encode("utf-8")), 65_536)

    async def test_auto_selection_retains_exact_member_universe_and_persisted_envelope(self):
        import json
        from jous_api.customer_supply_policy import SupplyAuthority
        item = candidate("route-authorized", supply_authority=SupplyAuthority.JOUS_QUALIFIED)
        universe, source = authorized_universe((item,))
        result = await self._auto_select((item,), selector=auto_selector((item,), universe, source))
        self.assertIsNotNone(result)
        self.assertEqual(result.mode, RouteSelectionMode.AUTO)
        self.assertEqual(result.authorized_universe_sha256, universe.binding_sha256)
        self.assertEqual(result.authorized_member, universe.members[0])
        task = SimpleNamespace(
            id="task-1", organization_id="org-1", project_id="project-1",
            actor_user_id="actor-1", dispatch_claim_id="claim-1",
            request_parameters={"selection_mode": "AUTO"},
        )
        values = decision_insert_values(task, result)
        snapshot = json.loads(values["decision_snapshot"])
        envelope = snapshot["auto_continuity"]
        self.assertEqual(envelope["selection_mode"], "AUTO")
        self.assertEqual(envelope["logical_model_version"], result.decision.logical_model_version)
        self.assertEqual(envelope["authorized_universe_sha256"], universe.binding_sha256)
        self.assertEqual(envelope["member"], universe.members[0].evidence())
        self.assertEqual(values["snapshot_sha256"], bytes.fromhex(
            __import__("hashlib").sha256(values["decision_snapshot"].encode()).hexdigest()))

    async def test_auto_candidate_absent_or_added_after_universe_never_reaches_ranking(self):
        permitted = candidate("route-authorized")
        added = candidate("route-added", cost="0.00001",
                          supply_authority=SupplyAuthority.CUSTOMER_AUTHORIZED)
        universe, source = authorized_universe((permitted,))
        selector = auto_selector((permitted, added), universe, source)
        from jous_api import server_route_selection
        with patch.object(server_route_selection, "decide_routes",
                          wraps=server_route_selection.decide_routes) as ranking:
            await self._auto_select((permitted, added), selector=selector)
        self.assertEqual([route.route_id for route in ranking.call_args.args[1]],
                         ["route-authorized"])

        # A candidate created after the original universe cannot be appended
        # by a later source response.
        selector = auto_selector((added,), universe, source)
        with patch.object(server_route_selection, "decide_routes") as ranking:
            self.assertIsNone(await self._auto_select((added,), selector=selector))
        ranking.assert_not_called()

    async def test_auto_identity_scope_and_authority_mismatches_fail_before_ranking(self):
        base = candidate("route-base")
        universe, source = authorized_universe((base,))
        variants = (
            replace(base, route=replace(base.route, supplier_id="other-supplier"),
                    dispatch_route=SimpleNamespace(route_id="route-base", supplier_id="other-supplier",
                                                   logical_model_id=base.route.logical_model_id)),
            replace(base, route=replace(base.route, logical_model_id="other.model"),
                    dispatch_route=SimpleNamespace(route_id="route-base", supplier_id=base.route.supplier_id,
                                                   logical_model_id="other.model")),
            replace(base, capability_id="other-capability"),
            replace(base, route=replace(base.route, route_id="other-route"),
                    dispatch_route=SimpleNamespace(route_id="other-route", supplier_id=base.route.supplier_id,
                                                   logical_model_id=base.route.logical_model_id)),
            replace(base, route=replace(base.route, version=2)),
            replace(base, supply_authority=SupplyAuthority.CUSTOMER_AUTHORIZED),
            replace(base, supply_authority=None),
        )
        from jous_api import server_route_selection
        for item in variants:
            with self.subTest(candidate=item):
                selector = auto_selector((item,), universe, source)
                with patch.object(server_route_selection, "decide_routes") as ranking:
                    self.assertIsNone(await self._auto_select((item,), selector=selector))
                ranking.assert_not_called()

    async def test_auto_both_supply_authority_substitution_directions_are_rejected(self):
        for authorized, substituted in (
            (SupplyAuthority.CUSTOMER_AUTHORIZED, SupplyAuthority.JOUS_QUALIFIED),
            (SupplyAuthority.JOUS_QUALIFIED, SupplyAuthority.CUSTOMER_AUTHORIZED),
        ):
            member_candidate = candidate("route-authority", supply_authority=authorized)
            universe, source = authorized_universe((member_candidate,))
            replaced = replace(member_candidate, supply_authority=substituted)
            selector = auto_selector((replaced,), universe, source)
            from jous_api import server_route_selection
            with self.subTest(authorized=authorized, substituted=substituted):
                with patch.object(server_route_selection, "decide_routes") as ranking:
                    self.assertIsNone(await self._auto_select((replaced,), selector=selector))
                ranking.assert_not_called()

    async def test_auto_universe_authority_and_currentness_are_required(self):
        item = candidate("route-authorized")
        from jous_api import server_route_selection
        with patch.object(server_route_selection, "decide_routes") as ranking:
            self.assertIsNone(await self._auto_select(
                (item,), selector=auto_selector((item,), universe=None, authority_source=None)))
        ranking.assert_not_called()

        universe, source = authorized_universe((item,))
        selector = auto_selector((item,), universe, authority_source=None)
        with patch.object(server_route_selection, "decide_routes") as ranking:
            self.assertIsNone(await self._auto_select((item,), selector=selector))
        ranking.assert_not_called()

        stale = SimpleNamespace(resolve_current=lambda candidate: None)
        selector = auto_selector((item,), universe, stale)
        with patch.object(server_route_selection, "decide_routes") as ranking:
            self.assertIsNone(await self._auto_select((item,), selector=selector))
        ranking.assert_not_called()

    async def test_auto_downstream_narrowing_and_expansion_behavior(self):
        first = candidate("route-a")
        second = candidate("route-b")
        universe, source = authorized_universe((first, second))
        # The server candidate source is allowed to narrow the universe.
        selector = auto_selector((second,), universe, source)
        from jous_api import server_route_selection
        with patch.object(server_route_selection, "decide_routes",
                          wraps=server_route_selection.decide_routes) as ranking:
            result = await self._auto_select((second,), selector=selector)
        self.assertIsNotNone(result)
        self.assertEqual([route.route_id for route in ranking.call_args.args[1]], ["route-b"])

        outsider = candidate("route-outsider", supply_authority=SupplyAuthority.CUSTOMER_AUTHORIZED)
        selector = auto_selector((first, outsider), universe, source)
        with patch.object(server_route_selection, "decide_routes",
                          wraps=server_route_selection.decide_routes) as ranking:
            await self._auto_select((first, outsider), selector=selector)
        self.assertEqual([route.route_id for route in ranking.call_args.args[1]], ["route-a"])

    async def test_auto_unauthorized_health_or_credentials_do_not_add_candidates(self):
        permitted = candidate("route-permitted")
        attractive = candidate("route-attractive", cost="0.00001", admitted=True,
                               supply_authority=SupplyAuthority.CUSTOMER_AUTHORIZED,
                               provider_binding={"credential_available": True})
        universe, source = authorized_universe((permitted,))
        selector = auto_selector((permitted, attractive), universe, source)
        from jous_api import server_route_selection
        with patch.object(server_route_selection, "decide_routes",
                          wraps=server_route_selection.decide_routes) as ranking:
            result = await self._auto_select((permitted, attractive), selector=selector)
        self.assertIsNotNone(result)
        self.assertEqual([route.route_id for route in ranking.call_args.args[1]],
                         ["route-permitted"])

    async def test_auto_customer_direct_exact_customer_authorized_member_remains_compatible(self):
        from jous_api.openai_route_qualification import OPENAI_ROUTE_QUALIFICATION
        route = OPENAI_ROUTE_QUALIFICATION.route_version_contract()
        binding = {
            "organization_id": "org-1", "connection_id": "connection-1",
            "credential_version": 3, "transmission_authorization_id": "grant-1",
            "transmission_authorization_version": 4,
        }
        direct = candidate(
            OPENAI_CUSTOMER_DIRECT_ROUTE.route_id,
            supplier_id=OPENAI_CUSTOMER_DIRECT_ROUTE.supplier_id,
            logical_model_id=OPENAI_CUSTOMER_DIRECT_ROUTE.logical_model_id,
            capability_id="text_generation", supply_authority=SupplyAuthority.CUSTOMER_AUTHORIZED,
            dispatch_route=OPENAI_CUSTOMER_DIRECT_ROUTE, route=route, provider_binding=binding,
        )
        universe, source = authorized_universe((direct,))
        selector = auto_selector((direct,), universe, source)
        result = await self._auto_select((direct,), selector=selector,
                                         openai_admission_binding=binding)
        self.assertIsNotNone(result)
        self.assertEqual(result.candidate.dispatch_route, OPENAI_CUSTOMER_DIRECT_ROUTE)
        self.assertEqual(result.candidate.supply_authority, SupplyAuthority.CUSTOMER_AUTHORIZED)

    async def test_non_auto_behavior_and_candidate_contract_remain_compatible(self):
        legacy = replace(candidate("legacy-route"), supply_authority=None, capability_id=None)
        result = await self.select((legacy,))
        self.assertIsNotNone(result)
        self.assertEqual(result.decision.selected_route_id, "legacy-route")

    async def test_auto_mode_cannot_be_selected_through_select_or_task_arguments(self):
        import inspect
        item = candidate("route-a")
        parameters = inspect.signature(ServerRouteSelector.select).parameters
        self.assertNotIn("mode", parameters)
        self.assertNotIn("authorized_universe", parameters)
        self.assertNotIn("supply_authority_source", parameters)
        for client_authority_field in (
                "supply_authority", "capability_id", "candidate_source",
                "authorized_universe_source", "current_authority_source"):
            self.assertNotIn(client_authority_field, parameters)
        selector = auto_selector((item,), universe=None, authority_source=None)
        with self.assertRaises(TypeError):
            await selector.select(AutoUnit(), HF_ROUTE.logical_model_id, "org-1",
                                  decision_time=NOW, input_token_bound=10, mode="NON_AUTO")
        self.assertEqual(candidate("x").capability_id, "text_generation")
        self.assertEqual(candidate("x").capability_id, candidate("x").route.capabilities[0])

    async def test_auto_requires_explicit_supply_authority_and_canonical_capability_metadata(self):
        authorized = candidate("route-a")
        universe, source = authorized_universe((authorized,))
        variants = (
            replace(authorized, supply_authority=None),
            replace(authorized, supply_authority="CUSTOMER_AUTHORIZED"),
            replace(authorized, capability_id=None),
            replace(authorized, capability_id="unsupported-capability"),
        )
        from jous_api import server_route_selection
        for item in variants:
            with self.subTest(authority=item.supply_authority, capability=item.capability_id):
                selector = auto_selector((item,), universe, source)
                with patch.object(server_route_selection, "decide_routes") as ranking:
                    self.assertIsNone(await self._auto_select((item,), selector=selector))
                ranking.assert_not_called()

    async def test_auto_provider_route_funding_and_credential_metadata_cannot_create_authority(self):
        permitted = candidate("route-authorized")
        universe, source = authorized_universe((permitted,))
        # These candidates present plausible labels and customer-associated
        # metadata, but none is a member of the trusted universe.
        provider_only = candidate(
            "openai-customer-direct-route", supplier_id="openai",
            supply_authority=None, provider_binding={"owner": "customer"},
        )
        route_name_only = candidate(
            "customer-authorized-route", supplier_id="hugging_face",
            supply_authority=None,
        )
        funding_or_credential_only = replace(candidate(
            "route-funded-for-customer", supplier_id="hugging_face",
            supply_authority=None,
            provider_binding={"credential_owner": "customer", "credential_available": True},
        ), funding_binding={"cost_bearer": "customer", "funding_source": "customer-credit"})
        candidates = (provider_only, route_name_only, funding_or_credential_only)
        selector = auto_selector(candidates, universe, source)
        from jous_api import server_route_selection
        with patch.object(server_route_selection, "decide_routes") as ranking:
            self.assertIsNone(await self._auto_select(candidates, selector=selector))
        ranking.assert_not_called()

    async def test_auto_route_contract_and_dispatch_identity_must_agree(self):
        permitted = candidate("route-authorized")
        universe, source = authorized_universe((permitted,))
        inconsistent = replace(
            permitted,
            route=replace(permitted.route, supplier_id="other-supplier"),
        )
        selector = auto_selector((inconsistent,), universe, source)
        from jous_api import server_route_selection
        with patch.object(server_route_selection, "decide_routes") as ranking:
            self.assertIsNone(await self._auto_select((inconsistent,), selector=selector))
        ranking.assert_not_called()

    async def test_decide_routes_generic_contract_remains_unchanged(self):
        import inspect
        from jous_api.route_economics import decide_routes
        self.assertNotIn("authorized_universe", inspect.signature(decide_routes).parameters)
        self.assertNotIn("supply_authority", inspect.signature(decide_routes).parameters)


if __name__ == "__main__":
    unittest.main()
