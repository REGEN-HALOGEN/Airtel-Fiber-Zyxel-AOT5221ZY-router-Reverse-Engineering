#!/usr/bin/env python3
"""
Step 4: Privacy, Anti-BRAS-Lock Hardening & Live Verification Audit over SSH.

Disables Airtel watchdogs and management channels without terminating ztr69
(since /usr/bin/hachi restarts/reboots if ztr69 disappears), saves to flash,
and outputs a clean live security/network audit.
"""

import argparse
from ssh_helper import run_ccctest, run_ssh_sh
from zyxel_backup_restore import Logger, get_router_credentials


def main() -> None:
    parser = argparse.ArgumentParser(description="Harden AOT-5221ZY and verify lock/telemetry status")
    parser.add_argument("-r", "--router", help="Router IP")
    parser.add_argument("-u", "--username", help="Router username")
    parser.add_argument("-p", "--password", help="Router password")
    parser.add_argument("--port", type=int, default=22, help="SSH port")
    parser.add_argument("--scrub-acs", action="store_true", help="Blank ManagementServer URL/creds and flush CURRENT_ACS port 7547")
    parser.add_argument("--sinkhole-hosts", action="store_true", help="Point Airtel ACS/MQTT domains to 127.0.0.1 in /etc/hosts")
    parser.add_argument("--disable-radvd", action="store_true", help="Stop radvd (prevents empty ::/0 RA on IPv4-only ISPs)")
    parser.add_argument("--audit-only", action="store_true", help="Only inspect live state without changing settings")
    args = parser.parse_args()

    router_ip, username, password = get_router_credentials(args.router, args.username, args.password)

    if not args.audit_only:
        Logger.header("Applying Hardening Settings via ccctest")
        cmds = [
            "REQUEST;",
            "SEL InternetGatewayDevice.X_5067F0_Bras;",
            "SET Enable boolean 0;",
            "SEND;",
            "REQUEST;",
            "SEL InternetGatewayDevice.X_5067F0_DeviceRecognition;",
            "SET Enable boolean 0;",
            "SEND;",
            "REQUEST;",
            "SEL InternetGatewayDevice.X_5067F0_Ext.WANSwitch;",
            "SET WanAutoDetect boolean 0;",
            "SEND;",
            "REQUEST;",
            "SEL InternetGatewayDevice.WANDevice.1.X_5067F0_GponInterafceConfig;",
            "SET Enable boolean 0;",
            "SEND;",
            "REQUEST;",
            "SEL InternetGatewayDevice.ManagementServer;",
            "SET EnableCWMP boolean 0;",
            "SET PeriodicInformEnable boolean 0;",
        ]
        if args.scrub_acs:
            cmds.extend(
                [
                    "SET URL string ;",
                    "SET Username string ;",
                    "SET Password string ;",
                    "SET ConnectionRequestUsername string ;",
                    "SET ConnectionRequestPassword string ;",
                ]
            )
        cmds.extend(
            [
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.X_5067F0_RemoteMGMT;",
                "SET Enable boolean 1;",
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.X_5067F0_RemoteMGMT.HTTP;",
                "SET Interface string LAN;",
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.X_5067F0_RemoteMGMT.HTTP2;",
                "SET Interface string LAN;",
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.X_5067F0_RemoteMGMT.SSH;",
                "SET Interface string LAN;",
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.X_5067F0_RemoteMGMT.TELNET;",
                "SET Interface string Disable;",
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.X_5067F0_RemoteMGMT.FTP;",
                "SET Interface string Disable;",
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.X_5067F0_RemoteMGMT.SNMP;",
                "SET Interface string Disable;",
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.X_5067F0_Syslog;",
                "SET Mode string Local;",
                "SET ServerIP string ;",
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.X_5067F0_PCAP.RemoteCaptured;",
                "SET Enable boolean 0;",
                "SEND;",
            ]
        )
        run_ccctest(router_ip, username, password, cmds, port=args.port, save=True, sync_fs=True)

        extra_sh = [
            "if [ -f /tmp/braslockpid ]; then kill $(cat /tmp/braslockpid 2>/dev/null) 2>/dev/null; rm -f /tmp/braslockpid; fi",
        ]
        if args.scrub_acs:
            extra_sh.extend(
                [
                    "iptables -t nat -F CURRENT_ACS 2>/dev/null",
                    "iptables -t mangle -F CURRENT_ACS 2>/dev/null",
                ]
            )
        if args.sinkhole_hosts:
            extra_sh.append(
                """
TMP=$(mktemp)
awk '!/# BEGIN_AIRTEL_SINKHOLE/,/# END_AIRTEL_SINKHOLE/' /etc/hosts > "$TMP"
cat <<'__EOF__' >> "$TMP"
# BEGIN_AIRTEL_SINKHOLE
127.0.0.1 tms.airtelbroadband.in testacs.airtelbroadband.in broadband-mqtt.airtel.com
# END_AIRTEL_SINKHOLE
__EOF__
mv "$TMP" /etc/hosts
"""
            )
        if args.disable_radvd:
            extra_sh.append("killall radvd 2>/dev/null || true")
        run_ssh_sh(router_ip, username, password, "\n".join(extra_sh), port=args.port)
        Logger.success("Hardening settings applied and synced to flash.")

    Logger.header("Live Router Security & WAN Audit")
    audit_sh = r"""
echo "=== UPTIME ==="
cat /proc/uptime
echo "=== BRASLOCK_PID ==="
ls -la /tmp/braslockpid 2>/dev/null || echo "NONE (Clean)"
echo "=== RDM_AUDIT ==="
/usr/bin/ccctest -f /proc/self/fd/0 <<'EOF'
RDMNAME config;
REQUEST;
SEL InternetGatewayDevice.X_5067F0_Bras;
GET Enable;
SEND;
REQUEST;
SEL InternetGatewayDevice.X_5067F0_DeviceRecognition;
GET Enable;
SEND;
REQUEST;
SEL InternetGatewayDevice.ManagementServer;
GET EnableCWMP;
GET PeriodicInformEnable;
GET URL;
SEND;
REQUEST;
SEL InternetGatewayDevice.X_5067F0_Ext.WANSwitch;
GET WANMode;
GET WanAutoDetect;
SEND;
REQUEST;
SEL InternetGatewayDevice.WANDevice.1.X_5067F0_GponInterafceConfig;
GET Enable;
SEND;
REQUEST;
SEL InternetGatewayDevice.DeviceInfo;
GET X_5067F0_DebugVersionFlag;
SEND;
EOF
echo "=== HWNAT_AND_PPP ==="
cat /proc/fc/ctrl/hwnat | head -n 1
ip addr show ppp131 2>/dev/null || echo "ppp131 DOWN"
ip route | head -n 10
echo "=== LISTENERS ==="
netstat -tulnp 2>/dev/null
echo "=== NAT_CURRENT_ACS ==="
iptables -t nat -L CURRENT_ACS -n -v 2>/dev/null
echo "=== CRONTAB ==="
cat /var/spool/cron/crontabs/admin 2>/dev/null
echo "=== DORMANT_SERVICES ==="
ps w | grep -E 'obuspa|mosapp|telnetd|snmpd|vsftpd|inadyn' | grep -v grep || echo "NONE RUNNING"
"""
    res = run_ssh_sh(router_ip, username, password, audit_sh, port=args.port)
    print(res.stdout)


if __name__ == "__main__":
    main()
