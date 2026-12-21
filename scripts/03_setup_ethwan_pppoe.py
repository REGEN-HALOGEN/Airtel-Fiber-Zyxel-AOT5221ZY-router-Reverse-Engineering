#!/usr/bin/env python3
"""
Step 3: Configure Standalone Ethernet WAN (LAN4) + PPPoE (or DHCP/IPoE) on AOT-5221ZY.

Automates every firmware workaround required for stock Airtel AOT-5221ZY (R_2.11):
  Stage A (XML backup edit & restore):
    - Sets X_5067F0_Ext/WANSwitch: WANMode=ETHER, WanAutoDetect=0
      (disarms linkdetection so it cannot clobber ManagementServer.URL or routes)
    - Sets WANDevice/i1/X_5067F0_GponInterafceConfig/Enable=0
      (unlocks ETH Connections Table in broadband.cgi)
    - Parks GPON WCD.1.WANPPPConnection.1 Enable=0 (never deletes WCD.1)
    - Provisions WCD.3.WANPPPConnection.1 (ppp131) on nas0_notag (or nas0_<vlan>)
      with user ISP PPPoE credentials, MTU/MRU, and updates Layer3Forwarding DCS
    - Disables X_5067F0_Bras (5-min watchdog), X_5067F0_DeviceRecognition, EnableCWMP,
      PeriodicInformEnable, and Airtel_Zerotouch* guest SSIDs
    - Optionally adjusts LAN IP / subnet / DHCP range

  Stage B (Post-reboot persistent SSH setup & B-NEW-1 runtime fix):
    - Installs /etc/rc4_mstc.d/S99zz_ethwan_fix:
        1. Clears /tmp/braslockpid & forces X_5067F0_Bras/DeviceRecognition/CWMP=0
        2. Waits up to 180s for nas0_notag (or nas0_<vlan>) & /etc/ppp/options_*
        3. Clones optional WAN MAC onto nas0 + WAN subinterface (if --clone-mac given)
        4. Fixes firmware bug B-NEW-1 in libbemodules.so (`pppoe_srv_name <svc>linkname ppp131`
           -> missing newline before `linkname ppp131`) via safe awk rewrite
        5. Optionally stops radvd on IPv4-only ISPs (`--disable-radvd`)
        6. Starts /bin/pppd cleanly and persists via `ccctest SAVE;` + `sync`
    - Ensures /etc/rc.local UI unlock hook is present
"""

import argparse
from datetime import datetime
import ipaddress
from pathlib import Path
import re
import time
import xml.etree.ElementTree as ET

from ssh_helper import run_ccctest, run_ssh_sh, wait_for_ssh
from zyxel_backup_restore import Logger, ZyxelBackupTool, get_router_credentials

MAC_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def ensure_path(root: ET.Element, path: str) -> ET.Element:
    cur = root
    for part in path.split("/"):
        nxt = cur.find(part)
        if nxt is None:
            nxt = ET.SubElement(cur, part)
        cur = nxt
    return cur


def set_leaf(parent: ET.Element, tag: str, value: str, **attrs: str) -> None:
    node = parent.find(tag)
    if node is None:
        node = ET.SubElement(parent, tag, PARAMETER="configured", **attrs)
    node.text = value


