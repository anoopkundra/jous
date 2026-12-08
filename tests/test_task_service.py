import unittest
from unittest.mock import AsyncMock,patch
from types import SimpleNamespace
from uuid import uuid4
from datetime import datetime, timezone
from decimal import Decimal
from jous_api.task_permissions import authorize_project
from jous_api.identity import AccessDenied,RequestIdentity
from jous_api.permissions import permits
from jous_api.task_context import validate_claim
from test_execution_service import Store,data,fake_economic_components
from jous_api.execution_service import ExecutionService
from jous_supply.contracts import Outcome
from jous_api.task_service import validate_route_decision_snapshot_binding


class RouteDecisionCEPCReloadBindingTests(unittest.TestCase):
    def setUp(self):
        self.decided = datetime(2026, 12, 1, tzinfo=timezone.utc)
        self.row = {
            "decided_at": self.decided, "input_token_bound": 100,
            "output_allowance": 200, "customer_price_authority_id": "price-1",
            "customer_price_authority_version": 2, "customer_price_authority_digest": b"p" * 32,
            "customer_effective_cost_usd": Decimal("0.012000000000"),
        }
        self.snapshot = {
            "decision_time": "2026-12-01T00:00:00Z", "input_token_bound": 100,
            "output_allowance": 200,
            "economic_objective": {
                "objective_id": "CUSTOMER_EFFECTIVE_PRE_DISPATCH_COST_V1",
                "objective_version": 1, "currency": "USD",
                "ranking_tuple": ["customer_effective_cost_usd", "supplier_id", "route_id", "route_version"],
            },
            "selected": {
                "customer_price_authority_id": "price-1", "customer_price_authority_version": 2,
                "customer_price_authority_digest": (b"p" * 32).hex(),
                "customer_effective_cost_usd": "0.012",
            },
        }

    def test_auto_relational_binding_must_match_hash_verified_snapshot(self):
        validate_route_decision_snapshot_binding(self.row, self.snapshot, ({}, object()))

    def test_auto_relational_identity_objective_amount_and_bounds_mismatch_fail(self):
        from copy import deepcopy
        mutations = (
            ("customer_price_authority_id", "other"),
            ("customer_price_authority_version", 3),
            ("customer_price_authority_digest", b"x" * 32),
            ("customer_effective_cost_usd", Decimal("0.013")),
            ("input_token_bound", 101), ("output_allowance", 201),
        )
        for column, value in mutations:
            row = dict(self.row); row[column] = value
            with self.subTest(column=column), self.assertRaises(ValueError):
                validate_route_decision_snapshot_binding(row, self.snapshot, ({}, object()))
        snapshot = deepcopy(self.snapshot)
        snapshot["economic_objective"]["objective_version"] = True
        with self.assertRaises(ValueError):
            validate_route_decision_snapshot_binding(self.row, snapshot, ({}, object()))
        snapshot = deepcopy(self.snapshot)
        snapshot["decision_time"] = "2026-12-02T00:00:00Z"
        with self.assertRaises(ValueError):
            validate_route_decision_snapshot_binding(self.row, snapshot, ({}, object()))

    def test_legacy_non_auto_requires_no_cepc_binding_and_rejects_partial_binding(self):
        from copy import deepcopy
        row = dict(self.row)
        for name in ("customer_price_authority_id", "customer_price_authority_version",
                     "customer_price_authority_digest", "customer_effective_cost_usd"):
            row[name] = None
        snapshot = {"decision_time": "2026-12-01T00:00:00Z", "input_token_bound": 100,
                    "output_allowance": 200, "selected": {"route_id": "legacy"}}
        validate_route_decision_snapshot_binding(row, snapshot, None)
        altered = deepcopy(snapshot); altered["economic_objective"] = {"objective_id": "CEPC"}
        with self.assertRaises(ValueError):
            validate_route_decision_snapshot_binding(row, altered, None)


class PermissionTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_only_additive_permission(self):
        access=SimpleNamespace(session=SimpleNamespace(scalar=AsyncMock()))
        project=SimpleNamespace(id=uuid4(),organization_id=uuid4())
        identity=RequestIdentity(uuid4())
        with patch('jous_api.task_permissions.ProjectService') as cls:
            cls.return_value.read=AsyncMock(return_value=project)
            for role in ('member','admin',None,'owner'):
                access.session.scalar.return_value=role
                if role=='owner':self.assertIs(await authorize_project(access,identity,project.id,execute=True),project)
                else:
                    with self.assertRaises(AccessDenied):await authorize_project(access,identity,project.id,execute=True)
            await authorize_project(access,identity,project.id)
        self.assertFalse(permits('owner','task.execute'));self.assertTrue(permits('member','project.read'))

    async def test_nested_claim_evidence_tampering(self):
        store=Store();resolver,authorizer=fake_economic_components()
        service=ExecutionService(store,SimpleNamespace(execute=AsyncMock(return_value=Outcome('succeeded',response_text='fixture',usage={'input_tokens':1},usage_status='partial',credential_authority_ref='ACCOUNT_A'))),
            credential_resolver=resolver,economic_authorizer=authorizer,admission=lambda route:None)
        await service.submit('mapped',store.project.id,data())
        from copy import deepcopy
        original=vars(next(iter(store.rows.values())))
        for key in ('request_parameters','token_bound_evidence','context_package'):
            values=deepcopy(original);values[key]['extra']='not approved'
            with self.assertRaises(ValueError):validate_claim(values)
        values=deepcopy(original);values['tokenizer_manifest_sha256']=b'x'*32
        with self.assertRaises(ValueError):validate_claim(values)
        # Even a self-consistent generic digest cannot relax the legacy Qwen
        # manifest/revision/template evidence checks.
        values=deepcopy(original)
        values['token_bound_evidence']['asset_revision']='forged-revision'
        from jous_api.admission_authority import _generic_evidence
        from jous_api.task_context import validate_package
        from jous_supply.registry import HF_ROUTE
        _,system,user=validate_package(values['context_package'])
        values['request_parameters']['admission_authority']=_generic_evidence(
            system,user,values['context_sha256'],HF_ROUTE,
            values['input_token_upper_bound'],values['token_bound_evidence'],
            values['tokenizer_manifest_sha256'])
        with self.assertRaises(ValueError):validate_claim(values)
        for path, replacement in (
            (('authority_type',), 'PROVIDER_COUNT'),
            (('authority_version',), 2),
            (('evidence_sha256',), '0'*64),
            (('context_sha256',), '0'*64),
            (('request_context_sha256',), '0'*64),
            (('context_bound','unit'), 'bytes'),
            (('economic_quantity','unit'), 'bytes'),
            (('compatibility','logical_model_id'), 'other.model'),
            (('compatibility','request_format_id'), 'other-format'),
        ):
            values=deepcopy(original);evidence=values['request_parameters']['admission_authority']
            target=evidence
            for part in path[:-1]:target=target[part]
            target[path[-1]]=replacement
            with self.subTest(path=path),self.assertRaises(ValueError):validate_claim(values)
        values=deepcopy(original);values['actor_user_id']='spoof'
        with self.assertRaises(ValueError):validate_claim(values)

    async def test_post_execution_does_not_rewrite_admission_or_decision_evidence(self):
        store=Store();resolver,authorizer=fake_economic_components()
        service=ExecutionService(store,SimpleNamespace(execute=AsyncMock(return_value=Outcome(
            'succeeded',response_text='fixture',usage={'input_tokens':4},usage_status='available',
            credential_authority_ref='ACCOUNT_A'))),credential_resolver=resolver,
            economic_authorizer=authorizer,admission=lambda route:None)
        await service.submit('mapped',store.project.id,data())
        task=next(iter(store.rows.values()))
        self.assertEqual(task.request_parameters['admission_authority']['context_bound']['value'],
                         task.input_token_upper_bound)
        self.assertEqual(task.request_parameters['admission_authority']['evidence_sha256'],
                         store.decision['admission_evidence_sha256'])
        self.assertIsNotNone(store.outcomes.get(task.id))
