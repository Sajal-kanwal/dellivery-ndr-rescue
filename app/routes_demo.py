"""Public showcase endpoints and authenticated console demo seeding routes."""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI
from pydantic import BaseModel

from app.config import get_settings
from app.demo import (
    DEMO_SCENARIOS,
    UNSERVICEABLE_DEMO_PINCODES,
    launch_demo_scenario,
    list_brands_meta,
    seed_demo_showcase,
)
from app.metrics import compute_metrics


class DemoLaunchRequest(BaseModel):
    scenario_id: str | None = None
    brand: str | None = None
    reason_code: str | None = None
    language: str | None = None
    cod_amount: int | None = None


class DemoSeedRequest(BaseModel):
    reset: bool = False


VERIFIED_BENCHMARK: dict[str, Any] = {
    "sample_eval_accuracy": "300 / 300 (100%)",
    "adversarial_suite": "13 / 13 passed",
    "unit_test_suite": "20 / 20 passed",
    "provisional_cost_per_rescue_inr": 1.12,
    "tms_rate_limit_cap_rpm": 28,
    "failure_rate_pct": 18,
    "rto_loss_range_inr": "150-200",
    "d2c_brands_served": 2000,
    "rto_baseline_pct": 31,
    "rto_target_pct": 24,
}


def register_demo_routes(app: FastAPI, get_session: Any, require_console_auth: Any) -> None:
    """Attach showcase scenarios, live sandbox launch, overview metrics, and demo seeder."""

    @app.get("/api/demo/scenarios")
    async def get_demo_scenarios() -> dict[str, Any]:
        return {
            "scenarios": DEMO_SCENARIOS,
            "brands": list_brands_meta(),
            "unserviceable_test_pincodes": sorted(UNSERVICEABLE_DEMO_PINCODES),
        }

    @app.post("/api/demo/launch")
    async def post_demo_launch(req: DemoLaunchRequest, session=Depends(get_session)) -> dict[str, Any]:
        ref_now = getattr(app.state, "ref_now", None)
        return await launch_demo_scenario(
            session,
            scenario_id=req.scenario_id,
            brand=req.brand,
            reason_code=req.reason_code,
            language=req.language,
            cod_amount=req.cod_amount,
            ref_now=ref_now,
        )

    @app.get("/api/overview")
    async def get_overview(session=Depends(get_session)) -> dict[str, Any]:
        live_metrics = await compute_metrics(session)
        settings = get_settings()
        return {
            "live": live_metrics,
            "benchmark": VERIFIED_BENCHMARK,
            "brands": list_brands_meta(),
            "eval_hooks_enabled": settings.eval_hooks,
        }

    @app.get("/api/console/session-info")
    async def get_console_session_info() -> dict[str, Any]:
        settings = get_settings()
        return {"using_dev_default_password": settings.console_password == "dellivery-ops-dev"}

    @app.post("/api/console/demo-seed", dependencies=[Depends(require_console_auth)])
    async def post_console_demo_seed(
        req: DemoSeedRequest | None = None,
        session=Depends(get_session),
    ) -> dict[str, Any]:
        reset = req.reset if req is not None else False
        ref_now = getattr(app.state, "ref_now", None)
        return await seed_demo_showcase(session, reset=reset, ref_now=ref_now)
