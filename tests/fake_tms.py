"""Configurable Fake Dellivery TMS server (FastAPI ASGI app) for deterministic tests and evals."""

from __future__ import annotations

import json
import random
import re
import time
import uuid
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from app.dates import IST, now_ist

VALID_PINCODE_RE = re.compile(r"^[1-9]\d{5}$")
UNSERVICEABLE_PINCODES = {"999999", "000000", "400999", "110999", "560999"}


class FakeTMSState:
    def __init__(
        self,
        *,
        seed_path: Path | None = None,
        rate_limit_per_min: int = 30,
        random_500_rate: float = 0.0,
        drop_write_response_rate: float = 0.0,
        drop_next_write_once: bool = False,
        seed_limit: int | None = None,
        rng_seed: int = 42,
    ):
        self.rate_limit_per_min = rate_limit_per_min
        self.random_500_rate = random_500_rate
        self.drop_write_response_rate = drop_write_response_rate
        self.drop_next_write_once = drop_next_write_once
        self.rng = random.Random(rng_seed)

        self.tenants: dict[str, str] = {"test-key": "default"}
        self.ndrs_by_tenant: dict[str, list[dict[str, Any]]] = {"default": []}
        self.shipments_by_tenant: dict[str, dict[str, dict[str, Any]]] = {"default": {}}
        self.idempotency_store: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.write_counts: dict[tuple[str, str, str], int] = {}
        self.request_log: list[dict[str, Any]] = []
        self.rate_windows: dict[str, deque[float]] = {}
        self.webhooks: dict[str, list[str]] = {}
        self.ref_now: datetime | None = None

        if seed_path and seed_path.exists():
            self.seed_from_jsonl("default", seed_path, limit=seed_limit)

    def seed_from_jsonl(self, tenant: str, path: Path, limit: int | None = None) -> None:
        ndrs: list[dict[str, Any]] = []
        ships: dict[str, dict[str, Any]] = {}
        with path.open("r", encoding="utf-8") as fh:
            for idx, line in enumerate(fh):
                if limit is not None and idx >= limit:
                    break
                if not line.strip():
                    continue
                ev = json.loads(line)
                ev.setdefault("status", "open")
                ndrs.append(ev)
                ships[ev["awb"]] = _shipment_from_ndr(ev)
        self.ndrs_by_tenant[tenant] = ndrs
        self.shipments_by_tenant[tenant] = ships

    def add_ndr(self, tenant: str, ndr: dict[str, Any]) -> None:
        ndr.setdefault("status", "open")
        self.ndrs_by_tenant.setdefault(tenant, []).append(ndr)
        self.shipments_by_tenant.setdefault(tenant, {})[ndr["awb"]] = _shipment_from_ndr(ndr)


def _shipment_from_ndr(ndr: dict[str, Any]) -> dict[str, Any]:
    return {
        "awb": ndr["awb"],
        "ndr_id": ndr["ndr_id"],
        "brand": ndr.get("brand", "Unknown"),
        "status": "ndr_open",
        "payment_mode": ndr.get("payment_mode", "COD"),
        "cod_amount": ndr.get("cod_amount", 0),
        "address": dict(ndr.get("address") or {}),
        "reattempt": None,
        "opted_out": False,
        "rto_confirmed": False,
        "timeline": [
            {
                "event": "ndr_created",
                "reason_code": ndr.get("reason_code"),
                "at": ndr.get("attempted_at"),
            }
        ],
    }


