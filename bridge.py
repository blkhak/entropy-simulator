"""웹 화면과 시뮬레이션을 잇는 요청 처리기.

같은 코드를 두 곳에서 쓴다.
- app.py (Flask): PC 에서 서버로 실행할 때
- worker.js (Pyodide): GitHub Pages 처럼 서버 없이 브라우저 안에서 Python 을 실행할 때

handle(path, body_json) 은 JSON 문자열을 받아 JSON 문자열을 돌려준다.
"""
from __future__ import annotations

import json
import uuid

from simulation import Params, Simulation, compare_dimensions

_sims: dict[str, Simulation] = {}
MAX_SIMS = 50


class NotFound(Exception):
    pass


def _get(sim_id: str) -> Simulation:
    sim = _sims.get(sim_id)
    if sim is None:
        raise NotFound("simulation not found")
    return sim


def new_sim(body: dict) -> dict:
    sim = Simulation(Params.from_dict(body))
    sim_id = uuid.uuid4().hex
    if len(_sims) >= MAX_SIMS:
        _sims.pop(next(iter(_sims)))
    _sims[sim_id] = sim
    return {"id": sim_id, **sim.snapshot(include_history=True)}


def step(sim_id: str, body: dict) -> dict:
    sim = _get(sim_id)
    steps = max(1, min(int(body.get("steps", 1)), 200))
    sim.step(steps)
    snap = sim.snapshot()
    snap["new_history"] = sim.history[-steps:]  # 이번에 새로 생긴 기록만
    return snap


def reverse(sim_id: str) -> dict:
    sim = _get(sim_id)
    sim.reverse()
    return {"ok": True, "t": sim.t}


def compare(body: dict) -> dict:
    body = dict(body)
    steps = max(50, min(int(body.pop("steps", 500)), 2000))
    phi = max(0.0, min(float(body.pop("phi", 0.0)), 0.2))
    bins = max(2, min(int(body.pop("bins", 10)), 20))
    trials = max(1, min(int(body.pop("trials", 1)), 100))
    dims = sorted({int(d) for d in body.pop("dims", [2, 3, 4]) if 2 <= int(d) <= 5}) or [2, 3, 4]
    body["n"] = max(10, min(int(body.get("n", 100)), 3000))
    return compare_dimensions(body, steps=steps, bins=bins, phi=phi, dims=tuple(dims), trials=trials)


def dispatch(path: str, body: dict) -> dict:
    """'api/new', 'api/<id>/step', 'api/<id>/reverse', 'api/compare', 'api/ping'."""
    parts = [p for p in path.split("/") if p]
    if parts and parts[0] == "api":
        parts = parts[1:]
    if parts == ["ping"]:
        return {"ok": True}
    if parts == ["new"]:
        return new_sim(body)
    if parts == ["compare"]:
        return compare(body)
    if len(parts) == 2 and parts[1] == "step":
        return step(parts[0], body)
    if len(parts) == 2 and parts[1] == "reverse":
        return reverse(parts[0])
    raise NotFound(f"unknown path: {path}")


def handle(path: str, body_json: str) -> str:
    """Pyodide 에서 부르는 입구. 오류도 JSON 으로 돌려준다."""
    try:
        return json.dumps(dispatch(path, json.loads(body_json or "{}")))
    except NotFound as e:
        return json.dumps({"error": str(e), "status": 404})
    except Exception as e:  # noqa: BLE001  화면에 오류를 보여 주기 위해
        return json.dumps({"error": f"{type(e).__name__}: {e}", "status": 500})
