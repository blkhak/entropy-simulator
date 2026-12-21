"""D차원(2~5차원) 상자 안의 기체 입자 시뮬레이션과 엔트로피 계산.

상자 [0, 1]^D 의 각 축을 grid 칸으로 나누어(거친 입자화, coarse-graining)
grid^D 개의 칸에 들어 있는 입자 수로 엔트로피를 계산한다.

- 깁스/섀넌 엔트로피:  S = -sum p_i ln p_i            (p_i = n_i / N)
- 볼츠만 엔트로피:     S = ln W,  W = N! / prod(n_i!)
- 축별 엔트로피:       한 축으로만 본 분포의 엔트로피 (어느 방향으로 퍼졌는지)
- 혼합 엔트로피(두 기체): 칸마다 -sum x_s ln x_s 를 입자 수로 가중 평균
"""
from __future__ import annotations

from dataclasses import dataclass, field
from itertools import product
from math import gamma, log, sqrt

import numpy as np

INITIAL_STATES = ("left", "corner", "center", "mixing", "uniform")
MIN_DIM, MAX_DIM = 2, 5
MAX_CELLS = 100_000           # grid^D 의 상한
DEFAULT_GRID = {2: 10, 3: 6, 4: 4, 5: 3}
BRUTE_FORCE_N = 150          # 이 이하면 충돌 후보로 모든 쌍을 본다


def max_grid(dim: int) -> int:
    """grid^dim 이 MAX_CELLS 를 넘지 않는 가장 큰 grid (최대 40)."""
    g = int(round(MAX_CELLS ** (1 / dim)))
    while g ** dim > MAX_CELLS:
        g -= 1
    return min(g, 40)


@dataclass
class Params:
    n: int = 800              # 입자 수
    dim: int = 2              # 공간 차원 D
    grid: int = 10            # 축마다 칸 수 (전체 칸 = grid^D)
    speed: float = 0.004      # 한 스텝당 평균 이동 거리 (상자 한 변 = 1)
    dt: float = 1.0
    noise: float = 0.0        # 브라운 운동 세기 (0 이면 완전 결정론적)
    initial: str = "left"     # 초기 상태
    radius: float = 0.0       # 입자 반지름. 0 이면 입자끼리 충돌하지 않음 (이상기체)
    seed: int | None = None

    @classmethod
    def from_dict(cls, d: dict) -> "Params":
        p = cls()
        p.n = int(np.clip(int(d.get("n", p.n)), 10, 5000))
        p.dim = int(np.clip(int(d.get("dim", p.dim)), MIN_DIM, MAX_DIM))
        p.grid = int(np.clip(int(d.get("grid", DEFAULT_GRID[p.dim])), 2, max_grid(p.dim)))
        p.speed = float(np.clip(float(d.get("speed", p.speed)), 0.0005, 0.03))
        p.noise = float(np.clip(float(d.get("noise", p.noise)), 0.0, 1.0))
        init = d.get("initial", p.initial)
        p.initial = init if init in INITIAL_STATES else "left"
        p.radius = float(np.clip(float(d.get("radius", p.radius)), 0.0, 0.25))
        seed = d.get("seed")
        p.seed = int(seed) if seed not in (None, "") else None
        return p


def mean_chi(dim: int) -> float:
    """표준정규 성분 dim 개로 된 벡터 길이의 평균 (카이 분포의 평균)."""
    return sqrt(2) * gamma((dim + 1) / 2) / gamma(dim / 2)


