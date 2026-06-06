#!/usr/bin/env python3
"""
Automated Config Deployment Script
------------------------------------
Reads a list of devices from a CSV, SSHes into each one,
optionally pulls the running config, and/or pushes a config template.
Logs success/failure per device to a timestamped CSV report.

Requirements:
    pip install paramiko

Usage:
    python3 config_deployer.py                        # uses devices.csv + config_template.txt
    python3 config_deployer.py --devices my_list.csv  # custom device list
    python3 config_deployer.py --pull-only            # only pull configs, don't push
    python3 config_deployer.py --push-only            # only push, don't pull
    python3 config_deployer.py --dry-run              # connect + pull only, never push

Device CSV format (devices.csv):
    ip,name,username,password,port
    192.168.1.1,Core-Switch,admin,password123,22
    10.0.0.5,Radio-Gateway,admin,secret,22
"""

import csv
import os
import sys
import time
import argparse
import threading
from datetime import datetime
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed

try:
    import paramiko
except ImportError:
    print("[ERROR] Paramiko is not installed. Run:  pip install paramiko")
    sys.exit(1)


# ─────────────────────────────────────────────
# CONFIGURATION
# ─────────────────────────────────────────────

DEVICES_FILE      = "devices.csv"
CONFIG_TEMPLATE   = "config_template.txt"
PULLED_CONFIGS_DIR = "pulled_configs"   # folder to save pulled configs
SSH_TIMEOUT       = 10                  # seconds to establish SSH connection
CMD_TIMEOUT       = 30                  # seconds to wait for command output
MAX_WORKERS       = 5                   # parallel SSH sessions (keep low — be kind to devices)

# Commands to run after pushing config (device-type dependent)
# These are generic Linux/network examples — adjust for your device type
PULL_CONFIG_CMD  = "cat /etc/network/interfaces"   # Linux example
VERIFY_CMD       = "ip addr show"                  # run after push to verify


# ─────────────────────────────────────────────
# SSH HELPERS
# ─────────────────────────────────────────────

def ssh_connect(ip: str, username: str, password: str, port: int = 22) -> paramiko.SSHClient:
    """
    Open an SSH connection to a device.
    Returns a connected SSHClient.
    """
    client = paramiko.SSHClient()
    # Auto-add unknown host keys (acceptable in lab/staging; use known_hosts in production)
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    client.connect(
        hostname=ip,
        port=port,
        username=username,
        password=password,
        timeout=SSH_TIMEOUT,
        banner_timeout=SSH_TIMEOUT,
        auth_timeout=SSH_TIMEOUT,
        look_for_keys=False,   # don't try SSH key files
        allow_agent=False,
    )
    return client


def run_command(client: paramiko.SSHClient, command: str) -> tuple[str, str, int]:
    """
    Execute a command over SSH.
    Returns (stdout, stderr, exit_code).
    """
    stdin, stdout, stderr = client.exec_command(command, timeout=CMD_TIMEOUT)
    exit_code = stdout.channel.recv_exit_status()
    out = stdout.read().decode("utf-8", errors="replace").strip()
    err = stderr.read().decode("utf-8", errors="replace").strip()
    return out, err, exit_code


def push_file(client: paramiko.SSHClient, local_path: str, remote_path: str) -> None:
    """
    SCP a local file to a remote path using SFTP.
    """
    with client.open_sftp() as sftp:
        sftp.put(local_path, remote_path)


# ─────────────────────────────────────────────
# CORE DEPLOYMENT LOGIC
# ─────────────────────────────────────────────

def pull_config(client: paramiko.SSHClient, device: dict, output_dir: str) -> dict:
    """
    Pull running config from device and save it locally.
    Returns a result dict.
    """
    ip   = device["ip"]
    name = device["name"]

    out, err, code = run_command(client, PULL_CONFIG_CMD)

    if code == 0 and out:
        os.makedirs(output_dir, exist_ok=True)
        ts        = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = name.replace(" ", "_").replace("/", "-")
        filepath  = os.path.join(output_dir, f"{safe_name}_{ip}_{ts}.txt")
        with open(filepath, "w") as f:
            f.write(f"# Config pulled from {name} ({ip}) at {ts}\n")
            f.write(f"# Command: {PULL_CONFIG_CMD}\n\n")
            f.write(out)
        return {"pull_status": "SUCCESS", "pull_file": filepath, "pull_error": ""}
    else:
        return {"pull_status": "FAILED", "pull_file": "", "pull_error": err or "No output"}


