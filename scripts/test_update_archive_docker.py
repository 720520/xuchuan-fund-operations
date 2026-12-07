"""Opt-in regression using only disposable Docker resources and synthetic data.

RUN_DOCKER_BACKUP_TESTS=1 python3 scripts/test_update_archive_docker.py
Requires a locally cached python:3.12-slim image; does not pull images.
"""
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest
import uuid


@unittest.skipUnless(os.getenv("RUN_DOCKER_BACKUP_TESTS") == "1", "explicit Docker test opt-in required")
class ArchiveDockerTests(unittest.TestCase):
    def test_stopped_container_without_its_image_exports_and_restores_actual_volume(self):
        def docker(*args, **kwargs):
            return subprocess.run(["docker", *args], check=True, capture_output=True, **kwargs)

        docker("image", "inspect", "python:3.12-slim")
        name = "xuchuan-archive-test-" + uuid.uuid4().hex[:12]
        image = name + ":test"
        volume = name + "-data"
        container = None
        created_volume = False
        try:
            with tempfile.TemporaryDirectory(prefix=name) as directory:
                root = Path(directory)
                # A unique image config allows deleting this test image by ID
                # without deleting any pre-existing/shared application image.
                (root / "Dockerfile").write_text(
                    "FROM python:3.12-slim\nLABEL xuchuan.archive-test=" + name + "\n"
                )
                docker("build", "--pull=false", "--network", "none", "-t", image, str(root))
                image_id = docker("image", "inspect", "--format", "{{.Id}}", image).stdout.decode().strip()
                docker("volume", "create", volume)
                created_volume = True
                container = docker(
                    "run", "-d", "--name", name, "--network", "none", "--read-only", "--user", "10001:10001",
                    "--mount", f"type=volume,source={volume},target=/data/archive", image, "sleep", "300",
                ).stdout.decode().strip()
                docker("exec", "--user", "0", container, "python", "-c", """
from pathlib import Path
import os
root = Path('/data/archive')
(root / 'nested').mkdir()
(root / 'nested/原件.bin').write_bytes(b'synthetic-document\\x00\\xff')
(root / '.hidden').write_bytes(b'hidden-metadata')
(root / 'empty').mkdir()
(root / 'shortcut').symlink_to('nested/原件.bin')
for item in [root, *root.rglob('*')]:
    os.chown(item, 10001, 10001, follow_symlinks=False)
(root / 'nested/原件.bin').chmod(0o600)
"""
                )
                docker("stop", "--time", "1", container)
                docker("image", "rm", "--force", image_id)
                missing = subprocess.run(["docker", "image", "inspect", image_id], capture_output=True)
                self.assertNotEqual(missing.returncode, 0, "test requires a genuinely absent old image")
                archive_path = root / "archive.tar.gz.partial"
                subprocess.run([
                    "bash", "-c", 'set -o pipefail; docker cp "$1:/data/archive/." - | gzip > "$2"',
                    "backup-test", container, str(archive_path),
                ], check=True)
                subprocess.run(["gzip", "-t", str(archive_path)], check=True)
                subprocess.run(["tar", "-tzf", str(archive_path)], check=True, capture_output=True)
                with tarfile.open(archive_path) as archive:
                    members = {member.name.removeprefix("./"): member for member in archive.getmembers()}
                    self.assertIn("nested/原件.bin", members)
                    self.assertIn(".hidden", members)
                    self.assertIn("empty", members)
                    self.assertEqual(members["nested/原件.bin"].uid, 10001)
                    self.assertEqual(members["nested/原件.bin"].mode, 0o600)
                    self.assertTrue(members["shortcut"].issym())
                restored = root / "restored"
                restored.mkdir()
                subprocess.run(["tar", "-xzf", str(archive_path), "--no-same-owner", "-C", str(restored)], check=True)
                self.assertEqual((restored / "nested/原件.bin").read_bytes(), b"synthetic-document\x00\xff")
                self.assertEqual((restored / ".hidden").read_bytes(), b"hidden-metadata")
                self.assertTrue((restored / "empty").is_dir())
                self.assertEqual((restored / "shortcut").readlink(), Path("nested/原件.bin"))
                self.assertFalse((restored / "archive").exists(), "restore must not add an archive/ wrapper directory")
        finally:
            if container:
                docker("rm", "-f", container)
            if created_volume:
                docker("volume", "rm", volume)
            subprocess.run(["docker", "image", "rm", "-f", image], capture_output=True)


if __name__ == "__main__":
    unittest.main()
