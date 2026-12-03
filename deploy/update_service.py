#!/usr/bin/env python3
"""Linux host service. Standard library only; a local socket, no TCP listener.

The application can request status/check/update, never commands, paths or branches.
Raw subprocess output stays in private host files and is not returned to browsers.
"""
import argparse
import copy
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import socketserver
import subprocess
import threading
import time
import uuid

PHASES = {"prepare", "build", "backup", "migrate", "restart", "complete"}
COMMIT = re.compile(r"^[0-9a-f]{40}$")


def timestamp():
    return datetime.now(timezone.utc).isoformat()


class Updater:
    def __init__(self, project, branch):
        self.project = Path(project).resolve()
        self.branch = branch
        self.directory = self.project / "runtime/deployment/web-update"
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path = self.directory / "state.json"
        self.lock = threading.RLock()
        self.state = {"branch": branch, "current": None, "release": None, "job": None}
        if self.path.exists():
            self.state.update(json.loads(self.path.read_text()))
        self.state["branch"] = branch
        self.state["release"] = None  # A fresh check is required after service restart.
        job = self.state.get("job")
        if job and job["status"] == "running":
            job.update(status="interrupted", finished_at=timestamp(),
                       message="宿主机更新服务曾中断，请检查服务与备份后再操作。")
        self.save()

    def save(self):
        temporary = self.path.with_suffix(".tmp")
        with temporary.open("w") as stream:
            json.dump(self.state, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.chmod(0o600)
        temporary.replace(self.path)

    def snapshot(self):
        with self.lock:
            result = copy.deepcopy(self.state)
            try:
                deployed = (self.project / "runtime/deployment/commit").read_text().strip()
                if COMMIT.fullmatch(deployed):
                    result["current"] = deployed
            except FileNotFoundError:
                pass
            return result

    def dispatch(self, request):
        action = request.get("action")
        allowed = {"status": {"action"}, "check": {"action", "actor_id"},
                   "update": {"action", "actor_id", "target"}}
        if not isinstance(action, str) or action not in allowed or set(request) - allowed[action]:
            return {"error": "不支持的更新操作"}
        if action == "status":
            return self.snapshot()
        actor = request.get("actor_id")
        if not isinstance(actor, str) or not 1 <= len(actor) <= 100:
            return {"error": "缺少有效操作人"}
        with self.lock:
            if self.state.get("job") and self.state["job"]["status"] == "running":
                return {"error": "已有检查或更新正在运行，请等待完成"}
            if action == "update":
                release = self.state.get("release")
                if (not release or not release["available"] or
                        request.get("target") != release["target"] or
                        time.time() - release["checked_epoch"] > 900):
                    return {"error": "版本信息已变化或过期，请重新检查更新"}
            self.state["job"] = {
                "id": uuid.uuid4().hex, "kind": action, "status": "running",
                "phase": "check" if action == "check" else "prepare",
                "started_at": timestamp(), "finished_at": None,
                "actor_id": actor, "target": request.get("target"), "message": "",
            }
            if action == "check":
                self.state["release"] = None
            self.save()
            result = self.snapshot()
            threading.Thread(target=self.run, args=(action, request.get("target")), daemon=True).start()
            return result

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.project), *args], check=True, capture_output=True,
            text=True, timeout=90, env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        ).stdout.strip()

    def check(self):
        lock_path = self.project / "runtime/deployment/update.lock"
        with lock_path.open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError("服务器正在执行命令行更新，请稍后再检查。")
            if self.git("rev-parse", "--show-toplevel") != str(self.project):
                raise ValueError("部署目录不是独立 Git 克隆，请联系部署管理员。")
            if self.git("symbolic-ref", "--quiet", "--short", "HEAD") != self.branch:
                raise ValueError("服务器当前分支与配置的发布分支不一致。")
            if self.git("status", "--porcelain"):
                raise ValueError("服务器源码存在本地修改，请先由部署管理员处理。")
            current = self.git("rev-parse", "HEAD")
            deployed = self.snapshot().get("current")
            if deployed and deployed != current:
                raise ValueError("源码与已部署版本不一致，请先检查上次更新并恢复服务。")
            self.git("fetch", "--no-tags", "origin", self.branch)
            target = self.git("rev-parse", "FETCH_HEAD")
            try:
                self.git("merge-base", "--is-ancestor", current, target)
            except subprocess.CalledProcessError:
                raise ValueError("本地与远程版本已分叉，不能自动更新。")
            changes = self.git("log", "-20", "--format=%h %s", f"{current}..{target}")
            with self.lock:
                self.state["current"] = current
                self.state["release"] = {"target": target, "available": current != target,
                                         "checked_at": timestamp(), "checked_epoch": time.time(),
                                         "changes": changes[:6000].splitlines()}
                self.save()

    def update(self, target, log):
        environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0",
                       "XUCHUAN_UPDATE_BRANCH": self.branch, "XUCHUAN_UPDATE_TARGET": target}
        environment.pop("XUCHUAN_UPDATE_ROOT", None)
        # The update script retains its own lock, backup and failure recovery logic.
        with subprocess.Popen(
            ["bash", str(self.project / "一键更新.sh")], cwd=self.project,
            env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        ) as process:
            for line in iter(process.stdout.readline, b""):
                log.write(line)
                log.flush()
                marker = line.decode("utf-8", errors="replace").strip()
                if marker.startswith("XUCHUAN_UPDATE_PHASE="):
                    phase = marker.partition("=")[2]
                    if phase in PHASES:
                        with self.lock:
                            self.state["job"]["phase"] = phase
                            self.save()
            if process.wait() != 0:
                raise ValueError("更新未完成，请部署管理员查看宿主机任务日志和备份；不要直接降级数据库。")

    def run(self, action, target):
        job_id = self.state["job"]["id"]
        status, message = "succeeded", "检查完成" if action == "check" else "更新完成，服务健康检查已通过。"
        with (self.directory / f"{job_id}.log").open("wb") as log:
            os.chmod(log.name, 0o600)
            try:
                if action == "check":
                    self.check()
                else:
                    self.update(target, log)
            except ValueError as exc:
                status, message = "failed", str(exc)
                log.write(str(exc).encode())
            except Exception as exc:
                status, message = "failed", "操作未完成，请检查仓库访问、网络和宿主机日志。"
                log.write(repr(exc).encode())
            finally:
                with self.lock:
                    self.state["job"].update(status=status, message=message, finished_at=timestamp())
                    if action == "update":
                        self.state["release"] = None
                        if status == "succeeded":
                            self.state["current"] = target
                    self.save()
                    with (self.directory / "history.jsonl").open("a") as history:
                        history.write(json.dumps(self.state["job"], ensure_ascii=False) + "\n")


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(3)
        try:
            raw = self.rfile.readline(8193)
            if len(raw) > 8192:
                raise ValueError("oversized request")
            request = json.loads(raw)
            if not isinstance(request, dict):
                raise ValueError("invalid request")
            response = self.server.updater.dispatch(request)
        except (OSError, ValueError, TypeError):
            response = {"error": "无效的更新请求"}
        try:
            self.wfile.write(json.dumps(response, ensure_ascii=False).encode() + b"\n")
        except OSError:
            pass  # A lost browser/API connection does not cancel the host job.


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True)
    parser.add_argument("--branch", default="main")
    args = parser.parse_args()
    os.umask(0o077)
    project = Path(args.project).resolve()
    if args.branch.startswith("-"):
        parser.error("invalid branch")
    # Prevent another instance unlinking a live socket.
    directory = project / "runtime/deployment/web-update"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / "service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        updater = Updater(project, args.branch)
        path = project / "runtime/update-socket/updater.sock"
        path.unlink(missing_ok=True)
        with Server(str(path), Handler) as server:
            os.chmod(path, 0o660)
            server.updater = updater
            server.serve_forever()


if __name__ == "__main__":
    main()
