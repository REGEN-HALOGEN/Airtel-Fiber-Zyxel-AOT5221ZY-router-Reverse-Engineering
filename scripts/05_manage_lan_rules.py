#!/usr/bin/env python3
"""
Step 5 (Optional): Manage Static DHCP Leases & WCD.3 Port Forwarding on AOT-5221ZY.

Why use this helper?
  - Static DHCP leases require X_5067F0_DHCPStaticAddressEnable = 1 in addition to
    DHCPStaticAddress entries.
  - Port forwarding rules must live under WCD.3.WANPPPConnection.1.PortMapping
    (Ethernet WAN) rather than legacy WCD.1 (GPON).
"""

import argparse
import re
from ssh_helper import run_ccctest, run_ssh_sh
from zyxel_backup_restore import Logger, get_router_credentials

MAC_RE = re.compile(r"^([0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}$")


def main() -> None:
    parser = argparse.ArgumentParser(description="Manage static DHCP leases and WCD.3 port forwarding")
    parser.add_argument("-r", "--router", help="Router IP")
    parser.add_argument("-u", "--username", help="Router username")
    parser.add_argument("-p", "--password", help="Router password")
    parser.add_argument("--port", type=int, default=22, help="SSH port")

    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", help="Show active udhcpd static leases and NAT_PREROUTING forwards")

    p_dhcp = sub.add_parser("add-dhcp", help="Add a static DHCP reservation")
    p_dhcp.add_argument("--mac", required=True, help="Client MAC aa:bb:cc:dd:ee:ff")
    p_dhcp.add_argument("--ip", required=True, help="Static LAN IP e.g. 192.168.0.50")

    p_fwd = sub.add_parser("add-forward", help="Add a port forward on Ethernet PPPoE WCD.3.WANPPPConnection.1")
    p_fwd.add_argument("--proto", required=True, choices=["TCP", "UDP", "TCP/UDP"])
    p_fwd.add_argument("--ext-port", required=True, type=int)
    p_fwd.add_argument("--int-ip", required=True)
    p_fwd.add_argument("--int-port", type=int, help="Internal port (defaults to --ext-port)")
    p_fwd.add_argument("--ext-end", type=int, help="External port end range (defaults to --ext-port)")
    p_fwd.add_argument("--int-end", type=int, help="Internal port end range (defaults to --int-port)")
    p_fwd.add_argument("--name", default="PortRule", help="Rule description")

    args = parser.parse_args()
    router_ip, username, password = get_router_credentials(args.router, args.username, args.password)

    if args.cmd == "list":
        sh = """
echo "=== /etc/udhcpd.conf (static_lease) ==="
grep 'static_lease' /etc/udhcpd.conf 2>/dev/null || echo "NONE"
echo "=== iptables NAT_PREROUTING ==="
iptables -t nat -L NAT_PREROUTING -n -v 2>/dev/null
"""
        print(run_ssh_sh(router_ip, username, password, sh, port=args.port).stdout)
        return

    if args.cmd == "add-dhcp":
        if not MAC_RE.match(args.mac):
            raise SystemExit(f"Invalid MAC format: {args.mac}")
        out = run_ccctest(
            router_ip,
            username,
            password,
            [
                "REQUEST;",
                "SEL InternetGatewayDevice.LANDevice.1.LANHostConfigManagement;",
                "SET X_5067F0_DHCPStaticAddressEnable boolean 1;",
                "SEND;",
                "REQUEST;",
                "ADD InternetGatewayDevice.LANDevice.1.LANHostConfigManagement.DHCPStaticAddress;",
                "SET Enable boolean 1;",
                f"SET Chaddr mac {args.mac.lower()};",
                f"SET Yiaddr string {args.ip};",
                "SEND;",
            ],
            port=args.port,
            save=True,
        )
        print(out)
        Logger.success(f"Added static lease {args.mac.lower()} -> {args.ip}")

    elif args.cmd == "add-forward":
        int_port = args.int_port or args.ext_port
        ext_end = args.ext_end or args.ext_port
        int_end = args.int_end or int_port
        for p in (args.ext_port, ext_end, int_port, int_end):
            if not (1 <= p <= 65535):
                raise SystemExit(f"Invalid port: {p}")

        out = run_ccctest(
            router_ip,
            username,
            password,
            [
                "REQUEST;",
                "ADD InternetGatewayDevice.WANDevice.1.WANConnectionDevice.3.WANPPPConnection.1.PortMapping;",
                "SET PortMappingEnabled boolean 1;",
                f"SET PortMappingDescription string {args.name};",
                f"SET X_5067F0_Rulename string {args.name};",
                f"SET PortMappingProtocol string {args.proto};",
                f"SET ExternalPort uint16 {args.ext_port};",
                f"SET ExternalPortEndRange uint16 {ext_end};",
                f"SET InternalPort uint16 {int_port};",
                f"SET InternalPortEndRange uint16 {int_end};",
                f"SET InternalClient string {args.int_ip};",
                "SEND;",
            ],
            port=args.port,
            save=True,
        )
        print(out)
        Logger.success(
            f"Added port forward {args.name}: {args.proto} {args.ext_port}-{ext_end} -> {args.int_ip}:{int_port}-{int_end}"
        )


if __name__ == "__main__":
    main()
