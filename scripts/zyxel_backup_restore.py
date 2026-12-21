#!/usr/bin/env python3
"""
Zyxel / Airtel AOT-5221ZY (PX5311-R0) Configuration Backup & Restore Tool
=========================================================================

Adapted from sanidhyy/unlock-airtel-router (MIT License; see THIRD_PARTY_NOTICES.md)
with the AOT-5221ZY /cgi-bin/login_advance.cgi raw-MD5 login fix:
  - Only applies encodeURIComponent() escaping before MD5(password + ":" + sid)
    when the router's login HTML actually uses encodeURIComponent().
  - AOT-5221ZY (R_2.11) computes hex_md5(password + ":" + sid) directly.

Commands:
  download   Download encrypted backup (.cfg) from router via HTTP
  decrypt    Decrypt .cfg backup to TR-069 XML using OpenSSL AES-256-CBC (-md MD5)
  encrypt    Encrypt XML configuration back to .cfg format
  restore    Upload encrypted .cfg to router and trigger reboot
"""

import argparse
import getpass
import http.cookiejar
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional, Tuple

ENCRYPTION_PASSWORD = "EwhJaD44DfprDOs7OXx9jzAtLg5PKtD8"
DEFAULT_ROUTER_IP = "192.168.1.1"
DEFAULT_USERNAME = "admin"


def _find_openssl() -> str:
    found = shutil.which("openssl")
    if found:
        return found
    if sys.platform == "win32":
        for candidate in (
            r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe",
            r"C:\Program Files\Git\usr\bin\openssl.exe",
            r"C:\Program Files\Git\mingw64\bin\openssl.exe",
        ):
            if os.path.exists(candidate):
                return candidate
    raise FileNotFoundError("OpenSSL binary not found in PATH")


class Colors:
    RED = "\033[0;31m"
    GREEN = "\033[0;32m"
    YELLOW = "\033[1;33m"
    BLUE = "\033[0;34m"
    NC = "\033[0m"


class Logger:
    @staticmethod
    def info(msg: str) -> None:
        print(f"{Colors.BLUE}[INFO]{Colors.NC} {msg}")

    @staticmethod
    def success(msg: str) -> None:
        print(f"{Colors.GREEN}[SUCCESS]{Colors.NC} {msg}")

    @staticmethod
    def warning(msg: str) -> None:
        print(f"{Colors.YELLOW}[WARNING]{Colors.NC} {msg}")

    @staticmethod
    def error(msg: str) -> None:
        print(f"{Colors.RED}[ERROR]{Colors.NC} {msg}", file=sys.stderr)

    @staticmethod
    def header(msg: str) -> None:
        print(f"\n{Colors.GREEN}{'=' * 50}{Colors.NC}")
        print(f"{Colors.GREEN}{msg}{Colors.NC}")
        print(f"{Colors.GREEN}{'=' * 50}{Colors.NC}")


def _load_env_file(env_path: Path) -> dict:
    values = {}
    if not env_path.exists():
        return values
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if value.startswith('"'):
            try:
                value = json.loads(value)
            except json.JSONDecodeError:
                value = value.strip('"')
        elif value.startswith("'") and value.endswith("'"):
            value = value[1:-1]
        values[key.strip()] = value
    return values


def get_router_credentials(
    router_ip: Optional[str] = None,
    username: Optional[str] = None,
    password: Optional[str] = None,
    require_password: bool = True,
    save_env: bool = True,
) -> Tuple[str, str, Optional[str]]:
    """
    Resolve router credentials from CLI overrides -> environment -> local .env -> prompt.
    Never writes secrets into tracked repo directories (only gitignored .env if save_env=True).
    """
    cwd_env = Path.cwd() / ".env"
    script_env = Path(__file__).resolve().with_name(".env")
    env_file = cwd_env if cwd_env.exists() else script_env

    values = _load_env_file(env_file)
    for k in ("ROUTER_IP", "USERNAME", "PASSWORD"):
        if os.environ.get(k):
            values[k] = os.environ[k]
    if router_ip:
        values["ROUTER_IP"] = router_ip
    if username:
        values["USERNAME"] = username
    if password:
        values["PASSWORD"] = password

    prompted = False
    for key, label, default in [
        ("ROUTER_IP", "Router IP", DEFAULT_ROUTER_IP),
        ("USERNAME", "Username", DEFAULT_USERNAME),
    ]:
        if not values.get(key):
            values[key] = input(f"{label} [{default}]: ").strip() or default
            prompted = True

    if require_password and not values.get("PASSWORD"):
        values["PASSWORD"] = getpass.getpass("Router password: ")
        if not values["PASSWORD"]:
            raise SystemExit("Password is required")
        prompted = True

    if prompted and save_env:
        with env_file.open("w", encoding="utf-8") as handle:
            if sys.platform != "win32":
                env_file.chmod(0o600)
            for key in ("ROUTER_IP", "USERNAME", "PASSWORD"):
                if values.get(key) is not None:
                    handle.write(f"{key}={json.dumps(values[key], ensure_ascii=False)}\n")
        Logger.info(f"Router details saved to gitignored {env_file}")

    return values["ROUTER_IP"], values["USERNAME"], values.get("PASSWORD")


