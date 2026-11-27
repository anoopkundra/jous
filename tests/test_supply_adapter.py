import json
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch
import httpx
from jous_supply.hugging_face import HuggingFaceAdapter,DESTINATION
from jous_supply.contracts import ExecutionRequest,ResolvedSupplierCredential
from jous_supply.registry import HF_ROUTE


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    def request(self,**changes):
        values=dict(system='Server instruction',user='Untrusted task',
            deadline=datetime.now(timezone.utc)+timedelta(seconds=5),
            route_id=HF_ROUTE.route_id,supplier_id=HF_ROUTE.supplier_id,
            supplier_native_model_id=HF_ROUTE.supplier_native_model_id,
            underlying_provider=HF_ROUTE.underlying_provider)
        values.update(changes)
        return ExecutionRequest(**values)
    def credential(self,**changes):
        values=dict(credential_authority_ref='fixture:hf-account',supplier_id=HF_ROUTE.supplier_id,
            underlying_provider=HF_ROUTE.underlying_provider,secret='hf_fake_test_token_123')
        values.update(changes)
        return ResolvedSupplierCredential(**values)
    def body(self,**extra):
        value=dict(choices=[{'message':{'content':'Answer','reasoning_content':'NEVER RETAIN'},'finish_reason':'stop'}],
            model='Qwen/Qwen3-32B',id='response-1')
        value.update(extra)
        return value
    async def run_body(self,body,status=200,headers=None):
        calls=[]
        def handler(request):calls.append(request);return httpx.Response(status,json=body,headers=headers)
        result=await HuggingFaceAdapter().exercise_offline(self.request(),httpx.MockTransport(handler),self.credential())
        return result,calls
    async def test_exact_request_and_safe_normalization(self):
        outcome,calls=await self.run_body(self.body(usage={'prompt_tokens':2,'completion_tokens':3,'total_tokens':5}))
        self.assertEqual(len(calls),1);self.assertEqual(str(calls[0].url),DESTINATION)
        wire=json.loads(calls[0].content);self.assertFalse(wire['stream']);self.assertEqual(wire['chat_template_kwargs'],{'enable_thinking':False})
        self.assertEqual(calls[0].headers['authorization'],'Bearer hf_fake_test_token_123')
        self.assertEqual(wire['model'],'Qwen/Qwen3-32B:deepinfra')
        self.assertNotIn('provider',wire);self.assertNotIn('fallback',wire)
        self.assertNotIn('hf_fake_test_token_123',calls[0].content.decode())
        self.assertEqual(outcome.usage['total_tokens'],5)
        self.assertNotIn('cached_input_tokens',outcome.usage)
        self.assertNotIn('reasoning_tokens',outcome.usage)
        self.assertEqual(outcome.provider_response_id,'response-1')
        self.assertEqual(outcome.reported_model_id,'Qwen/Qwen3-32B')
        self.assertIsNone(outcome.provider_request_id)
        self.assertNotIn('NEVER RETAIN',repr(outcome));self.assertNotIn('hf_fake_test_token_123',repr(outcome))
        self.assertFalse(hasattr(outcome,'raw'))

    async def test_missing_or_mismatched_credential_fails_before_transport(self):
        calls=[]
        def handler(request):calls.append(request);return httpx.Response(200,json=self.body())
        transport=httpx.MockTransport(handler);adapter=HuggingFaceAdapter()
        missing=await adapter.exercise_offline(self.request(),transport)
        wrong_supplier=await adapter.exercise_offline(self.request(),transport,
            self.credential(supplier_id='other_supplier'))
        wrong_provider=await adapter.exercise_offline(self.request(),transport,
            self.credential(underlying_provider='OtherProvider'))
        wrong_route=await adapter.exercise_offline(self.request(route_id='other-route'),transport,self.credential())
        self.assertEqual([missing.error_code,wrong_supplier.error_code,wrong_provider.error_code,wrong_route.error_code],
            ['not_dispatched']*4)
        self.assertEqual(calls,[])

    async def test_provider_evidence_is_optional_but_conflicts_are_rejected(self):
        outcome,calls=await self.run_body(self.body())
        self.assertEqual(len(calls),1);self.assertIsNone(outcome.reported_provider_id)
        self.assertEqual(outcome.reported_model_id,'Qwen/Qwen3-32B')
        for body in (self.body(model='other/model'),self.body(provider='OtherProvider')):
            rejected,_=await self.run_body(body)
            self.assertEqual(rejected.error_code,'metadata_inconsistent')

    async def test_usage_normalizes_only_present_fields(self):
        available,_=await self.run_body(self.body(usage={'prompt_tokens':4,'completion_tokens':2,
            'total_tokens':6,'prompt_tokens_details':{'cached_tokens':1},
            'completion_tokens_details':{'reasoning_tokens':1}}))
        self.assertEqual(available.usage_status,'available')
        self.assertEqual(available.usage,{'input_tokens':4,'output_tokens':2,'total_tokens':6,
            'cached_input_tokens':1,'reasoning_tokens':1})
        partial,_=await self.run_body(self.body(usage={'prompt_tokens':4}))
        self.assertEqual(partial.usage_status,'partial');self.assertEqual(partial.usage,{'input_tokens':4})
        unavailable,_=await self.run_body(self.body())
        self.assertEqual(unavailable.usage_status,'unavailable');self.assertIsNone(unavailable.usage)
    async def test_partial_missing_usage_and_empty_success(self):
        for usage,expected in [(None,'unavailable'),({'prompt_tokens':0},'partial')]:
            body=self.body();body['choices'][0]['message']['content']=''
            if usage is not None:body['usage']=usage
            outcome,_=await self.run_body(body);self.assertEqual(outcome.usage_status,expected);self.assertEqual(outcome.response_text,'')
    async def test_refusal(self):
        body=self.body();body['choices'][0]['message']={'refusal':'Cannot help'}
        outcome,_=await self.run_body(body);self.assertEqual(outcome.status,'refused')
    async def test_errors_redirect_rate_limit_and_bounds(self):
        for body,status,code in [(self.body(),302,'supplier_rejected'),(self.body(),429,'rate_limited'),
             ({},200,'malformed_response'),({'choices':[None]},200,'malformed_response'),
             ({'choices':[{'message':'not an object'}]},200,'malformed_response'),
             (self.body(usage={'prompt_tokens':True}),200,'malformed_response')]:
            outcome,calls=await self.run_body(body,status);self.assertEqual(outcome.error_code,code);self.assertEqual(len(calls),1)
            self.assertNotIn('hf_fake_test_token_123',repr(outcome))
        body=self.body();body['choices'][0]['message']['content']='x'*65537
        self.assertEqual((await self.run_body(body))[0].error_code,'response_too_large')
        body=self.body();body['padding']='x'*1048576
        self.assertEqual((await self.run_body(body))[0].error_code,'response_too_large')
    async def test_metadata_and_inline_reasoning_rejected(self):
        for body in [self.body(model_override=True),self.body(usage={'prompt_tokens':2,'completion_tokens':3,'total_tokens':9})]:
            body['model']='different'
            self.assertEqual((await self.run_body(body))[0].error_code,'metadata_inconsistent')
        body=self.body();body['choices'][0]['message']['content']='<think>private</think>Answer'
        self.assertEqual((await self.run_body(body))[0].error_code,'metadata_inconsistent')
    async def test_timeout_no_retry(self):
        calls=[]
        def handler(request):calls.append(1);raise httpx.ReadTimeout('private upstream information')
        result=await HuggingFaceAdapter().exercise_offline(self.request(),httpx.MockTransport(handler),self.credential())
        self.assertEqual(len(calls),1);self.assertEqual(result.status,'unknown');self.assertNotIn('private',repr(result))
        self.assertNotIn('hf_fake_test_token_123',repr(result))
    async def test_stalled_transport_cancelled_by_total_deadline(self):
        import asyncio
        cancelled=asyncio.Event();calls=[]
        async def stalled(request):
            calls.append(request)
            try:await asyncio.Event().wait()
            finally:cancelled.set()
        request=ExecutionRequest('s','u',datetime.now(timezone.utc)+timedelta(milliseconds=40))
        async with asyncio.timeout(2):
            request=ExecutionRequest(**{**vars(request),'route_id':HF_ROUTE.route_id,
                'supplier_id':HF_ROUTE.supplier_id,'supplier_native_model_id':HF_ROUTE.supplier_native_model_id,
                'underlying_provider':HF_ROUTE.underlying_provider})
            outcome=await HuggingFaceAdapter().exercise_offline(request,httpx.MockTransport(stalled),self.credential())
        self.assertTrue(cancelled.is_set());self.assertEqual(len(calls),1)
        self.assertEqual(outcome.error_code,'provider_timeout')
    async def test_missing_credential_fails_closed_and_transport_restricted(self):
        with patch('socket.socket',side_effect=AssertionError('Network denied')):
            outcome=await HuggingFaceAdapter().execute(self.request())
            self.assertEqual(outcome.error_code,'not_dispatched')
        with self.assertRaises(ValueError):await HuggingFaceAdapter().exercise_offline(self.request(),object())

    async def test_usage_arithmetic_only_inconsistency(self):
        body=self.body(usage={'prompt_tokens':2,'completion_tokens':3,'total_tokens':9})
        outcome,_=await self.run_body(body)
        self.assertEqual(outcome.error_code,'metadata_inconsistent');self.assertIsNone(outcome.usage)
    async def test_reported_provider_independent_constraint(self):
        for provider,code in [('DeepInfra',None),('OtherProvider','metadata_inconsistent')]:
            outcome,_=await self.run_body(self.body(provider=provider))
            self.assertEqual(outcome.error_code,code)
