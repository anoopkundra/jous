"""Server-only credential binding for the Vercel AI Gateway offline fixture."""
from __future__ import annotations

from collections.abc import Mapping

from pydantic import SecretStr

from jous_supply.contracts import ResolvedSupplierCredential, RouteUnavailable
from jous_supply.vercel_gateway import VERCEL_GATEWAY_OFFLINE_ROUTE


class VercelGatewayCredentialResolver:
    """Resolve a configured gateway key only for the exact authorized fixture."""

    def __init__(self, token: SecretStr | None, credential_authority_ref: str | None):
        self._token = token
        self._credential_authority_ref = credential_authority_ref

    async def resolve(self, authority: Mapping[str, object]) -> ResolvedSupplierCredential:
        route = VERCEL_GATEWAY_OFFLINE_ROUTE
        if (not isinstance(authority, Mapping) or
                authority.get("route_id") != route.route_id or
                authority.get("route_version") != 1 or
                authority.get("supplier_id") != route.supplier_id or
                authority.get("underlying_provider") != route.underlying_provider or
                not self._credential_authority_ref or
                authority.get("credential_authority_ref") != self._credential_authority_ref or
                self._token is None):
            raise RouteUnavailable("Supplier credential authority is unavailable")
        return ResolvedSupplierCredential(
            self._credential_authority_ref,
            route.supplier_id,
            route.underlying_provider,
            self._token.get_secret_value(),
        )
