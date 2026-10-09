"""Contract 1.0.0 errors; details must never contain credentials or key material."""
class ContractError(ValueError):
    def __init__(self, code: str, message: str, field: str | None = None):
        super().__init__(message)
        self.code = code
        self.field = field

    def as_dict(self):
        return {"error_code": self.code, "message": str(self), "field": self.field}
