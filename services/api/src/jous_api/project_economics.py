"""Customer-safe, project-scoped projection over existing economic evidence."""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any, Mapping
from uuid import UUID

from sqlalchemy import text


# Runtime's existing customer-scoped grants provide task, execution and
# UsageEvent evidence. This query runs only after ProjectService authorizes the
# project and still binds both trusted scope identifiers explicitly.
PROJECT_EXECUTION_EVIDENCE_SQL = text("""
SELECT t.id AS task_id, e.id AS execution_id, e.status AS execution_status,
       e.request_started_at AS dispatch_started_at,
       u.usage_event_id, u.usage_status, u.input_tokens, u.output_tokens,
       u.total_tokens, u.logical_model_id, u.supplier_id,
       u.underlying_provider, u.reported_provider_id, u.route_id
FROM public.tasks t
LEFT JOIN public.executions e
  ON e.task_id=t.id AND e.organization_id=:organization_id
 AND e.project_id=:project_id
LEFT JOIN LATERAL (
  SELECT ue.usage_event_id, ue.usage_status, ue.input_tokens, ue.output_tokens,
         ue.total_tokens, ue.logical_model_id, ue.supplier_id,
         ue.underlying_provider, ue.reported_provider_id, ue.route_id
  FROM public.usage_events ue
  WHERE ue.execution_id=e.id
    AND ue.organization_id=:organization_id AND ue.project_id=:project_id
    AND NOT EXISTS (
      SELECT 1 FROM public.usage_events successor
      WHERE successor.supersedes_usage_event_id=ue.usage_event_id
        AND successor.organization_id=:organization_id
        AND successor.project_id=:project_id
    )
  ORDER BY ue.recorded_at DESC, ue.usage_event_id DESC
  LIMIT 1
) u ON true
WHERE t.organization_id=:organization_id AND t.project_id=:project_id
ORDER BY t.created_at, t.id, e.recorded_at, e.id
""")

# Processor authority is used only for this receipts-only read. The caller
# supplies event IDs from its already-authorized runtime project query.
CURRENT_PROJECT_RECEIPTS_SQL = text("""
SELECT r.usage_event_id, r.assessment_status,
       r.computed_usage_cost_usd, r.cost_bearer
FROM public.economic_receipts r
WHERE r.organization_id=:organization_id AND r.project_id=:project_id
  AND r.usage_event_id = ANY(CAST(:usage_event_ids AS uuid[]))
  AND NOT EXISTS (
    SELECT 1 FROM public.economic_receipts successor
    WHERE successor.supersedes_receipt_id=r.economic_receipt_id
      AND successor.organization_id=:organization_id
      AND successor.project_id=:project_id
  )
ORDER BY r.recorded_at, r.economic_receipt_id
""")


def _sum_present(values: list[int | None]) -> int | None:
    known = [value for value in values if value is not None]
    return sum(known) if known else None


def summarize_economic_evidence(
    rows: list[Mapping[str, Any]], receipts: list[Mapping[str, Any]],
) -> dict[str, Any]:
    """Apply the shared completeness, supersession and cost rules to evidence."""
    task_ids = {row["task_id"] for row in rows}
    executions: dict[UUID, Mapping[str, Any]] = {}
    for row in rows:
        if row["execution_id"] is not None:
            executions[row["execution_id"]] = row

    usage_rows = [row for row in executions.values() if row["usage_event_id"] is not None]
    execution_count = len(executions)
    available_count = sum(row["usage_status"] == "AVAILABLE" for row in usage_rows)
    partial_count = sum(row["usage_status"] == "PARTIAL" for row in usage_rows)
    if execution_count == 0:
        usage_status = "UNAVAILABLE"
    elif available_count == execution_count:
        usage_status = "AVAILABLE"
    elif available_count or partial_count:
        usage_status = "PARTIAL"
    else:
        usage_status = "UNAVAILABLE"

    mixes: dict[tuple[Any, ...], int] = defaultdict(int)
    # Route/model fields can be present for a known pre-dispatch rejection.
    # Such a task is not evidence that a supplier actually served execution.
    for row in usage_rows:
        if row.get("dispatch_started_at") is None:
            continue
        key = (row["logical_model_id"], row["supplier_id"], row["underlying_provider"],
               row["reported_provider_id"], row["route_id"])
        mixes[key] += 1

    receipt_by_usage = {row["usage_event_id"]: row for row in receipts}
    current_receipts = [receipt_by_usage[row["usage_event_id"]]
                        for row in usage_rows if row["usage_event_id"] in receipt_by_usage]
    computed = [row for row in current_receipts if row["assessment_status"] == "COMPUTED"]
    complete_computed = (
        execution_count > 0
        and len(usage_rows) == execution_count
        and available_count == execution_count
        and len(computed) == execution_count
        and all(row["computed_usage_cost_usd"] is not None for row in computed)
    )
    if execution_count == 0:
        economic_status = "NO_EXECUTION"
    elif not current_receipts:
        economic_status = "NO_EVIDENCE"
    elif complete_computed:
        economic_status = "COMPUTED"
    elif any(row["assessment_status"] == "INCOMPLETE_USAGE" for row in current_receipts):
        economic_status = "INCOMPLETE"
    elif any(row["assessment_status"] == "UNAVAILABLE_USAGE" for row in current_receipts):
        economic_status = "UNAVAILABLE"
    elif any(row["assessment_status"] == "MISSING_PRICING" for row in current_receipts):
        # Pricing absence is deliberately not exposed as processor assessment
        # vocabulary; it means the project lacks a complete computed total.
        economic_status = "PARTIAL"
    else:
        economic_status = "PARTIAL"

    amount = None
    cost_bearer = None
    if complete_computed:
        amount = sum((Decimal(row["computed_usage_cost_usd"]) for row in computed), Decimal(0))
        bearers = {row["cost_bearer"] for row in computed}
        if len(bearers) == 1:
            candidate = next(iter(bearers))
            cost_bearer = candidate if candidate in {"JOUS_BORNE", "CUSTOMER_DIRECT"} else None

    return {
        "task_count": len(task_ids),
        "execution_count": execution_count,
        "usage_status": usage_status,
        "usage_event_count": len(usage_rows),
        "input_tokens": _sum_present([row["input_tokens"] for row in usage_rows]),
        "output_tokens": _sum_present([row["output_tokens"] for row in usage_rows]),
        "total_tokens": _sum_present([row["total_tokens"] for row in usage_rows]),
        "economic_status": economic_status,
        "computed_cost_usd": None if amount is None else format(amount, "f"),
        "cost_bearer": cost_bearer,
        "receipt_count": len(current_receipts),
        "executed_supply": [
            {"logical_model_id": key[0], "supplier_id": key[1],
             "underlying_provider": key[2], "reported_provider_id": key[3],
             "route_id": key[4], "execution_count": count}
            for key, count in sorted(mixes.items(), key=lambda item: tuple(str(x or "") for x in item[0]))
        ],
    }


def summarize_project_economics(
    rows: list[Mapping[str, Any]], receipts: list[Mapping[str, Any]], project_id: UUID,
) -> dict[str, Any]:
    """Map current evidence rows to the strict project customer projection."""
    return {"project_id": project_id, **summarize_economic_evidence(rows, receipts)}
