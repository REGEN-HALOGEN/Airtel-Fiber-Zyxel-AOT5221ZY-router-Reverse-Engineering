# Step-by-Step Guide: Unlock & Repurpose Airtel Zyxel AOT-5221ZY as a Standalone Ethernet-WAN Router

This guide documents the complete, runtime-verified procedure to take a stock **Airtel Zyxel AOT-5221ZY (`PX5311-R0`, firmware `R_2.11`)** GPON ONT router and convert it into a **fully unlocked, standalone Ethernet-WAN router (`LAN4` WAN port)** with:

- Root/admin LAN SSH access (`dropbear`)
- Persistent unlocked Web UI (`X_5067F0_DebugVersionFlag = 1` + visible `ETH Connections Table`)
- Working PPPoE (or DHCP/IPoE) over physical **LAN4** (`nas0_notag` or VLAN-tagged `nas0_<vlan>`)
- Automated workaround for the stock `libbemodules.so` `pppoe_srv_name` missing-newline firmware defect (**B-NEW-1**)
- Optional WAN MAC cloning (for ISPs that lock PPPoE sessions to an existing router MAC)
- Neutralized **5-minute Airtel BRAS-lock reboot watchdog** (`X_5067F0_Bras`)
- Disabled Airtel phone-home (`TR-069` / `CWMP`, `WanAutoDetect` `linkdetection` clobbering)
- Persistent flash commits (`SAVE;` + `sync`), static DHCP reservations, and port forwarding on Ethernet WAN

> [!CAUTION]
> **Keep your original backup safe and private.** Decrypted `.xml` configuration files contain your Wi-Fi passphrases, admin password, and ISP PPPoE credentials in plaintext. Never commit `.cfg`, `.xml`, or `.env` files to Git.
>
> **Factory Reset Warning:** `/usr/var/default-pdm/config.xml` resides on read-only SquashFS. A physical reset button press reverts the router to Airtel defaults (re-enabling CWMP, BrasLock, GPON mode, and `Airtel_Zerotouch*` SSIDs), though `/overlay` files (`/etc/rc.local`, `/etc/rc4_mstc.d/`) may persist unless wiped with `firstboot`/`jffs2reset`. Always keep your `config-original.cfg` and latest `.cfg` backup.

---

## Prerequisites

Connect a PC to **LAN1, LAN2, or LAN3** (do **not** use LAN4 for PC connection once switching to Ethernet WAN — LAN4 becomes the WAN port!).

Install required host tools:

- **Python 3.8+** (standard library only — no `pip install` needed)
- **OpenSSL** CLI in `PATH` (`openssl version` must work; on Windows: `winget install ShiningLight.OpenSSL.Light` and add `bin` to `PATH`)
- **OpenSSH Client** (`ssh` in `PATH`)

Clone this repository and work from the repository root:

```bash
git clone https://github.com/REGEN-HALOGEN/Airtel-Fiber-Zyxel-AOT5221ZY-router-Reverse-Engineering.git
cd Airtel-Fiber-Zyxel-AOT5221ZY-router-Reverse-Engineering
```

---

## Step 1: Backup Current Config & Enable LAN SSH

Stock AOT-5221ZY firmware blocks SSH (`dropbear` only listens after `RemoteMGMT.SSH.Interface = LAN` and `UserLevel = 0`).

### Why stock backup scripts failed on AOT-5221ZY
Upstream Zyxel login scripts often run `encodeURIComponent()` unconditionally before hashing `MD5(password + ":" + sid)`. On AOT-5221ZY, `/cgi-bin/login_advance.cgi` hashes raw `MD5(password + ":" + sid)` without URL-encoding characters first. `scripts/zyxel_backup_restore.py` auto-detects `"encodeURIComponent"` in the router's login HTML so authentication works reliably.

### Run Step 1

```bash
python scripts/01_enable_ssh.py
```

When prompted, enter:
- **Router IP** (usually `192.168.1.1` on stock config)
- **Username** (usually `admin`)
- **Password** (your router Web UI password — stored locally in gitignored `.env`)

What this does:
1. Creates `backup-<timestamp>/config-original.cfg` and decrypted `config-original.xml`.
2. Sets `UserLevel = 0`, `X_5067F0_RemoteMGMT.Enable = 1`, and `X_5067F0_RemoteMGMT.SSH.Interface = LAN`.
3. Encrypts `config-ssh.cfg`, uploads it to `/cgi-bin/backupRestore.cgi`, and reboots (~90–120 seconds).
4. Optionally adds a `Host airtel` block to `~/.ssh/config` with `HostKeyAlgorithms +ssh-rsa` (required for Dropbear on this OpenWrt build).

---

## Step 2: Unlock Hidden Web UI & Reveal `ETH Connections Table`

After the router finishes rebooting, run:

```bash
python scripts/02_unlock_ui.py
```

