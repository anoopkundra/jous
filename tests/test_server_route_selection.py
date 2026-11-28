from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4
import unittest

from jous_api.route_economics import PricingVersion, RouteVersion
from jous_api.server_route_selection import (
    RouteCandidate, ServerRouteSelector, _route_version, decision_insert_values,
)
from jous_supply.registry import HF_ROUTE


NOW = datetime(2026, 11, 24, 12, tzinfo=timezone.utc)


def candidate(route_id, *, cost="1", admitted=True, funding=True):
    route = RouteVersion(
        route_id=route_id, version=1, logical_model_id=HF_ROUTE.logical_model_id,
        logical_model_version=1, supplier_id="hugging_face",
        supplier_native_model_id=HF_ROUTE.supplier_native_model_id, underlying_provider="DeepInfra",
        route_kind="gateway", gateway_id="hf-test-gateway", provider_selection="pinned",
        service_tier="standard", capabilities=("text_generation",), context_capacity=32768,
        operational_enabled=True, admission_authorized=admitted,
        token_authority_status="verified", route_authority_id="fixture-route-authority",
    )
    pricing = PricingVersion(
        pricing_version_id=f"price-{route_id}", route_id=route_id, route_version=1,
        service_tier="standard", currency="USD", input_price_per_1m=Decimal(cost),
        output_price_per_1m=Decimal("0"), provider_request_fee=None,
        gateway_request_fee=None, fee_basis_verified=True, source_type="manual_review",
        source_evidence_id=f"fixture-{route_id}", reviewed_at=NOW,
        effective_from=NOW-timedelta(days=1), valid_until=NOW+timedelta(days=1),
        status="approved", provider_fee_applicable=False, gateway_fee_applicable=False,
    )
    binding = ({"funding_authority_id": uuid4(), "authority_version": 1,
                "authority_digest": b"x"*32} if funding else None)
    dispatch = SimpleNamespace(route_id=route_id)
    return RouteCandidate(dispatch, route, pricing, binding)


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


if __name__ == "__main__":
    unittest.main()