@dataclass
class Simulation:
    params: Params = field(default_factory=Params)

    def __post_init__(self) -> None:
        self.record = True   # False 면 스텝마다 엔트로피 기록을 건너뛴다 (차원 비교용)
        self.reset()

    # ------------------------------------------------------------------ 초기화
    def reset(self) -> None:
        p = self.params
        D, n = p.dim, p.n
        self.rng = np.random.default_rng(p.seed)
        self.species = np.zeros(n, dtype=np.int8)  # 0 = A(빨강), 1 = B(파랑)

        if p.initial == "left":            # 첫 번째 축으로만 절반에 몰림
            pos = self.rng.random((n, D))
            pos[:, 0] *= 0.5
        elif p.initial == "corner":        # 모든 축에서 [0, 0.2] 에 몰림
            pos = self.rng.random((n, D)) * 0.2
        elif p.initial == "center":
            pos = 0.5 + self.rng.normal(0, 0.04, (n, D))
        elif p.initial == "mixing":        # 첫 번째 축을 기준으로 두 기체가 나뉨
            pos = self.rng.random((n, D))
            pos[:, 0] *= 0.5
            half = n // 2
            pos[half:, 0] += 0.5
            self.species[half:] = 1
        else:  # uniform
            pos = self.rng.random((n, D))

        margin = max(p.radius, 1e-6)
        self.pos = np.clip(pos, margin, 1 - margin)
        # 맥스웰-볼츠만 분포: 성분마다 같은 정규분포 (에너지 등분배, 같은 온도).
        # sigma 는 2차원에서 평균 속력이 speed 가 되도록 정한다. 그래서 차원이 달라도
        # 축 하나의 움직임은 똑같고, 전체 속력은 고차원일수록 커진다.
        self.sigma = p.speed / mean_chi(2)
        self.mean_speed = self.sigma * mean_chi(D)
        self.vel = self.rng.normal(0, self.sigma, (n, D))

        # ln k! 표 (볼츠만 엔트로피를 빠르게 계산하기 위해)
        self._lnfact = np.concatenate([[0.0], np.cumsum(np.log(np.arange(1, n + 1)))])
        self._cells = p.grid ** D
        q, r = divmod(n, self._cells)
        self._lnW_max = float(self._lnfact[n] - (self._cells - r) * self._lnfact[q]
                              - r * self._lnfact[min(q + 1, n)])
        # 충돌 계산에 쓰는 이웃 셀 오프셋: 자기 자신 + 이웃의 절반 (각 쌍을 한 번만 보기 위해)
        self._offsets = [o for o in product((-1, 0, 1), repeat=min(D, 3))
                         if next((v for v in o if v != 0), 1) > 0]

        self.t = 0
        self.collisions = 0
        self.history: list[dict] = []
        self._record()

    # ------------------------------------------------------------------ 진행
    def step(self, steps: int = 1) -> None:
        p = self.params
        for _ in range(steps):
            if p.noise > 0:
                kick = self.rng.normal(0, p.noise * self.sigma, self.vel.shape)
                self.vel += kick
                # 평균 속력을 유지 (온도 일정)
                cur = np.sqrt((self.vel ** 2).sum(axis=1)).mean()
                self.vel *= (self.mean_speed / cur) if cur > 0 else 1.0
            self.pos += self.vel * p.dt
            # 벽과의 탄성 충돌 (반사). 입자 중심은 [r, 1 - r] 안에 머문다
            lo, hi = p.radius, 1 - p.radius
            low = self.pos < lo
            high = self.pos > hi
            self.pos[low] = 2 * lo - self.pos[low]
            self.pos[high] = 2 * hi - self.pos[high]
            self.vel[low | high] *= -1
            np.clip(self.pos, lo, hi, out=self.pos)  # 수치 오차 방어
            if p.radius > 0:
                self._collide()
            self.t += 1
            if self.record:
                self._record()

    def reverse(self) -> None:
        """모든 속도를 뒤집는다 (로슈미트의 시간 역전 역설 실험)."""
        self.vel *= -1

    # ------------------------------------------------------------------ 입자 간 충돌
    def _candidate_pairs(self) -> tuple[np.ndarray, np.ndarray]:
        """셀 목록(cell list)으로 서로 가까운 입자 쌍 후보를 찾는다.

        한 변이 2r 이상인 셀로 상자를 나누면 충돌 가능한 상대는 자기 셀과
        이웃 셀에만 있다. 각 이웃 쌍을 한 번씩만 보도록 오프셋의 절반만 쓴다.
        D가 커지면 이웃 셀이 3^D - 1 개로 늘어나므로, 셀은 앞의 최대 3개
        축으로만 나누고 나머지 축은 실제 거리 검사에서 걸러낸다.
        """
        pos_t = np.ascontiguousarray(self.pos.T)
        k = len(self._offsets[0])
        g = max(1, int(1 / (2 * self.params.radius)))
        cell = np.minimum((self.pos[:, :k] * g).astype(np.int64), g - 1)
        weights = g ** np.arange(k, dtype=np.int64)
        key = cell @ weights
        order = np.argsort(key, kind="stable")
        sorted_key = key[order]

        pi, pj = [], []
        for off in self._offsets:
            ncell = cell + np.asarray(off, dtype=np.int64)
            valid = ((ncell >= 0) & (ncell < g)).all(axis=1)
            idx = np.nonzero(valid)[0]
            nkey = ncell[idx] @ weights
            s = np.searchsorted(sorted_key, nkey, "left")
            cnt = np.searchsorted(sorted_key, nkey, "right") - s
            total = int(cnt.sum())
            if total == 0:
                continue
            i = np.repeat(idx, cnt)
            within = np.arange(total) - np.repeat(np.cumsum(cnt) - cnt, cnt)
            j = order[np.repeat(s, cnt) + within]
            if not any(off):
                keep = i < j      # 같은 셀 안에서는 (i, j) 쌍을 한 번만
                i, j = i[keep], j[keep]
            # 셀로 나누지 않은 나머지 축은 한 축씩 거리 2r 이내인지 먼저 거른다
            for ax in range(k, self.params.dim):
                col = pos_t[ax]
                near = np.abs(col[j] - col[i]) < 2 * self.params.radius
                i, j = i[near], j[near]
            pi.append(i)
            pj.append(j)
        if not pi:
            return np.empty(0, int), np.empty(0, int)
        return np.concatenate(pi), np.concatenate(pj)

    def _collide(self) -> None:
        """질량이 같은 초구(hypersphere)끼리의 완전 탄성 충돌.

        중심을 잇는 방향의 속도 성분만 서로 맞바꾼다. 운동량과 운동에너지가
        모두 보존된다. 서로 다가오는 쌍만 충돌시켜 겹친 입자가 붙지 않게 한다.
        """
        n = self.params.n
        reach2 = (2 * self.params.radius) ** 2
        pos_t = np.ascontiguousarray(self.pos.T)
        vel_t = np.ascontiguousarray(self.vel.T)
        if n <= BRUTE_FORCE_N:
            # 입자가 적으면 모든 쌍의 거리를 n×n 표로 한 번에 계산하는 편이 빠르다
            dist2 = np.zeros((n, n))
            approach = np.zeros((n, n))
            for k in range(self.params.dim):
                dp = pos_t[k][None, :] - pos_t[k][:, None]   # [a, b] = pos_b - pos_a
                dist2 += dp * dp
                approach += dp * (vel_t[k][None, :] - vel_t[k][:, None])
            hit = np.triu((dist2 < reach2) & (dist2 > 0) & (approach < 0), 1)
            i, j = np.nonzero(hit)
            if i.size == 0:
                return
            dist2 = dist2[i, j]
            d = self.pos[j] - self.pos[i]
        else:
            i, j = self._candidate_pairs()
            if i.size == 0:
                return
            # 축별로 연속된 (D, 쌍 수) 배열로 계산한다. (쌍 수, D) 배열을 짧은 축으로
            # 합치는 것보다 훨씬 빠르다.
            d_t = pos_t[:, j] - pos_t[:, i]
            dist2 = np.einsum("kp,kp->p", d_t, d_t)
            approach = np.einsum("kp,kp->p", d_t, vel_t[:, j] - vel_t[:, i])
            hit = (dist2 < reach2) & (dist2 > 0) & (approach < 0)
            if not hit.any():
                return
            i, j, dist2 = i[hit], j[hit], dist2[hit]
            d = d_t[:, hit].T
        # 한 입자가 여러 입자와 동시에 닿을 수 있다. 충격량을 한꺼번에 더하면
        # 에너지가 보존되지 않으므로, 입자가 겹치지 않는 쌍들끼리 묶어
        # 여러 차례(round)로 나누어 처리한다. 한 차례 안에서는 벡터 연산으로 계산한다.
        count = 0
        while i.size:
            dot = (d * (self.vel[j] - self.vel[i])).sum(axis=1)
            live = dot < 0            # 앞선 충돌로 이미 멀어지는 쌍은 제외
            i, j, d, dist2, dot = i[live], j[live], d[live], dist2[live], dot[live]
            if not i.size:
                break
            # 각 입자가 처음 등장하는 쌍만 고르면 입자가 겹치지 않는 묶음이 된다
            idx = np.arange(i.size)
            first = np.full(n, i.size)
            np.minimum.at(first, i, idx)
            np.minimum.at(first, j, idx)
            pick = (first[i] == idx) & (first[j] == idx)
            impulse = (dot[pick] / dist2[pick])[:, None] * d[pick]
            self.vel[i[pick]] += impulse
            self.vel[j[pick]] -= impulse
            count += int(pick.sum())
            rest = ~pick
            i, j, d, dist2 = i[rest], j[rest], d[rest], dist2[rest]
        self.collisions += count

    # ------------------------------------------------------------------ 엔트로피
    def cell_index(self, bins: int, pos: np.ndarray | None = None) -> np.ndarray:
        """각 좌표가 몇 번째 칸에 있는지. 입자 중심이 갈 수 있는 범위 [r, 1 - r] 를
        bins 개로 나눈다. (상자 전체를 나누면 반지름이 클 때 벽 쪽 칸이 늘 비어서
        엔트로피 최댓값에 도달할 수 없다.)"""
        r = self.params.radius
        pos = self.pos if pos is None else pos
        unit = (pos - r) / (1 - 2 * r)
        return np.clip((unit * bins).astype(np.int64), 0, bins - 1)

    def counts(self, mask: np.ndarray | None = None) -> np.ndarray:
        g = self.params.grid
        pos = self.pos if mask is None else self.pos[mask]
        idx = self.cell_index(g, pos)
        flat = idx @ (g ** np.arange(self.params.dim, dtype=np.int64))
        return np.bincount(flat, minlength=self._cells)

    @staticmethod
    def shannon(counts: np.ndarray) -> float:
        total = counts.sum()
        if total == 0:
            return 0.0
        p = counts[counts > 0] / total
        return float(-(p * np.log(p)).sum())

    def entropy(self) -> dict:
        p = self.params
        g, n = p.grid, p.n
        c = self.counts()
        s = max(self.shannon(c), 0.0)
        s_max = log(self._cells)
        lnw = float(self._lnfact[n] - self._lnfact[c[c > 1]].sum())

        # 축별(주변 분포) 엔트로피: 각 축 방향으로 얼마나 퍼졌는지
        idx = self.cell_index(g)
        s_axes = [self.shannon(np.bincount(idx[:, k], minlength=g)) / log(g) for k in range(p.dim)]

        out = {
            "t": self.t,
            "S": s,
            "S_max": s_max,
            "S_norm": s / s_max,
            "lnW": lnw,
            "lnW_max": self._lnW_max,
            "S_axes": s_axes,
            "left_fraction": float((self.pos[:, 0] < 0.5).mean()),
            "collisions": self.collisions,
        }
        if p.initial == "mixing":
            ca = self.counts(self.species == 0)
            cb = self.counts(self.species == 1)
            tot = ca + cb
            nz = tot > 0
            xa = ca[nz] / tot[nz]
            xb = cb[nz] / tot[nz]
            with np.errstate(divide="ignore", invalid="ignore"):
                h = -(np.where(xa > 0, xa * np.log(xa), 0) + np.where(xb > 0, xb * np.log(xb), 0))
            out["S_mix"] = float((tot[nz] / tot.sum() * h).sum())
            out["S_mix_max"] = log(2)
        return out

    def _record(self) -> None:
        self.history.append(self.entropy())
        if len(self.history) > 5000:
            self.history = self.history[-5000:]

    # ------------------------------------------------------------------ 직렬화
    def snapshot(self, include_history: bool = False) -> dict:
        data = {
            "params": self.params.__dict__,
            "cells": self._cells,
            "t": self.t,
            "pos": np.round(self.pos, 4).ravel().tolist(),
            "species": self.species.tolist() if self.params.initial == "mixing" else None,
            "entropy": self.history[-1],
        }
        if include_history:
            data["history"] = self.history
        return data


