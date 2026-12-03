#!/usr/bin/env python3
"""One-time host installation: sudo python3 deploy/install_update_service.py ..."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import socket
import subprocess
import time


def unit_quote(value, command=False):
    if any(ord(char) < 32 for char in value):
        raise ValueError("路径和参数不能包含控制字符")
    value = value.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    if command:
        value = value.replace("$", "$$")
    return '"' + value + '"'


def render_unit(project, user, branch):
    # WorkingDirectory is a single path, not a shell-style argument list.
    # Unlike ExecStart, surrounding quotes become part of this directive's path.
    unit_quote(str(project))  # Validate control characters before writing a unit.
    if "\\" in str(project):
        raise ValueError("部署路径不能包含反斜线")
    working_directory = str(project).replace("%", "%%")
    script = project / "runtime/deployment/update_service.py"
    command = " ".join(unit_quote(str(value), command=True) for value in (
        "/usr/bin/python3", script, "--project", project, "--branch", branch,
    ))
    return f"""[Unit]
Description=Xuchuan web update service
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=simple
User={user}
Group=10001
WorkingDirectory={working_directory}
ExecStart={command}
Environment=GIT_TERMINAL_PROMPT=0
Environment="GIT_SSH_COMMAND=ssh -oBatchMode=yes -oConnectTimeout=20"
UMask=0077
Restart=on-failure
RestartSec=5
KillMode=control-group
TimeoutStopSec=60

[Install]
WantedBy=multi-user.target
"""


def configure_environment(content, admins):
    settings = {"SYSTEM_UPDATE_SOCKET": "/run/xuchuan-update/updater.sock",
                "SYSTEM_UPDATE_ADMINS": ",".join(admins)}
    lines = [line for line in content.splitlines() if line.split("=", 1)[0].strip() not in settings]
    return "\n".join(lines + [f"{key}={value}" for key, value in settings.items()]) + "\n"


def main():
    parser = argparse.ArgumentParser(description="安装网页更新服务；需 root，部署账号需已有 Git/Docker 访问权限")
    parser.add_argument("--user", required=True, help="现有部署目录所属的 Linux 用户")
    parser.add_argument("--admins", required=True, help="允许发布更新的已有管理员邮箱，逗号分隔")
    parser.add_argument("--branch", default="main")
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("请使用 sudo 运行此一次性安装脚本")
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.-]*[$]?", args.user):
        parser.error("无效的部署用户名")
    account = pwd.getpwnam(args.user)
    project = Path(__file__).resolve().parents[1]
    admins = [email.strip().lower() for email in args.admins.split(",") if email.strip()]
    if not admins or any(not re.fullmatch(r"[a-z0-9.!_+%-]+@[a-z0-9.-]+", email) for email in admins):
        parser.error("请提供有效的管理员邮箱")
    if subprocess.run(["git", "check-ref-format", "--branch", args.branch], capture_output=True).returncode:
        parser.error("无效的发布分支")
    if not (project / ".git").exists() or not (project / ".env").is_file():
        parser.error("请在已部署的 Git 克隆目录安装，必须保留原 .env")
    if project.stat().st_uid != account.pw_uid:
        parser.error("--user 必须与部署目录所有者一致")
    if len(os.fsencode(project / "runtime/update-socket/updater.sock")) >= 108:
        parser.error("部署路径过长，超出 Linux Unix socket 路径限制")
    if not Path("/run/systemd/system").is_dir() or not Path("/usr/bin/python3").exists():
        parser.error("此安装入口需要 systemd 和 /usr/bin/python3")
    unit_path = Path("/etc/systemd/system/xuchuan-updater.service")
    if unit_path.exists() and f"WorkingDirectory={str(project).replace('%', '%%')}\n" not in unit_path.read_text():
        parser.error("发现其他部署目录的同名更新服务，未覆盖")
    unit = render_unit(project, args.user, args.branch)
    os.umask(0o077)
    directory = project / "runtime/deployment"
    directory.mkdir(parents=True, exist_ok=True)
    os.chown(directory, account.pw_uid, account.pw_gid)
    with (directory / "update.lock").open("a") as lock:
        os.chown(lock.name, account.pw_uid, account.pw_gid)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.error("更新正在运行，请等待完成后再安装")
        state = directory / "web-update/state.json"
        if state.exists() and (json.loads(state.read_text()).get("job") or {}).get("status") == "running":
            parser.error("网页任务正在运行；如服务曾中断，先检查并恢复服务状态")
        socket_directory = project / "runtime/update-socket"
        socket_directory.mkdir(exist_ok=True)
        os.chown(socket_directory, account.pw_uid, 10001)
        socket_directory.chmod(0o750)
        # Install a stable copy: a Git update must not replace the running daemon.
        script = directory / "update_service.py"
        shutil.copyfile(project / "deploy/update_service.py", script)
        os.chown(script, account.pw_uid, account.pw_gid)
        script.chmod(0o700)
        env = project / ".env"
        shutil.copyfile(env, directory / "environment-before-web-update.env")
        os.chown(directory / "environment-before-web-update.env", account.pw_uid, account.pw_gid)
        (directory / "environment-before-web-update.env").chmod(0o600)
        temporary = directory / "environment-new.env"
        temporary.write_text(configure_environment(env.read_text(), admins))
        os.chown(temporary, account.pw_uid, account.pw_gid)
        temporary.chmod(0o600)
        temporary.replace(env)
        unit_path.write_text(unit)
        unit_path.chmod(0o644)
        subprocess.run(["systemctl", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "enable", "xuchuan-updater.service"], check=True)
        subprocess.run(["systemctl", "restart", "xuchuan-updater.service"], check=True)
        deadline = time.monotonic() + 10
        while True:
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.settimeout(2)
                    connection.connect(str(socket_directory / "updater.sock"))
                    connection.sendall(b'{"action":"status"}\n')
                    with connection.makefile("rb") as stream:
                        status = json.loads(stream.readline(65537))
                    if status.get("branch") != args.branch:
                        raise ValueError("发布分支未生效")
                    break
            except (OSError, ValueError):
                if time.monotonic() >= deadline:
                    parser.error("更新服务未就绪，请查看 journalctl -u xuchuan-updater.service；配置已保留")
                time.sleep(0.2)
    print("安装完成。以部署账号在当前目录运行以下命令，使 API 读取新授权配置：")
    print("bash 一键部署.sh --no-build --skip-admin")
    print("然后进入网页：设置 → 系统更新。")


if __name__ == "__main__":
    main()
