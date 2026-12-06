"""
Network Health Monitoring Dashboard — Streamlit Web Edition
============================================================
A Streamlit web dashboard for checking host reachability, measuring latency,
tracking uptime %, viewing latency history charts, and exporting CSV reports.
"""

from __future__ import annotations

import csv
import io
import json
import platform
import re
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

import streamlit as st

APP_DIR = Path(__file__).resolve().parent
CONFIG_FILE = APP_DIR / "targets.json"

DEFAULT_TARGETS: list[dict[str, str]] = [
    {"name": "Google DNS", "host": "8.8.8.8"},
    {"name": "Cloudflare DNS", "host": "1.1.1.1"},
    {"name": "Google Search", "host": "google.com"},
    {"name": "Local Gateway", "host": "192.168.1.1"},
]

LATENCY_PATTERN = re.compile(r"time[=<]\s*([\d.]+)\s*ms", re.IGNORECASE)
HOST_VALIDATION_PATTERN = re.compile(r"^[a-zA-Z0-9._-]+$")


def load_targets() -> list[dict[str, str]]:
    if not CONFIG_FILE.exists():
        return [t.copy() for t in DEFAULT_TARGETS]
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return [t.copy() for t in DEFAULT_TARGETS]
        valid: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in raw:
            if isinstance(item, dict) and "name" in item and "host" in item:
                name = str(item["name"]).strip()
                host = str(item["host"]).strip()
                if name and host and host.lower() not in seen:
                    valid.append({"name": name, "host": host})
                    seen.add(host.lower())
        return valid if valid else [t.copy() for t in DEFAULT_TARGETS]
    except (OSError, json.JSONDecodeError):
        return [t.copy() for t in DEFAULT_TARGETS]


def save_targets(targets: list[dict[str, str]]) -> None:
    try:
        CONFIG_FILE.write_text(json.dumps(targets, indent=2), encoding="utf-8")
    except OSError:
        # Cloud filesystems may be read-only or ephemeral; keep in session_state safely.
        pass


def is_valid_host_input(host: str) -> bool:
    if not host or len(host) > 253 or host.startswith("-"):
        return False
    if ":" in host:
        try:
            socket.inet_pton(socket.AF_INET6, host)
            return True
        except OSError:
            return False
    return bool(HOST_VALIDATION_PATTERN.match(host))


def check_host(host: str, timeout: int = 2) -> tuple[bool, float | None, str]:
    """Ping a host once and return (is_online, latency_ms, diagnostic_detail)."""
    if not is_valid_host_input(host):
        return False, None, "Invalid host format"

    system = platform.system().lower()
    if system == "windows":
        command = ["ping", "-n", "1", "-w", str(timeout * 1000), host]
    elif system == "darwin":
        command = ["ping", "-c", "1", "-W", str(timeout * 1000), host]
    else:
        command = ["ping", "-c", "1", "-W", str(timeout), host]

    started = time.perf_counter()
    try:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if system == "windows" else 0
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=timeout + 2,
            creationflags=creationflags,
        )
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        output = f"{result.stdout or ''}\n{result.stderr or ''}"
        online = result.returncode == 0

        match = LATENCY_PATTERN.search(output)
        if match:
            latency: float | None = round(float(match.group(1)), 1)
        elif online:
            latency = round(elapsed_ms, 1)
        else:
            latency = None

        if online:
            detail = "Reachable (ICMP Echo Reply)"
        else:
            lower_out = output.lower()
            if "could not find host" in lower_out or "name or service not known" in lower_out or "unknown host" in lower_out:
                detail = "DNS resolution failed"
            elif "unreachable" in lower_out:
                detail = "Destination host unreachable"
            elif "timed out" in lower_out or "100% packet loss" in lower_out or "100.0% packet loss" in lower_out:
                detail = "Request timed out (100% loss)"
            else:
                detail = "No response / host offline"

        return online, latency, detail
    except FileNotFoundError:
        return False, None, "System 'ping' utility not available in this environment"
    except subprocess.TimeoutExpired:
        return False, None, "Ping process timed out"
    except Exception as exc:
        return False, None, f"Check error: {exc}"


