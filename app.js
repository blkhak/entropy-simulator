// 엔트로피 시뮬레이터 프런트엔드: 서버(Python)가 계산한 결과를 그린다.
const $ = (id) => document.getElementById(id);
const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const SUB = ["₀", "₁", "₂", "₃", "₄", "₅"];
const axisName = (k) => `x${SUB[k + 1]}`;

// 차원별 기본값과 상한
const DEFAULT_GRID = { 2: 10, 3: 6, 4: 4, 5: 3 };
const MAX_GRID = { 2: 30, 3: 30, 4: 17, 5: 10 };
const MAX_RADIUS = { 2: 0.012, 3: 0.03, 4: 0.06, 5: 0.1 };
const DIM_COLORS = { 2: "--d2", 3: "--d3", 4: "--d4", 5: "--d5" };

const state = {
  id: null,
  snap: null,
  history: [],
  reversals: [],
  playing: false,
  busy: false,
  rot: null, // 회전 투영용 D×D 직교 행렬
};

// ---------------------------------------------------------------- 수학 도우미
function gammaFn(x) {
  // 반정수/정수만 쓰므로 간단한 재귀로 충분하다
  if (Math.abs(x - 1) < 1e-9) return 1;
  if (Math.abs(x - 0.5) < 1e-9) return Math.sqrt(Math.PI);
  return (x - 1) * gammaFn(x - 1);
}
const ballVolume = (d, r) => (Math.PI ** (d / 2) / gammaFn(d / 2 + 1)) * r ** d;

function identity(d) {
  return Array.from({ length: d }, (_, i) => Array.from({ length: d }, (_, j) => +(i === j)));
}
// 행렬 R 에 (a, b) 평면 회전을 왼쪽에서 곱한다
function rotate(R, a, b, angle) {
  const c = Math.cos(angle), s = Math.sin(angle);
  const ra = R[a], rb = R[b];
  for (let k = 0; k < ra.length; k++) {
    const x = ra[k], y = rb[k];
    ra[k] = c * x - s * y;
    rb[k] = s * x + c * y;
  }
}
function rotationPlanes(d) {
  const planes = [[0, 2], [1, 3], [0, 4], [1, 2], [2, 3], [3, 4], [0, 3], [1, 4]];
  return planes.filter(([a, b]) => a < d && b < d);
}
function initialRotation(d) {
  const R = identity(d);
  rotationPlanes(d).forEach(([a, b], i) => rotate(R, a, b, 0.45 + 0.17 * i));
  return R;
}

// ---------------------------------------------------------------- 컨트롤
const sliders = {
  n: (v) => v,
  grid: (v) => v,
  speed: (v) => Number(v).toFixed(3),
  noise: (v) => Number(v).toFixed(2),
  radius: (v) => (Number(v) === 0 ? "끔" : Number(v).toFixed(3)),
  spf: (v) => v,
};
for (const [key, fmt] of Object.entries(sliders)) {
  const input = $(key);
  input.addEventListener("input", () => {
    $(`${key}-out`).textContent = fmt(input.value);
    updateInfo();
  });
}
const dim = () => +$("dim").value;

function updateInfo() {
  const d = dim(), g = +$("grid").value, n = +$("n").value, r = +$("radius").value;
  const cells = g ** d;
  $("cells-info").innerHTML =
    `전체 칸 ${g}<sup>${d}</sup> = ${cells.toLocaleString()}개` +
    (cells > n ? ` <span class="warn">· 칸이 입자보다 많아 평형에서도 100%에 못 미칩니다</span>` : "");
  $("phi-info").textContent = r > 0
    ? `입자가 차지하는 부피 비율 φ = ${(volumeFraction(n, d, r) * 100).toFixed(2)}%`
    : "";
}
const volumeFraction = (n, d, r) => n * ballVolume(d, r);