def ball_volume(dim: int, r: float) -> float:
    """D차원 공(초구)의 부피  pi^(D/2) / Gamma(D/2 + 1) * r^D."""
    return np.pi ** (dim / 2) / gamma(dim / 2 + 1) * r ** dim


def volume_fraction(n: int, dim: int, r: float) -> float:
    """입자들이 차지하는 부피 비율 phi = N * V_D(r)  (상자 부피 = 1)."""
    return n * ball_volume(dim, r)


def radius_for_fraction(n: int, dim: int, phi: float) -> float:
    """부피 비율이 phi 가 되는 반지름."""
    return (phi / (n * ball_volume(dim, 1.0))) ** (1 / dim)


def slab_metrics(sim: Simulation, bins: int) -> tuple[float, float | None]:
    """x1 축을 bins 개의 판(slab)으로 잘라 본 엔트로피.

    칸을 x1 방향으로만 나누므로 차원과 상관없이 칸 수가 같다. 그래서 서로 다른
    차원을 공정하게 비교할 수 있다. (grid^D 칸으로 나누면 고차원에서 칸이 입자
    수보다 많아져 엔트로피가 실제보다 낮게 나온다.)
    반환: (x1 방향 엔트로피 / ln bins, 혼합 엔트로피 / ln 2 또는 None)
    """
    idx = sim.cell_index(bins, sim.pos[:, 0])
    s_x1 = Simulation.shannon(np.bincount(idx, minlength=bins)) / log(bins)
    if sim.params.initial != "mixing":
        return s_x1, None
    ca = np.bincount(idx[sim.species == 0], minlength=bins).astype(float)
    cb = np.bincount(idx[sim.species == 1], minlength=bins).astype(float)
    tot = ca + cb
    nz = tot > 0
    xa, xb = ca[nz] / tot[nz], cb[nz] / tot[nz]
    with np.errstate(divide="ignore", invalid="ignore"):
        h = -(np.where(xa > 0, xa * np.log(xa), 0) + np.where(xb > 0, xb * np.log(xb), 0))
    return s_x1, float((tot[nz] / tot.sum() * h).sum() / log(2))


