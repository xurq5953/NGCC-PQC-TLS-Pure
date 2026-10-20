"""Count assertions at their execution sites."""

from __future__ import annotations

import json

from tools.contracts.errors import ContractError


class Checks:
    def __init__(self):
        self.assertions = 0

    def check(self, value, message="assertion failed"):
        self.assertions += 1
        if not value:
            raise AssertionError(message)

    def equal(self, left, right, message="values differ"):
        self.check(left == right, message)

    def rejects(self, operation, code=None):
        self.assertions += 1
        try:
            operation()
        except ContractError as error:
            if code and error.code != code:
                raise AssertionError(f"Expected {code}, received {error.code}") from error
        else:
            raise AssertionError("Expected a contract error")

    async def rejects_async(self, operation, code=None):
        self.assertions += 1
        try:
            await operation()
        except ContractError as error:
            if code and error.code != code:
                raise AssertionError(f"Expected {code}, received {error.code}") from error
        else:
            raise AssertionError("Expected a contract error")

    def report(self, gate):
        print(json.dumps(dict(gate=gate, status="PASS", assertions=self.assertions)))
