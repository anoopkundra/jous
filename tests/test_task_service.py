import unittest
from unittest.mock import AsyncMock,patch
from types import SimpleNamespace
from uuid import uuid4
from jous_api.task_permissions import authorize_project
from jous_api.identity import AccessDenied,RequestIdentity
from jous_api.permissions import permits
from jous_api.task_context import validate_claim
from test_execution_service import Store,data,fake_economic_components
from jous_api.execution_service import ExecutionService
from jous_supply.contracts import Outcome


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
