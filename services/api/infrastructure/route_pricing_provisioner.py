"""Operator-only control-plane writer for V1.3 route pricing authority.

This module is deliberately separate from the application runtime. It accepts
an explicitly reviewed request, requires a connection as the existing table
owner, and inserts a new immutable pricing version. It never updates prices.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import json
import os
import re
import sys
from urllib.parse import urlsplit


DATABASE_URL_ENV = "JOUS_PRICING_DATABASE_URL"
BILLING_BASIS = "input_output_tokens_plus_request_fees_v1"
SOURCE_TYPES = frozenset({"provider_published", "gateway_published", "invoice_review", "manual_review"})
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/+_-]{0,254}$")
_DECIMAL = re.compile(r"^(?:0|[1-9][0-9]{0,7})(?:\.[0-9]{1,12})?$")
_FIELDS = frozenset({
    "pricing_version_id", "route_id", "route_version", "service_tier", "currency",
    "billing_basis", "input_price_per_1m", "output_price_per_1m",
    "provider_fee_applicable", "provider_request_fee_usd", "gateway_fee_applicable",
    "gateway_request_fee_usd", "fee_basis_verified", "source_type",
    "source_evidence_id", "reviewed_at", "effective_from", "valid_until", "pricing_status",
})


class PricingProvisionError(ValueError):
    """Safe-to-report provisioning validation or authority failure."""


@dataclass(frozen=True)
class PricingProvisionRequest:
    pricing_version_id: str
    route_id: str
    route_version: int
    service_tier: str
    currency: str
    billing_basis: str
    input_price_per_1m: Decimal
    output_price_per_1m: Decimal
    provider_fee_applicable: bool
    provider_request_fee_usd: Decimal | None
    gateway_fee_applicable: bool
    gateway_request_fee_usd: Decimal | None
    fee_basis_verified: bool
    source_type: str
    source_evidence_id: str
    reviewed_at: datetime
    effective_from: datetime
    valid_until: datetime
    pricing_status: str

    @classmethod
    def from_mapping(cls, value: object) -> "PricingProvisionRequest":
        if not isinstance(value, dict) or set(value) != _FIELDS:
            raise PricingProvisionError("Pricing request fields do not match the V1.3 contract")
        for key in ("pricing_version_id", "route_id", "service_tier", "source_evidence_id"):
            text = value[key]
            if not isinstance(text, str) or not _IDENTIFIER.fullmatch(text):
                raise PricingProvisionError(f"Invalid {key}")
        route_version = value["route_version"]
        if type(route_version) is not int or route_version < 1:
            raise PricingProvisionError("Invalid route_version")
        if value["currency"] != "USD":
            raise PricingProvisionError("V1.3 pricing supports USD only")
        if value["billing_basis"] != BILLING_BASIS:
            raise PricingProvisionError("Unsupported billing_basis")
        if value["pricing_status"] != "approved":
            raise PricingProvisionError("Control-plane provisioning requires explicit approved status")
        if value["source_type"] not in SOURCE_TYPES:
            raise PricingProvisionError("Invalid source_type")
        if value["fee_basis_verified"] is not True:
            raise PricingProvisionError("Approved pricing requires verified fee basis")
        for key in ("provider_fee_applicable", "gateway_fee_applicable"):
            if type(value[key]) is not bool:
                raise PricingProvisionError(f"Invalid {key}")

        def amount(key: str, *, applicable: bool = True) -> Decimal | None:
            raw = value[key]
            if raw is None:
                if applicable:
                    raise PricingProvisionError(f"{key} is required when its fee applies")
                return None
            if not isinstance(raw, str) or not _DECIMAL.fullmatch(raw):
                raise PricingProvisionError(f"{key} must be a nonnegative exact decimal string with at most 12 places")
            try:
                number = Decimal(raw)
            except InvalidOperation:
                raise PricingProvisionError(f"Invalid {key}") from None
            if not number.is_finite() or number < 0:
                raise PricingProvisionError(f"Invalid {key}")
            return number

        input_rate = amount("input_price_per_1m")
        output_rate = amount("output_price_per_1m")
        provider_applies = value["provider_fee_applicable"]
        gateway_applies = value["gateway_fee_applicable"]
        provider_fee = amount("provider_request_fee_usd", applicable=provider_applies)
        gateway_fee = amount("gateway_request_fee_usd", applicable=gateway_applies)
        if not provider_applies and value["provider_request_fee_usd"] is not None:
            raise PricingProvisionError("Non-applicable provider fee must be null, not zero")
        if not gateway_applies and value["gateway_request_fee_usd"] is not None:
            raise PricingProvisionError("Non-applicable gateway fee must be null, not zero")

        def timestamp(key: str) -> datetime:
            raw = value[key]
            if not isinstance(raw, str):
                raise PricingProvisionError(f"{key} must be an explicit timezone-aware timestamp")
            if re.search(r"\.\d{7,}(?:Z|[+-]\d{2}:?\d{2})$", raw):
                raise PricingProvisionError(f"{key} exceeds PostgreSQL timestamp precision")
            try:
                parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                raise PricingProvisionError(f"Invalid {key}") from None
            if parsed.tzinfo is None or parsed.utcoffset() is None:
                raise PricingProvisionError(f"{key} must be timezone-aware")
            return parsed.astimezone(timezone.utc)

        reviewed_at = timestamp("reviewed_at")
        effective_from = timestamp("effective_from")
        valid_until = timestamp("valid_until")
        if valid_until <= effective_from:
            raise PricingProvisionError("valid_until must be later than effective_from")

        return cls(
            pricing_version_id=value["pricing_version_id"], route_id=value["route_id"],
            route_version=route_version, service_tier=value["service_tier"], currency="USD",
            billing_basis=BILLING_BASIS, input_price_per_1m=input_rate,
            output_price_per_1m=output_rate, provider_fee_applicable=provider_applies,
            provider_request_fee_usd=provider_fee, gateway_fee_applicable=gateway_applies,
            gateway_request_fee_usd=gateway_fee, fee_basis_verified=True,
            source_type=value["source_type"], source_evidence_id=value["source_evidence_id"],
            reviewed_at=reviewed_at, effective_from=effective_from, valid_until=valid_until,
            pricing_status="approved",
        )

    def values(self) -> tuple[object, ...]:
        return tuple(getattr(self, key) for key in (
            "pricing_version_id", "route_id", "route_version", "service_tier", "currency",
            "billing_basis", "input_price_per_1m", "output_price_per_1m",
            "provider_fee_applicable", "provider_request_fee_usd", "gateway_fee_applicable",
            "gateway_request_fee_usd", "fee_basis_verified", "source_type", "source_evidence_id",
            "reviewed_at", "effective_from", "valid_until", "pricing_status",
        ))


_COLUMNS = (
    "pricing_version_id,route_id,route_version,service_tier,currency,billing_basis,"
    "input_price_per_1m,output_price_per_1m,provider_fee_applicable,provider_request_fee_usd,"
    "gateway_fee_applicable,gateway_request_fee_usd,fee_basis_verified,source_type,"
    "source_evidence_id,reviewed_at,effective_from,valid_until,pricing_status"
)
_INSERT = f"""INSERT INTO public.route_pricing_versions ({_COLUMNS})
VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18,$19)
ON CONFLICT (pricing_version_id) DO NOTHING
RETURNING {_COLUMNS}"""
_SELECT = f"SELECT {_COLUMNS} FROM public.route_pricing_versions WHERE pricing_version_id=$1"


async def _assert_control_plane_authority(connection) -> None:
    row = await connection.fetchrow("""SELECT current_user AS current_user,
      session_user AS session_user, pg_catalog.pg_get_userbyid(c.relowner) AS table_owner,
      c.relrowsecurity AS rls_enabled, c.relforcerowsecurity AS rls_forced,
      r.rolsuper AS is_superuser,
      NOT pg_catalog.has_table_privilege('jous_runtime','public.route_pricing_versions','INSERT')
        AND NOT pg_catalog.has_any_column_privilege('jous_runtime','public.route_pricing_versions','INSERT')
        AND NOT pg_catalog.has_table_privilege('jous_runtime','public.route_pricing_versions','UPDATE')
        AND NOT pg_catalog.has_any_column_privilege('jous_runtime','public.route_pricing_versions','UPDATE')
        AND NOT pg_catalog.has_table_privilege('jous_runtime','public.route_pricing_versions','DELETE')
        AND NOT pg_catalog.has_table_privilege('jous_runtime','public.route_pricing_versions','TRUNCATE')
        AS runtime_read_only
      FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
      JOIN pg_catalog.pg_roles r ON r.rolname=current_user
      WHERE n.nspname='public' AND c.relname='route_pricing_versions' AND c.relkind='r'""")
    if row is None:
        raise PricingProvisionError("V1.3 pricing table is unavailable")
    if (row["current_user"] != "postgres" or row["session_user"] != "postgres"
            or row["table_owner"] != "postgres"
            or not row["rls_enabled"] or not row["rls_forced"]
            or not row["is_superuser"]
            or not row["runtime_read_only"]):
        raise PricingProvisionError("Connection does not satisfy the existing owner-only V1.3 control-plane boundary")


def _row_matches_request(row, request: PricingProvisionRequest) -> bool:
    return tuple(row[key] for key in (
        "pricing_version_id", "route_id", "route_version", "service_tier", "currency",
        "billing_basis", "input_price_per_1m", "output_price_per_1m",
        "provider_fee_applicable", "provider_request_fee_usd", "gateway_fee_applicable",
        "gateway_request_fee_usd", "fee_basis_verified", "source_type", "source_evidence_id",
        "reviewed_at", "effective_from", "valid_until", "pricing_status",
    )) == request.values()


async def provision_pricing(connection, request: PricingProvisionRequest) -> tuple[str, object]:
    """Insert once or return exact replay; never update an existing row."""
    if not isinstance(request, PricingProvisionRequest):
        raise PricingProvisionError("Validated PricingProvisionRequest required")
    await _assert_control_plane_authority(connection)
    from asyncpg import UniqueViolationError

    async with connection.transaction():
        existing = await connection.fetchrow(_SELECT, request.pricing_version_id)
        if existing is not None:
            if not _row_matches_request(existing, request):
                raise PricingProvisionError("Pricing version ID already exists with conflicting immutable content")
            return "IDEMPOTENT_REPLAY", existing
        try:
            # The savepoint lets a concurrent exact replay recover from the
            # V1.3 interval trigger's unique-violation signal without leaving
            # the outer transaction aborted. No other integrity error is hidden.
            async with connection.transaction():
                inserted = await connection.fetchrow(_INSERT, *request.values())
        except UniqueViolationError:
            existing = await connection.fetchrow(_SELECT, request.pricing_version_id)
            if existing is None:
                raise
            if not _row_matches_request(existing, request):
                raise PricingProvisionError("Pricing version ID already exists with conflicting immutable content") from None
            return "IDEMPOTENT_REPLAY", existing
        if inserted is None:
            raise PricingProvisionError("Pricing identity conflict")
        return "CREATED", inserted


def _local_target(raw_url: str) -> None:
    parsed = urlsplit(raw_url)
    database = parsed.path.lstrip("/")
    if parsed.scheme not in {"postgres", "postgresql"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise PricingProvisionError("This checkpoint permits disposable loopback PostgreSQL targets only")
    if not database.startswith("jous_pricing_disposable_"):
        raise PricingProvisionError("Dedicated jous_pricing_disposable_ database required")


async def _run(request_path: str) -> int:
    raw_url = os.environ.get(DATABASE_URL_ENV, "")
    if not raw_url:
        raise PricingProvisionError(f"{DATABASE_URL_ENV} is required")
    _local_target(raw_url)
    if request_path == "-":
        if sys.stdin.isatty():
            raise PricingProvisionError("Request JSON must be piped explicitly to the operator command")
        payload = json.load(sys.stdin)
    else:
        with open(request_path, "r", encoding="utf-8") as request_file:
            payload = json.load(request_file)
    request = PricingProvisionRequest.from_mapping(payload)
    from asyncpg import connect
    connection = await connect(raw_url, server_settings={"application_name": "jous_route_pricing_control_plane"})
    try:
        outcome, row = await provision_pricing(connection, request)
        print(json.dumps({"result": outcome, "pricing_version_id": row["pricing_version_id"],
                          "route_id": row["route_id"], "route_version": row["route_version"],
                          "pricing_status": row["pricing_status"]}, sort_keys=True))
    finally:
        await connection.close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Operator-only V1.3 route pricing provisioner (loopback disposable DB only)")
    parser.add_argument("request_json", help="Reviewed V1.3 pricing request JSON file, or - to read explicit piped JSON")
    parser.add_argument("--confirm-provisioning", action="store_true",
                        help="Confirm this explicit control-plane insert into a disposable local pricing authority")
    args = parser.parse_args()
    if not args.confirm_provisioning:
        parser.error("--confirm-provisioning is required")
    try:
        return asyncio.run(_run(args.request_json))
    except Exception:
        print("Pricing provisioning rejected; inspect reviewed request and target without exposing connection details.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