def patch_config_xml(
    src_xml: Path,
    dst_xml: Path,
    pppoe_user: str,
    pppoe_pass: str,
    service_name: str,
    wan_proto: str,
    vlan_id: int,
    vlan_prio: int,
    mtu: int,
    lan_ip: str = "",
    lan_mask: str = "255.255.255.0",
    dhcp_start: str = "",
    dhcp_end: str = "",
    scrub_acs: bool = False,
) -> None:
    tree = ET.parse(src_xml)
    root = tree.getroot()

    # 1. Disable GPON interface flag (reveals ETH Connections Table in broadband.cgi)
    gpon = ensure_path(root, "WANDevice/i1/X_5067F0_GponInterafceConfig")
    set_leaf(gpon, "IfName", "nas0", TYPE="string", LENGTH="64")
    set_leaf(gpon, "Enable", "0", TYPE="boolean")

    # 2. Switch WAN mode to ETHER and disarm linkdetection auto-switching
    wansw = ensure_path(root, "X_5067F0_Ext/WANSwitch")
    set_leaf(wansw, "WANMode", "ETHER", TYPE="string", LENGTH="32")
    set_leaf(wansw, "WanAutoDetect", "0", TYPE="boolean")

    eth_if = ensure_path(root, "WANDevice/i1/WANEthernetInterfaceConfig")
    set_leaf(eth_if, "X_5067F0_IfName", "nas0", TYPE="string", LENGTH="64")
    set_leaf(eth_if, "Enable", "1", TYPE="boolean")

    # 3. Park legacy GPON WAN profiles without deleting WCD.1 (factory RDM references it)
    for parked_path in (
        "WANDevice/i1/WANConnectionDevice/i1/WANPPPConnection/i1",
        "WANDevice/i1/WANConnectionDevice/i2/WANIPConnection/i1",
    ):
        node = root.find(parked_path)
        if node is not None:
            set_leaf(node, "Enable", "0", TYPE="boolean")

    # 4. Provision WCD.3 (Ethernet WAN on LAN4)
    wcd3 = ensure_path(root, "WANDevice/i1/WANConnectionDevice/i3")
    ifname_l2 = f"nas0_{vlan_id}" if vlan_id > 0 else "nas0_notag"
    en_vlan = "1" if vlan_id > 0 else "0"

    if wan_proto == "pppoe":
        ip_i1 = root.find("WANDevice/i1/WANConnectionDevice/i3/WANIPConnection/i1")
        if ip_i1 is not None:
            set_leaf(ip_i1, "Enable", "0", TYPE="boolean")

        ppp_i1 = ensure_path(wcd3, "WANPPPConnection/i1")
        set_leaf(ppp_i1, "Enable", "1", TYPE="boolean")
        set_leaf(ppp_i1, "Name", "Eth_Internet", TYPE="string", LENGTH="256")
        set_leaf(ppp_i1, "ConnectionType", "IP_Routed", TYPE="string", LENGTH="16")
        set_leaf(ppp_i1, "X_5067F0_AddressingType", "Dynamic", TYPE="string", LENGTH="15")
        set_leaf(ppp_i1, "ConnectionTrigger", "AlwaysOn", TYPE="string", LENGTH="16")
        set_leaf(ppp_i1, "X_5067F0_PPPAuthenticationProtocol", "AUTO", TYPE="string", LENGTH="16")
        set_leaf(ppp_i1, "NATEnabled", "1", TYPE="boolean")
        set_leaf(ppp_i1, "Username", pppoe_user, TYPE="string", LENGTH="64")
        set_leaf(ppp_i1, "Password", pppoe_pass, TYPE="string", LENGTH="64")
        set_leaf(ppp_i1, "PPPoEServiceName", service_name, TYPE="string", LENGTH="256")
        set_leaf(ppp_i1, "X_5067F0_SERVICELIST", "INTERNET", TYPE="string", LENGTH="256")
        set_leaf(ppp_i1, "X_5067F0_Enable_VLANID", en_vlan, TYPE="boolean")
        set_leaf(ppp_i1, "X_5067F0_VLANID", str(vlan_id), TYPE="uint16", MIN="0", MAX="5000")
        set_leaf(ppp_i1, "X_5067F0_VlanMux8021p", str(vlan_prio), TYPE="uint8", MIN="0", MAX="7")
        set_leaf(ppp_i1, "X_5067F0_IfName", ifname_l2, TYPE="string", LENGTH="64")
        set_leaf(ppp_i1, "X_5067F0_InterfaceName", "ppp131", TYPE="string", LENGTH="64")
        set_leaf(ppp_i1, "MaxMTUSize", str(mtu), TYPE="uint16", MIN="68", MAX="1500")
        set_leaf(ppp_i1, "MaxMRUSize", str(mtu), TYPE="uint16", MIN="68", MAX="1500")
        set_leaf(ppp_i1, "X_5067F0_IPv6Enabled", "0", TYPE="boolean")
        set_leaf(ppp_i1, "X_5067F0_DualStack", "0", TYPE="uint8", MIN="0", MAX="2")
        target_dcs = "InternetGatewayDevice.WANDevice.1.WANConnectionDevice.3.WANPPPConnection.1"
    else:
        ppp_i1 = root.find("WANDevice/i1/WANConnectionDevice/i3/WANPPPConnection/i1")
        if ppp_i1 is not None:
            set_leaf(ppp_i1, "Enable", "0", TYPE="boolean")
        ip_i1 = ensure_path(wcd3, "WANIPConnection/i1")
        set_leaf(ip_i1, "Enable", "1", TYPE="boolean")
        set_leaf(ip_i1, "Name", "Eth_Internet", TYPE="string", LENGTH="256")
        set_leaf(ip_i1, "ConnectionType", "IP_Routed", TYPE="string", LENGTH="13")
        set_leaf(ip_i1, "AddressingType", "DHCP", TYPE="string", LENGTH="8")
        set_leaf(ip_i1, "NATEnabled", "1", TYPE="boolean")
        set_leaf(ip_i1, "X_5067F0_SERVICELIST", "INTERNET", TYPE="string", LENGTH="256")
        set_leaf(ip_i1, "X_5067F0_Enable_VLANID", en_vlan, TYPE="boolean")
        set_leaf(ip_i1, "X_5067F0_VLANID", str(vlan_id), TYPE="uint16", MIN="0", MAX="5000")
        set_leaf(ip_i1, "X_5067F0_VlanMux8021p", str(vlan_prio), TYPE="uint8", MIN="0", MAX="7")
        set_leaf(ip_i1, "X_5067F0_IfName", ifname_l2, TYPE="string", LENGTH="64")
        target_dcs = "InternetGatewayDevice.WANDevice.1.WANConnectionDevice.3.WANIPConnection.1"

    # 5. Update Layer3Forwarding and X_5067F0_IPv6Layer3Forwarding default connection services
    l3 = ensure_path(root, "Layer3Forwarding")
    set_leaf(l3, "DefaultConnectionService", target_dcs, EXTATTR="0x0800", TYPE="string", LENGTH="256")
    l3_multi = ensure_path(l3, "X_5067F0_DefaultConnectionService")
    set_leaf(l3_multi, "DefaultConnectionService_ETHER", target_dcs, TYPE="string", LENGTH="256")

    l3v6 = ensure_path(root, "X_5067F0_IPv6Layer3Forwarding")
    set_leaf(l3v6, "DefaultConnectionService", target_dcs, EXTATTR="0x0802", TYPE="string", LENGTH="256")
    l3v6_multi = ensure_path(l3v6, "MultiLinkTypeDefaultConnectionService")
    set_leaf(l3v6_multi, "DefaultConnectionService_ETHER", target_dcs, TYPE="string", LENGTH="256")

    # 6. Disable Airtel BRAS-lock 5-minute watchdog & CWMP/TR-069
    bras = ensure_path(root, "X_5067F0_Bras")
    set_leaf(bras, "Enable", "0", TYPE="boolean")

    mgmt = ensure_path(root, "ManagementServer")
    set_leaf(mgmt, "EnableCWMP", "0", TYPE="boolean")
    set_leaf(mgmt, "PeriodicInformEnable", "0", EXTATTR="0x0800", TYPE="boolean")
    if wan_proto == "pppoe":
        set_leaf(mgmt, "X_5067F0_DefaultRouteInterface", "ppp131", TYPE="string", LENGTH="16")
    if scrub_acs:
        set_leaf(mgmt, "URL", "", EXTATTR="0x0800", TYPE="string", LENGTH="256")
        set_leaf(mgmt, "Username", "", EXTATTR="0x0800", TYPE="string", LENGTH="256")
        set_leaf(mgmt, "Password", "", EXTATTR="0x0800", TYPE="string", LENGTH="256")

    # 7. Ensure hidden Airtel_Zerotouch* SSIDs stay disabled
    for wlan in root.findall("LANDevice/i1/WLANConfiguration/*"):
        ssid = wlan.findtext("SSID", "")
        if ssid.startswith("Airtel_Zerotouch"):
            set_leaf(wlan, "Enable", "0", TYPE="boolean")

    # 8. Optional LAN IP / DHCP pool adjustment
    if lan_ip:
        ip_obj = ipaddress.IPv4Address(lan_ip)
        lan_mgmt = ensure_path(root, "LANDevice/i1/LANHostConfigManagement")
        lan_if1 = ensure_path(lan_mgmt, "IPInterface/i1")
        set_leaf(lan_if1, "Enable", "1", TYPE="boolean")
        set_leaf(lan_if1, "IPInterfaceIPAddress", lan_ip, TYPE="string", LENGTH="16")
        set_leaf(lan_if1, "IPInterfaceSubnetMask", lan_mask, TYPE="string", LENGTH="16")
        set_leaf(lan_mgmt, "IPRouters", lan_ip, EXTATTR="0x0800", TYPE="string", LENGTH="64")
        set_leaf(lan_mgmt, "SubnetMask", lan_mask, EXTATTR="0x0800", TYPE="string", LENGTH="16")
        set_leaf(lan_mgmt, "DNSServers", lan_ip, EXTATTR="0x0800", TYPE="string", LENGTH="64")
        set_leaf(lan_mgmt, "DHCPServerEnable", "1", EXTATTR="0x0800", TYPE="boolean")
        set_leaf(lan_mgmt, "DHCPServerConfigurable", "1", EXTATTR="0x0800", TYPE="boolean")

        prefix = ".".join(str(ip_obj).split(".")[:3])
        d_start = dhcp_start or f"{prefix}.100"
        d_end = dhcp_end or f"{prefix}.199"
        set_leaf(lan_mgmt, "MinAddress", d_start, EXTATTR="0x0800", TYPE="string", LENGTH="16")
        set_leaf(lan_mgmt, "MaxAddress", d_end, EXTATTR="0x0800", TYPE="string", LENGTH="16")

    tree.write(dst_xml, encoding="UTF-8", xml_declaration=True, short_empty_elements=False)