function applyDimLimits() {
  const d = dim();
  const grid = $("grid"), radius = $("radius");
  grid.max = MAX_GRID[d];
  grid.value = DEFAULT_GRID[d];
  radius.max = MAX_RADIUS[d];
  radius.step = d <= 2 ? 0.001 : 0.002;
  if (+radius.value > MAX_RADIUS[d]) radius.value = MAX_RADIUS[d];
  for (const k of Object.keys(sliders)) $(`${k}-out`).textContent = sliders[k]($(k).value);

  // 축 선택 목록
  for (const [id, def] of [["axis-h", 0], ["axis-v", 1]]) {
    const sel = $(id);
    sel.innerHTML = "";
    for (let k = 0; k < d; k++) sel.add(new Option(axisName(k), k));
    sel.value = def;
  }
  $("view").value = d >= 3 ? "rotate" : "axes";
  $("view").disabled = d < 3;
  updateView();
  updateInfo();
}

function updateView() {
  const rotateMode = $("view").value === "rotate";
  document.body.classList.toggle("view-rotate", rotateMode);
  const d = dim();
  $("view-note").textContent = d < 3
    ? ""
    : rotateMode
      ? `${d}차원 초입방체를 여러 평면에서 돌리며 비춘 그림자입니다. 가까운 입자일수록 진하고 크게 그립니다.`
      : `${d}개 축 중 두 축만 본 그림자입니다. 나머지 ${d - 2}개 축 방향 위치는 겹쳐 보입니다.`;
  render();
}

function readParams() {
  return {
    dim: dim(),
    n: +$("n").value,
    grid: +$("grid").value,
    speed: +$("speed").value,
    noise: +$("noise").value,
    radius: +$("radius").value,
    initial: $("initial").value,
  };
}

// ---------------------------------------------------------------- 계산 엔진
// PC 에서 Flask 서버(app.py)로 띄우면 서버가 계산하고, 서버가 없으면(GitHub Pages 등)
// 브라우저 안의 Python(Pyodide, worker.js)이 같은 simulation.py 를 실행한다.
const engine = { kind: null, worker: null, pending: new Map(), nextId: 1 };