def equilibrium_reference(n: int, bins: int, mixing: bool, samples: int = 400,
                          seed: int = 12345) -> float:
    """완전히 무작위로 퍼진(평형) 상태에서 기대되는 엔트로피 값.

    입자가 유한하면 고르게 퍼져도 칸마다 개수가 흔들리므로 엔트로피가 최댓값
    (100%)보다 조금 낮게 나온다. 입자가 적을수록 그 차이가 크다.
    평형 상태를 여러 번 뽑아 평균한다.
    """
    rng = np.random.default_rng(seed)
    vals = []
    for _ in range(samples):
        idx = rng.integers(0, bins, n)
        if not mixing:
            vals.append(Simulation.shannon(np.bincount(idx, minlength=bins)) / log(bins))
            continue
        half = n // 2
        ca = np.bincount(idx[:half], minlength=bins).astype(float)
        cb = np.bincount(idx[half:], minlength=bins).astype(float)
        tot = ca + cb
        nz = tot > 0
        xa, xb = ca[nz] / tot[nz], cb[nz] / tot[nz]
        with np.errstate(divide="ignore", invalid="ignore"):
            h = -(np.where(xa > 0, xa * np.log(xa), 0) + np.where(xb > 0, xb * np.log(xb), 0))
        vals.append(float((tot[nz] / tot.sum() * h).sum() / log(2)))
    return float(np.mean(vals))


