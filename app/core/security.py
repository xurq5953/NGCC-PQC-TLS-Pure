"""Method-scoped read quotas without changing Guard's other security checks."""

from guard.middleware import SecurityMiddleware as GuardSecurityMiddleware
from guard_core.core.checks.implementations.rate_limit import RateLimitCheck
from guard_core.protocols.request_protocol import GuardRequest
from guard_core.protocols.response_protocol import GuardResponse
from starlette.routing import compile_path


class ReadRateLimitCheck(RateLimitCheck):
    async def _check_global_rate_limit(self, request: GuardRequest, client_ip: str) -> GuardResponse | None:
        """GET template declarations replace the global bucket for that read only.

        Plain path declarations retain Guard's original additive behavior. The
        template itself is the bucket key, so changing IDs cannot evade quotas.
        """
        if request.method == "GET":
            for key, (limit, window) in self.config.endpoint_rate_limits.items():
                if key.startswith("GET /") and compile_path(key[4:])[0].fullmatch(request.url_path):
                    return await self._apply_rate_limit_check(
                        request,
                        client_ip,
                        limit,
                        window,
                        "dynamic_rule_violation",
                        {"reason": "Read endpoint rate limit exceeded", "endpoint": key, "rate_limit": limit, "window": window},
                        endpoint_path=key,
                    )
        return await super()._check_global_rate_limit(request, client_ip)


class SecurityMiddleware(GuardSecurityMiddleware):
    def _build_security_pipeline(self) -> None:
        super()._build_security_pipeline()
        if self.security_pipeline is None:
            raise RuntimeError("Guard did not initialize its security pipeline")
        for index, check in enumerate(self.security_pipeline.checks):
            if isinstance(check, RateLimitCheck):
                self.security_pipeline.checks[index] = ReadRateLimitCheck(self)
                return
        raise RuntimeError("Guard rate-limit check is missing")