### What happens under the hood
1. Sets `InternetGatewayDevice.DeviceInfo.X_5067F0_DebugVersionFlag = 1` via `ccctest`. This unblocks server-side HTML template zones (`lanSetup.cgi` Apply button, `broadband.cgi` `Wan Mode` selector, `EasyMesh.cgi`, static DHCP/port forwarding menus).
2. Installs a `# BEGIN_UNLOCK_UI ... # END_UNLOCK_UI` block in `/etc/rc.local` (`sleep 20` after boot) because firmware initialization resets `DebugVersionFlag` to `0` on every reboot.
3. Sets `InternetGatewayDevice.WANDevice.1.X_5067F0_GponInterafceConfig.Enable = 0` and saves (`SAVE;` + `sync`).
   - **Why this matters:** Disassembly of `broadband.cgi` + `libwebutil.so` (`getWANDeviceObjectRequestedLinkType`) showed the UI checks `X_5067F0_GponInterafceConfig.Enable` **before** `WANSwitch.WANMode`. Leaving it `1` makes `ETH Connections Table` render completely empty even in `ETHER` mode!

*(EasyMesh note: The unlocked `EasyMesh` page supports `Controller` or `Disabled` only — not `Agent` repeater mode against third-party routers like TP-Link.)*

---

## Step 3: Switch to Standalone Ethernet WAN (`LAN4`) & PPPoE

Plug your upstream Ethernet WAN cable (from an external ONT in bridge mode or upstream ISP handoff) into **physical LAN4** (Switch Port 3, mask `0x08`). Keep your PC on LAN1–LAN3 or Wi-Fi.

### Important Firmware Obstacles Solved Automatically

1. **`libbemodules.so` Service-Name Bug (`B-NEW-1`):**
   If your ISP requires a non-empty PPPoE Service Name (`PPPoEServiceName`), `libbemodules.so` (`0xbd808`) formats `/etc/ppp/options_nas0_notag` with `"pppoe_srv_name %s"` **without a trailing `\n`**, producing a corrupted line:
   ```text
   pppoe_srv_name <SERVICE_NAME>linkname ppp131
   ```
   `pppd` parses `linkname ppp131` wrong and immediately exits (`exit 2`, `unrecognized option 'ppp131'`), so clicking **Connect** in the Web UI silently fails.
2. **`linkdetection` ACS Clobbering:**
   Leaving `X_5067F0_Ext.WANSwitch.WanAutoDetect = 1` causes `/usr/sbin/linkdetection` to overwrite `ManagementServer.URL` and revert `DefaultConnectionService` to DHCP `WANIPConnection.1`.
3. **5-Minute BRAS-Lock Reboot Watchdog (`X_5067F0_Bras`):**
   On non-Airtel BRAS servers, `ccc_be` (`BrasLock_EventHandlerFunc`) runs `/usr/bin/bras_lock_reboot.sh 300 /tmp/braslockpid` (`reboot -d 300`), rebooting the router **every ~300 seconds** once WAN comes up!
4. **ISP MAC Binding:**
   If replacing an older router whose WAN MAC is bound by your ISP (`PADI` receives no `PADO`), `nas0` and `nas0_notag` must clone the prior router's WAN MAC before `pppd` starts.

### Automated Provisioning Command

Run Step 3 with your ISP credentials (omit `--service-name` or `--clone-mac` if not needed by your ISP; add `--lan-ip 192.168.0.1` if you want to move off `192.168.1.1`):

```bash
python scripts/03_setup_ethwan_pppoe.py \
  --pppoe-user "<YOUR_ISP_USERNAME>" \
  --pppoe-pass "<YOUR_ISP_PASSWORD>" \
  --service-name "<YOUR_SERVICE_NAME>" \
  --vlan-id 0 \
  --mtu 1492 \
  --clone-mac "<OPTIONAL_OLD_ROUTER_WAN_MAC>" \
  --lan-ip "192.168.0.1" \
  --disable-radvd \
  --scrub-acs
```

*(If your ISP uses **DHCP/IPoE** instead of PPPoE, pass `--wan-proto dhcp` without `--pppoe-user`/`--pppoe-pass`.)*

What this script automates in one workflow:
- **Stage A (Config XML + Restore):** Configures `WANMode=ETHER`, `WanAutoDetect=0`, `GponInterafceConfig.Enable=0`, parks `WCD.1` (`Enable=0`), creates `WCD.3.WANPPPConnection.1` (`ppp131`), updates IPv4/IPv6 `Layer3Forwarding` `DefaultConnectionService`, disables `X_5067F0_Bras` and `CWMP`, optionally changes LAN IP/DHCP pool, encrypts `.cfg`, and restores it.
- **Stage B (Post-Reboot SSH Boot Hook):** Waits for SSH after reboot and installs `/etc/rc4_mstc.d/S99zz_ethwan_fix`:
  - Kills `/tmp/braslockpid` and forces `Bras.Enable=0`, `DeviceRecognition.Enable=0`, `EnableCWMP=0`, `PeriodicInformEnable=0`, `WanAutoDetect=0`, `GponInterafceConfig.Enable=0`
  - Waits for `nas0_notag` (or `nas0_<vlan>`) and `/etc/ppp/options_*`
  - Applies MAC clone (`ip link set dev nas0 address ... && ip link set dev <wan_if> address ...`) if configured
  - Splits `pppoe_srv_name <svc>linkname ppp131` with `\n` cleanly (`awk`)
  - Optionally stops `radvd` (`--disable-radvd`) so IPv4-only networks do not broadcast empty `::/0` IPv6 routes
  - Starts `/bin/pppd` and saves state to flash (`SAVE;` + `sync`)

