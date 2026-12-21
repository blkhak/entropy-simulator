"""엔트로피 시뮬레이터를 PC 에서 Flask 서버로 실행한다 (브라우저 안 Python 보다 빠르다).

실행:  python app.py   →  http://127.0.0.1:5000

서버 없이 열면(GitHub Pages 등) 같은 화면이 브라우저 안의 Python(Pyodide)으로 동작한다.
"""
from __future__ import annotations

import threading
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_from_directory

import bridge

ROOT = Path(__file__).resolve().parent
WEB_FILES = {"index.html", "style.css", "app.js", "worker.js", "simulation.py", "bridge.py"}

app = Flask(__name__, static_folder=None)
_lock = threading.Lock()


@app.get("/")
def index():
    return send_from_directory(ROOT, "index.html")


@app.get("/<path:name>")
def web_file(name: str):
    if name not in WEB_FILES:
        abort(404)
    return send_from_directory(ROOT, name)


@app.post("/api/<path:path>")
def api(path: str):
    body = request.get_json(silent=True) or {}
    try:
        with _lock:
            return jsonify(bridge.dispatch(path, body))
    except bridge.NotFound as e:
        return jsonify(error=str(e)), 404


if __name__ == "__main__":
    app.run(debug=True)
