// 서버 없이 브라우저 안에서 Python(Pyodide)으로 시뮬레이션을 돌리는 Web Worker.
// 화면(app.js)은 이 워커에 { id, path, body } 를 보내고 { id, result } 를 받는다.
// 계산을 별도 스레드에서 하므로 오래 걸리는 차원 비교 중에도 화면이 멈추지 않는다.
const PYODIDE_URL = "https://cdn.jsdelivr.net/pyodide/v0.29.0/full/";
importScripts(PYODIDE_URL + "pyodide.js");

const ready = (async () => {
  const pyodide = await loadPyodide({ indexURL: PYODIDE_URL });
  postMessage({ progress: "NumPy 불러오는 중…" });
  await pyodide.loadPackage("numpy");
  postMessage({ progress: "시뮬레이션 코드 불러오는 중…" });
  for (const file of ["simulation.py", "bridge.py"]) {
    const res = await fetch(file, { cache: "no-cache" });
    if (!res.ok) throw new Error(`${file}: ${res.status}`);
    pyodide.FS.writeFile(file, await res.text());
  }
  pyodide.runPython("import sys; sys.path.insert(0, '.'); import bridge");
  return pyodide.globals.get("bridge").handle;
})();

ready.then(
  () => postMessage({ ready: true }),
  (err) => postMessage({ fatal: String(err) }),
);

onmessage = async (e) => {
  const { id, path, body } = e.data;
  try {
    const handle = await ready;
    const result = JSON.parse(handle(path, JSON.stringify(body ?? {})));
    postMessage({ id, result });
  } catch (err) {
    postMessage({ id, result: { error: String(err), status: 500 } });
  }
};