def push_config(client: paramiko.SSHClient, device: dict, template_path: str, dry_run: bool) -> dict:
    """
    Push config template to device.
    Returns a result dict.
    """
    if dry_run:
        return {"push_status": "SKIPPED (dry-run)", "push_error": "", "verify_output": ""}

    if not os.path.exists(template_path):
        return {
            "push_status": "SKIPPED",
            "push_error":  f"Template not found: {template_path}",
            "verify_output": "",
        }

    remote_tmp = f"/tmp/config_deploy_{datetime.now().strftime('%H%M%S')}.tmp"

    try:
        # Step 1: upload template via SFTP
        push_file(client, template_path, remote_tmp)

        # Step 2: apply it (example: source as a shell script or copy to destination)
        # ⚠ Adjust this command for your actual device type:
        apply_cmd = f"bash {remote_tmp}"
        out, err, code = run_command(client, apply_cmd)

        if code != 0:
            return {
                "push_status":   "FAILED",
                "push_error":    err or f"Exit code {code}",
                "verify_output": "",
            }

        # Step 3: verify
        verify_out, _, _ = run_command(client, VERIFY_CMD)
        return {
            "push_status":   "SUCCESS",
            "push_error":    "",
            "verify_output": verify_out[:300],  # truncate for CSV
        }

    except Exception as exc:
        return {
            "push_status":   "ERROR",
            "push_error":    str(exc),
            "verify_output": "",
        }


def probe_device(device: dict, do_pull: bool, do_push: bool,
                 template_path: str, dry_run: bool) -> dict:
    """
    Connect to a single device, pull and/or push config.
    Returns a flat dict ready for the CSV report.
    """
    ip       = device["ip"]
    name     = device["name"]
    username = device["username"]
    password = device["password"]
    port     = int(device.get("port", 22))
    ts       = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    base = {
        "timestamp":      ts,
        "name":           name,
        "ip":             ip,
        "port":           port,
        "connect_status": "",
        "connect_error":  "",
        "pull_status":    "SKIPPED",
        "pull_file":      "",
        "pull_error":     "",
        "push_status":    "SKIPPED",
        "push_error":     "",
        "verify_output":  "",
    }

    try:
        client = ssh_connect(ip, username, password, port)
        base["connect_status"] = "OK"
    except Exception as exc:
        base["connect_status"] = "FAILED"
        base["connect_error"]  = str(exc)
        return base

    try:
        if do_pull:
            pull_result = pull_config(client, device, PULLED_CONFIGS_DIR)
            base.update(pull_result)

        if do_push:
            push_result = push_config(client, device, template_path, dry_run)
            base.update(push_result)
    finally:
        client.close()

    return base


# ─────────────────────────────────────────────
# REPORT
# ─────────────────────────────────────────────

FIELDNAMES = [
    "timestamp", "name", "ip", "port",
    "connect_status", "connect_error",
    "pull_status", "pull_file", "pull_error",
    "push_status", "push_error", "verify_output",
]


