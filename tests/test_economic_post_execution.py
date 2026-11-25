"""Focused offline tests for processor orchestration and bounded recovery."""
from contextlib import asynccontextmanager
import inspect
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from jous_api.config import Settings
from jous_api.economic_post_execution import EconomicPostExecutionProcessor


class FakeSession:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.statements = []

    async def execute(self, statement, params):
        self.statements.append((str(statement), params))
        return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: self.rows))


class SessionFactory:
    def __init__(self, session):
        self.session = session

    def __call__(self):
        @asynccontextmanager
        async def context():
            yield self.session
        return context()


class EconomicProcessorTests(IsolatedAsyncioTestCase):
    async def test_processing_reuses_receipt_and_ledger_functions_on_replay(self):
        processor = EconomicPostExecutionProcessor(Settings())
        processor._sessions = SessionFactory(FakeSession())
        processor._processor_available = AsyncMock(return_value=True)
        usage_id = uuid4()
        receipt_id = uuid4()
        transaction_id = uuid4()
        receipt = {"economic_receipt_id": receipt_id, "assessment_status": "COMPUTED"}
        posting = SimpleNamespace(status="POSTED", ledger_transaction_id=transaction_id)
        with patch("jous_api.economic_post_execution.derive_and_persist_economic_receipt",
                   new=AsyncMock(return_value=receipt)) as derive, \
             patch("jous_api.economic_post_execution.post_economic_receipt",
                   new=AsyncMock(return_value=posting)) as post:
            first = await processor.process_usage_event_economics(usage_id)
            replay = await processor.process_usage_event_economics(usage_id)
        self.assertEqual(first, replay)
        self.assertEqual(first.receipt_id, receipt_id)
        self.assertEqual(first.ledger_transaction_id, transaction_id)
        self.assertEqual(derive.await_args_list[0].args[1], usage_id)
        self.assertEqual(derive.await_args_list[1].args[1], usage_id)
        self.assertEqual(post.await_count, 2)
        self.assertNotIn("cost_bearer", repr(first))

    async def test_non_posted_receipt_returns_only_minimal_not_eligible_result(self):
        processor = EconomicPostExecutionProcessor(Settings())
        processor._sessions = SessionFactory(FakeSession())
        processor._processor_available = AsyncMock(return_value=True)
        receipt_id = uuid4()
        with patch("jous_api.economic_post_execution.derive_and_persist_economic_receipt",
                   new=AsyncMock(return_value={"economic_receipt_id": receipt_id,
                                               "assessment_status": "COMPUTED",
                                               "cost_bearer": "CUSTOMER_DIRECT"})), \
             patch("jous_api.economic_post_execution.post_economic_receipt",
                   new=AsyncMock(return_value=SimpleNamespace(status="INELIGIBLE",
                                                               reason="COST_BEARER_CUSTOMER_DIRECT"))):
            result = await processor.process_usage_event_economics(uuid4())
        self.assertEqual(result.status, "processed")
        self.assertEqual(result.ledger_status, "not_eligible")
        self.assertFalse(hasattr(result, "cost_bearer"))
        self.assertFalse(hasattr(result, "reason"))

    async def test_processor_unavailable_fails_closed_without_database_work(self):
        processor = EconomicPostExecutionProcessor(Settings())
        processor._sessions = SessionFactory(FakeSession())
        processor._processor_available = AsyncMock(return_value=False)
        with patch("jous_api.economic_post_execution.derive_and_persist_economic_receipt",
                   new=AsyncMock()) as derive:
            result = await processor.process_usage_event_economics(uuid4())
        self.assertEqual(result.status, "unavailable")
        derive.assert_not_awaited()

    async def test_recovery_is_bounded_paged_and_uses_only_economic_processor(self):
        ids = [uuid4() for _ in range(3)]
        session = FakeSession(ids)
        processor = EconomicPostExecutionProcessor(Settings())
        processor._sessions = SessionFactory(session)
        processor._processor_available = AsyncMock(return_value=True)
        processor.process_usage_event_economics = AsyncMock(side_effect=[
            SimpleNamespace(status="processed", ledger_status="posted"),
            SimpleNamespace(status="processed", ledger_status="not_eligible"),
        ])
        result = await processor.recover(limit=2)
        self.assertTrue(result.processor_available)
        self.assertEqual(result.attempted, 2)
        self.assertEqual(result.completed, 2)
        self.assertEqual(result.ledger_posted, 1)
        self.assertTrue(result.has_more)
        self.assertEqual(result.next_after, ids[1])
        self.assertEqual(processor.process_usage_event_economics.await_count, 2)
        self.assertEqual(session.statements[0][1]["fetch_limit"], 3)
        sql = session.statements[0][0]
        self.assertIn("WITH missing_receipt AS", sql)
        self.assertIn("NOT EXISTS (\n      SELECT 1 FROM public.economic_receipts", sql)
        self.assertIn("NOT EXISTS (\n      SELECT 1 FROM public.ledger_transactions", sql)
        self.assertEqual(sql.count("LIMIT :fetch_limit"), 3)
        self.assertIn("r.assessment_status='COMPUTED'", sql)
        self.assertIn("r.cost_bearer='JOUS_BORNE'", sql)
        self.assertIn("t.posting_purpose='COMPUTED_JOUS_COST_V1'", sql)
        recovery_source = inspect.getsource(EconomicPostExecutionProcessor.recover)
        self.assertNotIn("adapter", recovery_source)
        self.assertNotIn("credential_resolver", recovery_source)

    async def test_recovery_rejects_unbounded_or_invalid_pagination(self):
        processor = EconomicPostExecutionProcessor(Settings())
        with self.assertRaises(ValueError):
            await processor.recover(limit=101)
        with self.assertRaises(ValueError):
            await processor.recover(after="not-a-uuid")


if __name__ == "__main__":
    import unittest
    unittest.main()
