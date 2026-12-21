#!/usr/bin/env python3
"""
Cross-platform SSH & ccctest helper for Airtel Zyxel AOT-5221ZY.

Uses standard OpenSSH (`ssh`) with `SSH_ASKPASS` and cleans up temporary askpass
scripts in `finally` so credentials never persist in repo or temp directories.
Note: Dropbear on AOT-5221ZY requires legacy `ssh-rsa` host key algorithm flags.
"""

import os
import stat
import subprocess
import sys
import tempfile
import time
from typing import Iterable, Optional


def ssh_base_args(router_ip: str, username: str, port: int = 22) -> list:
    return [
        "ssh",
        "-p",
        str(port),
        "-o",
        "StrictHostKeyChecking=no",
        "-o",
        "UserKnownHostsFile=/dev/null",
        "-o",
        "HostKeyAlgorithms=+ssh-rsa",
        "-o",
        "PreferredAuthentications=password",
        "-o",
        "PasswordAuthentication=yes",
        "-o",
        "PubkeyAuthentication=no",
        "-o",
        "ConnectTimeout=5",
        f"{username}@{router_ip}",
    ]


def run_ssh_sh(
    router_ip: str,
    username: str,
    password: Optional[str],
    shell_script: str,
    port: int = 22,
    timeout: int = 60,
    check: bool = True,
) -> subprocess.CompletedProcess:
    """
    Execute a POSIX shell script on the router via `ssh ... sh -s`.
    Strips CR (`\\r`) so BusyBox `sh` never fails on CRLF line endings.
    """
    normalized = shell_script.replace("\r\n", "\n").replace("\r", "")
    if not normalized.endswith("\n"):
        normalized += "\n"

    askpass_path = None
    env = os.environ.copy()
    try:
        if password:
            suffix = ".cmd" if sys.platform == "win32" else ".sh"
            fd, askpass_path = tempfile.mkstemp(prefix="askpass_", suffix=suffix)
            os.close(fd)
            escaped = password.replace("^", "^^").replace("&", "^&").replace("|", "^|").replace("<", "^<").replace(">", "^>").replace("%", "%%") if sys.platform == "win32" else password.replace("'", "'\"'\"'")
            if sys.platform == "win32":
                content = f"@echo off\r\necho {escaped}\r\n"
            else:
                content = f"#!/bin/sh\nprintf '%s\\n' '{escaped}'\n"
            with open(askpass_path, "w", encoding="utf-8", newline="") as f:
                f.write(content)
            if sys.platform != "win32":
                os.chmod(askpass_path, stat.S_IRWXU)
            env["SSH_ASKPASS"] = askpass_path
            env["SSH_ASKPASS_REQUIRE"] = "force"
            env.setdefault("DISPLAY", "1")

        cmd = ssh_base_args(router_ip, username, port) + ["sh -s"]
        result = subprocess.run(
            cmd,
            input=normalized.encode("utf-8"),
            capture_output=True,
            env=env,
            timeout=timeout,
        )
        stdout = result.stdout.decode("utf-8", errors="replace")
        stderr = result.stderr.decode("utf-8", errors="replace")
        if check and result.returncode != 0:
            raise RuntimeError(f"SSH exited {result.returncode}:\n{stderr}\n{stdout}")
        return subprocess.CompletedProcess(cmd, result.returncode, stdout, stderr)
    finally:
        if askpass_path and os.path.exists(askpass_path):
            try:
                os.remove(askpass_path)
            except OSError:
                pass


def run_ccctest(
    router_ip: str,
    username: str,
    password: Optional[str],
    commands: Iterable[str],
    port: int = 22,
    save: bool = True,
    sync_fs: bool = True,
) -> str:
    """
    Execute a ccctest script cleanly via `/proc/self/fd/0`.
    Remember: `ccctest` on AOT-5221ZY segfaults on bare `GET;` without a parameter name!
    Always pass explicit parameter names (e.g. `GET Enable;`).
    """
    lines = ["RDMNAME config;"]
    lines.extend(line.rstrip() for line in commands if line.strip())
    if save:
        lines.extend(["REQUEST;", "SAVE;", "SEND;"])
    body = "\n".join(lines) + "\n"

    script = (
        "/usr/bin/ccctest -f /proc/self/fd/0 <<'__CCC_EOF__'\n"
        f"{body}"
        "__CCC_EOF__\n"
    )
    if sync_fs:
        script += "sync\n"

    res = run_ssh_sh(router_ip, username, password, script, port=port, check=True)
    return res.stdout


def wait_for_ssh(
    router_ip: str,
    username: str,
    password: Optional[str],
    port: int = 22,
    max_wait_sec: int = 180,
) -> bool:
    """Poll until Dropbear SSH accepts commands (useful after config restore reboot)."""
    deadline = time.time() + max_wait_sec
    while time.time() < deadline:
        try:
            res = run_ssh_sh(
                router_ip,
                username,
                password,
                "cat /proc/uptime\n",
                port=port,
                timeout=10,
                check=True,
            )
            if res.stdout.strip():
                return True
        except Exception:
            time.sleep(5)
    return False
