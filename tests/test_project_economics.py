"""Offline tests for the narrowly scoped Project Economics projection."""
from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock
from uuid import uuid4

from jous_api.config import Settings
from jous_api.economic_post_execution import EconomicPostExecutionProcessor
from jous_api.project_economics import (
    CURRENT_PROJECT_RECEIPTS_SQL, PROJECT_EXECUTION_EVIDENCE_SQL,
    summarize_project_economics,
)


def evidence_row(task_id, *, execution_id=None, usage_event_id=None, usage_status=None,
                 input_tokens=None, output_tokens=None, total_tokens=None,
                 assessment_status=None, cost=None, bearer=None, model=None,
                 supplier=None, provider=None, reported_provider=None, route=None):
    return {
        "task_id": task_id, "execution_id": execution_id, "execution_status": "succeeded",
        "dispatch_started_at": True if execution_id is not None else None,
        "usage_event_id": usage_event_id, "usage_status": usage_status,
        "input_tokens": input_tokens, "output_tokens": output_tokens,
        "total_tokens": total_tokens, "assessment_status": assessment_status,
        "computed_usage_cost_usd": cost, "cost_bearer": bearer,
        "logical_model_id": model, "supplier_id": supplier,
        "underlying_provider": provider, "reported_provider_id": reported_provider,
        "route_id": route,
    }


class FakeResult:
    def __init__(self, rows): self.rows = rows
    def mappings(self): return SimpleNamespace(all=lambda: self.rows)


class FakeSession:
    def __init__(self, rows): self.rows, self.calls = rows, []
    async def execute(self, statement, params):
        self.calls.append((str(statement), params))
        return FakeResult(self.rows)


class FakeSessions:
    def __init__(self, session): self.session = session
    def __call__(self):
        @asynccontextmanager
        async def context(): yield self.session
        return context()