class ZyxelBackupTool:
    def __init__(self, router_ip: str = DEFAULT_ROUTER_IP):
        self.base_url = (router_ip if "://" in router_ip else f"http://{router_ip}").rstrip("/")
        parsed = urllib.parse.urlsplit(self.base_url)
        if (
            parsed.scheme != "http"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Router must be an IP address or bare http://host URL")

        self.cookie_jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookie_jar)
        )

    @staticmethod
    def _calculate_md5(data: str) -> str:
        return hashlib.md5(data.encode("latin-1")).hexdigest()

    def _make_request(
        self,
        url: str,
        data: Optional[dict] = None,
        headers: Optional[dict] = None,
        timeout: int = 15,
    ) -> bytes:
        hdrs = dict(headers) if headers else {}
        encoded = urllib.parse.urlencode(data).encode() if data is not None else None
        req = urllib.request.Request(url, data=encoded, headers=hdrs)
        with self.opener.open(req, timeout=timeout) as resp:
            return resp.read()

    def login(self, username: str, password: str) -> bool:
        Logger.header("Logging into Router")
        Logger.info(f"Router: {self.base_url}")
        Logger.info(f"Username: {username}")

        try:
            self.cookie_jar.clear()
            login_url = f"{self.base_url}/cgi-bin/login_advance.cgi"
            Logger.info("Fetching login page...")
            login_page = self._make_request(login_url).decode("utf-8", errors="ignore")

            sid_match = re.search(r"var sid\s*=\s*'([^']+)'", login_page)
            if not sid_match:
                Logger.error("Failed to extract SID from login page")
                return False
            sid = sid_match.group(1)

            # AOT-5221ZY /cgi-bin/login_advance.cgi hashes raw password:sid unless encodeURIComponent is present
            effective_pwd = password
            if "encodeURIComponent" in login_page:
                quoted = urllib.parse.quote(password, safe="!'()*")
                effective_pwd = re.sub(
                    r"%[0-9A-F]{2}", lambda m: m.group(0).lower(), quoted
                )

            password_hash = self._calculate_md5(f"{effective_pwd}:{sid}")
            Logger.info("Authenticating...")
            self._make_request(
                login_url,
                data={
                    "Loginuser": username,
                    "LoginPasswordValue": password_hash,
                    "LoginSidValue": sid,
                    "submitValue": "1",
                },
            )

            for cookie in self.cookie_jar:
                if cookie.name == "COOKIE_SESSION_KEY":
                    Logger.success("Login successful!")
                    return True

            Logger.error("Login failed! (Check username/password/LAN reachability)")
            return False
        except Exception as exc:
            Logger.error(f"Login error: {exc}")
            return False

    def download_backup(self, output_file: str) -> bool:
        Logger.header("Downloading Backup from Router")
        try:
            backup_url = f"{self.base_url}/cgi-bin/backupRestore.cgi"
            headers = {"Referer": backup_url}
            Logger.info("Triggering backup export...")
            self._make_request(backup_url, data={"configFilter": "1"}, headers=headers)

            Logger.info("Downloading /romfile.cfg...")
            backup_data = self._make_request(f"{self.base_url}/romfile.cfg", headers=headers)
            Path(output_file).write_bytes(backup_data)

            if len(backup_data) > 0 and backup_data[:8] == b"Salted__":
                Logger.success(f"Backup downloaded: {output_file} ({len(backup_data)} bytes)")
                return True

            Logger.error("Downloaded file is not OpenSSL-encrypted (expected Salted__ header)")
            return False
        except Exception as exc:
            Logger.error(f"Download error: {exc}")
            return False

    def decrypt_backup(
        self, input_file: str, output_file: str, password: str = ENCRYPTION_PASSWORD
    ) -> bool:
        Logger.header("Decrypting Backup File")
        if not os.path.exists(input_file):
            Logger.error(f"Input file not found: {input_file}")
            return False

        try:
            openssl_bin = _find_openssl()
            res = subprocess.run(
                [
                    openssl_bin,
                    "aes-256-cbc",
                    "-md",
                    "MD5",
                    "-k",
                    password,
                    "-d",
                    "-in",
                    input_file,
                    "-out",
                    output_file,
                ],
                capture_output=True,
                text=True,
            )
            if res.returncode != 0 and "bad decrypt" in res.stderr:
                Logger.error("Decryption failed (wrong key or corrupt file)")
                return False

            if os.path.exists(output_file) and os.path.getsize(output_file) > 0:
                first_line = Path(output_file).read_text(encoding="utf-8", errors="ignore").splitlines()[0]
                if first_line.strip().startswith("<?xml"):
                    Logger.success(
                        f"Decrypted XML written to {output_file} ({os.path.getsize(output_file)} bytes)"
                    )
                    return True

            Logger.error("Decrypted output is not valid XML")
            return False
        except FileNotFoundError:
            Logger.error("OpenSSL binary not found in PATH")
            return False
        except Exception as exc:
            Logger.error(f"Decryption error: {exc}")
            return False

    def encrypt_config(
        self, input_file: str, output_file: str, password: str = ENCRYPTION_PASSWORD
    ) -> bool:
        Logger.header("Encrypting Configuration File")
        if not os.path.exists(input_file):
            Logger.error(f"Input XML not found: {input_file}")
            return False

        try:
            openssl_bin = _find_openssl()
            res = subprocess.run(
                [
                    openssl_bin,
                    "aes-256-cbc",
                    "-md",
                    "MD5",
                    "-k",
                    password,
                    "-e",
                    "-in",
                    input_file,
                    "-out",
                    output_file,
                ],
                capture_output=True,
                text=True,
            )
            if res.returncode != 0:
                Logger.error(f"Encryption failed: {res.stderr}")
                return False

            data = Path(output_file).read_bytes()
            if data[:8] == b"Salted__":
                Logger.success(f"Encrypted config written to {output_file} ({len(data)} bytes)")
                return True
            Logger.error("Encrypted file missing Salted__ header")
            return False
        except FileNotFoundError:
            Logger.error("OpenSSL binary not found in PATH")
            return False
        except Exception as exc:
            Logger.error(f"Encryption error: {exc}")
            return False

    def restore_backup(self, config_file: str) -> bool:
        Logger.header("Restoring Configuration to Router")
        Logger.warning("Uploading configuration will reboot the router!")
        file_data = Path(config_file).read_bytes()
        if file_data[:8] != b"Salted__":
            Logger.error("Configuration file must be encrypted first (Salted__ header missing)")
            return False

        try:
            backup_url = f"{self.base_url}/cgi-bin/backupRestore.cgi"
            boundary = "----WebKitFormBoundary" + os.urandom(16).hex()
            headers = {
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Referer": backup_url,
            }
            body = b"\r\n".join(
                [
                    f"--{boundary}".encode(),
                    b'Content-Disposition: form-data; name="tools_FW_UploadFile"; filename="config.cfg"',
                    b"Content-Type: application/octet-stream",
                    b"",
                    file_data,
                    f"--{boundary}".encode(),
                    b'Content-Disposition: form-data; name="postflag"',
                    b"",
                    b"1",
                    f"--{boundary}--".encode(),
                    b"",
                ]
            )
            req = urllib.request.Request(backup_url, data=body, headers=headers)
            with self.opener.open(req, timeout=20):
                pass
            Logger.success("Configuration uploaded! Router is rebooting (~90-120 seconds)...")
            return True
        except Exception as exc:
            Logger.error(f"Restore error: {exc}")
            return False


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Zyxel / Airtel AOT-5221ZY Backup & Restore Tool",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("command", choices=["download", "decrypt", "encrypt", "restore"])
    parser.add_argument("-r", "--router", default=DEFAULT_ROUTER_IP, help="Router IP or URL")
    parser.add_argument("-u", "--username", default=DEFAULT_USERNAME, help="Router username")
    parser.add_argument("-p", "--password", help="Router password")
    parser.add_argument("-i", "--input", help="Input file path")
    parser.add_argument("-o", "--output", help="Output file path")
    parser.add_argument("-k", "--key", default=ENCRYPTION_PASSWORD, help="OpenSSL passphrase")
    parser.add_argument("--yes", action="store_true", help="Skip interactive confirmation on restore")
    args = parser.parse_args()

    tool = ZyxelBackupTool(args.router)

    if args.command == "download":
        _, user, pwd = get_router_credentials(args.router, args.username, args.password)
        if not args.output:
            raise SystemExit("--output is required for download")
        if tool.login(user, pwd) and tool.download_backup(args.output):
            sys.exit(0)
        sys.exit(1)

    elif args.command == "decrypt":
        if not args.input or not args.output:
            raise SystemExit("--input and --output are required for decrypt")
        sys.exit(0 if tool.decrypt_backup(args.input, args.output, args.key) else 1)

    elif args.command == "encrypt":
        if not args.input or not args.output:
            raise SystemExit("--input and --output are required for encrypt")
        sys.exit(0 if tool.encrypt_config(args.input, args.output, args.key) else 1)

    elif args.command == "restore":
        if not args.input:
            raise SystemExit("--input is required for restore")
        if not args.yes:
            confirm = input("Type RESTORE to overwrite router config and reboot: ").strip()
            if confirm != "RESTORE":
                Logger.info("Restore cancelled")
                sys.exit(0)
        _, user, pwd = get_router_credentials(args.router, args.username, args.password)
        if tool.login(user, pwd) and tool.restore_backup(args.input):
            sys.exit(0)
        sys.exit(1)


if __name__ == "__main__":
    main()
