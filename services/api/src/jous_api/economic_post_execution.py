"""Narrow post-execution economic processing and bounded operator recovery."""
from __future__ import annotations

import asyncio
import argparse
from dataclasses import dataclass
from dataclasses import asdict
import json
import sys
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from . import economic_processor_transport
from .config import Settings
from .economic_dispatch_authorization import _ROLE_AUTHORITY_SQL
from .economic_ledger_posting import post_economic_receipt
from .economic_receipts import derive_and_persist_economic_receipt
from .project_economics import CURRENT_PROJECT_RECEIPTS_SQL
from .organization_overview import MAX_RECEIPTS, ORGANIZATION_CURRENT_RECEIPTS_SQL


MAX_RECOVERY_PAGE = 100

_RECOVERY_SQL = text("""
WITH missing_receipt AS (
  SELECT u.usage_event_id
  FROM public.usage_events u
  WHERE (CAST(:after_id AS uuid) IS NULL OR u.usage_event_id>CAST(:after_id AS uuid))
    AND NOT EXISTS (
      SELECT 1 FROM public.economic_receipts r
      WHERE r.usage_event_id=u.usage_event_id
    )
  ORDER BY u.usage_event_id
  LIMIT :fetch_limit
), missing_ledger AS (
  SELECT r.usage_event_id
  FROM public.economic_receipts r
  WHERE (CAST(:after_id AS uuid) IS NULL OR r.usage_event_id>CAST(:after_id AS uuid))
    AND r.assessment_status='COMPUTED'
    AND r.cost_bearer='JOUS_BORNE'
    AND r.currency='USD'
    AND r.computed_usage_cost_usd>0
    AND NOT EXISTS (
      SELECT 1 FROM public.ledger_transactions t
      WHERE t.economic_receipt_id=r.economic_receipt_id
        AND t.posting_purpose='COMPUTED_JOUS_COST_V1'
    )
  ORDER BY r.usage_event_id
  LIMIT :fetch_limit
), pending AS (
  SELECT usage_event_id FROM missing_receipt
  UNION ALL
  SELECT usage_event_id FROM missing_ledger
)
SELECT usage_event_id FROM pending
ORDER BY usage_event_id
LIMIT :fetch_limit
""")


@dataclass(frozen=True)
class EconomicProcessingResult:
    """Minimal internal result; never carries bearer or pricing details."""

    status: str
    receipt_id: UUID | None = None
    receipt_status: str | None = None
    ledger_status: str | None = None
    ledger_transaction_id: UUID | None = None


@dataclass(frozen=True)
class EconomicRecoveryResult:
    processor_available: bool
    attempted: int
    completed: int
    deferred: int
    ledger_posted: int
    has_more: bool
    next_after: UUID | None


