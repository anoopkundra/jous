"""Server-only credential binding for the pinned Hugging Face route."""
from __future__ import annotations

from typing import Mapping

from pydantic import SecretStr

from jous_supply.contracts import ResolvedSupplierCredential, RouteUnavailable
from jous_supply.registry import HF_ROUTE


class HuggingFaceCredentialResolver:
    """Resolve one configured HF secret only for its exact authorized account."""

    def __init__(self, token: SecretStr | None, credential_authority_ref: str | None):
        self._token = token
        self._credential_authority_ref = credential_authority_ref

    async def resolve(self, authority: Mapping[str, object]) -> ResolvedSupplierCredential:
        if (not isinstance(authority, Mapping) or
                authority.get("route_id") != HF_ROUTE.route_id or
                authority.get("route_version") != 1 or
                authority.get("supplier_id") != HF_ROUTE.supplier_id or
                authority.get("underlying_provider") != HF_ROUTE.underlying_provider or
                not self._credential_authority_ref or
                authority.get("credential_authority_ref") != self._credential_authority_ref or
                self._token is None):
            raise RouteUnavailable("Supplier credential authority is unavailable")
        # Settings validates header-safe syntax. Never include the value in an
        # exception or diagnostic; it crosses this boundary only as a secret.
        return ResolvedSupplierCredential(
            self._credential_authority_ref,
            HF_ROUTE.supplier_id,
            HF_ROUTE.underlying_provider,
            self._token.get_secret_value(),
        )
