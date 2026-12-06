"""
Network Health Monitoring Dashboard
===================================
A responsive, multi-threaded desktop application built with Python and Tkinter
to monitor host availability, measure round-trip latency, track uptime SLA,
visualize real-time latency trends, and export diagnostic reports.
"""

from __future__ import annotations

import csv
import json
import platform
import queue
import re
import socket
import subprocess
import threading
import time
import tkinter as tk
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

# ---------------------------------------------------------------------------
# Application Constants & Paths
# ---------------------------------------------------------------------------
APP_TITLE = "Network Health Monitoring Dashboard"
APP_VERSION = "2.0.0"

APP_DIR = Path(__file__).resolve().parent
CONFIG_FILE = APP_DIR / "targets.json"
LOG_FILE = APP_DIR / "monitor_log.csv"

DEFAULT_TARGETS: list[dict[str, str]] = [
    {"name": "Google DNS", "host": "8.8.8.8"},
    {"name": "Cloudflare DNS", "host": "1.1.1.1"},
    {"name": "Google Search", "host": "google.com"},
    {"name": "Local Gateway", "host": "192.168.1.1"},
]

# Precompiled regex for parsing ping latency across Windows, Linux, and macOS
LATENCY_PATTERN = re.compile(r"time[=<]\s*([\d.]+)\s*ms", re.IGNORECASE)
HOST_VALIDATION_PATTERN = re.compile(r"^[a-zA-Z0-9._-]+$")

# UI Color Palette (Modern Slate & Emerald)
COLORS = {
    "bg_main": "#f1f5f9",
    "bg_card": "#ffffff",
    "bg_header": "#0f172a",
    "bg_subbar": "#e2e8f0",
    "border": "#cbd5e1",
    "text_primary": "#0f172a",
    "text_secondary": "#475569",
    "text_muted": "#64748b",
    "accent_blue": "#2563eb",
    "accent_blue_hover": "#1d4ed8",
    "online": "#059669",
    "online_bg": "#ecfdf5",
    "offline": "#dc2626",
    "offline_bg": "#fef2f2",
    "warning": "#d97706",
    "waiting": "#64748b",
}


# ---------------------------------------------------------------------------
# Configuration Persistence
# ---------------------------------------------------------------------------
def load_targets() -> list[dict[str, str]]:
    """Load monitored targets from targets.json, creating defaults if missing."""
    if not CONFIG_FILE.exists():
        save_targets(DEFAULT_TARGETS)
        return [t.copy() for t in DEFAULT_TARGETS]
    try:
        raw = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        if not isinstance(raw, list):
            return [t.copy() for t in DEFAULT_TARGETS]
        valid: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in raw:
            if isinstance(item, dict) and "name" in item and "host" in item:
                host = str(item["host"]).strip()
                name = str(item["name"]).strip()
                if host and name and host.lower() not in seen:
                    valid.append({"name": name, "host": host})
                    seen.add(host.lower())
        return valid if valid else [t.copy() for t in DEFAULT_TARGETS]
    except (OSError, json.JSONDecodeError):
        return [t.copy() for t in DEFAULT_TARGETS]


def save_targets(targets: list[dict[str, str]]) -> None:
    """Persist monitored targets cleanly to targets.json."""
    try:
        CONFIG_FILE.write_text(json.dumps(targets, indent=2), encoding="utf-8")
    except OSError:
        pass


def is_valid_host_input(host: str) -> bool:
    """Validate that host input is a safe IPv4/IPv6 or hostname without shell metacharacters."""
    if not host or len(host) > 253 or host.startswith("-"):
        return False
    if ":" in host:  # Basic IPv6 allowance
        try:
            socket.inet_pton(socket.AF_INET6, host)
            return True
        except OSError:
            return False
    return bool(HOST_VALIDATION_PATTERN.match(host))