def write_csv(results: list[dict]) -> str:
    ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"deploy_report_{ts}.csv"
    with open(filename, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(results)
    return filename


def print_summary(results: list[dict]) -> None:
    ok   = sum(1 for r in results if r["connect_status"] == "OK")
    fail = len(results) - ok

    print("\n" + "=" * 65)
    print(f"  CONFIG DEPLOYER — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 65)
    print(f"  {'NAME':<20} {'IP':<16} {'CONNECT':<8} {'PULL':<10} {'PUSH'}")
    print("-" * 65)
    for r in results:
        conn  = "✓ OK"   if r["connect_status"] == "OK" else "✗ FAIL"
        pull  = r.get("pull_status", "—")
        push  = r.get("push_status", "—")
        print(f"  {r['name']:<20} {r['ip']:<16} {conn:<8} {pull:<10} {push}")
    print("-" * 65)
    print(f"  Connected: {ok}   Failed: {fail}   Total: {len(results)}")
    print("=" * 65 + "\n")


# ─────────────────────────────────────────────
# DEVICE LIST LOADER
# ─────────────────────────────────────────────

def load_devices(filepath: str) -> list[dict]:
    """
    Load devices from CSV.
    Required columns: ip, name, username, password
    Optional: port (default 22)
    """
    devices = []
    with open(filepath, newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            row = {k.strip(): v.strip() for k, v in row.items()}
            if not row.get("ip"):
                continue
            row.setdefault("port", "22")
            row.setdefault("name", row["ip"])
            devices.append(row)
    return devices


# ─────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────

def parse_args():
    parser = argparse.ArgumentParser(
        description="Automated Config Deployment — SSH into devices, pull/push configs."
    )
    parser.add_argument("--devices",   default=DEVICES_FILE,   help="Device list CSV (default: devices.csv)")
    parser.add_argument("--template",  default=CONFIG_TEMPLATE, help="Config template to push (default: config_template.txt)")
    parser.add_argument("--pull-only", action="store_true",    help="Only pull configs, skip push")
    parser.add_argument("--push-only", action="store_true",    help="Only push config, skip pull")
    parser.add_argument("--dry-run",   action="store_true",    help="Connect and pull only; never push anything")
    parser.add_argument("--workers",   type=int, default=MAX_WORKERS, help=f"Parallel SSH workers (default: {MAX_WORKERS})")
    return parser.parse_args()


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def main():
    args = parse_args()

    # Determine what to do
    do_pull = not args.push_only
    do_push = not args.pull_only
    if args.dry_run:
        do_push = False
        print("[DRY RUN] Will connect and pull only — no config will be pushed.\n")

    # Load devices
    if not os.path.exists(args.devices):
        print(f"[ERROR] Device file not found: {args.devices}")
        print("        Create a devices.csv with columns: ip,name,username,password,port")
        sys.exit(1)

    devices = load_devices(args.devices)
    if not devices:
        print("[ERROR] No devices found in the CSV.")
        sys.exit(1)

    print(f"\n[*] Loaded {len(devices)} device(s) from {args.devices}")
    print(f"[*] Pull: {'YES' if do_pull else 'NO'}   Push: {'YES' if do_push else 'NO'}   Workers: {args.workers}")
    print(f"[*] Starting deployment...\n")

    # Run concurrently
    results = []
    lock    = threading.Lock()

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = {
            executor.submit(
                probe_device, dev, do_pull, do_push, args.template, args.dry_run
            ): dev
            for dev in devices
        }
        for future in as_completed(futures):
            dev = futures[future]
            try:
                result = future.result()
            except Exception as exc:
                result = {
                    "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "name":      dev.get("name", dev["ip"]),
                    "ip":        dev["ip"],
                    "port":      dev.get("port", 22),
                    "connect_status": "ERROR",
                    "connect_error":  str(exc),
                    "pull_status": "", "pull_file": "", "pull_error": "",
                    "push_status": "", "push_error": "", "verify_output": "",
                }
            with lock:
                results.append(result)
                status = result["connect_status"]
                flag   = "✓" if status == "OK" else "✗"
                print(f"  {flag} {result['name']:<20} {result['ip']:<16} [{status}]")

    # Sort back to original order
    ip_order = {d["ip"]: i for i, d in enumerate(devices)}
    results.sort(key=lambda r: ip_order.get(r["ip"], 999))

    print_summary(results)
    report = write_csv(results)
    print(f"[✓] Report saved → {report}")
    if do_pull:
        print(f"[✓] Pulled configs saved in → ./{PULLED_CONFIGS_DIR}/\n")


if __name__ == "__main__":
    main()
