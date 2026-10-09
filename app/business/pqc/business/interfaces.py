"""Main-frozen service ABI for P06/P07, independent of FastAPI Request objects."""

from __future__ import annotations

from dataclasses import dataclass

from tools.contracts.errors import ContractError


@dataclass(frozen=True, slots=True)
class ControlActor:
    user_id: str
    authenticated: bool

    def require_authenticated(self) -> str:
        if self.authenticated is not True or not isinstance(self.user_id, str) or not self.user_id:
            raise ContractError("UNAUTHORIZED", "authenticated control actor is required")
        return self.user_id
