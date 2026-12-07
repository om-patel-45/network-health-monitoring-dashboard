# Network Health Monitoring Dashboard

A cross-platform, multi-threaded desktop application built with **Python 3** and **Tkinter** for real-time network availability monitoring, ICMP round-trip latency measurement, SLA uptime calculation, and diagnostic reporting.

---

## Key Features

- **Concurrent Multi-Host Probing:** Uses a `ThreadPoolExecutor` worker pool so slow or unreachable hosts never block or delay checks for healthy servers.
- **Live Status & SLA Tracking:** Displays real-time `ONLINE` / `OFFLINE` status, round-trip response latency (`ms`), cumulative **Uptime %**, total probe count, and failure diagnostics (DNS failure, host unreachable, or packet timeout).
- **Interactive Latency Sparkline Chart:** Select any host row to inspect a live response-time trend graph with Min, Average, and Max latency metrics.
- **Instant Filtering & Column Sorting:** Search hosts dynamically by name or IP/hostname and sort any column in ascending or descending order.
- **Responsive Controls:** Start continuous monitoring at configurable intervals (`3s` to `60s`), trigger an immediate **Check Now** sweep, or add/remove hosts with input validation.
- **Automated Logging & CSV Reports:** Continuously appends check history to `monitor_log.csv` (thread-safe) and exports timestamped summary reports on demand.
- **Zero External Dependencies:** Built 100% with the Python Standard Library (`tkinter`, `concurrent.futures`, `subprocess`, `threading`, `queue`, `csv`, `json`).

---

## Project Structure

```text
Network_Health_Monitoring_Dashboard/
├── network_monitor.py        # Main GUI application and concurrent ping engine
├── test_network_monitor.py   # Automated unit test suite
├── targets.json              # Persistent list of monitored hosts
├── requirements.txt          # Dependency specification (Standard Library only)
├── .gitignore                # Git ignore rules for logs and cache files
└── README.md                 # Setup, architecture, and viva documentation
```

---

## How to Run

### Prerequisites
- **Python 3.9 or newer**
- **Tkinter** (included by default on Windows and macOS; on Ubuntu/Debian install via `sudo apt install python3-tk`)

### Launch the Dashboard
1. Extract the ZIP archive and open a terminal inside `Network_Health_Monitoring_Dashboard/`.
2. Run the application:
   ```bash
   python network_monitor.py
   ```
   *(On macOS/Linux, you may need `python3 network_monitor.py`.)*
3. Click **Start Monitoring** for continuous checks or **Check Now** for a single immediate sweep.

### Run Unit Tests
```bash
python -m unittest test_network_monitor.py
```

---

## Architecture & Design Highlights

| Component | Implementation | Purpose |
| :--- | :--- | :--- |
| **GUI Thread** | `tkinter` + `ttk.Treeview` + `Canvas` | Renders KPI cards, sortable table, and live latency sparkline without freezing. |
| **Worker Engine** | `threading.Thread` + `ThreadPoolExecutor` | Executes OS-native ICMP `ping` probes concurrently across all targets. |
| **Thread Sync** | `queue.Queue` + `threading.Lock` | Safely passes probe results to the Tkinter event loop and serializes CSV writes. |
| **Persistence** | `targets.json` & `monitor_log.csv` | Saves host configurations across restarts and logs historical diagnostics. |

---

## Viva / Presentation Guide

1. **Why use `ThreadPoolExecutor` instead of sequential pinging?**  
   If 10 hosts are monitored and 3 are offline with a 2-second timeout, sequential pinging wastes 6+ seconds per cycle. Concurrent execution checks all hosts simultaneously in ~2 seconds.
2. **How does the app avoid Tkinter threading crashes?**  
   Tkinter is not thread-safe. Background workers push tuples onto a thread-safe `queue.Queue`, and the main UI thread polls `events.get_nowait()` every `200 ms` via `root.after()`.
3. **Why is input validation applied to hostnames?**  
   Validating host inputs prevents malformed flags (such as strings starting with `-`) from being passed to the system `ping` command.
4. **What are the technical limitations of ICMP monitoring?**  
   Some enterprise firewalls or cloud servers block ICMP Echo Requests (`ping`), causing a host to report `OFFLINE` even when HTTP/HTTPS services on port 80/443 are active.

<img width="959" height="546" alt="Screenshot 2026-12-07 163154" src="https://github.com/user-attachments/assets/be7a5f5c-4070-4f7e-bcfc-39a322556087" />
<img width="959" height="544" alt="Screenshot 2026-12-07 163241" src="https://github.com/user-attachments/assets/0606d083-b3c3-45d8-bbad-93b1d7aaf7df" />