class ProjectEconomicsProjectionTests(unittest.IsolatedAsyncioTestCase):
    def test_empty_project_has_no_execution_and_no_fake_zero(self):
        project_id = uuid4()
        result = summarize_project_economics([], [], project_id)
        self.assertEqual(result["task_count"], 0)
        self.assertEqual(result["execution_count"], 0)
        self.assertEqual(result["economic_status"], "NO_EXECUTION")
        self.assertIsNone(result["computed_cost_usd"])
        self.assertIsNone(result["input_tokens"])

    def test_tasks_without_execution_do_not_create_economic_amount(self):
        project_id, task_id = uuid4(), uuid4()
        result = summarize_project_economics([evidence_row(task_id)], [], project_id)
        self.assertEqual(result["task_count"], 1)
        self.assertEqual(result["execution_count"], 0)
        self.assertIsNone(result["computed_cost_usd"])

    def test_only_complete_computed_current_receipts_support_project_amount(self):
        project_id, task_id, execution_id, usage_id = uuid4(), uuid4(), uuid4(), uuid4()
        row = evidence_row(task_id, execution_id=execution_id, usage_event_id=usage_id,
                           usage_status="AVAILABLE", input_tokens=10, output_tokens=2,
                           total_tokens=12,
                           model="logical.text.v1", supplier="supplier", provider="provider",
                           reported_provider="reported-provider", route="route")
        receipt = {"usage_event_id": usage_id, "assessment_status": "COMPUTED",
                   "computed_usage_cost_usd": Decimal("0.000012"), "cost_bearer": "JOUS_BORNE"}
        result = summarize_project_economics([row], [receipt], project_id)
        self.assertEqual(result["economic_status"], "COMPUTED")
        self.assertEqual(result["computed_cost_usd"], "0.000012")
        self.assertEqual(result["cost_bearer"], "JOUS_BORNE")
        self.assertEqual(result["executed_supply"][0]["reported_provider_id"], "reported-provider")
        self.assertEqual(result["input_tokens"], 10)

    def test_partial_usage_and_missing_or_noncomputed_receipts_never_become_zero(self):
        project_id, task1, task2 = uuid4(), uuid4(), uuid4()
        rows = [
            evidence_row(task1, execution_id=uuid4(), usage_event_id=uuid4(), usage_status="AVAILABLE",
                         input_tokens=8, output_tokens=2, total_tokens=10,
                         model="m", supplier="s", provider="p", route="r"),
            evidence_row(task2, execution_id=uuid4(), usage_event_id=uuid4(), usage_status="PARTIAL",
                         input_tokens=3, model="m", supplier="s",
                         provider="p", route="r"),
        ]
        receipts = [
            {"usage_event_id": rows[0]["usage_event_id"], "assessment_status": "COMPUTED",
             "computed_usage_cost_usd": Decimal("0.000010"), "cost_bearer": "JOUS_BORNE"},
            {"usage_event_id": rows[1]["usage_event_id"], "assessment_status": "INCOMPLETE_USAGE",
             "computed_usage_cost_usd": None, "cost_bearer": "JOUS_BORNE"},
        ]
        result = summarize_project_economics(rows, receipts, project_id)
        self.assertEqual(result["usage_status"], "PARTIAL")
        self.assertEqual(result["economic_status"], "INCOMPLETE")
        self.assertIsNone(result["computed_cost_usd"])
        self.assertEqual(result["input_tokens"], 11)

    def test_unavailable_usage_and_missing_receipt_are_not_zero(self):
        project_id, task_id = uuid4(), uuid4()
        row = evidence_row(task_id, execution_id=uuid4(), usage_event_id=uuid4(),
                           usage_status="UNAVAILABLE")
        receipts = [{"usage_event_id": row["usage_event_id"], "assessment_status": "UNAVAILABLE_USAGE",
                     "computed_usage_cost_usd": None, "cost_bearer": "JOUS_BORNE"}]
        result = summarize_project_economics([row], receipts, project_id)
        self.assertEqual(result["usage_status"], "UNAVAILABLE")
        self.assertEqual(result["economic_status"], "UNAVAILABLE")
        self.assertIsNone(result["computed_cost_usd"])

    def test_usage_without_receipt_and_noncomputed_receipt_have_no_amount(self):
        project_id, task_id = uuid4(), uuid4()
        without_receipt = evidence_row(task_id, execution_id=uuid4(), usage_event_id=uuid4(),
                                       usage_status="AVAILABLE", input_tokens=1, output_tokens=0,
                                       total_tokens=1)
        result = summarize_project_economics([without_receipt], [], project_id)
        self.assertEqual(result["economic_status"], "NO_EVIDENCE")
        self.assertIsNone(result["computed_cost_usd"])
        missing_price = {"usage_event_id": without_receipt["usage_event_id"],
                         "assessment_status": "MISSING_PRICING", "computed_usage_cost_usd": None,
                         "cost_bearer": "JOUS_BORNE"}
        result = summarize_project_economics([without_receipt], [missing_price], project_id)
        self.assertEqual(result["economic_status"], "PARTIAL")
        self.assertIsNone(result["computed_cost_usd"])

    def test_zero_is_returned_only_when_computed_receipts_authorize_zero(self):
        project_id = uuid4()
        row = evidence_row(uuid4(), execution_id=uuid4(), usage_event_id=uuid4(),
                           usage_status="AVAILABLE", input_tokens=0, output_tokens=0,
                           total_tokens=0)
        receipt = {"usage_event_id": row["usage_event_id"], "assessment_status": "COMPUTED",
                   "computed_usage_cost_usd": Decimal("0"), "cost_bearer": "JOUS_BORNE"}
        result = summarize_project_economics([row], [receipt], project_id)
        self.assertEqual(result["economic_status"], "COMPUTED")
        self.assertEqual(result["computed_cost_usd"], "0")

    async def test_processor_queries_receipts_only_with_both_trusted_scope_parts(self):
        org_id, project_id = uuid4(), uuid4()
        usage_id = uuid4()
        receipt = {"usage_event_id": usage_id, "assessment_status": "COMPUTED",
                   "computed_usage_cost_usd": Decimal("0.000001"), "cost_bearer": "JOUS_BORNE"}
        session = FakeSession([receipt])
        processor = EconomicPostExecutionProcessor(Settings())
        processor._sessions = FakeSessions(session)
        processor._processor_available = AsyncMock(return_value=True)
        result = await processor.read_project_economics(org_id, project_id, [usage_id])
        self.assertEqual(result, [receipt])
        sql, params = session.calls[0]
        self.assertEqual(params, {"organization_id": org_id, "project_id": project_id,
                                  "usage_event_ids": [usage_id]})
        self.assertIn("r.organization_id=:organization_id AND r.project_id=:project_id", sql)
        self.assertIn("r.usage_event_id = ANY(CAST(:usage_event_ids AS uuid[]))", sql)
        self.assertIn("successor.supersedes_receipt_id=r.economic_receipt_id", sql)
        self.assertNotIn("pricing_snapshot", sql)
        self.assertNotIn("credential_authority_ref", sql)
        self.assertNotIn("canonical_payload", sql)

    def test_runtime_query_is_project_scoped_and_excludes_superseded_usage(self):
        sql = str(PROJECT_EXECUTION_EVIDENCE_SQL)
        self.assertIn("t.organization_id=:organization_id AND t.project_id=:project_id", sql)
        self.assertIn("e.organization_id=:organization_id", sql)
        self.assertIn("ue.organization_id=:organization_id AND ue.project_id=:project_id", sql)
        self.assertIn("successor.supersedes_usage_event_id=ue.usage_event_id", sql)
        self.assertNotIn("economic_receipts", sql)

    async def test_processor_unavailable_returns_no_economic_projection(self):
        processor = EconomicPostExecutionProcessor(Settings())
        processor._sessions = FakeSessions(FakeSession([]))
        processor._processor_available = AsyncMock(return_value=False)
        self.assertIsNone(await processor.read_project_economics(uuid4(), uuid4(), [uuid4()]))


if __name__ == "__main__":
    unittest.main()