def _slab_entropy_batch(idx: np.ndarray, bins: int, species: np.ndarray | None) -> np.ndarray:
    """(실행 수, n) 칸 번호 → 실행마다 x1 방향 엔트로피 또는 혼합 엔트로피 (정규화)."""
    runs = idx.shape[0]
    offs = (np.arange(runs) * bins)[:, None]

    def count(mask=None):
        flat = (idx + offs) if mask is None else (idx + offs)[mask]
        return np.bincount(flat.ravel(), minlength=runs * bins).reshape(runs, bins).astype(float)

    def plogp(x):
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where(x > 0, x * np.log(x), 0.0)

    if species is None:
        c = count()
        p = c / c.sum(axis=1, keepdims=True)
        return -plogp(p).sum(axis=1) / log(bins)
    ca = count(np.broadcast_to(species == 0, idx.shape))
    cb = count(np.broadcast_to(species == 1, idx.shape))
    tot = ca + cb
    with np.errstate(divide="ignore", invalid="ignore"):
        xa = np.where(tot > 0, ca / tot, 0)
        xb = np.where(tot > 0, cb / tot, 0)
    h = -(plogp(xa) + plogp(xb))
    w = tot / tot.sum(axis=1, keepdims=True)
    return (w * h).sum(axis=1) / log(2)