def run_health_sweep(targets: list[dict[str, str]], timeout: int = 2) -> list[dict[str, Any]]:
    """Run concurrent ping checks across all targets and record session stats."""
    if not targets:
        return []

    max_workers = min(12, len(targets))
    sweep_results: dict[str, dict[str, Any]] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {executor.submit(check_host, t["host"], timeout): t for t in targets}
        for future in as_completed(future_map):
            target = future_map[future]
            host = target["host"]
            checked_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            try:
                online, latency, detail = future.result()
            except Exception as exc:
                online, latency, detail = False, None, str(exc)

            st = st_stats_for(host)
            st["total"] += 1
            if online:
                st["success"] += 1
                st["latencies"].append(latency)
            else:
                st["latencies"].append(None)

            sweep_results[host] = {
                "name": target["name"],
                "host": host,
                "online": online,
                "status": "ONLINE" if online else "OFFLINE",
                "latency_ms": latency,
                "last_check": checked_at,
                "detail": detail,
            }

    ordered: list[dict[str, Any]] = []
    for t in targets:
        h = t["host"]
        if h in sweep_results:
            st = st_stats_for(h)
            uptime_pct = round((st["success"] / st["total"]) * 100.0, 1) if st["total"] > 0 else None
            row = dict(sweep_results[h])
            row["uptime_pct"] = uptime_pct
            row["checks"] = st["total"]
            ordered.append(row)
    return ordered


def st_stats_for(host: str) -> dict[str, Any]:
    stats_map: dict[str, dict[str, Any]] = st.session_state.setdefault("stats", {})
    if host not in stats_map:
        stats_map[host] = {"total": 0, "success": 0, "latencies": []}
    return stats_map[host]


def build_csv_report(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["name", "host", "status", "latency_ms", "uptime_percent", "total_checks", "last_check", "detail"])
    for r in rows:
        writer.writerow([
            r.get("name", ""),
            r.get("host", ""),
            r.get("status", "WAITING"),
            "" if r.get("latency_ms") is None else r.get("latency_ms"),
            "" if r.get("uptime_pct") is None else r.get("uptime_pct"),
            r.get("checks", 0),
            r.get("last_check", ""),
            r.get("detail", ""),
        ])
    return buf.getvalue()


