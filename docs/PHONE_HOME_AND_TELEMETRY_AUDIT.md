# Phone-Home, Watchdog & Telemetry Audit (Airtel Zyxel AOT-5221ZY `R_2.11`)

This document summarizes what daemons, management protocols, watchdogs, and hardcoded Airtel URLs exist on stock **AOT-5221ZY** firmware (`R_2.11`), verified directly via live runtime process/socket/conntrack inspection and RDM queries alongside binary analysis.

---

## 1. Watchdogs & ISP Lock Mechanisms

### 1.1 Airtel 5-Minute Reboot Watchdog (`X_5067F0_Bras` / `BrasLock`)
- **Severity:** Critical blocker on non-Airtel ISPs (causes infinite reboot loop every ~300 seconds once PPPoE connects).
- **Mechanism:** `ccc_be` / `/lib/MSTC/libbemodules.so` (`beModuleInit_BrasLock`, `BrasLock_EventHandlerFunc`) inspects the connected PPPoE concentrator (BRAS / AC-Name) against `InternetGatewayDevice.X_5067F0_Bras.BrasList` (`AIRBRAS_*`, `brasdel-*`, etc.).
- When connected to a non-Airtel ISP BRAS with `Bras.Enable = 1`, `ccc_be` spawns:
  ```text
  /usr/bin/bras_lock_reboot.sh 300 /tmp/braslockpid
  ```
  which triggers `reboot -d 300`.
- **Neutralization:**
  1. Kill any running PID stored in `/tmp/braslockpid` and delete `/tmp/braslockpid`.
  2. Set `InternetGatewayDevice.X_5067F0_Bras.Enable = 0` (`SAVE;` + `sync`) AND `InternetGatewayDevice.X_5067F0_DeviceRecognition.Enable = 0`.
  3. Reinforce both in `/etc/rc4_mstc.d/S99zz_ethwan_fix` on every boot because `config.xml` / backup restores can omit `<Enable>0</Enable>` when falling back to PDM defaults.

### 1.2 `linkdetection` Mode-Switch & ACS Overwrite (`WanAutoDetect`)
- **Mechanism:** `/usr/sbin/linkdetection` polls Switch Port 3 (`LAN4`) and GPON Rx optical power. When `X_5067F0_Ext.WANSwitch.WanAutoDetect = 1`, switching modes invokes `linkdetect_switch_WanMode`, which hardcodes:
  - `ManagementServer.URL` overwrite (`http://testacs.airtelbroadband.in:8103/` or `http://tms.airtelbroadband.in:8103`)
  - `DefaultConnectionService` reset back to DHCP `WCD.3.WANIPConnection.1`
- **Neutralization:** Keep `InternetGatewayDevice.X_5067F0_Ext.WANSwitch.WanAutoDetect = 0`.

---

## 2. Remote Management & Phone-Home Daemons