class EconomicPostExecutionProcessor:
    """Separate processor pool exposing only accounting and bounded recovery."""

    def __init__(self, settings: Settings, *, engine: AsyncEngine | None = None):
        self._engine = engine
        self._sessions = None
        self._timeout = settings.database_timeout_seconds
        self._owns_engine = engine is None
        if self._engine is None and settings.economic_processor_database_url is not None:
            try:
                connect_args = economic_processor_transport.connection_arguments(settings)
                url = make_url(settings.economic_processor_database_url.get_secret_value()).set(
                    drivername="postgresql+asyncpg"
                )
                self._engine = create_async_engine(
                    url, pool_size=1, max_overflow=0, pool_timeout=self._timeout,
                    pool_pre_ping=True, connect_args=connect_args, echo=False,
                    hide_parameters=True,
                )
            except Exception:
                self._engine = None
        if self._engine is not None:
            self._sessions = async_sessionmaker(
                self._engine, expire_on_commit=False, autoflush=False
            )

    async def _processor_available(self) -> bool:
        if self._engine is None:
            return False
        async with self._engine.connect() as connection:
            valid = await connection.scalar(_ROLE_AUTHORITY_SQL)
            await connection.commit()
            return valid is True

    async def process_usage_event_economics(
        self, usage_event_id: UUID,
    ) -> EconomicProcessingResult:
        """Derive/replay one receipt, then let the existing poster decide eligibility."""
        if not isinstance(usage_event_id, UUID) or self._sessions is None:
            return EconomicProcessingResult("unavailable")
        try:
            async with asyncio.timeout(self._timeout):
                if not await self._processor_available():
                    return EconomicProcessingResult("unavailable")
                async with self._sessions() as session:
                    receipt: dict[str, Any] = await derive_and_persist_economic_receipt(
                        session, usage_event_id
                    )
                    posting = await post_economic_receipt(
                        session, receipt["economic_receipt_id"]
                    )
                    posted = posting.status == "POSTED"
                    return EconomicProcessingResult(
                        "processed",
                        receipt_id=receipt["economic_receipt_id"],
                        receipt_status=receipt["assessment_status"],
                        ledger_status="posted" if posted else "not_eligible",
                        ledger_transaction_id=posting.ledger_transaction_id if posted else None,
                    )
        except Exception:
            # Keep connection, SQL and row details inside the processor boundary.
            return EconomicProcessingResult("unavailable")

    async def read_project_economics(
        self, organization_id: UUID, project_id: UUID, usage_event_ids: list[UUID],
    ) -> list[dict[str, Any]] | None:
        """Read only current scoped receipts; ``None`` means processor unavailable."""
        if (not isinstance(organization_id, UUID) or not isinstance(project_id, UUID)
                or not isinstance(usage_event_ids, list)
                or any(not isinstance(value, UUID) for value in usage_event_ids)
                or self._sessions is None):
            return None
        if not usage_event_ids:
            return []
        try:
            async with asyncio.timeout(self._timeout):
                if not await self._processor_available():
                    return None
                async with self._sessions() as session:
                    rows = (await session.execute(CURRENT_PROJECT_RECEIPTS_SQL, {
                        "organization_id": organization_id,
                        "project_id": project_id,
                        "usage_event_ids": usage_event_ids,
                    })).mappings().all()
                    # Only the receipt evidence consumed by the customer mapper
                    # crosses this processor boundary; no raw table rows/fields.
                    return [{
                        "usage_event_id": row["usage_event_id"],
                        "assessment_status": row["assessment_status"],
                        "computed_usage_cost_usd": row["computed_usage_cost_usd"],
                        "cost_bearer": row["cost_bearer"],
                    } for row in rows]
        except Exception:
            # Keep SQL, connection, and raw row details inside processor authority.
            return None

    async def read_organization_economics(
        self, organization_id: UUID, scopes: list[tuple[UUID, UUID]],
    ) -> list[dict[str, Any]] | None:
        """Read current receipts for bounded trusted (project, usage) pairs only."""
        if (not isinstance(organization_id, UUID) or not isinstance(scopes, list)
                or len(scopes) > MAX_RECEIPTS
                or any(not isinstance(pair, tuple) or len(pair) != 2
                       or not isinstance(pair[0], UUID) or not isinstance(pair[1], UUID)
                       for pair in scopes)
                or self._sessions is None):
            return None
        if not scopes:
            return []
        try:
            async with asyncio.timeout(self._timeout):
                if not await self._processor_available():
                    return None
                async with self._sessions() as session:
                    rows = (await session.execute(ORGANIZATION_CURRENT_RECEIPTS_SQL, {
                        "organization_id": organization_id,
                        "project_ids": [pair[0] for pair in scopes],
                        "usage_event_ids": [pair[1] for pair in scopes],
                    })).mappings().all()
                    return [{
                        "project_id": row["project_id"],
                        "usage_event_id": row["usage_event_id"],
                        "assessment_status": row["assessment_status"],
                        "computed_usage_cost_usd": row["computed_usage_cost_usd"],
                        "cost_bearer": row["cost_bearer"],
                    } for row in rows]
        except Exception:
            return None

    async def recover(
        self, *, limit: int = 25, after: UUID | None = None,
    ) -> EconomicRecoveryResult:
        """Process one ordered page of existing gaps; never dispatches provider work."""
        if type(limit) is not int or not 1 <= limit <= MAX_RECOVERY_PAGE:
            raise ValueError(f"Recovery limit must be between 1 and {MAX_RECOVERY_PAGE}")
        if after is not None and not isinstance(after, UUID):
            raise ValueError("Recovery cursor must be a UUID")
        if self._sessions is None:
            return EconomicRecoveryResult(False, 0, 0, 0, 0, False, after)
        try:
            async with asyncio.timeout(self._timeout):
                if not await self._processor_available():
                    return EconomicRecoveryResult(False, 0, 0, 0, 0, False, after)
                async with self._sessions() as session:
                    rows = (await session.execute(_RECOVERY_SQL, {
                        "after_id": after,
                        "fetch_limit": limit + 1,
                    })).scalars().all()
        except Exception:
            return EconomicRecoveryResult(False, 0, 0, 0, 0, False, after)

        has_more = len(rows) > limit
        usage_event_ids = rows[:limit]
        completed = deferred = posted = 0
        for usage_event_id in usage_event_ids:
            result = await self.process_usage_event_economics(usage_event_id)
            if result.status != "processed":
                deferred += 1
            else:
                completed += 1
                if result.ledger_status == "posted":
                    posted += 1

        # On any failed item, retain the input cursor so the same page can be
        # retried safely. Deterministic receipt/posting idempotency handles repeats.
        next_after = after if deferred else (usage_event_ids[-1] if usage_event_ids else after)
        return EconomicRecoveryResult(
            processor_available=True, attempted=len(usage_event_ids), completed=completed, deferred=deferred,
            ledger_posted=posted, has_more=has_more, next_after=next_after,
        )

    async def dispose(self) -> None:
        if self._owns_engine and self._engine is not None:
            await self._engine.dispose()
        self._engine = None
        self._sessions = None


async def _run_recovery(limit: int, after: UUID | None) -> int:
    from .config import ConfigurationError, load_settings

    settings = load_settings()
    if settings.economic_processor_database_url is None:
        raise ConfigurationError("JOUS_ECONOMIC_PROCESSOR_DATABASE_URL is required")
    processor = EconomicPostExecutionProcessor(settings)
    try:
        result = await processor.recover(limit=limit, after=after)
        print(json.dumps(asdict(result), default=str, sort_keys=True))
        return 0 if result.processor_available and result.deferred == 0 else 2
    finally:
        await processor.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Operator-invoked, bounded post-execution economic recovery"
    )
    parser.add_argument("--limit", type=int, default=25,
                        help=f"Maximum gaps to process (1-{MAX_RECOVERY_PAGE})")
    parser.add_argument("--after", type=UUID, default=None,
                        help="Continue after a prior page's usage-event UUID cursor")
    parser.add_argument("--confirm-recovery", action="store_true",
                        help="Confirm the bounded recovery operation using the processor connection")
    args = parser.parse_args()
    if not args.confirm_recovery:
        parser.error("--confirm-recovery is required")
    try:
        return asyncio.run(_run_recovery(args.limit, args.after))
    except Exception:
        print("Economic recovery unavailable; inspect processor configuration and retry the bounded page.",
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