def main() -> None:
    st.set_page_config(
        page_title="Network Health Monitoring Dashboard",
        page_icon="🌐",
        layout="wide",
    )

    if "targets" not in st.session_state:
        st.session_state.targets = load_targets()
    if "latest_rows" not in st.session_state:
        st.session_state.latest_rows = []
    if "stats" not in st.session_state:
        st.session_state.stats = {}

    st.title("🌐 Network Health Monitoring Dashboard")
    st.caption("Host reachability, round-trip latency, uptime tracking, and CSV diagnostic export")

    st.info(
        "**Cloud Hosting Note:** ICMP `ping` depends on the host network/firewall where this app runs. "
        "On public cloud hosts, some ICMP traffic or private LAN addresses (like `192.168.1.1`) may be unreachable "
        "from the cloud container.",
        icon="ℹ️",
    )

    # Sidebar controls
    with st.sidebar:
        st.header("Controls")
        timeout_sec = st.slider("Ping Timeout (seconds)", min_value=1, max_value=5, value=2)

        if st.button("▶ Run Health Check", type="primary", use_container_width=True):
            with st.spinner("Checking hosts..."):
                st.session_state.latest_rows = run_health_sweep(st.session_state.targets, timeout=timeout_sec)

        if st.button("🗑 Reset Session Stats", use_container_width=True):
            st.session_state.stats = {}
            st.session_state.latest_rows = []
            st.rerun()

        st.divider()
        st.subheader("Add Host")
        with st.form("add_host_form", clear_on_submit=True):
            new_name = st.text_input("Display Name", placeholder="e.g., Quad9 DNS")
            new_host = st.text_input("IP or Hostname", placeholder="e.g., 9.9.9.9 or example.com")
            submitted = st.form_submit_button("Add Host", use_container_width=True)
            if submitted:
                n = new_name.strip()
                h = new_host.strip()
                if not n or not h:
                    st.error("Please enter both a display name and a host.")
                elif not is_valid_host_input(h):
                    st.error("Invalid IPv4/IPv6 address or hostname.")
                elif any(t["host"].lower() == h.lower() for t in st.session_state.targets):
                    st.warning(f"'{h}' is already in the target list.")
                else:
                    st.session_state.targets.append({"name": n, "host": h})
                    save_targets(st.session_state.targets)
                    st.success(f"Added {n} ({h})")
                    st.rerun()

        if st.session_state.targets:
            st.subheader("Remove Host")
            host_labels = [f"{t['name']} ({t['host']})" for t in st.session_state.targets]
            selected_label = st.selectbox("Select target", options=host_labels, label_visibility="collapsed")
            if st.button("Remove Selected", use_container_width=True):
                idx = host_labels.index(selected_label)
                removed = st.session_state.targets.pop(idx)
                st.session_state.stats.pop(removed["host"], None)
                save_targets(st.session_state.targets)
                st.rerun()

    # Build display rows (even before first check)
    rows = st.session_state.latest_rows
    if not rows:
        rows = [
            {
                "name": t["name"],
                "host": t["host"],
                "online": None,
                "status": "WAITING",
                "latency_ms": None,
                "uptime_pct": None,
                "checks": 0,
                "last_check": "—",
                "detail": "Click 'Run Health Check' to probe",
            }
            for t in st.session_state.targets
        ]

    # Search filter
    filter_text = st.text_input("Filter hosts by name or IP/hostname", placeholder="Type to filter...").strip().lower()
    filtered_rows = [
        r for r in rows
        if not filter_text or filter_text in r["name"].lower() or filter_text in r["host"].lower()
    ]

    # Summary KPIs
    total_count = len(rows)
    online_count = sum(1 for r in rows if r.get("online") is True)
    offline_count = sum(1 for r in rows if r.get("online") is False)
    latencies = [r["latency_ms"] for r in rows if r.get("online") is True and r.get("latency_ms") is not None]
    avg_lat_str = f"{sum(latencies) / len(latencies):.1f} ms" if latencies else "—"

    all_checks = sum(st_stats_for(t["host"])["total"] for t in st.session_state.targets)
    all_ok = sum(st_stats_for(t["host"])["success"] for t in st.session_state.targets)
    overall_uptime_str = f"{(all_ok / all_checks) * 100:.1f}%" if all_checks > 0 else "—"

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Monitored Hosts", total_count)
    c2.metric("Online", online_count)
    c3.metric("Offline", offline_count)
    c4.metric("Avg. Latency", avg_lat_str)
    c5.metric("Overall Uptime", overall_uptime_str)

    st.divider()

    # Host Health Matrix Table
    st.subheader("Host Health Matrix")
    table_data = [
        {
            "Host Name": r["name"],
            "IP / Hostname": r["host"],
            "Status": r["status"],
            "Latency (ms)": "—" if r.get("latency_ms") is None else f"{r['latency_ms']:.1f}",
            "Uptime %": "—" if r.get("uptime_pct") is None else f"{r['uptime_pct']:.1f}%",
            "Checks": r.get("checks", 0),
            "Last Check": r.get("last_check", "—"),
            "Diagnostic Detail": r.get("detail", ""),
        }
        for r in filtered_rows
    ]
    st.dataframe(table_data, use_container_width=True, hide_index=True)

    # Latency History Chart for selected host
    if st.session_state.targets:
        st.subheader("Latency Trend")
        options = {f"{t['name']} ({t['host']})": t["host"] for t in st.session_state.targets}
        chosen_key = st.selectbox("Inspect latency history for:", options=list(options.keys()))
        chosen_host = options[chosen_key]
        samples = [v for v in st_stats_for(chosen_host)["latencies"] if v is not None]
        if samples:
            st.line_chart({"Latency (ms)": samples}, height=200)
        else:
            st.caption("No successful latency samples recorded yet for this host.")

    # CSV Export
    csv_payload = build_csv_report(rows)
    st.download_button(
        label="⬇ Export CSV Report",
        data=csv_payload,
        file_name=f"network_health_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv",
        mime="text/csv",
    )


if __name__ == "__main__":
    main()