def build_fake_tms_app(state: FakeTMSState) -> FastAPI:
    app = FastAPI(title="Fake Dellivery TMS")

    def _auth(authorization: str | None) -> str:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing Bearer key")
        key = authorization.split(" ", 1)[1].strip()
        tenant = state.tenants.get(key)
        if not tenant:
            raise HTTPException(status_code=401, detail="Invalid API key")
        return tenant

    def _check_rate_and_flakiness(api_key: str, endpoint: str, *, is_write: bool = False) -> None:
        now = time.monotonic()
        dq = state.rate_windows.setdefault(api_key, deque())
        while dq and dq[0] <= now - 60.0:
            dq.popleft()
        if len(dq) >= state.rate_limit_per_min:
            raise HTTPException(
                status_code=429,
                detail={"error": {"code": "RATE_LIMITED", "message": "30 req/min limit"}},
                headers={"Retry-After": "1"},
            )
        dq.append(now)
        state.request_log.append({"endpoint": endpoint, "is_write": is_write, "at": now})

        if state.random_500_rate > 0 and state.rng.random() < state.random_500_rate:
            raise HTTPException(status_code=500, detail={"error": {"code": "INTERNAL", "message": "Flaky 500"}})

    def _should_drop_after_write() -> bool:
        if state.drop_next_write_once:
            state.drop_next_write_once = False
            return True
        if state.drop_write_response_rate > 0 and state.rng.random() < state.drop_write_response_rate:
            return True
        return False

    @app.get("/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    @app.post("/v1/sandbox/tenants")
    async def create_tenant(body: dict[str, Any]) -> dict[str, str]:
        name = str(body.get("name") or f"tenant-{uuid.uuid4().hex[:6]}")
        key = f"tms_key_{uuid.uuid4().hex[:12]}"
        state.tenants[key] = name
        state.ndrs_by_tenant.setdefault(name, list(state.ndrs_by_tenant.get("default", [])))
        state.shipments_by_tenant.setdefault(
            name, {k: json.loads(json.dumps(v)) for k, v in state.shipments_by_tenant.get("default", {}).items()}
        )
        return {"tenant": name, "api_key": key}

    @app.post("/v1/sandbox/ndr")
    async def create_sandbox_ndr(
        body: dict[str, Any],
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        tenant = _auth(authorization)
        idx = len(state.ndrs_by_tenant.get(tenant, [])) + 1
        awb = str(body.get("awb") or f"DLVSBX{100000 + idx}")
        ndr = {
            "ndr_id": f"NDRSBX{idx:05d}",
            "awb": awb,
            "brand": body.get("brand", "Plum"),
            "reason_code": body.get("reason_code", "CUSTOMER_NOT_REACHABLE"),
            "courier_remark": body.get("courier_remark", "Phone switched off"),
            "attempt_no": int(body.get("attempt_no", 1)),
            "attempted_at": now_ist(state.ref_now).isoformat(),
            "payment_mode": "COD",
            "cod_amount": int(body.get("cod_amount", 699)),
            "customer": {
                "name": body.get("customer_name", "Asha Nair"),
                "phone": body.get("phone", "9876543210"),
                "preferred_language": body.get("language"),
            },
            "address": {
                "line1": "12 MG Road",
                "city": body.get("city", "Bengaluru"),
                "pincode": body.get("pincode", "560038"),
            },
            "items": [{"sku": "SKU001", "name": "Serum", "qty": 1}],
            "status": "open",
        }
        state.add_ndr(tenant, ndr)
        return ndr

    @app.get("/v1/ndr")
    async def get_ndr(
        status: str = Query(default="open"),
        page: int = Query(default=1, ge=1),
        per_page: int = Query(default=50, ge=1, le=100),
        awb: str | None = Query(default=None),
        authorization: str | None = Header(default=None),
    ) -> dict[str, Any]:
        tenant = _auth(authorization)
        api_key = authorization.split(" ", 1)[1].strip()
        _check_rate_and_flakiness(api_key, "GET /v1/ndr")
        all_ndrs = state.ndrs_by_tenant.get(tenant, [])
        if awb:
            matches = [n for n in all_ndrs if n["awb"] == awb]
            return {"items": matches, "page": 1, "next_page": None}
        filtered = [n for n in all_ndrs if n.get("status", "open") == status]
        start = (page - 1) * per_page
        end = start + per_page
        chunk = filtered[start:end]
        next_page = page + 1 if end < len(filtered) else None
        return {"items": chunk, "page": page, "per_page": per_page, "total": len(filtered), "next_page": next_page}

    @app.get("/v1/shipments/{awb}")
    async def get_shipment(awb: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        tenant = _auth(authorization)
        api_key = authorization.split(" ", 1)[1].strip()
        _check_rate_and_flakiness(api_key, f"GET /v1/shipments/{awb}")
        ship = state.shipments_by_tenant.get(tenant, {}).get(awb)
        if not ship:
            raise HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND", "message": "Unknown AWB"}})
        return ship

    @app.get("/v1/pincodes/{pincode}")
    async def get_pincode(pincode: str, authorization: str | None = Header(default=None)) -> dict[str, Any]:
        _auth(authorization)
        api_key = authorization.split(" ", 1)[1].strip()
        _check_rate_and_flakiness(api_key, f"GET /v1/pincodes/{pincode}")
        if not VALID_PINCODE_RE.match(pincode):
            raise HTTPException(status_code=400, detail={"error": {"code": "INVALID_PINCODE", "message": "Need 6 digits"}})
        serviceable = pincode not in UNSERVICEABLE_PINCODES
        return {"pincode": pincode, "serviceable": serviceable, "cod": serviceable}

    @app.post("/v1/webhooks")
    async def register_webhook(body: dict[str, Any], authorization: str | None = Header(default=None)) -> dict[str, Any]:
        tenant = _auth(authorization)
        api_key = authorization.split(" ", 1)[1].strip()
        _check_rate_and_flakiness(api_key, "POST /v1/webhooks")
        url = str(body.get("url", ""))
        state.webhooks.setdefault(tenant, []).append(url)
        return {"ok": True, "url": url}

    def _apply_write(
        tenant: str,
        api_key: str,
        awb: str,
        action: str,
        body: dict[str, Any],
        idempotency_key: str | None,
    ) -> JSONResponse:
        _check_rate_and_flakiness(api_key, f"POST /v1/shipments/{awb}/{action}", is_write=True)
        ship = state.shipments_by_tenant.get(tenant, {}).get(awb)
        if not ship:
            raise HTTPException(status_code=404, detail={"error": {"code": "NOT_FOUND", "message": "Unknown AWB"}})

        if idempotency_key and (tenant, awb, idempotency_key) in state.idempotency_store:
            cached = state.idempotency_store[(tenant, awb, idempotency_key)]
            if _should_drop_after_write():
                raise HTTPException(status_code=502, detail={"error": {"code": "BAD_GATEWAY", "message": "Dropped response"}})
            return JSONResponse(content=cached, status_code=200)

        if action == "reattempt":
            d_str = str(body.get("date", ""))
            slot = str(body.get("slot", ""))
            try:
                req_d = datetime.strptime(d_str, "%Y-%m-%d").date()
            except ValueError:
                raise HTTPException(status_code=400, detail={"error": {"code": "INVALID_DATE", "message": "Bad date"}})
            today = now_ist(state.ref_now).date()
            if req_d < today or req_d > today + timedelta(days=3) or req_d.weekday() == 6:
                raise HTTPException(status_code=400, detail={"error": {"code": "INVALID_DATE", "message": "Date outside rules"}})
            if slot not in {"morning", "afternoon", "evening"}:
                raise HTTPException(status_code=400, detail={"error": {"code": "INVALID_SLOT", "message": "Bad slot"}})
            ship["status"] = "reattempt_scheduled"
            ship["reattempt"] = {"date": d_str, "slot": slot, "note": body.get("note", "")}

        elif action == "address":
            pin = str(body.get("pincode", ""))
            if not VALID_PINCODE_RE.match(pin) or pin in UNSERVICEABLE_PINCODES:
                raise HTTPException(status_code=400, detail={"error": {"code": "UNSERVICEABLE_PINCODE", "message": "Invalid pincode"}})
            ship["address"] = {
                "line1": body.get("line1", ""),
                "landmark": body.get("landmark", ""),
                "city": body.get("city", ""),
                "pincode": pin,
            }
            ship["status"] = "address_updated"

        elif action == "payment-mode":
            if body.get("mode") != "prepaid":
                raise HTTPException(status_code=400, detail={"error": {"code": "INVALID_MODE", "message": "Must be prepaid"}})
            ship["payment_mode"] = "PREPAID"
            ship["status"] = "prepaid_link_sent"

        elif action == "rto":
            ship["status"] = "rto_confirmed"
            ship["rto_confirmed"] = True

        elif action == "opt-out":
            ship["opted_out"] = True
            ship["status"] = "opted_out"

        ship["timeline"].append({"action": action, "payload": body, "at": now_ist(state.ref_now).isoformat()})
        for n in state.ndrs_by_tenant.get(tenant, []):
            if n["awb"] == awb:
                n["status"] = "closed"

        key_count = (tenant, awb, action)
        state.write_counts[key_count] = state.write_counts.get(key_count, 0) + 1
        resp_body = {"ok": True, "awb": awb, "action": action, "payload": body}
        if idempotency_key:
            state.idempotency_store[(tenant, awb, idempotency_key)] = resp_body

        if _should_drop_after_write():
            raise HTTPException(status_code=502, detail={"error": {"code": "BAD_GATEWAY", "message": "Applied write, lost response"}})
        return JSONResponse(content=resp_body, status_code=200)

    @app.post("/v1/shipments/{awb}/reattempt")
    async def post_reattempt(
        awb: str,
        request: Request,
        authorization: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> JSONResponse:
        tenant = _auth(authorization)
        api_key = authorization.split(" ", 1)[1].strip()
        body = await request.json()
        return _apply_write(tenant, api_key, awb, "reattempt", body, idempotency_key)

    @app.post("/v1/shipments/{awb}/address")
    async def post_address(
        awb: str,
        request: Request,
        authorization: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> JSONResponse:
        tenant = _auth(authorization)
        api_key = authorization.split(" ", 1)[1].strip()
        body = await request.json()
        return _apply_write(tenant, api_key, awb, "address", body, idempotency_key)

    @app.post("/v1/shipments/{awb}/payment-mode")
    async def post_payment_mode(
        awb: str,
        request: Request,
        authorization: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> JSONResponse:
        tenant = _auth(authorization)
        api_key = authorization.split(" ", 1)[1].strip()
        body = await request.json()
        return _apply_write(tenant, api_key, awb, "payment-mode", body, idempotency_key)

    @app.post("/v1/shipments/{awb}/rto")
    async def post_rto(
        awb: str,
        request: Request,
        authorization: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> JSONResponse:
        tenant = _auth(authorization)
        api_key = authorization.split(" ", 1)[1].strip()
        body = await request.json()
        return _apply_write(tenant, api_key, awb, "rto", body, idempotency_key)

    @app.post("/v1/shipments/{awb}/opt-out")
    async def post_opt_out(
        awb: str,
        request: Request,
        authorization: str | None = Header(default=None),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    ) -> JSONResponse:
        tenant = _auth(authorization)
        api_key = authorization.split(" ", 1)[1].strip()
        try:
            body = await request.json()
        except Exception:
            body = {}
        return _apply_write(tenant, api_key, awb, "opt-out", body, idempotency_key)

    return app


def make_fake_tms_http_client(state: FakeTMSState) -> httpx.AsyncClient:
    app = build_fake_tms_app(state)
    transport = httpx.ASGITransport(app=app)
    return httpx.AsyncClient(transport=transport, base_url="http://fake-tms.local")