def run_ensemble(base: dict, dim: int, trials: int, steps: int, bins: int,
                 radius: float) -> tuple[np.ndarray, int, float, float]:
    """같은 조건의 시뮬레이션 trials 개를 한꺼번에(배열 하나로) 돌린다.

    입자가 적을 때 반복 실행을 하나씩 돌리면 파이썬 오버헤드가 대부분이므로,
    (실행 수, 입자 수, D) 배열로 묶어 모든 실행을 동시에 계산한다.
    충돌은 같은 실행 안의 입자끼리만 일어난다 (실행마다 n×n 거리 표).
    반환: (실행 × 시간 엔트로피 배열, 총 충돌 수, 평균 속력, 실제 반지름)
    """
    seed0 = int(base.get("seed") or 0)
    sims = [Simulation(Params.from_dict(dict(base, dim=dim, grid=2, radius=radius,
                                             seed=seed0 + 1000 * k + dim)))
            for k in range(trials)]
    p = sims[0].params
    n, r = p.n, p.radius
    pos = np.stack([s.pos for s in sims])          # (B, n, D)
    vel = np.stack([s.vel for s in sims])
    species = sims[0].species if p.initial == "mixing" else None  # 실행마다 같은 배치
    mean_speed, sigma = sims[0].mean_speed, sims[0].sigma
    rng = np.random.default_rng(seed0 + dim)
    lo, hi = r, 1 - r
    reach2 = (2 * r) ** 2
    tri = np.triu(np.ones((n, n), dtype=bool), 1)
    B = trials

    def slab(pos_now):
        unit = (pos_now[:, :, 0] - r) / (1 - 2 * r)
        idx = np.clip((unit * bins).astype(np.int64), 0, bins - 1)
        return _slab_entropy_batch(idx, bins, species)

    # 이웃 목록(Verlet list): 거리 2r + skin 안의 쌍만 기억해 두고 매 스텝 그 쌍만 검사한다.
    # 마지막으로 목록을 만든 뒤 어떤 입자든 skin/2 이상 움직였을 수 있으면 다시 만든다.
    skin = max(r, 6 * mean_speed)
    cut2 = (2 * r + skin) ** 2
    flat_pos = pos.reshape(B * n, dim)     # pos, vel 과 메모리를 공유하는 뷰
    flat_vel = vel.reshape(B * n, dim)

    def build_neighbors():
        dist2 = np.zeros((B, n, n))
        for k in range(dim):
            pk = pos[:, :, k]
            dp = pk[:, None, :] - pk[:, :, None]
            dist2 += dp * dp
        b, i, j = np.nonzero((dist2 < cut2) & tri)
        return b * n + i, b * n + j        # 입자 번호를 실행 전체에서 고유하게

    if r > 0:
        nb_i, nb_j = build_neighbors()
        moved = np.zeros(B * n)

    out = np.empty((B, steps + 1))
    out[:, 0] = slab(pos)
    collisions = 0
    for t in range(1, steps + 1):
        if p.noise > 0:
            vel += rng.normal(0, p.noise * sigma, vel.shape)
            cur = np.sqrt((vel ** 2).sum(axis=2)).mean(axis=1, keepdims=True)
            vel *= np.where(cur > 0, mean_speed / cur, 1.0)[:, :, None]
        if r > 0:
            moved += np.sqrt(np.einsum("pk,pk->p", flat_vel, flat_vel))
        pos += vel
        low, high = pos < lo, pos > hi
        pos[low] = 2 * lo - pos[low]
        pos[high] = 2 * hi - pos[high]
        vel[low | high] *= -1
        np.clip(pos, lo, hi, out=pos)

        if r > 0:
            if 2 * moved.max() > skin:
                nb_i, nb_j = build_neighbors()
                moved[:] = 0
            d = flat_pos[nb_j] - flat_pos[nb_i]
            d2 = np.einsum("pk,pk->p", d, d)
            app = np.einsum("pk,pk->p", d, flat_vel[nb_j] - flat_vel[nb_i])
            hit = (d2 < reach2) & (d2 > 0) & (app < 0)
            if hit.any():
                gi, gj, d, d2 = nb_i[hit], nb_j[hit], d[hit], d2[hit]
                while gi.size:   # 입자가 겹치지 않는 쌍끼리 차례로 처리 (에너지 보존)
                    dot = (d * (flat_vel[gj] - flat_vel[gi])).sum(axis=1)
                    live = dot < 0
                    gi, gj, d, d2, dot = gi[live], gj[live], d[live], d2[live], dot[live]
                    if not gi.size:
                        break
                    order = np.arange(gi.size)
                    first = np.full(B * n, gi.size)
                    np.minimum.at(first, gi, order)
                    np.minimum.at(first, gj, order)
                    pick = (first[gi] == order) & (first[gj] == order)
                    imp = (dot[pick] / d2[pick])[:, None] * d[pick]
                    flat_vel[gi[pick]] += imp
                    flat_vel[gj[pick]] -= imp
                    collisions += int(pick.sum())
                    rest = ~pick
                    gi, gj, d, d2 = gi[rest], gj[rest], d[rest], d2[rest]
        out[:, t] = slab(pos)
    return out, collisions, mean_speed, r


