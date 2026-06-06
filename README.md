# Network Ops Toolkit

A collection of Python-based network automation and diagnostics tools built for systems engineering workflows — particularly useful in communications infrastructure environments (LAN/WAN, P25, radio systems staging).

---

## Tools Included

| Script | Description |
|---|---|
| `system_health_monitor.py` | Pings hosts and checks TCP ports, outputs a timestamped CSV report |
| `config_deployer.py` | SSHes into a list of devices to pull running configs and/or push a config template |

---

## How to start....

### Requirements!
- Python 3.10+
- `paramiko` (for config_deployer only)

```bash
pip install paramiko
```

---

## System Health Monitor Tool

Pings a list of hosts, checks specified TCP ports, resolves hostnames, and saves a timestamped CSV report. Runs all checks in parallel for speed.

### To use....

```bash
# Run with built-in default hosts
python3 system_health_monitor.py

# Use a custom hosts file
python3 system_health_monitor.py --hosts hosts.txt

# Probe specific IPs and ports
python3 system_health_monitor.py --host 192.168.1.1 10.0.0.5 --ports 22 443 8080
```

### Hosts file format (`hosts.txt`)
```
# One host per line — IP or IP,FriendlyName
8.8.8.8,Google DNS
192.168.1.1,Default Gateway
10.0.0.5,Radio-Gateway
```

### Sample console output
```
=======================================================
  SYSTEM HEALTH MONITOR — 2026-06-04 19:00:00
=======================================================
  NAME                 IP               STATUS    LATENCY
-------------------------------------------------------
  ✓ Google DNS         8.8.8.8          UP          12.4 ms
  ✓ Cloudflare DNS     1.1.1.1          UP           9.1 ms
  ✗ Device-01          192.168.1.100    DOWN              —
-------------------------------------------------------
  UP: 2   DOWN: 1   TOTAL: 3
=======================================================
```

### CSV report columns
`timestamp, name, ip, hostname, status, latency_ms, port_22, port_80, port_443, port_8080`

---

## ⚙️ Config Deployer

SSHes into multiple devices in parallel, pulls their running config (saved locally with timestamps), and optionally pushes a config template. Logs every result to a CSV report.

### To use....

```bash
# Pull + push to all devices
python3 config_deployer.py

# Dry run — connect and pull only, never push
python3 config_deployer.py --dry-run

# Pull running configs only
python3 config_deployer.py --pull-only

# Push config template only
python3 config_deployer.py --push-only

# Custom device list
python3 config_deployer.py --devices my_devices.csv

# Run more parallel SSH sessions
python3 config_deployer.py --workers 10
```

### Device list format (`devices.csv`)
```
ip,name,username,password,port
192.168.1.1,Core-Switch,admin,yourpassword,22
10.0.0.5,Radio-Gateway,admin,yourpassword,22
```

> # NOTE! Use `devices_example.csv` as a template for your real `devices.csv`, that should have your actual devices info. Edit `devices_example.csv` and rename it as `devices.csv` to use!

### Config template (`config_template.txt`)
A bash script that gets uploaded via SFTP and executed on each device. Edit it to match your device type and what you want to deploy!

### CSV report columns
`timestamp, name, ip, port, connect_status, connect_error, pull_status, pull_file, pull_error, push_status, push_error, verify_output`

---

## The file Structure...

```
network-ops-toolkit/
├── system_health_monitor.py   # Ping + port checker
├── config_deployer.py         # SSH config pull/push
├── hosts.txt                  # Example hosts file
├── devices_example.csv        # Example device list (no real credentials)
├── config_template.txt        # Example config template
├── .gitignore
└── README.md
```

---

## Use Cases!

- **Staging environments** — verify all devices are reachable before a deployment window
- **Pre-deployment audits** — pull configs from all sites for a before/after comparison
- **Baseline config rollouts** — push a standard config to a batch of devices at once
- **Radio system infrastructure** — monitor P25 sites, gateways, and controllers across a WAN

---

## This was built with....

- Python 3.10+
- [`paramiko`](https://www.paramiko.org/) — SSH2 protocol library
- `concurrent.futures` — parallel execution
- `socket`, `subprocess`, `csv` — standard library

---

## License

MIT License — free to use, modify, and distribute.
