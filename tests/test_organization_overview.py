"""Bounded organization overview reuses the frozen project economics rules."""
from contextlib import asynccontextmanager
from decimal import Decimal
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

from jous_api.config import Settings
from jous_api.economic_post_execution import EconomicPostExecutionProcessor
from jous_api.organization_overview import (
    MAX_EVIDENCE_ROWS, OVERVIEW_COUNTS_SQL, OVERVIEW_EVIDENCE_SQL,
    ORGANIZATION_CURRENT_RECEIPTS_SQL, summarize_organization_overview,
)


def row(project_id, task_id, execution_id, usage_id, *, status="AVAILABLE", model="m", supplier="s",
        provider="p", reported=None, route="r", input_tokens=10, output_tokens=2, total_tokens=12):
    return {
        "project_id": project_id, "task_id": task_id, "execution_id": execution_id,
        "execution_status": "succeeded", "dispatch_started_at": True,
        "usage_event_id": usage_id, "usage_status": status,
        "input_tokens": input_tokens, "output_tokens": output_tokens, "total_tokens": total_tokens,
        "logical_model_id": model, "supplier_id": supplier, "underlying_provider": provider,
        "reported_provider_id": reported, "route_id": route,
    }


class OrganizationOverviewTests(unittest.TestCase):
    def test_complete_organization_cost_and_executed_mix(self):
        p1, p2 = uuid4(), uuid4()
        rows = [row(p1, uuid4(), uuid4(), uuid4(), model="model-a", supplier="supplier-a"),
                row(p2, uuid4(), uuid4(), uuid4(), model="model-b", supplier="supplier-b",
                    provider="provider-b", reported="reported-b")]
        receipts = [
            {"project_id": item["project_id"], "usage_event_id": item["usage_event_id"],
             "assessment_status": "COMPUTED", "computed_usage_cost_usd": Decimal(amount),
             "cost_bearer": "JOUS_BORNE"}
            for item, amount in zip(rows, ("1", "2"))
        ]
        result = summarize_organization_overview(
            rows, receipts, project_count=2, task_count=2, execution_count=2,
            projects_truncated=False, tasks_truncated=False, executions_truncated=False,
            evidence_truncated=False, receipt_truncated=False, recent_projects=[],
        )
        self.assertEqual(result["computed_cost_usd"], "3")
        self.assertEqual(result["economic_status"], "COMPUTED")
        self.assertEqual(result["total_tokens"], 24)
        self.assertEqual({item["logical_model_id"] for item in result["model_mix"]}, {"model-a", "model-b"})
        self.assertEqual(result["provider_mix"][1]["reported_provider_id"], "reported-b")

    def test_one_incomplete_project_blocks_whole_organization_cost(self):
        p1, p2 = uuid4(), uuid4()
        rows = [row(p1, uuid4(), uuid4(), uuid4()), row(p2, uuid4(), uuid4(), uuid4(), status="PARTIAL")]
        receipts = [
            {"project_id": rows[0]["project_id"], "usage_event_id": rows[0]["usage_event_id"],
             "assessment_status": "COMPUTED", "computed_usage_cost_usd": Decimal("1"),
             "cost_bearer": "JOUS_BORNE"},
            {"project_id": rows[1]["project_id"], "usage_event_id": rows[1]["usage_event_id"],
             "assessment_status": "INCOMPLETE_USAGE", "computed_usage_cost_usd": None,
             "cost_bearer": "JOUS_BORNE"},
        ]
        result = summarize_organization_overview(
            rows, receipts, project_count=2, task_count=2, execution_count=2,
            projects_truncated=False, tasks_truncated=False, executions_truncated=False,
            evidence_truncated=False, receipt_truncated=False, recent_projects=[],
        )
        self.assertIsNone(result["computed_cost_usd"])
        self.assertEqual(result["economic_status"], "INCOMPLETE")
        self.assertEqual(result["usage_status"], "PARTIAL")

    def test_missing_receipt_is_not_zero_but_authoritative_computed_zero_is(self):
        evidence = row(uuid4(), uuid4(), uuid4(), uuid4())
        args = dict(project_count=1, task_count=1, execution_count=1,
                    projects_truncated=False, tasks_truncated=False, executions_truncated=False,
                    evidence_truncated=False, receipt_truncated=False, recent_projects=[])
        missing = summarize_organization_overview([evidence], [], **args)
        self.assertIsNone(missing["computed_cost_usd"])
        zero = summarize_organization_overview([evidence], [{
            "project_id": evidence["project_id"], "usage_event_id": evidence["usage_event_id"],
            "assessment_status": "COMPUTED", "computed_usage_cost_usd": Decimal("0"),
            "cost_bearer": "JOUS_BORNE",
        }], **args)
        self.assertEqual(zero["computed_cost_usd"], "0")

    def test_pre_dispatch_execution_fields_are_not_counted_as_executed_supply(self):
        evidence = row(uuid4(), uuid4(), uuid4(), uuid4())
        evidence["dispatch_started_at"] = None
        result = summarize_organization_overview(
            [evidence], [], project_count=1, task_count=1, execution_count=1,
            projects_truncated=False, tasks_truncated=False, executions_truncated=False,
            evidence_truncated=False, receipt_truncated=False, recent_projects=[])
        self.assertEqual(result["model_mix"], [])
        self.assertEqual(result["provider_mix"], [])

    def test_any_bound_truncation_withholds_computed_organization_total(self):
        evidence = row(uuid4(), uuid4(), uuid4(), uuid4())
        result = summarize_organization_overview([evidence], [{
            "project_id": evidence["project_id"], "usage_event_id": evidence["usage_event_id"],
            "assessment_status": "COMPUTED", "computed_usage_cost_usd": Decimal("4"),
            "cost_bearer": "JOUS_BORNE",
        }], project_count=100, task_count=500, execution_count=1,
            projects_truncated=True, tasks_truncated=False, executions_truncated=False,
            evidence_truncated=False, receipt_truncated=False, recent_projects=[])
        self.assertIsNone(result["computed_cost_usd"])
        self.assertTrue(result["evidence_truncated"])
        self.assertEqual(result["economic_status"], "INCOMPLETE")

    def test_sql_is_capped_scoped_and_excludes_superseded_evidence(self):
        counts = str(OVERVIEW_COUNTS_SQL)
        evidence = str(OVERVIEW_EVIDENCE_SQL)
        receipts = str(ORGANIZATION_CURRENT_RECEIPTS_SQL)
        self.assertIn("LIMIT :project_limit", counts)
        self.assertIn("LIMIT :task_limit", counts)
        self.assertIn("LIMIT :execution_limit", counts)
        self.assertIn("LIMIT :limit", evidence)
        self.assertIn("p.organization_id=:organization_id", evidence)
        self.assertIn("NOT EXISTS (", evidence)
        self.assertIn("successor.supersedes_usage_event_id=ue.usage_event_id", evidence)
        self.assertIn("r.organization_id=:organization_id", receipts)
        self.assertIn("requested.project_id=r.project_id AND requested.usage_event_id=r.usage_event_id", receipts)
        self.assertIn("successor.supersedes_receipt_id=r.economic_receipt_id", receipts)
        self.assertEqual(MAX_EVIDENCE_ROWS, 1000)


class ProcessorOverviewBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_processor_receipt_read_binds_exact_trusted_project_event_pairs(self):
        organization_id, project_id, usage_id = uuid4(), uuid4(), uuid4()
        expected = [{"project_id": project_id, "usage_event_id": usage_id,
                     "assessment_status": "COMPUTED", "computed_usage_cost_usd": Decimal("1"),
                     "cost_bearer": "CUSTOMER_DIRECT"}]

        class Result:
            def mappings(self):
                return SimpleNamespace(all=lambda: expected)

        class Session:
            calls = []
            async def execute(self, statement, params):
                self.calls.append((str(statement), params))
                return Result()

        session = Session()
        class Sessions:
            def __call__(self):
                @asynccontextmanager
                async def context():
                    yield session
                return context()

        processor = EconomicPostExecutionProcessor(Settings())
        processor._sessions = Sessions()
        processor._processor_available = AsyncMock(return_value=True)
        result = await processor.read_organization_economics(organization_id, [(project_id, usage_id)])
        self.assertEqual(result, expected)
        sql, params = session.calls[0]
        self.assertEqual(params, {"organization_id": organization_id,
                                  "project_ids": [project_id], "usage_event_ids": [usage_id]})
        self.assertIn("r.organization_id=:organization_id", sql)
        self.assertIn("requested.project_id=r.project_id AND requested.usage_event_id=r.usage_event_id", sql)
        self.assertNotIn("pricing_snapshot", sql)
        self.assertNotIn("credential_authority_ref", sql)


if __name__ == "__main__":
    unittest.main()
