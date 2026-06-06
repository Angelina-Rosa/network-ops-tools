#!/usr/bin/env python3
"""
System Health Monitor
---------------------
Pings a list of hosts and checks specified TCP ports.
Outputs a timestamped CSV report.

Usage:
    python3 system_health_monitor.py
    python3 system_health_monitor.py --hosts hosts.txt
    python3 system_health_monitor.py --host 192.168.1.1 --ports 22 80 443
"""

import csv
import socket
import subprocess
import platform
import argparse
import sys
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor, as_completed


# DEFAULT TARGETS (TO USE: edit these or use CLI args)
DEFAULT_HOSTS = [
    {"ip": "8.8.8.8",       "name": "Google DNS"},
    {"ip": "1.1.1.1",       "name": "Cloudflare DNS"},
    {"ip": "192.168.1.1",   "name": "Default Gateway"},
    {"ip": "192.168.1.100", "name": "Device-01"},
    {"ip": "10.0.0.1",      "name": "Core Switch"},
]

DEFAULT_PORTS = [22, 80, 443, 8080] # TO EDIT

PING_TIMEOUT_SEC = 2      # seconds per ping
PORT_TIMEOUT_SEC = 2      # seconds per port check
MAX_WORKERS      = 20     # parallel threads


# FUNCTIONS

def ping_host(ip: str) -> tuple[bool, float]:
    """
    Ping a host once. Returns (reachable: bool, latency_ms: float).
    Uses the OS ping command so it works without root/admin rights.
    """
    system = platform.system().lower()
    if system == "windows":
        cmd = ["ping", "-n", "1", "-w", str(PING_TIMEOUT_SEC * 1000), ip]
    else:
        cmd = ["ping", "-c", "1", "-W", str(PING_TIMEOUT_SEC), ip]

    try:
        start = datetime.now()
        result = subprocess.run(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=PING_TIMEOUT_SEC + 1,
        )
        elapsed_ms = (datetime.now() - start).total_seconds() * 1000
        reachable = result.returncode == 0
        return reachable, round(elapsed_ms, 1) if reachable else 0.0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False, 0.0


def check_port(ip: str, port: int) -> bool:
    """
    Attempt a TCP connection to ip:port. Returns True if open.
    """
    try:
        with socket.create_connection((ip, port), timeout=PORT_TIMEOUT_SEC):
            return True
    except (socket.timeout, ConnectionRefusedError, OSError):
        return False


def resolve_hostname(ip: str) -> str:
    """Attempt reverse DNS lookup. Returns hostname or empty string."""
    try:
        return socket.gethostbyaddr(ip)[0]
    except socket.herror:
        return ""


def probe_host(host: dict, ports: list[int]) -> dict:
    """
    Full probe of a single host: ping + port checks + DNS.
    Returns a flat dict ready to write to CSV.
    """
    ip   = host["ip"]
    name = host.get("name", ip)

    reachable, latency_ms = ping_host(ip)
    hostname = resolve_hostname(ip) if reachable else ""

    port_results = {}
    for port in ports:
        if reachable:
            port_results[f"port_{port}"] = "OPEN" if check_port(ip, port) else "CLOSED"
        else:
            port_results[f"port_{port}"] = "N/A"

    return {
        "timestamp":   datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "name":        name,
        "ip":          ip,
        "hostname":    hostname,
        "status":      "UP" if reachable else "DOWN",
        "latency_ms":  latency_ms if reachable else "",
        **port_results,
    }


# REPORT

def write_csv(results: list[dict], ports: list[int]) -> str:
    """Write results to a timestamped CSV file. Returns filename."""
    ts       = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"health_report_{ts}.csv"

    fieldnames = [
        "timestamp", "name", "ip", "hostname",
        "status", "latency_ms",
    ] + [f"port_{p}" for p in ports]

    with open(filename, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(results)

    return filename


def print_summary(results: list[dict]) -> None:
    """Print a quick summary table to stdout."""
    up   = sum(1 for r in results if r["status"] == "UP")
    down = len(results) - up

    print("\n" + "=" * 55)
    print(f"  SYSTEM HEALTH MONITOR — {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 55)
    print(f"  {'NAME':<20} {'IP':<16} {'STATUS':<6} {'LATENCY':>10}")
    print("-" * 55)
    for r in results:
        latency = f"{r['latency_ms']} ms" if r["latency_ms"] != "" else "—"
        status  = r["status"]
        flag    = "✓" if status == "UP" else "✗"
        print(f"  {flag} {r['name']:<19} {r['ip']:<16} {status:<6} {latency:>10}")
    print("-" * 55)
    print(f"  UP: {up}   DOWN: {down}   TOTAL: {len(results)}")
    print("=" * 55 + "\n")


# CLI

def parse_args():
    parser = argparse.ArgumentParser(
        description="System Health Monitor — pings hosts and checks TCP ports."
    )
    parser.add_argument(
        "--hosts", metavar="FILE",
        help="Path to a text file with one IP (or IP,Name) per line."
    )
    parser.add_argument(
        "--host", metavar="IP", nargs="+",
        help="One or more IPs to probe directly."
    )
    parser.add_argument(
        "--ports", metavar="PORT", nargs="+", type=int,
        help="TCP ports to check (default: 22 80 443 8080)."
    )
    return parser.parse_args()


def load_hosts_from_file(filepath: str) -> list[dict]:
    """
    Load hosts from a plain-text file.
    Accepted formats per line:
        192.168.1.1
        192.168.1.1,Router
        192.168.1.1, My Router
    """
    hosts = []
    with open(filepath) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split(",", 1)]
            ip   = parts[0]
            name = parts[1] if len(parts) > 1 else ip
            hosts.append({"ip": ip, "name": name})
    return hosts


# MAIN

def main():
    args = parse_args()

    # Resolve host list
    if args.hosts:
        try:
            hosts = load_hosts_from_file(args.hosts)
        except FileNotFoundError:
            print(f"[ERROR] Host file not found: {args.hosts}", file=sys.stderr)
            sys.exit(1)
    elif args.host:
        hosts = [{"ip": ip, "name": ip} for ip in args.host]
    else:
        hosts = DEFAULT_HOSTS

    # Resolve port list
    ports = args.ports if args.ports else DEFAULT_PORTS

    print(f"\n[*] Probing {len(hosts)} host(s) on ports {ports} ...")
    print("[*] Running checks in parallel — please wait...\n")

    # Run probes concurrently
    results = []
    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        futures = {executor.submit(probe_host, h, ports): h for h in hosts}
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception as exc:
                host = futures[future]
                print(f"[WARN] Error probing {host['ip']}: {exc}", file=sys.stderr)

    # Sort by original host order
    ip_order = {h["ip"]: i for i, h in enumerate(hosts)}
    results.sort(key=lambda r: ip_order.get(r["ip"], 999))

    # Output
    print_summary(results)
    filename = write_csv(results, ports)
    print(f"[✓] Report saved → {filename}\n")


if __name__ == "__main__":
    main()
