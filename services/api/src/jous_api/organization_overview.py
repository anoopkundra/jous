"""Bounded organization overview over existing customer-authorized evidence."""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping
from uuid import UUID

from sqlalchemy import text

from .project_economics import summarize_economic_evidence

MAX_PROJECTS = 100
MAX_TASKS = 500
MAX_EXECUTIONS = 500
MAX_EVIDENCE_ROWS = MAX_TASKS + MAX_EXECUTIONS
MAX_RECEIPTS = 500
MAX_MIX_ITEMS = 12

OVERVIEW_PROJECTS_SQL = text("""
SELECT p.id AS project_id, p.name AS project_name, p.created_at
FROM public.projects p
WHERE p.organization_id=:organization_id AND p.status='active'
ORDER BY p.created_at DESC, p.id DESC
LIMIT :limit
""")

# Each CTE is explicitly capped and returns only IDs. A limit+1 sentinel lets
# the DTO distinguish exact counts from lower bounds without an unbounded scan.
OVERVIEW_COUNTS_SQL = text("""
WITH project_sample AS (
  SELECT p.id FROM public.projects p
  WHERE p.organization_id=:organization_id AND p.status='active'
  ORDER BY p.id LIMIT :project_limit
), task_sample AS (
  SELECT t.id FROM public.tasks t
  JOIN public.projects p ON p.id=t.project_id AND p.organization_id=t.organization_id
  WHERE t.organization_id=:organization_id AND p.status='active'
  ORDER BY t.created_at DESC, t.id DESC LIMIT :task_limit
), execution_sample AS (
  SELECT e.id FROM public.executions e
  JOIN public.tasks t ON t.id=e.task_id AND t.organization_id=e.organization_id
  JOIN public.projects p ON p.id=t.project_id AND p.organization_id=t.organization_id
  WHERE e.organization_id=:organization_id AND p.status='active'
  ORDER BY e.recorded_at DESC, e.id DESC LIMIT :execution_limit
)
SELECT (SELECT count(*) FROM project_sample) AS project_count,
       (SELECT count(*) FROM task_sample) AS task_count,
       (SELECT count(*) FROM execution_sample) AS execution_count
""")

# The evidence page is restricted to the bounded recent-project window and
# capped. Current UsageEvent selection mirrors Project Economics exactly.
OVERVIEW_EVIDENCE_SQL = text("""
SELECT p.id AS project_id, t.id AS task_id, e.id AS execution_id,
       e.status AS execution_status, e.request_started_at AS dispatch_started_at,
       u.usage_event_id, u.usage_status,
       u.input_tokens, u.output_tokens, u.total_tokens, u.logical_model_id,
       u.supplier_id, u.underlying_provider, u.reported_provider_id, u.route_id
FROM public.projects p
JOIN public.tasks t ON t.project_id=p.id AND t.organization_id=p.organization_id
LEFT JOIN public.executions e
  ON e.task_id=t.id AND e.organization_id=:organization_id AND e.project_id=p.id
LEFT JOIN LATERAL (
  SELECT ue.usage_event_id, ue.usage_status, ue.input_tokens, ue.output_tokens,
         ue.total_tokens, ue.logical_model_id, ue.supplier_id,
         ue.underlying_provider, ue.reported_provider_id, ue.route_id
  FROM public.usage_events ue
  WHERE ue.execution_id=e.id AND ue.organization_id=:organization_id
    AND ue.project_id=p.id
    AND NOT EXISTS (
      SELECT 1 FROM public.usage_events successor
      WHERE successor.supersedes_usage_event_id=ue.usage_event_id
        AND successor.organization_id=:organization_id
        AND successor.project_id=p.id
    )
  ORDER BY ue.recorded_at DESC, ue.usage_event_id DESC
  LIMIT 1
) u ON true
WHERE p.organization_id=:organization_id AND p.status='active'
  AND p.id = ANY(CAST(:project_ids AS uuid[]))
ORDER BY t.created_at DESC, t.id DESC, e.recorded_at DESC, e.id DESC
LIMIT :limit
""")

