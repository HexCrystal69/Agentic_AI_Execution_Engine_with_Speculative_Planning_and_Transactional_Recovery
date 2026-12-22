"""Seed a temporary E2E test tenant/admin in PostgreSQL and print JSON to stdout."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import uuid

from agent_engine.auth.service import AuthService
from agent_engine.core.config import Settings
from agent_engine.state.database import build_async_engine, build_session_factory


async def main() -> None:
    db_url = os.environ["DATABASE_URL"]
    email = os.environ.get("SEED_EMAIL", f"e2e-{uuid.uuid4().hex[:6]}@local.test")
    pw = os.environ.get("SEED_PW", f"E2e!{secrets.token_hex(10)}")
    tenant = os.environ.get("SEED_TENANT", f"e2e-{uuid.uuid4().hex[:6]}")
    engine = build_async_engine(db_url)
    try:
        async with build_session_factory(engine)() as s:
            cfg = Settings(
                app_env="test",
                secret_key=secrets.token_hex(24),
                approval_hmac_key=secrets.token_hex(24),
                database_url=db_url,
            )
            await AuthService(s, cfg).register_tenant_admin(
                tenant_name=tenant, email=email, password=pw
            )
            await s.commit()
        print(json.dumps({"seeded": True, "tenant": tenant}))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
