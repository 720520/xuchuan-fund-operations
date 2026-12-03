"""No real Docker/systemd changes: real Git and socket with an isolated host."""
import importlib.util
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "deploy" / f"{name}.py")
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


service = module("update_service")
installer = module("install_update_service")


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.origin = self.root / "origin"
        self.repo = self.root / "repo"
        self.git(self.root, "init", "-b", "main", str(self.origin))
        self.git(self.origin, "config", "user.email", "test@example.invalid")
        self.git(self.origin, "config", "user.name", "test")
        (self.origin / ".gitignore").write_text("runtime/\n")
        (self.origin / "一键更新.sh").write_text("printf 'XUCHUAN_UPDATE_PHASE=backup\\n'\nsleep 0.1\nprintf 'XUCHUAN_UPDATE_PHASE=complete\\n'\n")
        self.git(self.origin, "add", ".")
        self.git(self.origin, "commit", "-m", "initial")
        self.git(self.root, "clone", str(self.origin), str(self.repo))
        self.old = self.git(self.repo, "rev-parse", "HEAD")
        self.updater = service.Updater(self.repo, "main")
        (self.repo / "runtime/deployment/commit").write_text(self.old)
        (self.origin / "new.txt").write_text("release")
        self.git(self.origin, "add", ".")
        self.git(self.origin, "commit", "-m", "new version")
        self.target = self.git(self.origin, "rev-parse", "HEAD")

    def git(self, directory, *args):
        return subprocess.run(["git", "-C", str(directory), *args], capture_output=True, text=True, check=True).stdout.strip()

    def wait(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = self.updater.snapshot()
            if state["job"]["status"] != "running":
                return state
            time.sleep(0.01)
        self.fail("host job did not finish")

    def check(self):
        self.updater.dispatch({"action": "check", "actor_id": "admin"})
        result = self.wait()
        self.assertEqual(result["job"]["status"], "succeeded", result)
        return result

    def test_check_real_git_reports_current_target_and_changes(self):
        result = self.check()
        self.assertEqual(result["current"], self.old)
        self.assertEqual(result["release"]["target"], self.target)
        self.assertTrue(result["release"]["available"])
        self.assertIn("new version", result["release"]["changes"][0])

    def test_update_is_single_job_and_progress_survives_lost_connection(self):
        self.check()
        request = {"action": "update", "actor_id": "admin", "target": self.target}
        self.assertEqual(self.updater.dispatch(request)["job"]["status"], "running")
        self.assertIn("error", self.updater.dispatch(request))
        result = self.wait()
        self.assertEqual(result["job"]["status"], "succeeded")
        self.assertEqual(result["job"]["phase"], "complete")
        self.assertIsNone(result["release"])
        restarted = service.Updater(self.repo, "main")
        self.assertEqual(restarted.snapshot()["job"]["id"], result["job"]["id"])
        self.assertEqual((self.updater.directory / "state.json").stat().st_mode & 0o777, 0o600)

    def test_unchecked_changed_and_expired_targets_rejected(self):
        request = {"action": "update", "actor_id": "admin", "target": self.target}
        self.assertIn("error", self.updater.dispatch(request))
        self.check()
        self.assertIn("error", self.updater.dispatch({**request, "target": "f" * 40}))
        self.updater.state["release"]["checked_epoch"] -= 901
        self.assertIn("error", self.updater.dispatch(request))
        self.assertIn("error", self.updater.dispatch({**request, "command": "id"}))

    def test_dirty_and_wrong_branch_are_not_updatable(self):
        (self.repo / "local.txt").write_text("local edit")
        self.updater.dispatch({"action": "check", "actor_id": "admin"})
        self.assertEqual(self.wait()["job"]["status"], "failed")
        self.assertIsNone(self.updater.snapshot()["release"])
        (self.repo / "local.txt").unlink()
        self.updater.branch = "other"
        self.updater.dispatch({"action": "check", "actor_id": "admin"})
        self.assertIn("分支", self.wait()["job"]["message"])

    def test_interrupted_job_is_not_reported_as_running_forever(self):
        self.updater.state["job"] = {"status": "running", "kind": "update", "phase": "migrate"}
        self.updater.save()
        result = service.Updater(self.repo, "main").snapshot()
        self.assertEqual(result["job"]["status"], "interrupted")
        self.assertIsNone(result["release"])

    def test_failed_update_keeps_phase_and_private_log(self):
        self.check()
        (self.repo / "一键更新.sh").write_text("echo 'XUCHUAN_UPDATE_PHASE=migrate'\necho 'private-log-marker'\nexit 7\n")
        self.updater.dispatch({"action": "update", "actor_id": "admin", "target": self.target})
        result = self.wait()
        self.assertEqual(result["job"]["status"], "failed")
        self.assertEqual(result["job"]["phase"], "migrate")
        self.assertNotIn("private-log-marker", json.dumps(result))
        log = self.updater.directory / (result["job"]["id"] + ".log")
        self.assertIn("private-log-marker", log.read_text())
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)

    def test_socket_only_accepts_fixed_operations(self):
        path = str(self.root / "service.sock")
        with service.Server(path, service.Handler) as server:
            server.updater = self.updater
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                    client.connect(path)
                    client.sendall(b'{"action":"shell","command":"id"}\n')
                    self.assertIn("error", json.loads(client.recv(8192)))
            finally:
                server.shutdown()
                thread.join(2)

    def test_install_config_preserves_existing_secrets_and_quotes_paths(self):
        content = "POSTGRES_PASSWORD=unchanged\nMAIL_ENCRYPTION_KEY=unchanged\nSYSTEM_UPDATE_ADMINS=old\n"
        result = installer.configure_environment(content, ["admin@example.invalid"])
        self.assertIn("POSTGRES_PASSWORD=unchanged", result)
        self.assertIn("MAIL_ENCRYPTION_KEY=unchanged", result)
        self.assertEqual(result.count("SYSTEM_UPDATE_ADMINS="), 1)
        unit = installer.render_unit(Path('/srv/project space/运营'), "deploy", "main")
        self.assertIn('WorkingDirectory=/srv/project space/运营\n', unit)
        self.assertIn("User=deploy\nGroup=10001", unit)
        self.assertNotIn("docker.sock", unit)


if __name__ == "__main__":
    unittest.main()