---

## Step 4: Harden Privacy & Verify Live Router State

Even if you configured WAN manually in the Web UI, run Step 4 to confirm BRAS-lock is disabled, Airtel CWMP/TR-069 and remote management are locked down, and `ppp131` is healthy:

```bash
python scripts/04_harden_and_verify.py --scrub-acs --sinkhole-hosts --disable-radvd
```

(Pass `--audit-only` to run read-only verification without changing anything.)

Expected verification highlights:
- `X_5067F0_Bras` `Enable`: `Value=0`, `/tmp/braslockpid`: `NONE (Clean)`
- `ManagementServer` `EnableCWMP`: `Value=0`, `PeriodicInformEnable`: `Value=0`
- `iptables -t nat -L CURRENT_ACS`: empty (port `7547` rule flushed)
- `cat /proc/uptime`: stays up cleanly past `300+` seconds with zero reboots
- `ip addr show ppp131`: shows your ISP IP + default route `via <gateway> dev ppp131`
- `/proc/fc/ctrl/hwnat`: `1: Enable acceleration (default)`

---

## Step 5 (Optional): Static DHCP Leases & Port Forwarding

Use `scripts/05_manage_lan_rules.py` so rules target the active Ethernet WAN (`WCD.3.WANPPPConnection.1`) and enable `X_5067F0_DHCPStaticAddressEnable`:

```bash
# List active static leases and NAT port forwards
python scripts/05_manage_lan_rules.py list

# Add static DHCP lease
python scripts/05_manage_lan_rules.py add-dhcp --mac aa:bb:cc:dd:ee:ff --ip 192.168.0.50

# Add port forward on Ethernet PPPoE (WCD.3.WANPPPConnection.1)
python scripts/05_manage_lan_rules.py add-forward --proto TCP --ext-port 443 --int-ip 192.168.0.50 --int-port 443 --name WebHTTPS
```

---

## Useful CLI & Firmware Quirks to Know

- **Persistence on this router:** Always run `SAVE;` inside `ccctest` followed by `sync` before unplugging power. Unplugging power immediately after a Web UI or `SEND;` change without `SAVE;` can revert RDM settings to the previous flash snapshot!
- **Never kill `ztr69` directly:** `/usr/bin/hachi` monitors `ccc_be`, `ccc_das`, `ccc_mr`, `ztr69`, `pppd`, `udhcpd`, `mini_httpd`, etc. Killing `ccc_*` causes a reboot; killing `ztr69` just makes `hachi` respawn it. Setting `EnableCWMP=0` puts `ztr69` into idle `state change to 1` cleanly.
- **BusyBox shell limitations:** Firmware lacks `nohup`, `strings`, `base64`, `uptime` (`cat /proc/uptime` works), and `/bin/curl` is a broken build wrapper (`openssl s_client`, `wget`, or `uclient-fetch` work). In `ccctest`, bare `GET;` with no parameter name causes a segmentation fault.
- **Wi-Fi 5GHz stability:** If experiencing wireless drops or congestion, prefer `80MHz` (or fixed channel `36`/`40`/`44`/`48`) over `160MHz Auto` on `WLANConfiguration.5`, and `20MHz` over `40MHz Auto` on congested `2.4GHz`.
- **iOS "This network is blocking encrypted DNS traffic":** On IPv4-only ISPs, stopping `radvd` (`--disable-radvd`) removes empty IPv6 `::/0` RAs; also check if NextDNS **"Block Bypass Methods"** or **iCloud Private Relay** conflicts on the phone itself (forgetting/rejoining Wi-Fi clears cached setup-time warnings).

---

## Rollback & Recovery

1. **Web UI Restore:** Log into `http://<ROUTER_IP>` -> Maintenance -> Backup/Restore and upload `backup-<timestamp>/config-original.cfg` (or run `python scripts/zyxel_backup_restore.py restore -i backup-.../config-original.cfg`).
2. **If LAN IP changed or you forgot what IP is active:** If you lose Ethernet reachability after an unexpected power cut before `SAVE;`, the router falls back to its previous flash LAN IP (`192.168.1.1` on factory config). Connect via Ethernet, verify your gateway IP, and re-restore your saved `.cfg`.
3. **Emergency Factory Reset:** Hold the physical Reset pinhole for 10+ seconds to restore factory defaults (`/usr/var/default-pdm/config.xml`), then repeat Steps 1–4.
