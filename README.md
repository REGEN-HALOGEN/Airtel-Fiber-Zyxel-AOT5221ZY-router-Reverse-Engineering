# Airtel AOT5221ZY (Zyxel PX5311-R0) Reverse Engineering & Unlock Toolkit

[![SoC: Realtek RTL9607C](https://img.shields.io/badge/SoC-Realtek_RTL9607C-blue.svg)](https://www.realtek.com/)
[![Arch: AArch64](https://img.shields.io/badge/Arch-AArch64_Cortex--A53-orange.svg)]()
[![Kernel: Linux 5.10.138](https://img.shields.io/badge/Kernel-Linux_5.10.138-green.svg)]()
[![Protocol: PPPoE over Ethernet](https://img.shields.io/badge/WAN-PPPoE_over_LAN4-purple.svg)]()
[![Status: Runtime Validated](https://img.shields.io/badge/Status-Unlocked_%26_Validated-brightgreen.svg)]()

> **Complete reverse engineering reference, step-by-step unlock guide, and automation scripts for converting the Airtel Zyxel AOT-5221ZY (Zyxel PX5311-R0 OEM, Realtek Taurus platform, firmware `R_2.11`) from a locked ISP-branded GPON ONT into an unlocked, standalone Ethernet-WAN (`LAN4`) router.**

---

## 📋 Table of Contents

- [Overview & Current Status](#-overview--current-status)
- [Quick Start (Automated Scripts)](#-quick-start-automated-scripts)
- [Target Hardware & Platform](#-target-hardware--platform)
- [Key Runtime Discoveries Beyond Static Analysis](#-key-runtime-discoveries-beyond-static-analysis)
- [Repository Structure](#-repository-structure)
- [Deep Dive: Subsystem Architecture](#-deep-dive-subsystem-architecture)
- [Cryptographic Proofs & Evidence Verification](#-cryptographic-proofs--evidence-verification)
- [Credits & Third-Party Notices](#-credits--third-party-notices)

---

## 🎯 Overview & Current Status

The **Airtel AOT-5221ZY** is a Wi-Fi 6 (802.11ax) dual-band GPON gateway manufactured by **Zyxel (`PX5311-R0`)** on the **Realtek Taurus (`RTL9607C`)** SoC. Stock Bharti Airtel firmware restricts the web UI, disables SSH, routes WAN exclusively over GPON (`nas0_0`), reboots every 5 minutes on non-Airtel BRAS connections, and runs Airtel TR-069 (`ztr69`) remote management.

This project solves **all firmware locks** cleanly without modifying dm-verity SquashFS flash images, turning **physical LAN4** (Switch Port 3, mask `0x08`) into a full standalone Ethernet WAN router (PPPoE or DHCP/IPoE) while retaining full `hwnat` (`fc_8277c.ko`) hardware offloading and Wi-Fi 6 routing.

👉 **Follow the full guide:** [Step-by-Step Unlock & Setup Guide](docs/STEP_BY_STEP_GUIDE.md)  
👉 **Read the security audit:** [Phone-Home, Watchdog & Telemetry Audit](docs/PHONE_HOME_AND_TELEMETRY_AUDIT.md)

---

## 🚀 Quick Start (Automated Scripts)

All scripts in [`scripts/`](scripts/) require only **Python 3.8+** (standard library only), **OpenSSL**, and **OpenSSH** (`ssh`). Store no secrets in Git — local `.env`, `backup-*/`, `*.cfg`, and `*.xml` files are ignored by `.gitignore`.

```bash
# 1. Backup stock config & enable LAN SSH (reboots router)
python scripts/01_enable_ssh.py

# 2. Unlock hidden Web UI (DebugVersionFlag=1 via /etc/rc.local) & fix ETH Connections Table visibility
python scripts/02_unlock_ui.py

# 3. Provision standalone Ethernet WAN (LAN4) + PPPoE + B-NEW-1 / BrasLock boot fixes
python scripts/03_setup_ethwan_pppoe.py \
  --pppoe-user "<YOUR_ISP_USERNAME>" \
  --pppoe-pass "<YOUR_ISP_PASSWORD>" \
  --service-name "<OPTIONAL_SERVICE_NAME>" \
  --vlan-id 0 \
  --mtu 1492 \
  --lan-ip "192.168.0.1" \
  --disable-radvd \
  --scrub-acs

# 4. Harden telemetry/remote access & run live verification audit
python scripts/04_harden_and_verify.py --scrub-acs --sinkhole-hosts --disable-radvd

# 5. (Optional) Add Static DHCP reservations or WCD.3 port forwards
python scripts/05_manage_lan_rules.py add-dhcp --mac aa:bb:cc:dd:ee:ff --ip 192.168.0.50
python scripts/05_manage_lan_rules.py add-forward --proto TCP --ext-port 443 --int-ip 192.168.0.50 --int-port 443 --name WebHTTPS
```

See [docs/STEP_BY_STEP_GUIDE.md](docs/STEP_BY_STEP_GUIDE.md) for DHCP/IPoE WAN, MAC cloning (`--clone-mac`), VLAN tagging (`--vlan-id`), and recovery/rollback instructions.

---

## 🔬 Target Hardware & Platform

| Parameter | Specification |
| :--- | :--- |
| **Device Model** | Airtel AOT-5221ZY |
| **OEM Base Model** | Zyxel PX5311-R0 |
| **System-on-Chip (SoC)** | Realtek Taurus RTL9607C (Chip ID `0x6706`) |
| **CPU Architecture** | Dual-Core ARM Cortex-A53 (AArch64 Little-Endian) |
| **Operating System** | Embedded Linux 5.10.138 (OpenWrt + MSTC CCC stack) |
| **Kernel Modules** | `ca-rtk.ko` (Switch/MAC), `ca-ne.ko` (Network Engine), `fc_8277c.ko` (Hardware NAT) |
| **Configuration Engine** | Zyxel / MSTC CCC (`ccc_be`, `ccc_das`, `libcmsg.so`, `libcccrdm.so`, `librdm.so`) |
| **Storage Structure** | SPI NAND Flash, UBI Volumes, dm-verity SquashFS + `/overlay` persistence |

---

## ⚡ Key Runtime Discoveries Beyond Static Analysis

1. **`login_advance.cgi` Raw MD5 Quirk:** Unlike some Zyxel ONTs that call `encodeURIComponent(password)` before hashing `MD5(password + ":" + sid)`, AOT-5221ZY hashes the raw string when `encodeURIComponent` is absent from the login HTML. `scripts/zyxel_backup_restore.py` checks the fetched HTML dynamically.
2. **Hidden `ETH Connections Table` Caused by GPON Flag:** `broadband.cgi` and `libwebutil.so` (`getWANDeviceObjectRequestedLinkType`) check `WANDevice.1.X_5067F0_GponInterafceConfig.Enable` before `WANSwitch.WANMode`. Leaving it `1` makes the Ethernet WAN table render completely empty even in `ETHER` mode; setting `Enable = 0` reveals all 8 WAN rows.
3. **Runtime Confirmation & Fix for `B-NEW-1` (`pppoe_srv_name` Missing Newline):** `libbemodules.so` (`0xbd808`) writes `"pppoe_srv_name %s"` without `\n`, creating `pppoe_srv_name <SERVICE>linkname ppp131` in `/etc/ppp/options_nas0_notag` and causing `pppd` to exit with code `2`. `/etc/rc4_mstc.d/S99zz_ethwan_fix` detects the concatenated line on boot, inserts `\n`, applies optional WAN MAC cloning on `nas0` and `nas0_notag`, and launches `/bin/pppd`.
4. **Airtel 5-Minute Reboot Watchdog (`X_5067F0_Bras`):** `ccc_be` (`BrasLock_EventHandlerFunc`) checks the PPPoE BRAS/AC-Name against Airtel's allowlist (`BrasList`) and runs `/usr/bin/bras_lock_reboot.sh 300 /tmp/braslockpid` (`reboot -d 300`) on non-Airtel ISPs. Disabling `X_5067F0_Bras.Enable = 0`, `X_5067F0_DeviceRecognition.Enable = 0`, and clearing `/tmp/braslockpid` eliminates the 5-minute reboot loop.
5. **Safe Phone-Home Neutralization (`ztr69`, `obuspa`, `linkdetection`):**
   - Disabling `ManagementServer.EnableCWMP = 0` and `PeriodicInformEnable = 0` moves `ztr69` into idle `state change to 1` and closes TR-069 listener port `7547` without triggering watchdog `/usr/bin/hachi` (which respawns `ztr69` if killed).
   - Keeping `X_5067F0_Ext.WANSwitch.WanAutoDetect = 0` prevents `linkdetection` from overwriting `ManagementServer.URL` (`testacs.airtelbroadband.in:8103/`) and resetting `DefaultConnectionService`.
   - `obuspa` (TR-369), `Airtel_Zerotouch*` SSIDs, `WCD.1` (`ppp111`), remote syslog, and remote PCAP are disabled/inert.
6. **Flash Persistence & Power-Loss Caveat:** Runtime `ccctest` changes require `SAVE;` + `sync` to survive sudden power loss.
7. **EasyMesh Repeater Limitation:** Unlocked `EasyMesh.cgi` supports `Controller` or `Disabled` roles only (no `Agent` extender UI).

*(For complete static & runtime phase logs, see [`REVERSE_ENG.md`](REVERSE_ENG.md) and branch `research/ethernet-wan-pppoe`.)*

---

## 📁 Repository Structure

```text
├── README.md                                  # Master overview & quick start
├── REVERSE_ENG.md                             # Complete Phases 0–20 reverse-engineering chronicle
├── docs/
│   ├── STEP_BY_STEP_GUIDE.md                  # Full operator walkthrough & recovery guide
│   └── PHONE_HOME_AND_TELEMETRY_AUDIT.md      # Watchdog, TR-069, TR-369 & firewall audit
├── scripts/
│   ├── THIRD_PARTY_NOTICES.md                 # MIT license notice for upstream Zyxel tools
│   ├── zyxel_backup_restore.py                # Fixed backup/decrypt/encrypt/restore CLI
│   ├── ssh_helper.py                          # Cross-platform SSH & ccctest helper
│   ├── 01_enable_ssh.py                       # Step 1: backup + enable LAN SSH
│   ├── 02_unlock_ui.py                        # Step 2: unlock Web UI + reveal ETH WAN table
│   ├── 03_setup_ethwan_pppoe.py               # Step 3: LAN4 Ethernet WAN + PPPoE + boot hook
│   ├── 04_harden_and_verify.py                # Step 4: anti-lock / anti-CWMP hardening & audit
│   └── 05_manage_lan_rules.py                 # Step 5: static DHCP leases & WCD.3 port forwards
├── analysis/                                  # Disassembly scripts, symbols & decoded schemas
├── DUMPFILES/                                 # Extracted target binaries & RDM snapshots
└── full-router-dump/                          # Extracted root filesystem & SHA-256 manifests
```

---

## 🔍 Deep Dive: Subsystem Architecture

1. **Switch Port Mapping (`libcccbe.so` @ `0x37c84`):** `rtk_wan_port_mapping(0, "nas0")` removes Switch Port 3 (physical LAN4, mask `0x08`) from LAN bridge `br0` and assigns it to `nas0` via `/proc/ni/dev_port_mapping` and `/proc/fc/ctrl/wan_port_mask`.
2. **SMUX Interface Demux (`/bin/smuxctl`):** Registers `nas0_notag` for untagged Ethernet WAN frames or `nas0_<vlan>` for tagged frames.
3. **RDM & PPP Naming (`ccc_be`):** Instance `WANDevice.1.WANConnectionDevice.3.WANPPPConnection.1` maps deterministically via `IA 1.3.1` to Linux PPP unit `ppp131` with `hwnat` acceleration active (`/proc/fc/ctrl/hwnat = 1`) and global MSS clamping (`TCPMSS --clamp-mss-to-pmtu`).
4. **Boot Persistence:** `/etc/rc.local` re-applies `DebugVersionFlag = 1` (`sleep 20`), while `/etc/rc4_mstc.d/S99zz_ethwan_fix` enforces anti-BRAS-lock, clones MAC if configured, fixes the `pppoe_srv_name` newline bug in `/etc/ppp/options_nas0*`, and starts `/bin/pppd`.

---

## 🔒 Cryptographic Proofs & Evidence Verification

All firmware binaries verified against SHA-256 digests from extracted router dumps:

| Target File | Extracted Size | SHA-256 Digest |
| :--- | :---: | :--- |
| `broadband.cgi` | 61,760 B | `6a43d922bb0db5dfd3fdf21187d995c613ca9c3629f1d044bb71f021ee53b062` |
| `libbemodules.so` | 1,074,680 B | `1de450de0a9a00aed959b2bf7a7076328d6aabd2850f718e9ef631880ee9a513` |
| `libcccbe.so` | 377,312 B | `ddacad88fc7598a19a890d8c8cecdf9999ba5e9da53e4f0fefa51e6d2d976022` |
| `ccc_be` | 122,064 B | `1da56bc3181df59aab087bdb5034ec8334f7ea58d0f34646fcabea3af549805f` |
| `ccc_das` | 112,704 B | `911685fbebbd6278f43c24427e13a9b6aeb339c57581add2ce3cff325cc4c5ab` |
| `pppd` | 236,432 B | `c94df0226cd33298f27007d74c73ff335e745c4ed50c5d7cf36dfd0e7e7f0596` |
| `smuxctl` | 53,616 B | `3b97d99f84f242f4774906116e84073570029efa1066381a004e9e0ab5e50638` |
| `librtk.so` | 2,204,184 B | `54f58020848bd4d3b2d34fea1b3687276a367c49495074c297a17aabfc654e0e` |
| `ca-rtk.ko` | 392,040 B | `155ca47508b260c065ff772c3bde2cd708ff0bac96a46f2ab50cec9e38178dc9` |
| `ca-ne.ko` | 3,975,376 B | `fb4166f8ca75e16ba59b0546662151ff1d6201527661cec2bf4b94654cb384d3` |
| `fc_8277c.ko` | 2,088,432 B | `c9116160081ef242f69315e11e408e5423d061cfeedf7b8f235af31ee884ecf0` |
| `config.rdm` | 63,005 B | `fb50191e922a0b90dfa565fa973f854fdf52611aba40ff067d4e7f853f7b70e7` |

### Milestones
- [x] Phases 0–15: Static hardware switch mapping, SMUX, `pppd` & RDM schema analysis.
- [x] Phase 16: Fixed `login_advance.cgi` authentication & unlocked `broadband.cgi` `ETH Connections Table`.
- [x] Phase 17: Confirmed & bypassed `libbemodules.so` `B-NEW-1` newline bug (`S99zz_ethwan_fix`).
- [x] Phase 18: Identified & neutralized 5-minute BRAS-lock reboot watchdog (`X_5067F0_Bras`).
- [x] Phase 19: Completed full TR-069/TR-369/telemetry audit (`ztr69`, `obuspa`, `linkdetection`, `ACL`).
- [x] Phase 20: Full standalone Ethernet-WAN router operation validated across power cycles (`hwnat=1`, static DHCP, `WCD.3` port forwarding).

---

## 🙏 Credits & Third-Party Notices

- **[sanidhyy/unlock-airtel-router](https://github.com/sanidhyy/unlock-airtel-router)** (MIT License) — Web UI unlock (`DebugVersionFlag`), LAN SSH config enable, and Python Zyxel AES-256-CBC backup/restore framework adapted in [`scripts/zyxel_backup_restore.py`](scripts/zyxel_backup_restore.py), [`scripts/01_enable_ssh.py`](scripts/01_enable_ssh.py), and [`scripts/02_unlock_ui.py`](scripts/02_unlock_ui.py). See [`scripts/THIRD_PARTY_NOTICES.md`](scripts/THIRD_PARTY_NOTICES.md).
- **[ankurpandeyvns](https://gist.github.com/ankurpandeyvns/0f72eb73f5724f83b9ceebe079162505)** — original Zyxel backup decryption key discovery.
- **Educational & Research Disclaimer:** Only use on hardware you own or have authorization to administer. Keep all `.cfg`/`.xml`/`.env` backups offline and private.
