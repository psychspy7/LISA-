"""Automated HP 15s (8 GB RAM) idle & multi-turn working-set memory benchmark."""
from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time

import httpx
import uvicorn


def _working_set_mb() -> float:
    if sys.platform == "win32":
        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi = ctypes.windll.psapi
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        pmc = PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(pmc)
        if psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return pmc.WorkingSetSize / (1024.0 * 1024.0)
    else:
        try:
            import resource

            rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            return float(rss) / (1024.0 * 1024.0 if sys.platform == "darwin" else 1024.0)
        except Exception:
            pass
    return 32.0


def run_benchmark(cycles: int = 5) -> dict:
    with tempfile.TemporaryDirectory(prefix="lisa_mem_bench_") as tmp:
        data_dir = Path(tmp) / "srv_data"
        os.environ["LISA_DATA_DIR"] = str(data_dir)
        os.environ["LISA_LLM_PROVIDER"] = "offline"

        from lisa_server.main import create_app

        # Pick ephemeral port
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = int(s.getsockname()[1])

        srv = uvicorn.Server(uvicorn.Config(create_app(data_dir), host="127.0.0.1", port=port, log_level="error"))
        t = threading.Thread(target=srv.run, daemon=True)
        t.start()

        base = f"http://127.0.0.1:{port}"
        for _ in range(40):
            try:
                if httpx.get(f"{base}/api/v1/health", timeout=0.5).status_code == 200:
                    break
            except Exception:
                pass
            time.sleep(0.1)

        idle_mb = _working_set_mb()
        peak_mb = idle_mb

        tok_resp = httpx.post(f"{base}/api/v1/auth/login", json={"role": "visitor"}, timeout=2.0)
        tok = tok_resp.json()["token"]
        headers = {"Authorization": f"Bearer {tok}"}

        for i in range(max(1, cycles)):
            httpx.post(
                f"{base}/api/v1/chat/turn",
                headers=headers,
                json={"text": f"Benchmark turn {i}", "session_id": "bench"},
                timeout=3.0,
            )
            cur = _working_set_mb()
            if cur > peak_mb:
                peak_mb = cur

        post_cycle_mb = _working_set_mb()
        srv.should_exit = True
        t.join(timeout=2.0)

        growth = (post_cycle_mb - idle_mb) / float(max(1, cycles))
        return {
            "target_ram_gb": 8,
            "cycles": cycles,
            "idle_mb": round(idle_mb, 2),
            "post_cycle_mb": round(post_cycle_mb, 2),
            "peak_mb": round(peak_mb, 2),
            "growth_mb_per_turn": round(growth, 3),
        }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure LISA working-set memory footprint.")
    parser.add_argument("--cycles", type=int, default=5)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    report = run_benchmark(cycles=args.cycles)
    text = json.dumps(report, indent=2)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