def build_boot_fix_script(
    wan_if: str,
    service_name: str,
    clone_mac: str,
    disable_radvd: bool,
    scrub_acs: bool,
) -> str:
    # Build safe POSIX init script installed at /etc/rc4_mstc.d/S99zz_ethwan_fix
    lines = [
        "#!/bin/sh",
        'case "$1" in',
        "start)",
        "(",
        "    LOG=/tmp/ethwan-fix.log",
        '    echo "ETH WAN fix started" > "$LOG"',
        "",
        "    # Kill Airtel 5-minute BRAS-lock watchdog timer if started early in boot",
        "    if [ -f /tmp/braslockpid ]; then",
        '        kill "$(cat /tmp/braslockpid 2>/dev/null)" 2>/dev/null',
        "        rm -f /tmp/braslockpid",
        '        echo "Cleared /tmp/braslockpid" >> "$LOG"',
        "    fi",
        "",
        "    # Wait until CCC RDM ready, then force anti-lock / anti-CWMP defaults",
        "    C=0",
        '    while [ "$C" -lt 90 ] && [ ! -f /tmp/ccc_be_ready ]; do',
        "        sleep 1",
        "        C=$((C + 1))",
        "    done",
        "    /usr/bin/ccctest -f /proc/self/fd/0 >/dev/null 2>&1 <<'__CCC_LOCK_EOF__'",
        "RDMNAME config;",
        "REQUEST;",
        "SEL InternetGatewayDevice.X_5067F0_Bras;",
        "SET Enable boolean 0;",
        "SEND;",
        "REQUEST;",
        "SEL InternetGatewayDevice.X_5067F0_DeviceRecognition;",
        "SET Enable boolean 0;",
        "SEND;",
        "REQUEST;",
        "SEL InternetGatewayDevice.ManagementServer;",
        "SET EnableCWMP boolean 0;",
        "SET PeriodicInformEnable boolean 0;",
        "SEND;",
        "REQUEST;",
        "SEL InternetGatewayDevice.X_5067F0_Ext.WANSwitch;",
        "SET WanAutoDetect boolean 0;",
        "SEND;",
        "REQUEST;",
        "SEL InternetGatewayDevice.WANDevice.1.X_5067F0_GponInterafceConfig;",
        "SET Enable boolean 0;",
        "SEND;",
        "__CCC_LOCK_EOF__",
    ]

    if scrub_acs:
        lines.extend(
            [
                "    iptables -t nat -F CURRENT_ACS 2>/dev/null",
                "    iptables -t mangle -F CURRENT_ACS 2>/dev/null",
            ]
        )

    if disable_radvd:
        lines.extend(
            [
                "    killall radvd 2>/dev/null",
                '    echo "Stopped radvd (IPv4-only LAN)" >> "$LOG"',
            ]
        )

    lines.extend(
        [
            f'    WAN_IF="{wan_if}"',
            f'    OPT_FILE="/etc/ppp/options_${{WAN_IF}}"',
            "    COUNT=0",
            '    while [ "$COUNT" -lt 180 ]; do',
            '        if [ -f "$OPT_FILE" ] && ip link show "$WAN_IF" >/dev/null 2>&1; then',
            '            echo "Found $OPT_FILE and $WAN_IF" >> "$LOG"',
            "            break",
            "        fi",
            "        sleep 1",
            "        COUNT=$((COUNT + 1))",
            "    done",
            '    if [ "$COUNT" -ge 180 ]; then',
            '        echo "Timed out waiting for $WAN_IF" >> "$LOG"',
            "        exit 1",
            "    fi",
            "    sleep 2",
            "    NEED_RESTART=0",
        ]
    )

    if clone_mac:
        lines.extend(
            [
                f'    TARGET_MAC="{clone_mac.lower()}"',
                '    CUR_MAC=$(cat /sys/class/net/"$WAN_IF"/address 2>/dev/null)',
                '    if [ "$CUR_MAC" != "$TARGET_MAC" ]; then',
                '        ip link set dev "$WAN_IF" down 2>/dev/null',
                "        ip link set dev nas0 down 2>/dev/null",
                '        ip link set dev nas0 address "$TARGET_MAC" 2>/dev/null',
                "        ip link set dev nas0 up 2>/dev/null",
                '        ip link set dev "$WAN_IF" address "$TARGET_MAC" 2>/dev/null',
                '        ip link set dev "$WAN_IF" up 2>/dev/null',
                '        echo "Cloned WAN MAC to $TARGET_MAC" >> "$LOG"',
                "        NEED_RESTART=1",
                "    fi",
            ]
        )

    if service_name:
        safe_svc = service_name.replace("'", "'\"'\"'")
        lines.extend(
            [
                f"    SVC_NAME='{safe_svc}'",
                "    if grep -q 'pppoe_srv_name .*linkname ppp131' \"$OPT_FILE\" 2>/dev/null; then",
                "        TMP_OPT=$(mktemp)",
                "        awk -v svc=\"$SVC_NAME\" '{",
                '            if ($0 ~ /^pppoe_srv_name .*linkname ppp131$/) {',
                '                print "pppoe_srv_name " svc',
                '                print "linkname ppp131"',
                "            } else { print $0 }",
                '        }\' "$OPT_FILE" > "$TMP_OPT" && mv "$TMP_OPT" "$OPT_FILE"',
                '        echo "Fixed B-NEW-1 missing newline in $OPT_FILE" >> "$LOG"',
                "        NEED_RESTART=1",
                "    fi",
            ]
        )

    lines.extend(
        [
            '    if ! ps w | grep "[p]ppd.*${OPT_FILE}" >/dev/null 2>&1; then',
            "        NEED_RESTART=1",
            "    fi",
            '    if [ "$NEED_RESTART" -eq 1 ]; then',
            "        killall pppd 2>/dev/null",
            "        sleep 1",
            '        /bin/pppd file "$OPT_FILE" "$WAN_IF" >/tmp/pppd-info.tmp 2>&1 &',
            '        echo "Started pppd on $WAN_IF" >> "$LOG"',
            "    fi",
            '    echo "ETH WAN fix completed" >> "$LOG"',
            ") </dev/null >/dev/null 2>&1 &",
            ";;",
            "esac",
            "exit 0",
        ]
    )
    return "\n".join(lines) + "\n"