ORGANIZATION_CURRENT_RECEIPTS_SQL = text("""
SELECT r.project_id, r.usage_event_id, r.assessment_status,
       r.computed_usage_cost_usd, r.cost_bearer
FROM public.economic_receipts r
JOIN unnest(CAST(:project_ids AS uuid[]), CAST(:usage_event_ids AS uuid[]))
  AS requested(project_id, usage_event_id)
  ON requested.project_id=r.project_id AND requested.usage_event_id=r.usage_event_id
WHERE r.organization_id=:organization_id
  AND NOT EXISTS (
    SELECT 1 FROM public.economic_receipts successor
    WHERE successor.supersedes_receipt_id=r.economic_receipt_id
      AND successor.organization_id=:organization_id
      AND successor.project_id=r.project_id
  )
ORDER BY r.project_id, r.recorded_at, r.economic_receipt_id
""")


def summarize_organization_overview(
    rows: list[Mapping[str, Any]], receipts: list[Mapping[str, Any]], *,
    project_count: int, task_count: int, execution_count: int,
    projects_truncated: bool, tasks_truncated: bool, executions_truncated: bool,
    evidence_truncated: bool, receipt_truncated: bool,
    recent_projects: list[Mapping[str, Any]],
) -> dict[str, Any]:
    """Reuse project cost/usage rules, then apply organization coverage caps."""
    summary = summarize_economic_evidence(rows, receipts)
    truncated = any((projects_truncated, tasks_truncated, executions_truncated,
                     evidence_truncated, receipt_truncated))
    if truncated and execution_count > 0:
        # The page represents only a bounded subset. Never promote its cost to
        # an organization total, even if every returned row has a receipt.
        summary["usage_status"] = "PARTIAL"
        summary["economic_status"] = "INCOMPLETE"
        summary["computed_cost_usd"] = None
        summary["cost_bearer"] = None

    model_counts: dict[str, int] = defaultdict(int)
    provider_counts: dict[tuple[str, str, str | None], int] = defaultdict(int)
    for item in summary["executed_supply"]:
        model_counts[item["logical_model_id"]] += item["execution_count"]
        provider_counts[(item["supplier_id"], item["underlying_provider"],
                         item["reported_provider_id"])] += item["execution_count"]

    model_items = sorted(model_counts.items(), key=lambda pair: (-pair[1], pair[0]))
    provider_items = sorted(provider_counts.items(), key=lambda pair: (-pair[1], pair[0]))
    return {
        "project_count": project_count,
        "projects_truncated": projects_truncated,
        "task_count": task_count,
        "tasks_truncated": tasks_truncated,
        "execution_count": execution_count,
        "executions_truncated": executions_truncated,
        "usage_status": summary["usage_status"],
        "input_tokens": summary["input_tokens"],
        "output_tokens": summary["output_tokens"],
        "total_tokens": summary["total_tokens"],
        "economic_status": summary["economic_status"],
        "computed_cost_usd": summary["computed_cost_usd"],
        "cost_bearer": summary["cost_bearer"],
        "evidence_truncated": truncated,
        "models_truncated": len(model_items) > MAX_MIX_ITEMS,
        "providers_truncated": len(provider_items) > MAX_MIX_ITEMS,
        "model_mix": [
            {"logical_model_id": model, "execution_count": count}
            for model, count in model_items[:MAX_MIX_ITEMS]
        ],
        "provider_mix": [
            {"supplier_id": key[0], "underlying_provider": key[1],
             "reported_provider_id": key[2], "execution_count": count}
            for key, count in provider_items[:MAX_MIX_ITEMS]
        ],
        "recent_projects": [
            {"project_id": row["project_id"], "project_name": row["project_name"],
             "created_at": row["created_at"]}
            for row in recent_projects[:6]
        ],
    }
