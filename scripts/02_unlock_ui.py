#!/usr/bin/env python3
"""
Step 2: Unlock hidden Web UI settings persistently & expose ETH WAN UI table.

What this script does over SSH:
  1. Sets InternetGatewayDevice.DeviceInfo.X_5067F0_DebugVersionFlag = 1
     (restores hidden Web UI pages & Save/Apply buttons in broadband.cgi, lanSetup.cgi, etc.).
  2. Installs an idempotent /etc/rc.local startup block (waits 20s after boot, then re-enables
     DebugVersionFlag because boot resets the RDM runtime flag to 0).
  3. Optionally (enabled by default unless --keep-gpon) sets
     InternetGatewayDevice.WANDevice.1.X_5067F0_GponInterafceConfig.Enable = 0
     so broadband.cgi renders all rows in ETH Connections Table instead of an empty table.
  4. Saves RDM to flash (`SAVE;`) and runs `sync`.
"""

import argparse
from ssh_helper import run_ccctest, run_ssh_sh
from zyxel_backup_restore import Logger, get_router_credentials

BEGIN_MARKER = "# BEGIN_UNLOCK_UI"
END_MARKER = "# END_UNLOCK_UI"

RCLOCAL_BLOCK = r"""# BEGIN_UNLOCK_UI
(
    sleep 20
reply=$(/usr/bin/ccctest -f /proc/self/fd/0 2>&1 <<'UNLOCK_CCC'
RDMNAME config;
REQUEST;
SEL InternetGatewayDevice.DeviceInfo;
SET X_5067F0_DebugVersionFlag uint8 1;
SEND;
REQUEST;
SEL InternetGatewayDevice.DeviceInfo;
GET X_5067F0_DebugVersionFlag;
SEND;
UNLOCK_CCC
) || :
if ! printf '%s\n' "$reply" | grep -q 'GET X_5067F0_DebugVersionFlag: success' ||
   ! printf '%s\n' "$reply" | grep -q '^[[:space:]]*Value=1[[:space:]]*$'; then
    reply=$(/usr/bin/ccctest -f /proc/self/fd/0 2>&1 <<'UNLOCK_CCC'
RDMNAME config;
REQUEST;
SEL InternetGatewayDevice.DeviceInfo;
SET X_5067F0_DebugVersionFlag boolean 1;
SEND;
REQUEST;
SEL InternetGatewayDevice.DeviceInfo;
GET X_5067F0_DebugVersionFlag;
SEND;
UNLOCK_CCC
    ) || :
fi
printf '%s\n' "$reply"
if printf '%s\n' "$reply" | grep -q 'GET X_5067F0_DebugVersionFlag: success' &&
   printf '%s\n' "$reply" | grep -q '^[[:space:]]*Value=1[[:space:]]*$'; then
    echo 'UI flag enabled.'
else
    echo 'Could not confirm the UI flag.' >&2
    exit 1
fi
) </dev/null > /tmp/unlock-ui.log 2>&1 &
# END_UNLOCK_UI"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Unlock hidden Web UI and expose ETH Connections Table")
    parser.add_argument("-r", "--router", help="Router IP")
    parser.add_argument("-u", "--username", help="Router username")
    parser.add_argument("-p", "--password", help="Router password")
    parser.add_argument("--port", type=int, default=22, help="SSH port (default 22)")
    parser.add_argument("--keep-gpon", action="store_true", help="Do not set X_5067F0_GponInterafceConfig.Enable=0")
    args = parser.parse_args()

    router_ip, username, password = get_router_credentials(args.router, args.username, args.password)

    Logger.header("Unlocking Web UI & Installing /etc/rc.local Hook")

    # Apply X_5067F0_DebugVersionFlag=1 immediately (trying uint8 then boolean for schema safety)
    out = run_ccctest(
        router_ip,
        username,
        password,
        [
            "REQUEST;",
            "SEL InternetGatewayDevice.DeviceInfo;",
            "SET X_5067F0_DebugVersionFlag boolean 1;",
            "SEND;",
            "REQUEST;",
            "SEL InternetGatewayDevice.DeviceInfo;",
            "GET X_5067F0_DebugVersionFlag;",
            "SEND;",
        ],
        port=args.port,
        save=False,
    )
    if "Value=1" not in out:
        out = run_ccctest(
            router_ip,
            username,
            password,
            [
                "REQUEST;",
                "SEL InternetGatewayDevice.DeviceInfo;",
                "SET X_5067F0_DebugVersionFlag uint8 1;",
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.DeviceInfo;",
                "GET X_5067F0_DebugVersionFlag;",
                "SEND;",
            ],
            port=args.port,
            save=False,
        )
    if "Value=1" not in out:
        raise SystemExit(f"Failed to verify X_5067F0_DebugVersionFlag=1:\n{out}")
    Logger.success("X_5067F0_DebugVersionFlag = 1 active in runtime RDM")

    if not args.keep_gpon:
        Logger.info("Disabling X_5067F0_GponInterafceConfig.Enable=0 so ETH Connections Table renders in UI...")
        gpon_out = run_ccctest(
            router_ip,
            username,
            password,
            [
                "REQUEST;",
                "SEL InternetGatewayDevice.WANDevice.1.X_5067F0_GponInterafceConfig;",
                "SET Enable boolean 0;",
                "SEND;",
                "REQUEST;",
                "SEL InternetGatewayDevice.WANDevice.1.X_5067F0_GponInterafceConfig;",
                "GET Enable;",
                "SEND;",
            ],
            port=args.port,
            save=True,
        )
        if "Value=0" in gpon_out:
            Logger.success("X_5067F0_GponInterafceConfig.Enable = 0 saved")
        else:
            Logger.warning(f"Unexpected GPON check output:\n{gpon_out}")

    # Install / update idempotent /etc/rc.local block before exit 0
    install_sh = f"""
[ -f /etc/rc.local ] || printf '#!/bin/sh\nexit 0\n' > /etc/rc.local
TMP=$(mktemp)
awk '
  /^# BEGIN_UNLOCK_UI$/ {{ skip=1; next }}
  /^# END_UNLOCK_UI$/   {{ skip=0; next }}
  !skip {{ print }}
' /etc/rc.local > "$TMP"

BLOCK=$(cat <<'__BLOCK_EOF__'
{RCLOCAL_BLOCK}
__BLOCK_EOF__
)

if grep -q '^[[:space:]]*exit 0' "$TMP"; then
  awk -v blk="$BLOCK" '
    !done && /^[[:space:]]*exit 0/ {{ print blk; done=1 }}
    {{ print }}
  ' "$TMP" > /etc/rc.local
else
  cat "$TMP" > /etc/rc.local
  printf '%s\nexit 0\n' "$BLOCK" >> /etc/rc.local
fi
rm -f "$TMP"
chmod 755 /etc/rc.local
sh -n /etc/rc.local && echo "RC_LOCAL_OK"
"""
    res = run_ssh_sh(router_ip, username, password, install_sh, port=args.port)
    if "RC_LOCAL_OK" not in res.stdout:
        raise SystemExit(f"Failed installing /etc/rc.local hook:\n{res.stdout}\n{res.stderr}")
    Logger.success("Persistent /etc/rc.local UI unlock hook installed and verified.")


if __name__ == "__main__":
    main()