def install_ssh_runtime(
    router_ip: str,
    username: str,
    password: str,
    ssh_port: int,
    wan_if: str,
    service_name: str,
    clone_mac: str,
    disable_radvd: bool,
    scrub_acs: bool,
) -> None:
    Logger.header("Installing Persistent Ethernet WAN Boot Fix over SSH")
    boot_script = build_boot_fix_script(wan_if, service_name, clone_mac, disable_radvd, scrub_acs)

    remote_sh = f"""
cat <<'__S99_EOF__' > /etc/rc4_mstc.d/S99zz_ethwan_fix
{boot_script}__S99_EOF__
chmod 755 /etc/rc4_mstc.d/S99zz_ethwan_fix
sh -n /etc/rc4_mstc.d/S99zz_ethwan_fix || exit 1
/etc/rc4_mstc.d/S99zz_ethwan_fix start
sleep 6
/usr/bin/ccctest -f /proc/self/fd/0 <<'__CCC_SAVE__'
RDMNAME config;
REQUEST;
SAVE;
SEND;
__CCC_SAVE__
sync
echo "===ETHWAN_FIX_LOG==="
cat /tmp/ethwan-fix.log 2>/dev/null
echo "===PPP131_IF==="
ifconfig ppp131 2>/dev/null || echo "ppp131 not yet up (check ISP cable in LAN4 or /tmp/pppd-info.tmp)"
"""
    res = run_ssh_sh(router_ip, username, password, remote_sh, port=ssh_port, timeout=90)
    print(res.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Provision Ethernet WAN (LAN4) PPPoE + B-NEW-1/BrasLock fixes on AOT-5221ZY"
    )
    parser.add_argument("-r", "--router", help="Current router IP (default from .env or 192.168.1.1)")
    parser.add_argument("-u", "--username", help="Router admin username")
    parser.add_argument("-p", "--password", help="Router admin password")
    parser.add_argument("--ssh-port", type=int, default=22, help="SSH port (default 22)")
    parser.add_argument("--wan-proto", choices=["pppoe", "dhcp"], default="pppoe")
    parser.add_argument("--pppoe-user", default="", help="ISP PPPoE username")
    parser.add_argument("--pppoe-pass", default="", help="ISP PPPoE password")
    parser.add_argument("--service-name", default="", help="Optional PPPoE service name (triggers B-NEW-1 fix)")
    parser.add_argument("--vlan-id", type=int, default=0, help="WAN VLAN ID (0 = untagged nas0_notag)")
    parser.add_argument("--vlan-prio", type=int, default=0, help="WAN 802.1p priority (0-7)")
    parser.add_argument("--mtu", type=int, default=1492, help="PPP MTU/MRU (default 1492)")
    parser.add_argument("--clone-mac", default="", help="Optional WAN MAC clone aa:bb:cc:dd:ee:ff")
    parser.add_argument("--lan-ip", default="", help="Optional new router LAN IP (e.g. 192.168.0.1)")
    parser.add_argument("--lan-mask", default="255.255.255.0", help="LAN subnet mask")
    parser.add_argument("--dhcp-start", default="", help="Optional DHCP pool start IP")
    parser.add_argument("--dhcp-end", default="", help="Optional DHCP pool end IP")
    parser.add_argument("--disable-radvd", action="store_true", help="Stop empty IPv6 RA advertisements on IPv4 ISPs")
    parser.add_argument("--scrub-acs", action="store_true", help="Blank Airtel ACS URL/credentials and flush CURRENT_ACS")
    parser.add_argument("--input-xml", help="Use an existing decrypted XML instead of downloading over HTTP")
    parser.add_argument("--prepare-only", action="store_true", help="Only build config-ethwan.cfg without uploading")
    parser.add_argument("--ssh-only", action="store_true", help="Skip HTTP backup/restore; install SSH fix only")
    parser.add_argument("--yes", action="store_true", help="Skip interactive confirmation before rebooting")
    args = parser.parse_args()

    if args.clone_mac and not MAC_RE.match(args.clone_mac):
        raise SystemExit(f"Invalid MAC address: {args.clone_mac}")
    if args.wan_proto == "pppoe" and not args.ssh_only and (not args.pppoe_user or not args.pppoe_pass):
        raise SystemExit("--pppoe-user and --pppoe-pass are required for PPPoE XML provisioning (or pass --ssh-only)")

    router_ip, username, password = get_router_credentials(args.router, args.username, args.password)
    wan_if = f"nas0_{args.vlan_id}" if args.vlan_id > 0 else "nas0_notag"

    if args.ssh_only:
        install_ssh_runtime(
            router_ip,
            username,
            password,
            args.ssh_port,
            wan_if,
            args.service_name,
            args.clone_mac,
            args.disable_radvd,
            args.scrub_acs,
        )
        return

    work_dir = Path(datetime.now().strftime("backup-ethwan-%Y%m%d-%H%M%S"))
    work_dir.mkdir(mode=0o700, exist_ok=True)
    src_cfg = work_dir / "config-before-ethwan.cfg"
    src_xml = Path(args.input_xml) if args.input_xml else (work_dir / "config-before-ethwan.xml")
    dst_xml = work_dir / "config-ethwan.xml"
    dst_cfg = work_dir / "config-ethwan.cfg"

    tool = ZyxelBackupTool(router_ip)
    if not args.input_xml:
        if not tool.login(username, password):
            raise SystemExit("HTTP login failed")
        if not tool.download_backup(str(src_cfg)):
            raise SystemExit("Backup download failed")
        if not tool.decrypt_backup(str(src_cfg), str(src_xml)):
            raise SystemExit("Backup decryption failed")

    patch_config_xml(
        src_xml=src_xml,
        dst_xml=dst_xml,
        pppoe_user=args.pppoe_user,
        pppoe_pass=args.pppoe_pass,
        service_name=args.service_name,
        wan_proto=args.wan_proto,
        vlan_id=args.vlan_id,
        vlan_prio=args.vlan_prio,
        mtu=args.mtu,
        lan_ip=args.lan_ip,
        lan_mask=args.lan_mask,
        dhcp_start=args.dhcp_start,
        dhcp_end=args.dhcp_end,
        scrub_acs=args.scrub_acs,
    )
    if not tool.encrypt_config(str(dst_xml), str(dst_cfg)):
        raise SystemExit("Encryption failed")

    Logger.success(f"Prepared encrypted Ethernet WAN config: {dst_cfg}")
    if args.prepare_only:
        return

    if not args.yes:
        ans = input("Upload config-ethwan.cfg, reboot router, and install S99zz_ethwan_fix? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            Logger.info("Cancelled upload.")
            return

    if not tool.login(username, password):
        raise SystemExit("Re-login failed")
    if not tool.restore_backup(str(dst_cfg)):
        raise SystemExit("Restore failed")

    target_ip = args.lan_ip or router_ip
    Logger.info(f"Waiting for router SSH on {target_ip} after reboot (ensure PC IP matches {target_ip} subnet)...")
    time.sleep(25)
    if not wait_for_ssh(target_ip, username, password, port=args.ssh_port, max_wait_sec=180):
        raise SystemExit(
            f"Timed out waiting for SSH at {target_ip}. Once reachable, run:\n"
            f"  python scripts/03_setup_ethwan_pppoe.py --ssh-only -r {target_ip} "
            f"--service-name \"{args.service_name}\" --clone-mac \"{args.clone_mac}\""
        )

    install_ssh_runtime(
        target_ip,
        username,
        password,
        args.ssh_port,
        wan_if,
        args.service_name,
        args.clone_mac,
        args.disable_radvd,
        args.scrub_acs,
    )
    Logger.success("Ethernet WAN setup complete! Plug external ONT/WAN Ethernet cable into physical LAN4.")


if __name__ == "__main__":
    main()
