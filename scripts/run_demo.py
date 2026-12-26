"""Local interactive demo runner: starts FakeTMS + Dellivery NDR Rescue seeded with pilot dataset samples."""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import uvicorn

from app.main import create_app
from app.agent.flow import open_conversation_for_ndr
from app.tms import PerKeyRateLimiter, TMSClient
from tests.fake_tms import FakeTMSState, make_fake_tms_http_client

ROOT = Path(__file__).resolve().parent.parent
NDR_DATASET = ROOT / "1797841775583-dellivery_pack_v1.1" / "ndr_events.jsonl"


async def _noop_sleep(_: float) -> None:
    return None


async def _seed_demo(app, ndrs: list[dict]) -> list[tuple[str, str, str]]:
    links = []
    async with app.state.session_factory() as session:
        for ndr in ndrs:
            conv, _ = await open_conversation_for_ndr(session, ndr, tenant="default")
            links.append((ndr["awb"], ndr["reason_code"], f"/chat/{conv.chat_token}"))
    return links


def main() -> None:
    os.environ.setdefault("EVAL_HOOKS", "1")
    os.environ.setdefault("CONSOLE_PASSWORD", "dellivery-ops-dev")

    state = FakeTMSState(seed_path=NDR_DATASET, seed_limit=50, rate_limit_per_min=200, random_500_rate=0.05)
    tms_client = TMSClient(
        http_client=make_fake_tms_http_client(state),
        rate_limiter=PerKeyRateLimiter(max_per_minute=200, poll_cap_per_minute=200, sleep_fn=_noop_sleep),
        sleep_fn=_noop_sleep,
        jitter_fn=lambda a, b: 0.0,
    )
    app = create_app(
        database_url="sqlite+aiosqlite:///./dellivery_demo.db",
        tms_client=tms_client,
        start_background_loop=True,
    )
    app.state.tenant_keys["default"] = "test-key"

    sample_ndrs = [json.loads(line) for idx, line in enumerate(NDR_DATASET.open("r", encoding="utf-8")) if idx < 15]
    config = uvicorn.Config(app, host="127.0.0.1", port=8000, log_level="info")
    server = uvicorn.Server(config)

    async def runner() -> None:
        async with app.router.lifespan_context(app):
            links = await _seed_demo(app, sample_ndrs)
            print("\n=== Dellivery NDR Rescue Demo Ready ===")
            print("Ops Console: http://127.0.0.1:8000/console  (password: dellivery-ops-dev)")
            for awb, reason, url in links[:6]:
                print(f"  Chat ({reason}): http://127.0.0.1:8000{url}  [AWB {awb}]")
            print("Press Ctrl+C to stop.\n")
            await server.serve()

    asyncio.run(runner())


if __name__ == "__main__":
    main()