# ---------------------------------------------------------------------------
# Network Probe Logic
# ---------------------------------------------------------------------------
def check_host(host: str, timeout: int = 2) -> tuple[bool, float | None, str]:
    """
    Ping a host once and return (is_online, latency_ms, status_detail).
    Supports Windows, Linux, and macOS ping flags safely.
    """
    if not is_valid_host_input(host):
        return False, None, "Invalid host format"

    system = platform.system().lower()
    if system == "windows":
        command = ["ping", "-n", "1", "-w", str(timeout * 1000), host]
    elif system == "darwin":
        # macOS ping uses -W in milliseconds
        command = ["ping", "-c", "1", "-W", str(timeout * 1000), host]
    else:
        # Linux ping uses -W in seconds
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
            latency = round(float(match.group(1)), 1)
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
        return False, None, "System 'ping' utility not found"
    except subprocess.TimeoutExpired:
        return False, None, "Ping process timed out"
    except Exception as exc:
        return False, None, f"Check error: {exc}"


# ---------------------------------------------------------------------------
# Main GUI Application
# ---------------------------------------------------------------------------
class MonitorApp:
    """Tkinter GUI Controller for the Network Health Monitoring Dashboard."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(f"{APP_TITLE}  v{APP_VERSION}")
        self.root.geometry("1120x740")
        self.root.minsize(920, 620)
        self.root.configure(bg=COLORS["bg_main"])

        # State
        self.targets: list[dict[str, str]] = load_targets()
        self.results: dict[str, tuple[bool, float | None, str, str]] = {}
        self.stats: dict[str, dict[str, Any]] = {}
        self._init_stats_for_targets()

        self.running = False
        self.stop_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.events: queue.Queue[tuple[str, tuple[bool, float | None, str, str]]] = queue.Queue()
        self.log_lock = threading.Lock()

        # UI Variables
        self.interval = tk.IntVar(value=5)
        self.search_var = tk.StringVar(value="")
        self.status_var = tk.StringVar(value="Ready — Press 'Start Monitoring' or 'Check Now'")
        self.sort_col: str | None = None
        self.sort_reverse: bool = False

        self._configure_styles()
        self._build_ui()
        self._refresh_table()
        self._draw_latency_chart()

        self.root.after(200, self._process_events)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _init_stats_for_targets(self) -> None:
        for t in self.targets:
            h = t["host"]
            if h not in self.stats:
                self.stats[h] = {
                    "total": 0,
                    "success": 0,
                    "latencies": deque(maxlen=25),
                }

    def _configure_styles(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass

        style.configure(
            "Treeview",
            font=("Segoe UI", 10),
            rowheight=34,
            background=COLORS["bg_card"],
            fieldbackground=COLORS["bg_card"],
            foreground=COLORS["text_primary"],
            borderwidth=0,
        )
        style.configure(
            "Treeview.Heading",
            font=("Segoe UI", 9, "bold"),
            background="#e2e8f0",
            foreground=COLORS["text_primary"],
            relief="flat",
            padding=(8, 6),
        )
        style.map(
            "Treeview",
            background=[("selected", "#dbeafe")],
            foreground=[("selected", "#1e3a8a")],
        )
        style.configure("TCombobox", padding=5, font=("Segoe UI", 10))

    # -----------------------------------------------------------------------
    # UI Layout Construction
    # -----------------------------------------------------------------------
    def _build_ui(self) -> None:
        # 1. Top Header Banner
        header = tk.Frame(self.root, bg=COLORS["bg_header"], padx=24, pady=16)
        header.pack(fill="x")

        title_row = tk.Frame(header, bg=COLORS["bg_header"])
        title_row.pack(fill="x")
        tk.Label(
            title_row,
            text="NETWORK HEALTH MONITORING DASHBOARD",
            bg=COLORS["bg_header"],
            fg="white",
            font=("Segoe UI", 18, "bold"),
        ).pack(side="left")

        self.live_badge = tk.Label(
            title_row,
            text="● IDLE",
            bg="#1e293b",
            fg="#94a3b8",
            font=("Segoe UI", 9, "bold"),
            padx=10,
            pady=4,
        )
        self.live_badge.pack(side="right")

        tk.Label(
            header,
            text="Real-time concurrent ICMP availability, latency analytics & SLA uptime tracker",
            bg=COLORS["bg_header"],
            fg="#94a3b8",
            font=("Segoe UI", 10),
        ).pack(anchor="w", pady=(3, 0))

        # 2. Control Toolbar
        controls = tk.Frame(self.root, bg=COLORS["bg_main"], padx=24, pady=12)
        controls.pack(fill="x")

        self.start_btn = tk.Button(
            controls,
            text="▶  Start Monitoring",
            command=self.start,
            bg=COLORS["online"],
            fg="white",
            activebackground="#047857",
            activeforeground="white",
            relief="flat",
            padx=14,
            pady=7,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        self.start_btn.pack(side="left")

        self.stop_btn = tk.Button(
            controls,
            text="■  Stop",
            command=self.stop,
            bg="#cbd5e1",
            fg=COLORS["text_primary"],
            relief="flat",
            padx=14,
            pady=7,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
            state="disabled",
        )
        self.stop_btn.pack(side="left", padx=(8, 8))

        self.check_now_btn = tk.Button(
            controls,
            text="↻  Check Now",
            command=self.check_once,
            bg=COLORS["accent_blue"],
            fg="white",
            activebackground=COLORS["accent_blue_hover"],
            activeforeground="white",
            relief="flat",
            padx=12,
            pady=7,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2",
        )
        self.check_now_btn.pack(side="left", padx=(0, 18))

        tk.Label(
            controls,
            text="Interval:",
            bg=COLORS["bg_main"],
            fg=COLORS["text_secondary"],
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left")

        interval_box = ttk.Combobox(
            controls,
            textvariable=self.interval,
            values=[3, 5, 10, 15, 30, 60],
            width=4,
            state="readonly",
        )
        interval_box.pack(side="left", padx=6)
        tk.Label(
            controls,
            text="sec",
            bg=COLORS["bg_main"],
            fg=COLORS["text_secondary"],
            font=("Segoe UI", 9),
        ).pack(side="left")

        # Right-aligned host management buttons
        tk.Button(
            controls,
            text="+ Add Host",
            command=self.add_host,
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            relief="solid",
            bd=1,
            padx=12,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        ).pack(side="right")

        tk.Button(
            controls,
            text="Remove Selected",
            command=self.remove_host,
            bg=COLORS["bg_card"],
            fg=COLORS["offline"],
            relief="solid",
            bd=1,
            padx=12,
            pady=6,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="right", padx=8)

        # 3. KPI Summary Cards (5 cards)
        cards = tk.Frame(self.root, bg=COLORS["bg_main"], padx=24)
        cards.pack(fill="x", pady=(0, 12))

        self.total_value = self._metric_card(cards, "MONITORED HOSTS", "0", COLORS["text_primary"])
        self.online_value = self._metric_card(cards, "ONLINE", "0", COLORS["online"])
        self.offline_value = self._metric_card(cards, "OFFLINE", "0", COLORS["offline"])
        self.avg_value = self._metric_card(cards, "AVG. LATENCY", "—", COLORS["accent_blue"])
        self.uptime_value = self._metric_card(cards, "OVERALL UPTIME", "—", "#7c3aed", is_last=True)

        # 4. Main Host Status Table Panel
        panel = tk.Frame(
            self.root,
            bg=COLORS["bg_card"],
            padx=16,
            pady=12,
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        panel.pack(fill="both", expand=True, padx=24, pady=(0, 10))

        top_bar = tk.Frame(panel, bg=COLORS["bg_card"])
        top_bar.pack(fill="x", pady=(0, 10))

        tk.Label(
            top_bar,
            text="HOST HEALTH MATRIX",
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=("Segoe UI", 11, "bold"),
        ).pack(side="left")

        # Search Filter
        search_frame = tk.Frame(top_bar, bg=COLORS["bg_card"])
        search_frame.pack(side="left", padx=(24, 0))
        tk.Label(
            search_frame,
            text="Filter:",
            bg=COLORS["bg_card"],
            fg=COLORS["text_muted"],
            font=("Segoe UI", 9),
        ).pack(side="left", padx=(0, 5))
        search_entry = tk.Entry(
            search_frame,
            textvariable=self.search_var,
            width=22,
            font=("Segoe UI", 9),
            relief="solid",
            bd=1,
        )
        search_entry.pack(side="left")
        self.search_var.trace_add("write", lambda *_: self._refresh_table())

        # Action buttons on table header
        tk.Button(
            top_bar,
            text="Export Report (CSV)",
            command=self.export_csv,
            bg="#eff6ff",
            fg=COLORS["accent_blue"],
            relief="flat",
            padx=10,
            pady=5,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        ).pack(side="right")

        tk.Button(
            top_bar,
            text="Reset Stats",
            command=self.reset_stats,
            bg="#f8fafc",
            fg=COLORS["text_secondary"],
            relief="flat",
            padx=10,
            pady=5,
            font=("Segoe UI", 9),
            cursor="hand2",
        ).pack(side="right", padx=(0, 8))

        # Treeview + Scrollbar
        table_container = tk.Frame(panel, bg=COLORS["bg_card"])
        table_container.pack(fill="both", expand=True)

        columns = ("name", "host", "status", "latency", "uptime", "checks", "last_check", "detail")
        self.table = ttk.Treeview(
            table_container,
            columns=columns,
            show="headings",
            selectmode="browse",
        )
        scrollbar = ttk.Scrollbar(table_container, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)

        headings = {
            "name": "HOST NAME",
            "host": "IP / HOSTNAME",
            "status": "STATUS",
            "latency": "LATENCY",
            "uptime": "UPTIME %",
            "checks": "CHECKS",
            "last_check": "LAST CHECK",
            "detail": "DIAGNOSTIC DETAIL",
        }
        widths = {
            "name": 145,
            "host": 145,
            "status": 95,
            "latency": 90,
            "uptime": 85,
            "checks": 75,
            "last_check": 140,
            "detail": 230,
        }
        for col in columns:
            self.table.heading(col, text=headings[col], command=lambda c=col: self._sort_by(c))
            anchor = "w" if col in ("name", "host", "detail") else "center"
            self.table.column(col, width=widths[col], minwidth=65, anchor=anchor)

        self.table.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.table.tag_configure("online", foreground=COLORS["online"])
        self.table.tag_configure("offline", foreground=COLORS["offline"])
        self.table.tag_configure("waiting", foreground=COLORS["waiting"])
        self.table.bind("<<TreeviewSelect>>", lambda _: self._draw_latency_chart())

        # 5. Live Latency Sparkline Panel
        chart_panel = tk.Frame(
            self.root,
            bg=COLORS["bg_card"],
            padx=16,
            pady=10,
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        chart_panel.pack(fill="x", padx=24, pady=(0, 10))

        chart_header = tk.Frame(chart_panel, bg=COLORS["bg_card"])
        chart_header.pack(fill="x", pady=(0, 4))
        self.chart_title_var = tk.StringVar(value="LATENCY TREND — Select a host row to inspect response history")
        tk.Label(
            chart_header,
            textvariable=self.chart_title_var,
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=("Segoe UI", 9, "bold"),
        ).pack(side="left")

        self.chart_stats_var = tk.StringVar(value="")
        tk.Label(
            chart_header,
            textvariable=self.chart_stats_var,
            bg=COLORS["bg_card"],
            fg=COLORS["text_muted"],
            font=("Segoe UI", 9),
        ).pack(side="right")

        self.chart_canvas = tk.Canvas(
            chart_panel,
            height=78,
            bg="#f8fafc",
            highlightthickness=1,
            highlightbackground="#e2e8f0",
        )
        self.chart_canvas.pack(fill="x")
        self.chart_canvas.bind("<Configure>", lambda _: self._draw_latency_chart())

        # 6. Footer Status Bar
        footer = tk.Frame(self.root, bg=COLORS["bg_subbar"], padx=24, pady=8)
        footer.pack(fill="x", side="bottom")
        tk.Label(
            footer,
            textvariable=self.status_var,
            bg=COLORS["bg_subbar"],
            fg=COLORS["text_secondary"],
            font=("Segoe UI", 9),
        ).pack(side="left")
        tk.Label(
            footer,
            text=f"Python {platform.python_version()} • Tkinter • Concurrent ICMP Engine",
            bg=COLORS["bg_subbar"],
            fg=COLORS["text_muted"],
            font=("Segoe UI", 9),
        ).pack(side="right")

    def _metric_card(
        self,
        parent: tk.Frame,
        label: str,
        value: str,
        accent: str,
        is_last: bool = False,
    ) -> tk.Label:
        card = tk.Frame(
            parent,
            bg=COLORS["bg_card"],
            padx=14,
            pady=10,
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        card.pack(side="left", fill="x", expand=True, padx=(0, 0 if is_last else 10))
        tk.Label(
            card,
            text=label,
            bg=COLORS["bg_card"],
            fg=COLORS["text_muted"],
            font=("Segoe UI", 8, "bold"),
        ).pack(anchor="w")
        val = tk.Label(
            card,
            text=value,
            bg=COLORS["bg_card"],
            fg=accent,
            font=("Segoe UI", 20, "bold"),
        )
        val.pack(anchor="w", pady=(2, 0))
        return val

    # -----------------------------------------------------------------------
    # Table & Chart Rendering
    # -----------------------------------------------------------------------
    def _sort_by(self, col: str) -> None:
        if self.sort_col == col:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_col = col
            self.sort_reverse = False
        self._refresh_table()

    def _refresh_table(self) -> None:
        selected_before = self.table.selection()
        selected_id = selected_before[0] if selected_before else None

        query = self.search_var.get().strip().lower()
        rows: list[tuple[dict[str, str], tuple[Any, ...], str]] = []

        for target in self.targets:
            host = target["host"]
            name = target["name"]
            if query and query not in host.lower() and query not in name.lower():
                continue

            st = self.stats.setdefault(host, {"total": 0, "success": 0, "latencies": deque(maxlen=25)})
            total_checks = st["total"]
            uptime_pct = (st["success"] / total_checks * 100.0) if total_checks > 0 else None
            uptime_text = f"{uptime_pct:.1f}%" if uptime_pct is not None else "—"

            result = self.results.get(host)
            if result:
                online, latency, checked, detail = result
                status = "ONLINE" if online else "OFFLINE"
                latency_text = f"{latency:.1f} ms" if latency is not None else "—"
                tag = "online" if online else "offline"
            else:
                status, latency_text, checked, detail, tag = (
                    "WAITING",
                    "—",
                    "—",
                    "Pending initial check",
                    "waiting",
                )

            values = (name, host, status, latency_text, uptime_text, str(total_checks), checked, detail)
            rows.append((target, values, tag))

        if self.sort_col:
            col_idx = ("name", "host", "status", "latency", "uptime", "checks", "last_check", "detail").index(self.sort_col)

            def sort_key(item: tuple[dict[str, str], tuple[Any, ...], str]) -> Any:
                val = item[1][col_idx]
                if self.sort_col == "latency":
                    return float(val.replace(" ms", "")) if val != "—" else float("inf")
                if self.sort_col == "uptime":
                    return float(val.replace("%", "")) if val != "—" else -1.0
                if self.sort_col == "checks":
                    return int(val)
                return str(val).lower()

            rows.sort(key=sort_key, reverse=self.sort_reverse)

        for item in self.table.get_children():
            self.table.delete(item)

        for target, values, tag in rows:
            self.table.insert("", "end", iid=target["host"], values=values, tags=(tag,))

        if selected_id and self.table.exists(selected_id):
            self.table.selection_set(selected_id)

        self._update_metrics()
        self._draw_latency_chart()

    def _update_metrics(self) -> None:
        total = len(self.targets)
        online = sum(1 for t in self.targets if self.results.get(t["host"], (None,))[0] is True)
        offline = sum(1 for t in self.targets if self.results.get(t["host"], (None,))[0] is False)
        latencies = [
            r[1]
            for t in self.targets
            if (r := self.results.get(t["host"])) and r[0] and r[1] is not None
        ]

        total_probes = sum(self.stats.get(t["host"], {}).get("total", 0) for t in self.targets)
        total_ok = sum(self.stats.get(t["host"], {}).get("success", 0) for t in self.targets)

        self.total_value.config(text=str(total))
        self.online_value.config(text=str(online))
        self.offline_value.config(text=str(offline))
        self.avg_value.config(text=f"{sum(latencies) / len(latencies):.1f} ms" if latencies else "—")
        self.uptime_value.config(
            text=f"{(total_ok / total_probes) * 100:.1f}%" if total_probes > 0 else "—"
        )

    def _draw_latency_chart(self) -> None:
        self.chart_canvas.delete("all")
        w = max(self.chart_canvas.winfo_width(), 300)
        h = max(self.chart_canvas.winfo_height(), 78)

        selected = self.table.selection()
        target_host = selected[0] if selected else (self.targets[0]["host"] if self.targets else None)

        if not target_host or target_host not in self.stats:
            self.chart_title_var.set("LATENCY TREND — No host available")
            self.chart_stats_var.set("")
            return

        target_name = next((t["name"] for t in self.targets if t["host"] == target_host), target_host)
        samples: list[float | None] = list(self.stats[target_host]["latencies"])
        valid_vals = [v for v in samples if v is not None]

        self.chart_title_var.set(f"LATENCY TREND — {target_name} ({target_host})")
        if not valid_vals:
            self.chart_stats_var.set("Waiting for ping samples...")
            self.chart_canvas.create_text(
                w / 2,
                h / 2,
                text="No successful latency samples recorded yet for this host",
                fill=COLORS["text_muted"],
                font=("Segoe UI", 9),
            )
            return

        min_v, max_v, avg_v = min(valid_vals), max(valid_vals), sum(valid_vals) / len(valid_vals)
        self.chart_stats_var.set(
            f"Min: {min_v:.1f} ms  |  Avg: {avg_v:.1f} ms  |  Max: {max_v:.1f} ms  |  Samples: {len(samples)}"
        )

        pad_x, pad_y = 24, 14
        plot_w = max(w - 2 * pad_x, 10)
        plot_h = max(h - 2 * pad_y, 10)
        span = max(max_v - min_v, 1.0)

        # Subtle horizontal baseline
        self.chart_canvas.create_line(pad_x, h - pad_y, w - pad_x, h - pad_y, fill="#cbd5e1", dash=(2, 2))

        n = len(samples)
        step_x = plot_w / max(n - 1, 1)
        points: list[tuple[float, float, float | None]] = []

        for idx, val in enumerate(samples):
            x = pad_x + (idx * step_x if n > 1 else plot_w / 2)
            if val is not None:
                norm = (val - min_v) / span
                y = (h - pad_y) - (norm * plot_h * 0.85 + plot_h * 0.07)
            else:
                y = h - pad_y
            points.append((x, y, val))

        # Draw connecting line segments for consecutive successful pings
        for i in range(len(points) - 1):
            x1, y1, v1 = points[i]
            x2, y2, v2 = points[i + 1]
            if v1 is not None and v2 is not None:
                self.chart_canvas.create_line(x1, y1, x2, y2, fill=COLORS["accent_blue"], width=2)

        # Draw data points (green/blue for online, red X/dot for packet loss)
        for x, y, val in points:
            if val is not None:
                self.chart_canvas.create_oval(
                    x - 3.5, y - 3.5, x + 3.5, y + 3.5,
                    fill=COLORS["accent_blue"], outline="white", width=1
                )
            else:
                self.chart_canvas.create_oval(
                    x - 3.5, y - 3.5, x + 3.5, y + 3.5,
                    fill=COLORS["offline"], outline="white", width=1
                )

    # -----------------------------------------------------------------------
    # Monitoring Lifecycle & Threading
    # -----------------------------------------------------------------------
    def start(self) -> None:
        if self.running:
            return
        if not self.targets:
            messagebox.showwarning("No Hosts", "Please add at least one host before starting monitoring.")
            return

        self.running = True
        self.stop_event.clear()
        self.start_btn.config(state="disabled")
        self.stop_btn.config(state="normal")
        self.live_badge.config(text="● LIVE MONITORING", bg="#064e3b", fg="#6ee7b7")
        self.status_var.set("Monitoring active — checking hosts concurrently...")

        self.worker = threading.Thread(target=self._monitor_loop, daemon=True)
        self.worker.start()

    def stop(self) -> None:
        self.running = False
        self.stop_event.set()
        self.start_btn.config(state="normal")
        self.stop_btn.config(state="disabled")
        self.live_badge.config(text="● STOPPED", bg="#1e293b", fg="#94a3b8")
        self.status_var.set("Monitoring stopped")

    def check_once(self) -> None:
        """Run an immediate single concurrent sweep across all hosts."""
        if not self.targets:
            messagebox.showwarning("No Hosts", "Please add at least one host first.")
            return
        self.status_var.set("Running immediate health check across all hosts...")
        threading.Thread(target=self._run_single_cycle, daemon=True).start()

    def _run_single_cycle(self) -> None:
        snapshot = list(self.targets)
        if not snapshot:
            return
        max_workers = min(16, len(snapshot))
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_map = {executor.submit(check_host, t["host"]): t for t in snapshot}
            for future in as_completed(future_map):
                if self.stop_event.is_set() and self.running:
                    break
                target = future_map[future]
                try:
                    online, latency, detail = future.result()
                except Exception as exc:
                    online, latency, detail = False, None, str(exc)
                checked = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                record = (online, latency, checked, detail)
                self.events.put((target["host"], record))
                self._write_log(target, online, latency, checked, detail)

    def _monitor_loop(self) -> None:
        while self.running and not self.stop_event.is_set():
            cycle_start = time.monotonic()
            self._run_single_cycle()
            current_interval = max(1, int(self.interval.get()))
            elapsed = time.monotonic() - cycle_start
            remaining = max(0.0, current_interval - elapsed)
            if self.stop_event.wait(timeout=remaining):
                break

    def _write_log(
        self,
        target: dict[str, str],
        online: bool,
        latency: float | None,
        checked: str,
        detail: str,
    ) -> None:
        with self.log_lock:
            new_file = not LOG_FILE.exists()
            try:
                with LOG_FILE.open("a", newline="", encoding="utf-8") as f:
                    writer = csv.writer(f)
                    if new_file:
                        writer.writerow(["timestamp", "name", "host", "status", "latency_ms", "detail"])
                    writer.writerow([
                        checked,
                        target["name"],
                        target["host"],
                        "ONLINE" if online else "OFFLINE",
                        f"{latency:.1f}" if latency is not None else "",
                        detail,
                    ])
            except OSError:
                pass

    def _process_events(self) -> None:
        changed = False
        while True:
            try:
                host, record = self.events.get_nowait()
            except queue.Empty:
                break

            online, latency, checked, detail = record
            self.results[host] = record
            st = self.stats.setdefault(host, {"total": 0, "success": 0, "latencies": deque(maxlen=25)})
            st["total"] += 1
            if online:
                st["success"] += 1
                st["latencies"].append(latency)
            else:
                st["latencies"].append(None)
            changed = True

        if changed:
            self._refresh_table()
            self.status_var.set(
                f"Last update: {datetime.now().strftime('%H:%M:%S')}  •  Auto-log: {LOG_FILE.name}"
            )

        self.root.after(200, self._process_events)

    # -----------------------------------------------------------------------
    # User Actions (Add, Remove, Reset, Export)
    # -----------------------------------------------------------------------
    def add_host(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Add Monitored Host")
        dialog.configure(bg=COLORS["bg_card"])
        dialog.resizable(False, False)
        dialog.transient(self.root)
        dialog.grab_set()

        frame = tk.Frame(dialog, bg=COLORS["bg_card"], padx=22, pady=18)
        frame.pack()

        tk.Label(
            frame,
            text="Display Name:",
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=("Segoe UI", 9, "bold"),
        ).grid(row=0, column=0, sticky="w", pady=6)
        name_entry = tk.Entry(frame, width=32, font=("Segoe UI", 10), relief="solid", bd=1)
        name_entry.grid(row=0, column=1, padx=(10, 0), pady=6)

        tk.Label(
            frame,
            text="IP Address / Hostname:",
            bg=COLORS["bg_card"],
            fg=COLORS["text_primary"],
            font=("Segoe UI", 9, "bold"),
        ).grid(row=1, column=0, sticky="w", pady=6)
        host_entry = tk.Entry(frame, width=32, font=("Segoe UI", 10), relief="solid", bd=1)
        host_entry.grid(row=1, column=1, padx=(10, 0), pady=6)

        tk.Label(
            frame,
            text="Examples: 8.8.8.8, 192.168.1.1, github.com",
            bg=COLORS["bg_card"],
            fg=COLORS["text_muted"],
            font=("Segoe UI", 8),
        ).grid(row=2, column=1, sticky="w", padx=(10, 0))

        def save() -> None:
            name = name_entry.get().strip()
            host = host_entry.get().strip()
            if not name or not host:
                messagebox.showwarning("Missing Information", "Please enter both a display name and a host.", parent=dialog)
                return
            if not is_valid_host_input(host):
                messagebox.showwarning(
                    "Invalid Host",
                    "Enter a valid IPv4/IPv6 address or domain name (no spaces or special symbols).",
                    parent=dialog,
                )
                return
            if any(t["host"].lower() == host.lower() for t in self.targets):
                messagebox.showwarning("Duplicate Host", f"'{host}' is already in the monitoring list.", parent=dialog)
                return

            self.targets.append({"name": name, "host": host})
            self.stats[host] = {"total": 0, "success": 0, "latencies": deque(maxlen=25)}
            save_targets(self.targets)
            self._refresh_table()
            dialog.destroy()

        btn_row = tk.Frame(frame, bg=COLORS["bg_card"])
        btn_row.grid(row=3, column=0, columnspan=2, sticky="e", pady=(14, 0))
        tk.Button(
            btn_row,
            text="Cancel",
            command=dialog.destroy,
            bg="#e2e8f0",
            fg=COLORS["text_primary"],
            relief="flat",
            padx=12,
            pady=6,
            cursor="hand2",
        ).pack(side="left", padx=(0, 8))
        tk.Button(
            btn_row,
            text="Add Host",
            command=save,
            bg=COLORS["online"],
            fg="white",
            relief="flat",
            padx=14,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        ).pack(side="left")

        dialog.bind("<Return>", lambda _: save())
        name_entry.focus_set()

    def remove_host(self) -> None:
        selected = self.table.selection()
        if not selected:
            messagebox.showinfo("No Selection", "Please select a host row in the table to remove.")
            return
        host = selected[0]
        if not messagebox.askyesno("Confirm Removal", f"Remove '{host}' from monitoring?"):
            return
        self.targets = [t for t in self.targets if t["host"] != host]
        self.results.pop(host, None)
        self.stats.pop(host, None)
        save_targets(self.targets)
        self._refresh_table()

    def reset_stats(self) -> None:
        if not messagebox.askyesno("Reset Session Statistics", "Clear current session uptime percentages and latency history?"):
            return
        self.results.clear()
        self.stats.clear()
        self._init_stats_for_targets()
        self._refresh_table()
        self.status_var.set("Session statistics cleared")

    def export_csv(self) -> None:
        default_name = f"network_health_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")],
            initialfile=default_name,
        )
        if not path:
            return
        try:
            with open(path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "name",
                    "host",
                    "status",
                    "latency_ms",
                    "uptime_percent",
                    "total_checks",
                    "last_check",
                    "detail",
                ])
                for target in self.targets:
                    host = target["host"]
                    st = self.stats.get(host, {"total": 0, "success": 0})
                    total_c = st["total"]
                    uptime_str = f"{(st['success'] / total_c) * 100:.1f}" if total_c > 0 else ""
                    r = self.results.get(host)
                    if r:
                        online, latency, checked, detail = r
                        writer.writerow([
                            target["name"],
                            host,
                            "ONLINE" if online else "OFFLINE",
                            f"{latency:.1f}" if latency is not None else "",
                            uptime_str,
                            total_c,
                            checked,
                            detail,
                        ])
                    else:
                        writer.writerow([target["name"], host, "WAITING", "", "", 0, "", "Pending initial check"])
            messagebox.showinfo("Export Complete", f"Diagnostic report saved to:\n{path}")
        except OSError as exc:
            messagebox.showerror("Export Failed", str(exc))

    def _on_close(self) -> None:
        self.running = False
        self.stop_event.set()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    MonitorApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