BATCH_LIMIT = 3_000_000    # 실행 수 × n² 이 이보다 작으면 한꺼번에 계산


def compare_dimensions(base: dict, steps: int = 500, bins: int = 10, phi: float = 0.0,
                       dims: tuple[int, ...] = (2, 3, 4), trials: int = 1) -> dict:
    """같은 조건(입자 수, 온도, 초기 상태, 칸 나누기)으로 차원만 바꿔 돌린다.

    - 엔트로피는 x1 축을 bins 개의 판으로 잘라 잰다 (차원과 무관하게 칸 수가 같음).
      혼합 상태면 혼합 엔트로피 / ln 2, 아니면 x1 방향 엔트로피 / ln bins.
    - trials 번 다른 난수로 반복해 평균과 표준편차를 낸다. 입자가 적으면
      한 번의 결과는 많이 흔들리므로 평균을 봐야 경향이 보인다.
    - phi > 0 이면 입자끼리 충돌시키되, 차원마다 반지름을 조절해 입자가 차지하는
      부피 비율(밀도)을 phi 로 똑같이 맞춘다. 같은 반지름을 쓰면 고차원일수록
      공간이 비어서 충돌이 거의 일어나지 않기 때문이다.
    """
    n = int(base.get("n", 100))
    mixing = base.get("initial") == "mixing"
    seed0 = int(base.get("seed") or 0)
    out = {
        "metric": "mix" if mixing else "x1",
        "bins": bins,
        "n": n,
        "trials": trials,
        "steps": steps,
        "equilibrium": equilibrium_reference(n, bins, mixing),
        "dims": {},
    }
    for dim in dims:
        radius = radius_for_fraction(n, dim, phi) if phi > 0 else 0.0
        if radius == 0 or trials * n * n <= BATCH_LIMIT:
            runs, collisions, mean_speed, radius = run_ensemble(base, dim, trials, steps, bins, radius)
        else:  # 입자가 많으면 실행을 하나씩 (셀 목록으로 충돌 계산)
            runs = np.empty((trials, steps + 1))
            collisions = 0
            for k in range(trials):
                cfg = dict(base, dim=dim, grid=2, radius=radius, seed=seed0 + 1000 * k + dim)
                sim = Simulation(Params.from_dict(cfg))
                sim.record = False
                for t in range(steps + 1):
                    if t:
                        sim.step(1)
                    s_x1, s_mix = slab_metrics(sim, bins)
                    runs[k, t] = s_mix if mixing else s_x1
                collisions += sim.collisions
            mean_speed, radius = sim.mean_speed, sim.params.radius
        # 평균 자유 행로: 입자 하나가 충돌 사이에 움직이는 평균 거리.
        # 충돌 한 번에 입자 두 개가 관여하므로 2 * 충돌 수로 나눈다.
        travelled = trials * n * mean_speed * steps
        out["dims"][dim] = {
            "radius": radius,
            "phi": volume_fraction(n, dim, radius),
            "collisions": collisions / trials,
            "mean_free_path": travelled / (2 * collisions) if collisions else None,
            "mean": np.round(runs.mean(axis=0), 5).tolist(),
            "std": np.round(runs.std(axis=0), 5).tolist(),
        }
    return out


if __name__ == "__main__":
    # 콘솔에서 빠르게 확인: python simulation.py
    for dim in range(MIN_DIM, MAX_DIM + 1):
        sim = Simulation(Params(n=1000, dim=dim, grid=DEFAULT_GRID[dim], initial="corner", seed=1))
        line = []
        for _ in range(6):
            line.append(f"{sim.entropy()['S_norm'] * 100:5.1f}%")
            sim.step(100)
        print(f"{dim}차원 (칸 {sim._cells:5d}개)  S/Smax: " + " → ".join(line))