async function detectServer() {
  try {
    const res = await fetch("api/ping", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
    if (!res.ok) return false;
    return (await res.json()).ok === true;
  } catch {
    return false;
  }
}

function startWorker() {
  return new Promise((resolve, reject) => {
    const w = new Worker("worker.js");
    engine.worker = w;
    w.onmessage = (e) => {
      const m = e.data;
      if (m.progress) $("loading-msg").textContent = m.progress;
      else if (m.ready) resolve();
      else if (m.fatal) reject(new Error(m.fatal));
      else if (m.id) {
        const p = engine.pending.get(m.id);
        engine.pending.delete(m.id);
        p?.(m.result);
      }
    };
    w.onerror = (e) => reject(new Error(e.message || "worker error"));
  });
}

async function initEngine() {
  if (await detectServer()) {
    engine.kind = "server";
    $("engine").textContent = "· 계산: PC의 Python 서버";
    return;
  }
  $("loading-msg").textContent = "브라우저용 Python(Pyodide) 불러오는 중…";
  await startWorker();
  engine.kind = "worker";
  $("engine").textContent = "· 계산: 브라우저 안의 Python (Pyodide)";
}

async function api(path, body = {}) {
  path = path.replace(/^\//, ""); // 상대 경로 (GitHub Pages 하위 주소에서도 동작)
  if (engine.kind === "server") {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(`${path}: ${res.status}`);
    return res.json();
  }
  const id = engine.nextId++;
  const result = await new Promise((resolve) => {
    engine.pending.set(id, resolve);
    engine.worker.postMessage({ id, path, body });
  });
  if (result && result.error) throw new Error(`${path}: ${result.error}`);
  return result;
}

async function newSim() {
  setPlaying(false);
  const data = await api("/api/new", readParams());
  state.id = data.id;
  state.snap = data;
  state.history = data.history;
  state.reversals = [];
  state.rot = initialRotation(data.params.dim);
  document.body.classList.toggle("mixing", data.params.initial === "mixing");
  buildAxisBars(data.params.dim);
  render();
}

async function step(steps) {
  if (!state.id || state.busy) return;
  state.busy = true;
  try {
    const data = await api(`/api/${state.id}/step`, { steps });
    state.snap = data;
    state.history.push(...data.new_history);
    if (state.history.length > 5000) state.history.splice(0, state.history.length - 5000);
  } catch (e) {
    console.error(e);
    await newSim(); // 서버가 재시작되면 새로 만든다
  } finally {
    state.busy = false;
  }
}

function setPlaying(on) {
  state.playing = on;
  $("btn-play").textContent = on ? "⏸ 일시정지" : "▶ 재생";
}

function loop() {
  if (state.playing) step(+$("spf").value);
  const d = state.snap?.params.dim ?? 2;
  if (state.rot && d >= 3 && $("view").value === "rotate" && $("spin").checked) {
    rotationPlanes(d).forEach(([a, b], i) => rotate(state.rot, a, b, 0.003 * (1 + 0.3 * i)));
  }
  render();
  requestAnimationFrame(loop);
}

$("btn-play").onclick = () => setPlaying(!state.playing);
$("btn-step").onclick = () => step(1);
$("btn-reset").onclick = newSim;
$("initial").onchange = newSim;
$("dim").onchange = () => { applyDimLimits(); newSim(); };
$("view").onchange = updateView;
$("btn-reverse").onclick = async () => {
  if (!state.id) return;
  const r = await api(`/api/${state.id}/reverse`);
  state.reversals.push(r.t);
};

// ---------------------------------------------------------------- 그리기
function render() {
  if (!state.snap) return;
  if (state.snap.params.dim >= 3 && $("view").value === "rotate") drawRotated();
  else drawAxes();
  drawChart();
  drawStats();
}

function particleColor(k) {
  const { species } = state.snap;
  return species ? (species[k] ? css("--blue") : css("--red")) : css("--text");
}
function baseRadius(W) {
  const p = state.snap.params;
  return p.radius > 0 ? Math.max(p.radius * W, 1.2) : p.n > 1500 ? 1.6 : 2.4;
}

// 두 축을 골라 비춘 그림자
function drawAxes() {
  const cv = $("box");
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  const { pos, params } = state.snap;
  const D = params.dim, g = params.grid, n = params.n, r = params.radius;
  const ah = +$("axis-h").value, av = +$("axis-v").value;
  ctx.clearRect(0, 0, W, H);

  // 칸 밀도 (두 축으로 본 주변 분포). 입자 중심이 갈 수 있는 범위 [r, 1-r] 를 나눈다
  if ($("show-grid").checked) {
    const counts = new Array(g * g).fill(0);
    const bin = (x) => Math.min(g - 1, Math.max(0, Math.floor(((x - r) / (1 - 2 * r)) * g)));
    for (let k = 0; k < n; k++) counts[bin(pos[k * D + av]) * g + bin(pos[k * D + ah])]++;
    const avg = n / (g * g);
    const span = 1 - 2 * r;
    for (let j = 0; j < g; j++) {
      for (let i = 0; i < g; i++) {
        const a = Math.min(counts[j * g + i] / (avg * 3), 1) * 0.35;
        ctx.fillStyle = `rgba(47,111,221,${a})`;
        const x0 = (r + (i / g) * span) * W, x1 = (r + ((i + 1) / g) * span) * W;
        const y0 = (r + (j / g) * span) * H, y1 = (r + ((j + 1) / g) * span) * H;
        ctx.fillRect(x0, H - y1, x1 - x0, y1 - y0);
      }
    }
  }

  // x₁ = 0.5 (원래 칸막이 위치)
  ctx.setLineDash([6, 6]);
  ctx.strokeStyle = css("--muted");
  ctx.beginPath();
  if (ah === 0) { ctx.moveTo(W / 2, 0); ctx.lineTo(W / 2, H); }
  if (av === 0) { ctx.moveTo(0, H / 2); ctx.lineTo(W, H / 2); }
  ctx.stroke();
  ctx.setLineDash([]);

  const rad = baseRadius(W);
  ctx.globalAlpha = D > 2 ? 0.75 : 1;
  for (let k = 0; k < n; k++) {
    ctx.fillStyle = particleColor(k);
    ctx.beginPath();
    ctx.arc(pos[k * D + ah] * W, H - pos[k * D + av] * H, rad, 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalAlpha = 1;

  // 축 이름
  ctx.fillStyle = css("--muted");
  ctx.font = "13px system-ui";
  ctx.fillText(`${axisName(ah)} →`, W - 40, H - 8);
  ctx.fillText(`↑ ${axisName(av)}`, 8, 18);
  drawLeftRight();
}

// D차원 초입방체를 회전시켜 비춘 그림자
function drawRotated() {
  const cv = $("box");
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  const { pos, params } = state.snap;
  const D = params.dim, n = params.n;
  const R = state.rot;
  const scale = (W * 0.47) / (Math.sqrt(D) / 2);
  const project = (c) => {
    let u = 0, v = 0, w = 0;
    for (let k = 0; k < D; k++) {
      u += R[0][k] * c[k];
      v += R[1][k] * c[k];
      w += R[2][k] * c[k];
    }
    return [W / 2 + u * scale, H / 2 - v * scale, w];
  };
  ctx.clearRect(0, 0, W, H);

  // 초입방체의 모서리: 꼭짓점 2^D 개, 비트 하나만 다른 꼭짓점끼리 연결
  const verts = [];
  for (let m = 0; m < 1 << D; m++) {
    verts.push(project(Array.from({ length: D }, (_, k) => ((m >> k) & 1) - 0.5)));
  }
  ctx.strokeStyle = css("--muted");
  ctx.lineWidth = 1;
  ctx.globalAlpha = 0.35;
  ctx.beginPath();
  for (let m = 0; m < 1 << D; m++) {
    for (let k = 0; k < D; k++) {
      const m2 = m | (1 << k);
      if (m2 === m) continue;
      ctx.moveTo(verts[m][0], verts[m][1]);
      ctx.lineTo(verts[m2][0], verts[m2][1]);
    }
  }
  ctx.stroke();

  // 입자: 깊이(w)로 정렬해 먼 것부터 그린다
  const pts = new Array(n);
  const c = new Array(D);
  for (let i = 0; i < n; i++) {
    for (let k = 0; k < D; k++) c[k] = pos[i * D + k] - 0.5;
    const [x, y, w] = project(c);
    pts[i] = { x, y, w, i };
  }
  pts.sort((a, b) => a.w - b.w);
  const depth = Math.sqrt(D) / 2;
  const rad = params.radius > 0 ? Math.max(params.radius * scale, 1.2) : baseRadius(W);
  for (const p of pts) {
    const f = (p.w + depth) / (2 * depth); // 0 = 멀다, 1 = 가깝다
    ctx.globalAlpha = 0.25 + 0.75 * f;
    ctx.fillStyle = particleColor(p.i);
    ctx.beginPath();
    ctx.arc(p.x, p.y, rad * (0.7 + 0.6 * f), 0, Math.PI * 2);
    ctx.fill();
  }
  ctx.globalAlpha = 1;
  drawLeftRight();
}

function drawLeftRight() {
  const lf = state.snap.entropy.left_fraction;
  $("lr-left").style.width = `${lf * 100}%`;
  $("lr-left-txt").textContent = `x₁ < 0.5 : ${(lf * 100).toFixed(1)}%`;
  $("lr-right-txt").textContent = `x₁ > 0.5 : ${((1 - lf) * 100).toFixed(1)}%`;
}

function buildAxisBars(d) {
  $("axis-bars").innerHTML = Array.from({ length: d }, (_, k) =>
    `<div class="axis-row"><span>${axisName(k)}</span><div class="bar"><div id="ax-${k}"></div></div><b id="axv-${k}">0%</b></div>`
  ).join("");
}

function lineChart(cv, { series, yLabel = (v) => `${Math.round(v * 100)}%`, markers = [], minT, maxT,
                         hlines = [], yMin = 0 }) {
  const ctx = cv.getContext("2d");
  const W = cv.width, H = cv.height;
  const pad = { l: 40, r: 10, t: 10, b: 26 };
  const pw = W - pad.l - pad.r, ph = H - pad.t - pad.b;
  ctx.clearRect(0, 0, W, H);
  const t0 = minT, t1 = Math.max(maxT, t0 + 50);
  const x = (t) => pad.l + ((t - t0) / (t1 - t0)) * pw;
  const y = (v) => pad.t + (1 - (Math.max(yMin, Math.min(1.02, v)) - yMin) / (1 - yMin)) * ph;

  ctx.font = "11px system-ui";
  ctx.fillStyle = css("--muted");
  ctx.strokeStyle = css("--line");
  ctx.lineWidth = 1;
  for (const v of [0, 0.25, 0.5, 0.75, 1].map((f) => yMin + f * (1 - yMin))) {
    ctx.beginPath(); ctx.moveTo(pad.l, y(v)); ctx.lineTo(W - pad.r, y(v)); ctx.stroke();
    ctx.fillText(yLabel(v), 4, y(v) + 4);
  }
  ctx.fillText(`t = ${t0}`, pad.l, H - 6);
  const lbl = `t = ${t1}`;
  ctx.fillText(lbl, W - pad.r - ctx.measureText(lbl).width, H - 6);

  ctx.strokeStyle = css("--rev");
  ctx.setLineDash([4, 4]);
  for (const t of markers) {
    if (t < t0) continue;
    ctx.beginPath(); ctx.moveTo(x(t), pad.t); ctx.lineTo(x(t), pad.t + ph); ctx.stroke();
  }
  ctx.setLineDash([]);

  // 기준선 (예: 평형 기댓값)
  for (const h of hlines) {
    ctx.strokeStyle = h.color;
    ctx.setLineDash([6, 4]);
    ctx.beginPath(); ctx.moveTo(pad.l, y(h.value)); ctx.lineTo(W - pad.r, y(h.value)); ctx.stroke();
    ctx.setLineDash([]);
    if (h.label) {
      ctx.fillStyle = h.color;
      const tw = ctx.measureText(h.label).width;
      ctx.fillText(h.label, W - pad.r - tw - 4, y(h.value) + 14);
    }
  }

  // 흔들림 폭 띠 (평균 ± 표준편차)
  for (const s of series) {
    if (!s.band) continue;
    ctx.fillStyle = s.color;
    ctx.globalAlpha = 0.13;
    ctx.beginPath();
    s.band.forEach(([t, lo], i) => (i ? ctx.lineTo(x(t), y(lo)) : ctx.moveTo(x(t), y(lo))));
    for (let i = s.band.length - 1; i >= 0; i--) ctx.lineTo(x(s.band[i][0]), y(s.band[i][2]));
    ctx.closePath();
    ctx.fill();
    ctx.globalAlpha = 1;
  }

  for (const s of series) {
    ctx.strokeStyle = s.color;
    ctx.lineWidth = 2;
    ctx.beginPath();
    s.points.forEach(([t, v], i) => (i ? ctx.lineTo(x(t), y(v)) : ctx.moveTo(x(t), y(v))));
    ctx.stroke();
  }
}

function drawChart() {
  const h = state.history;
  if (!h.length) return;
  const series = [{ color: css("--accent"), points: h.map((e) => [e.t, e.S_norm]) }];
  if (h[0].S_mix !== undefined) {
    series.push({ color: css("--mix"), points: h.map((e) => [e.t, e.S_mix / Math.LN2]) });
  }
  lineChart($("chart"), { series, markers: state.reversals, minT: h[0].t, maxT: h[h.length - 1].t });
}

function drawStats() {
  const e = state.snap.entropy;
  $("st-t").textContent = e.t;
  $("st-norm").textContent = `${(e.S_norm * 100).toFixed(1)}%`;
  $("st-s").textContent = `${e.S.toFixed(2)} / ${e.S_max.toFixed(2)}`;
  $("st-lnw").textContent = `${e.lnW.toFixed(0)} / ${e.lnW_max.toFixed(0)}`;
  $("st-col").textContent = state.snap.params.radius > 0 ? e.collisions.toLocaleString() : "끔";
  if (e.S_mix !== undefined) $("st-mix").textContent = `${((e.S_mix / e.S_mix_max) * 100).toFixed(1)}%`;
  e.S_axes.forEach((v, k) => {
    const bar = $(`ax-${k}`);
    if (!bar) return;
    bar.style.width = `${v * 100}%`;
    $(`axv-${k}`).textContent = `${(v * 100).toFixed(1)}%`;
  });
}

// ---------------------------------------------------------------- 차원 비교
$("btn-compare").onclick = async () => {
  const btn = $("btn-compare");
  const dims = [...document.querySelectorAll(".cmp-dim:checked")].map((c) => +c.value);
  if (!dims.length) {
    $("cmp-status").textContent = "비교할 차원을 하나 이상 고르세요.";
    return;
  }
  const req = {
    dims,
    initial: $("cmp-initial").value,
    speed: +$("speed").value,
    n: +$("cmp-n").value,
    trials: +$("cmp-trials").value,
    bins: +$("cmp-bins").value,
    phi: +$("cmp-phi").value,
    steps: +$("cmp-steps").value,
  };
  btn.disabled = true;
  $("cmp-status").textContent = req.phi > 0 && req.n * req.trials > 2000
    ? "계산 중… 충돌 계산이 있어 몇십 초 걸릴 수 있습니다."
    : "계산 중…";
  const started = performance.now();
  try {
    const data = await api("/api/compare", req);
    drawCompare(data, req);
    const sec = ((performance.now() - started) / 1000).toFixed(1);
    $("cmp-status").textContent = `완료 (${sec}초)`;
  } catch (e) {
    console.error(e);
    $("cmp-status").textContent = "오류가 났습니다. 서버 로그를 확인하세요.";
  } finally {
    btn.disabled = false;
  }
};

function drawCompare(data, req) {
  const dims = Object.keys(data.dims).map(Number).sort();
  const eq = data.equilibrium;
  const series = dims.map((d) => {
    const { mean, std } = data.dims[d];
    return {
      color: css(DIM_COLORS[d]),
      points: mean.map((v, t) => [t, v]),
      band: data.trials > 1 ? mean.map((v, t) => [t, v - std[t], v + std[t]]) : null,
    };
  });
  // 세로축은 데이터가 있는 범위로 확대 (10% 단위로 내림)
  const lowest = Math.min(...dims.map((d) => Math.min(...data.dims[d].mean.map((v, t) => v - data.dims[d].std[t]))));
  const yMin = Math.max(0, Math.floor((lowest - 0.02) * 10) / 10);
  lineChart($("cmp-chart"), {
    series,
    yMin,
    yLabel: (v) => `${(v * 100).toFixed(yMin > 0 ? 1 : 0).replace(/\.0$/, "")}%`,
    minT: 0,
    maxT: data.steps,
    hlines: [{ value: eq, color: css("--muted"), label: `평형 기댓값 ${(eq * 100).toFixed(1)}%` }],
  });

  const metric = data.metric === "mix" ? "혼합 엔트로피 / ln 2" : `x₁ 방향 엔트로피 / ln ${data.bins}`;
  $("cmp-legend").innerHTML =
    dims.map((d) => `<span><i class="sw" style="background:${css(DIM_COLORS[d])}"></i>${d}차원</span>`).join("") +
    `<span><i class="sw" style="background:${css("--muted")}"></i>평형 기댓값</span>` +
    `<span>세로축: ${metric}</span>`;

  const initName = $("cmp-initial").selectedOptions[0].textContent;
  const phiName = req.phi > 0 ? `충돌 켬 (φ = ${req.phi * 100}%)` : "충돌 끔 (이상기체)";
  $("cmp-conditions").textContent =
    `조건: 입자 ${data.n}개 · ${data.trials}회 평균${data.trials > 1 ? " (띠 = ±1 표준편차)" : ""} · ` +
    `x₁ 방향 ${data.bins}칸 · 온도 ${req.speed} · ${phiName} · 초기 상태: ${initName}`;

  // 평형 95% 도달: 시작값에서 평형 기댓값까지 거리의 95% 를 처음 넘는 시각
  $("cmp-table").querySelector("tbody").innerHTML = dims.map((d) => {
    const v = data.dims[d];
    const s0 = v.mean[0];
    const target = s0 + 0.95 * (eq - s0);
    const t95 = v.mean.findIndex((x) => x >= target);
    const mfp = v.mean_free_path;
    return `<tr>
      <td><i class="sw" style="background:${css(DIM_COLORS[d])}"></i>${d}차원</td>
      <td>${v.radius > 0 ? v.radius.toFixed(3) : "–"}</td>
      <td>${v.radius > 0 ? (v.phi * 100).toFixed(1) + "%" : "–"}</td>
      <td>${v.collisions ? Math.round(v.collisions).toLocaleString() : "–"}</td>
      <td>${mfp ? mfp.toFixed(3) : "∞"}</td>
      <td>${t95 >= 0 ? `t = ${t95}` : `> ${data.steps}`}</td>
    </tr>`;
  }).join("");

  const notes = [];
  if (eq < 0.97) {
    notes.push(`입자가 ${data.n}개뿐이라 완전히 퍼져도 칸마다 개수가 흔들려 엔트로피가 100%가 아닌 약 ${(eq * 100).toFixed(1)}%에서 멈춥니다 (점선).`);
  }
  if (req.phi > 0 && dims.some((d) => Math.abs(data.dims[d].phi - req.phi) > 0.002)) {
    notes.push("일부 차원은 반지름 상한(0.25) 때문에 φ를 목표만큼 맞추지 못했습니다.");
  }
  if (req.phi === 0) {
    notes.push("충돌이 없으면 축끼리 독립이라 x₁ 방향 움직임은 차원과 무관합니다. 곡선 차이는 띠 안의 통계적 흔들림입니다.");
  }
  $("cmp-note").textContent = notes.join(" ");
}

// ---------------------------------------------------------------- 시작
// 주소 뒤 옵션: ?dim=4&initial=mixing&radius=0.04&view=axes&play=1&compare=1
const query = new URLSearchParams(location.search);
if (query.get("dim")) $("dim").value = query.get("dim");
applyDimLimits();
if (query.get("initial")) $("initial").value = query.get("initial");
if (query.get("radius")) $("radius").value = query.get("radius");
if (query.get("view")) $("view").value = query.get("view");
for (const [q, id] of [["cn", "cmp-n"], ["ct", "cmp-trials"], ["cphi", "cmp-phi"], ["cinit", "cmp-initial"], ["cbins", "cmp-bins"]]) {
  if (query.get(q)) $(id).value = query.get(q);
}
for (const k of Object.keys(sliders)) $(`${k}-out`).textContent = sliders[k]($(k).value);
updateInfo();
updateView();
initEngine()
  .then(newSim)
  .then(() => {
    $("loading").classList.add("hidden");
    if (query.get("play") === "1") setPlaying(true);
    if (query.get("compare") === "1") $("btn-compare").click();
    loop();
  })
  .catch((err) => {
    console.error(err);
    $("loading-msg").textContent = `시뮬레이터를 시작하지 못했습니다: ${err.message}`;
    document.querySelector("#loading .spinner")?.remove();
  });
