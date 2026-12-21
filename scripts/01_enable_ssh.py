#!/usr/bin/env python3
"""
Step 1: Emergency Backup & Enable LAN SSH on Airtel Zyxel AOT-5221ZY.

Adapted from sanidhyy/unlock-airtel-router (MIT License).
Downloads and decrypts an original configuration backup first, enables UserLevel=0
and LAN SSH (Dropbear port 22), re-encrypts, and restores to the router.
"""

import argparse
from datetime import datetime
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from zyxel_backup_restore import Logger, ZyxelBackupTool, get_router_credentials


def set_xml_value(parent: ET.Element, name: str, value: str, **attrs: str) -> None:
    node = parent.find(name)
    if node is None:
        node = ET.SubElement(parent, name, PARAMETER="configured", **attrs)
    node.text = value


def offer_ssh_config(router_ip: str, username: str, port: str) -> bool:
    config = Path.home() / ".ssh" / "config"
    entry = f"""Host airtel
    HostName {router_ip}
    User {username}
    Port {port}
    HostKeyAlgorithms +ssh-rsa
    PreferredAuthentications password
    PasswordAuthentication yes
    PubkeyAuthentication no
"""
    print(f"\nOptional ~/.ssh/config entry ({config}):\n\n{entry}")
    ans = input("Add this entry to ~/.ssh/config? [y/N]: ").strip().lower()
    if ans not in ("y", "yes"):
        return False

    existing = config.read_text(encoding="utf-8") if config.exists() else ""
    for line in existing.splitlines():
        fields = line.split()
        if fields and fields[0].lower() == "host" and "airtel" in [x.lower() for x in fields[1:]]:
            Logger.info(f"Host airtel already exists in {config}; leaving unchanged.")
            return True

    config.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform != "win32":
        config.parent.chmod(0o700)
    config.write_text(entry + "\n" + existing, encoding="utf-8")
    if sys.platform != "win32":
        config.chmod(0o600)
    Logger.success(f"Added Host airtel to {config}")
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description="Enable LAN SSH and save emergency factory backup")
    parser.add_argument("-r", "--router", help="Router IP (default 192.168.1.1)")
    parser.add_argument("-u", "--username", help="Router username (default admin)")
    parser.add_argument("-p", "--password", help="Router password")
    parser.add_argument("--no-restore", action="store_true", help="Prepare config-ssh.cfg without uploading")
    parser.add_argument("--yes", action="store_true", help="Upload and reboot without prompt")
    args = parser.parse_args()

    router_ip, username, password = get_router_credentials(args.router, args.username, args.password)

    backup_dir = Path(datetime.now().strftime("backup-%Y%m%d-%H%M%S"))
    backup_dir.mkdir(mode=0o700, exist_ok=True)
    original_cfg = backup_dir / "config-original.cfg"
    original_xml = backup_dir / "config-original.xml"
    ssh_xml = backup_dir / "config-ssh.xml"
    ssh_cfg = backup_dir / "config-ssh.cfg"

    tool = ZyxelBackupTool(router_ip)
    if not tool.login(username, password):
        raise SystemExit("Login failed")
    if not tool.download_backup(str(original_cfg)):
        raise SystemExit("Backup download failed")
    if not tool.decrypt_backup(str(original_cfg), str(original_xml)):
        raise SystemExit("Backup decryption failed")

    tree = ET.parse(original_xml)
    root = tree.getroot()
    account = next(
        (entry for entry in root.findall("X_5067F0_Ext/LoginPrivilegeMgmt/*") if entry.findtext("UserName") == username),
        None,
    )
    remote = root.find("X_5067F0_RemoteMGMT")
    ssh = root.find("X_5067F0_RemoteMGMT/SSH")
    if account is None or remote is None or ssh is None:
        raise SystemExit("Could not find LoginPrivilegeMgmt / RemoteMGMT / SSH nodes in backup XML")

    port = ssh.findtext("Port", "22")
    set_xml_value(account, "UserLevel", "0", TYPE="uint8", MIN="0", MAX="2")
    set_xml_value(remote, "Enable", "1", TYPE="boolean")
    set_xml_value(ssh, "Interface", "LAN", TYPE="string", LENGTH="64")
    set_xml_value(ssh, "Port", port, TYPE="uint32", MIN="0", MAX="4294967295")

    tree.write(ssh_xml, encoding="UTF-8", xml_declaration=True, short_empty_elements=False)
    if not tool.encrypt_config(str(ssh_xml), str(ssh_cfg)):
        raise SystemExit("Encryption failed")

    Logger.success(f"Backups saved in {backup_dir}/ (keep config-original.* safe!)")
    if args.no_restore:
        Logger.info("--no-restore set; skipping upload.")
        return

    if not args.yes:
        ans = input("Upload config-ssh.cfg and reboot router now? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            Logger.info("Upload cancelled.")
            return

    if not tool.login(username, password):
        raise SystemExit("Re-login before restore failed")
    if not tool.restore_backup(str(ssh_cfg)):
        raise SystemExit("Restore failed")

    offer_ssh_config(router_ip, username, port)
    print("\nOnce the router finishes rebooting (~90-120s), proceed to Step 2:")
    print("  python scripts/02_unlock_ui.py")


if __name__ == "__main__":
    main()
