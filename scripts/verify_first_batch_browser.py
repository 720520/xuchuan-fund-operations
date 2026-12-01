#!/usr/bin/env python3
"""Run real two-account browser smoke tests in a disposable QA schema.

Requires TEST_DATABASE_URL ending /xuchuan_test, frontend build, and
npm install --prefix runtime/r02-r03-qa --no-audit --no-fund playwright
No worker or mailbox synchronization is started. All documents are synthetic.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from threading import Thread
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "backend/tests")]
import uvicorn
import conftest
from test_r02_pagination import capacity
from test_position_import_jobs import source, row, job_for
from app.position_imports import run_position_imports


def main():
    if not os.environ.get("TEST_DATABASE_URL", "").endswith("/xuchuan_test"):
        raise SystemExit("Use only the dedicated xuchuan_test database")
    if not (ROOT / "frontend/dist/index.html").exists():
        raise SystemExit("Build the frontend first")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    conftest.ORIGIN = base
    output = ROOT / "runtime/r02-r03-qa/browser"
    output.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="r02-r03-browser-") as temp:
        fixture = conftest.env.__wrapped__(Path(temp))
        env = next(fixture)
        server = None
        try:
            app, client, ids, hidden, allowed = capacity.__wrapped__(env)
            # Correct the missing product after an initial partial import. A UI
            # retry should then be safe; worker execution is verified separately.
            doc = source(app, ids, [row(allowed), ["BROWSER-LATER", "待建产品", "另一投资者", "2026-10-01", 10]], tag="browser")
            run_position_imports(app.state.factory, app.state.settings)
            job = job_for(app, doc)
            conftest.product(client, ids["a"], "BROWSER-LATER", shares=["总"])
            fixture_data = {"managerId": ids["a"], "jobId": job.id, "documentId": doc,
                            "password": conftest.PASSWORD, "output": str(output)}
            server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
            thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.05)
            if not server.started:
                raise RuntimeError("isolated server did not start")
            subprocess.run(["node", str(ROOT / "scripts/verify_first_batch_browser.mjs")], check=True, cwd=ROOT,
                           env={**os.environ, "FIRST_BATCH_BASE": base, "FIRST_BATCH_FIXTURE": json.dumps(fixture_data)})
            run_position_imports(app.state.factory, app.state.settings)
            result = job_for(app, doc)
            assert result.status == "succeeded" and result.summary["imported_rows"] == 2
            report_path = output / "report.json"
            report = json.loads(report_path.read_text())
            report["post_browser_retry"] = {"status": result.status, "summary": result.summary, "total_attempts": result.total_attempts}
            report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2))
            print(f"Browser report: {report_path}")
        finally:
            if server:
                server.should_exit = True
                thread.join(10)
            # pytest resumes yield fixtures to run teardown; close() would
            # raise GeneratorExit at yield and skip cleanup below it.
            try:
                next(fixture)
            except StopIteration:
                pass
            sock.close()


if __name__ == "__main__":
    main()