| Component | Default Stock State | Live Behavior After Unlock/Hardening | Neutralization / Notes |
| :--- | :--- | :--- | :--- |
| **`ztr69` (TR-069 / CWMP)** | `EnableCWMP=1`, `PeriodicInformEnable=1`, URL `http://tms.airtelbroadband.in:8103` (`Username=airtelacs`), listens for ACS connection request on TCP port `7547` (`CURRENT_ACS`) | With `EnableCWMP=0` and `PeriodicInformEnable=0`, `ztr69` switches to `state change to 1` and stops all outbound ACS attempts and port `7547` listening | Never kill `ztr69` (process watchdog `/usr/bin/hachi` respawns it). Disable via RDM + optionally blank `ManagementServer.URL`/creds, flush `iptables -t nat -F CURRENT_ACS`, and sinkhole domain in `/etc/hosts` |
| **`obuspa` / TR-369 / EmbedUR** | Read-only `/usr/var/default-pdm/config.xml` contains `X_5067F0_CloudURL = ssl://broadband-mqtt.airtel.com:8883` and `X_TELEFONICA_Firewall` template rules `EMBEDUR_TCP` (`8883`) & `EMBEDUR_UDP` (`9995`) | `obuspa` binary is not running; `/etc/syslog.conf` has `TR369 Enable=0`; `/tmp/tr369Mapping` is `0` bytes; `X_5067F0_CloudURL` does not exist in active `config.rdm`; `TR181_FrwlInputChain1` is empty | Inert out of the box once confirmed not running |
| **`mosapp` (GPON OMCI)** | Not started in `ETH` mode | Not running when GPON disabled (`X_5067F0_GponInterafceConfig.Enable = 0`) | Keep `GponInterafceConfig.Enable = 0` |
| **`X_5067F0_RemoteMGMT`** | Management ACL chain `ACL` / `acl_chain` | With `HTTP`, `HTTP2`, `SSH`, `DNS`, `ICMP` set to `LAN` and `TELNET`/`FTP`/`SNMP` set to `Disable`, `acl_chain` accepts `br0` only and WAN unsolicited packets drop in `TR181FrwlInput` | Check `/etc/dropbear/authorized_keys` (empty by default); port `2233` is loopback-only (`DROP !lo dpt:2233`); `rpcapd` disabled (`enable '0'`) |
| **`X_5067F0_Syslog` / Email / PCAP** | `Mode="Local"`, `ServerIP=""`; `Email.Enable=1` with blank `MailServer=""`; `RemoteCaptured.Enable=0` | Writes only locally to `/tmp/log/messages` (`syslogd -L`) | Confirm `Mode="Local"`, `ServerIP=""`, `RemoteCaptured.Enable=0` |
| **Dormant WAN & Wi-Fi Profiles** | `WCD.1` (`ppp111`, `TR069`, `newuser@airtelbroadband.in`), `WCD.2` (`VoIP`, `nas0_660`), and 6 hidden `Airtel_Zerotouch*` SSIDs | Disabled (`Enable=0`) when Ethernet WAN is active | Keep `WCD.1` parked at `Enable=0` (do not delete object because factory RDM nodes reference `.1`), and keep `Airtel_Zerotouch*` disabled |
| **VoIP (`icf.exe`, `mm.exe`, `voiceApp`)** | Opens local IPC UDP sockets `2709`/`2710` | `ProxyServer=""`, `RegistrarServer=""`, `UserAgentDomain=""`; zero WAN SIP traffic | Leave `WCD.2` disabled unless configuring VoIP |
| **`pingcheckd`, `zyDeviceId`, `nlListener`, `btm`, `HostsUpdater`, `zhotplugd`** | Run as local helper daemons | Hold only local UNIX domain/netlink sockets; zero WAN connections | Safe local platform helpers |

---

## 3. Normal Non-Airtel Router Traffic

After hardening (`EnableCWMP=0`, `Bras.Enable=0`), live `/proc/net/nf_conntrack` (`src=<WAN_IP>`) and `netstat -anp` confirm the router itself originates only:

1. **DNS forwarding (`dnsmasq`, UDP/53):** Forwards LAN client DNS requests and NTP lookups to your configured WAN DNS servers.
2. **NTP clock sync (`ntpclient`, UDP/123):** Queries `0.in.pool.ntp.org` and `1.in.pool.ntp.org` (`InternetGatewayDevice.Time`) every 86,400 seconds (`1` day).

Crontab (`/var/spool/cron/crontabs/admin`) and firmware spool (`/var/spool/fw/`) are empty.

---

## 4. Verification Commands

Run `python scripts/04_harden_and_verify.py --audit-only` or inspect directly over SSH:

```sh
# Confirm uptime stays well past 300s and no BRAS watchdog timer exists
cat /proc/uptime
ls -la /tmp/braslockpid 2>/dev/null || echo "Clean"

# Confirm active router-originated WAN connections only match DNS + NTP
WAN_IP=$(ip -4 addr show ppp131 | awk '/inet /{split($2,a,"/"); print a[1]}')
grep "^ipv4.* src=${WAN_IP} " /proc/net/nf_conntrack

# Confirm no TR-069 retries in syslog after CWMP disable
grep -i 'TR069' /tmp/log/messages | tail -n 15
```
