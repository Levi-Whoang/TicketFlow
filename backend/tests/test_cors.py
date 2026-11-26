"""CORS 中间件预检与响应头暴露测试。"""

from httpx import ASGITransport, AsyncClient

from app.config import PROJECT_ROOT, load_settings
from app.main import create_app


async def test_cors_allows_configured_frontend_origin_and_exposes_headers() -> None:
    """配置的前端来源允许跨域访问并暴露 X-Request-ID、Retry-After 等自定义头。"""
    settings = load_settings(PROJECT_ROOT / ".env.example")
    application = create_app(settings)

    async with AsyncClient(
        transport=ASGITransport(app=application),
        base_url="http://testserver",
    ) as client:
        preflight = await client.options(
            "/api/v1/tickets",
            headers={
                "Origin": "http://localhost:5173",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "Authorization,Content-Type,Idempotency-Key",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers.get("access-control-allow-origin") == "http://localhost:5173"
        allow_headers = (preflight.headers.get("access-control-allow-headers") or "").lower()
        assert "authorization" in allow_headers
        assert "idempotency-key" in allow_headers

        health = await client.get(
            "/health",
            headers={"Origin": "http://127.0.0.1:5173"},
        )
        assert health.status_code == 200
        assert health.headers.get("access-control-allow-origin") == "http://127.0.0.1:5173"
        exposed = (health.headers.get("access-control-expose-headers") or "").lower()
        assert "x-request-id" in exposed
        assert "retry-after" in exposed
        assert "x-cache" in exposed

        disallowed = await client.get(
            "/health",
            headers={"Origin": "https://evil.example.com"},
        )
        assert disallowed.status_code == 200
        assert "access-control-allow-origin" not in disallowed.headers
