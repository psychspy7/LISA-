"""Isolated subprocess supervisor and Windows process-tree memory reader."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from typing import Dict, Iterable, List, Mapping, Optional, Sequence

try:
    import psutil  # type: ignore
except ImportError:  # pragma: no cover - Windows ctypes fallback used when psutil absent
    psutil = None  # type: ignore


_STRIP_API_ENV_KEYS = (
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "OPENROUTER_API_KEY",
    "ELEVENLABS_API_KEY",
    "ANTHROPIC_API_KEY",
    "GROQ_API_KEY",
    "LISA_OWNER_SECRET",
)


def make_isolated_env(
    data_dir: Path,
    port: Optional[int] = None,
    extra_env: Optional[Mapping[str, str]] = None,
    strip_api_keys: bool = True,
) -> Dict[str, str]:
    """Create an isolated environment dict backed by `data_dir`."""
    data_dir = Path(data_dir).resolve()
    appdata = data_dir / "appdata"
    localappdata = data_dir / "localappdata"
    config_dir = data_dir / "config"
    for folder in (data_dir, appdata, localappdata, config_dir):
        folder.mkdir(parents=True, exist_ok=True)

    env = dict(os.environ)
    if strip_api_keys:
        for key in _STRIP_API_ENV_KEYS:
            env.pop(key, None)

    env.update(
        {
            "APPDATA": str(appdata),
            "LOCALAPPDATA": str(localappdata),
            "LISA_DATA_DIR": str(data_dir),
            "LISA_CONFIG_DIR": str(config_dir),
            "LISA_DB_PATH": str(data_dir / "lisa_memory.db"),
            "LISA_ENV": "test",
            "QT_SCALE_FACTOR": "1",
            "QTWEBENGINE_CHROMIUM_FLAGS": "--no-sandbox --disable-gpu-sandbox",
            "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    if port is not None:
        env["LISA_HOST"] = "127.0.0.1"
        env["LISA_PORT"] = str(port)
    if extra_env:
        env.update({str(k): str(v) for k, v in extra_env.items()})
    return env


class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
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


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def list_child_pids(root_pid: int) -> List[int]:
    """Return all descendant PIDs of `root_pid`."""
    if psutil is not None:
        try:
            proc = psutil.Process(root_pid)
            return [c.pid for c in proc.children(recursive=True)]
        except Exception:
            return []

    if os.name != "nt":
        return []

    TH32CS_SNAPPROCESS = 0x00000002
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == wintypes.HANDLE(-1).value:
        return []

    children_map: Dict[int, List[int]] = {}
    try:
        entry = _PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            children_map.setdefault(int(entry.th32ParentProcessID), []).append(
                int(entry.th32ProcessID)
            )
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)

    descendants: List[int] = []
    stack = list(children_map.get(root_pid, []))
    seen = {root_pid}
    while stack:
        pid = stack.pop(0)
        if pid in seen:
            continue
        seen.add(pid)
        descendants.append(pid)
        stack.extend(children_map.get(pid, []))
    return descendants


def get_process_working_set_bytes(pid: int) -> int:
    """Return current OS working-set (RSS) bytes for `pid`, or 0 if exited."""
    if psutil is not None:
        try:
            return int(psutil.Process(pid).memory_info().rss)
        except Exception:
            return 0

    if os.name != "nt":
        return 0

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)

    handle = kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, int(pid)
    )
    if not handle:
        handle = kernel32.OpenProcess(
            PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, int(pid)
        )
    if not handle:
        return 0

    try:
        pmc = _PROCESS_MEMORY_COUNTERS()
        pmc.cb = ctypes.sizeof(_PROCESS_MEMORY_COUNTERS)
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
            return int(pmc.WorkingSetSize)
        return 0
    finally:
        kernel32.CloseHandle(handle)


def get_process_tree_working_set_bytes(root_pid: int) -> int:
    """Sum OS working-set bytes across `root_pid` and all active descendants."""
    pids = [root_pid, *list_child_pids(root_pid)]
    total = 0
    for pid in pids:
        total += get_process_working_set_bytes(pid)
    return total


def _is_pid_alive(pid: int) -> bool:
    """Return True if `pid` is currently a live non-zombie OS process."""
    if psutil is not None:
        try:
            p = psutil.Process(pid)
            return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
        except Exception:
            return False

    if os.name != "nt":
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not handle:
        return False
    try:
        exit_code = wintypes.DWORD()
        if kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
            return int(exit_code.value) == STILL_ACTIVE
        return False
    finally:
        kernel32.CloseHandle(handle)


def terminate_process_tree(pid: int, timeout: float = 5.0) -> None:
    """Terminate `pid` and all descendant processes on Windows/POSIX."""
    if psutil is not None:
        try:
            parent = psutil.Process(pid)
            procs = parent.children(recursive=True) + [parent]
            for p in procs:
                try:
                    p.terminate()
                except Exception:
                    pass
            _, alive = psutil.wait_procs(procs, timeout=max(0.5, timeout / 2.0))
            for p in alive:
                try:
                    p.kill()
                except Exception:
                    pass
            return
        except Exception:
            pass

    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                text=True,
                timeout=max(2.0, timeout),
                check=False,
            )
        except Exception:
            pass


class ManagedProcess:
    """Subprocess wrapper with file-backed stdout/stderr and deterministic tree cleanup."""

    def __init__(
        self,
        cmd: Sequence[str],
        cwd: Path,
        env: Mapping[str, str],
        log_dir: Path,
        name: str = "proc",
    ) -> None:
        self.cmd = list(cmd)
        self.cwd = Path(cwd)
        self.env = dict(env)
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.name = name

        self.stdout_path = self.log_dir / f"{name}.stdout.log"
        self.stderr_path = self.log_dir / f"{name}.stderr.log"
        self._stdout_file = open(self.stdout_path, "wb")
        self._stderr_file = open(self.stderr_path, "wb")

        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]

        self.proc = subprocess.Popen(
            self.cmd,
            cwd=str(self.cwd),
            env=self.env,
            stdout=self._stdout_file,
            stderr=self._stderr_file,
            creationflags=creationflags,
        )

    @property
    def pid(self) -> int:
        return int(self.proc.pid)

    @property
    def returncode(self) -> Optional[int]:
        return self.proc.poll()

    def is_alive(self) -> bool:
        return self.proc.poll() is None

    def wait(self, timeout: float = 10.0) -> int:
        return int(self.proc.wait(timeout=timeout))

    @property
    def stdout_text(self) -> str:
        self._stdout_file.flush()
        try:
            return self.stdout_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    @property
    def stderr_text(self) -> str:
        self._stderr_file.flush()
        try:
            return self.stderr_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def working_set_bytes(self, include_children: bool = True) -> int:
        if include_children:
            return get_process_tree_working_set_bytes(self.pid)
        return get_process_working_set_bytes(self.pid)

    def working_set_mb(self, include_children: bool = True) -> float:
        return self.working_set_bytes(include_children=include_children) / (1024.0 * 1024.0)

    def terminate(self, timeout: float = 5.0) -> None:
        pre_descendants = list_child_pids(self.pid)
        if self.is_alive():
            terminate_process_tree(self.pid, timeout=timeout)
            try:
                self.proc.wait(timeout=min(2.0, timeout))
            except Exception:
                pass
        if self.is_alive():
            try:
                self.proc.kill()
                self.proc.wait(timeout=2.0)
            except Exception:
                pass

        # Ensure any surviving pre-snapshotted or detached descendants (e.g. via .venv shim) are killed.
        post_descendants = list_child_pids(self.pid)
        seen = {self.pid}
        for child_pid in [*pre_descendants, *post_descendants]:
            if child_pid in seen:
                continue
            seen.add(child_pid)
            if _is_pid_alive(child_pid):
                terminate_process_tree(child_pid, timeout=2.0)

        for fh in (self._stdout_file, self._stderr_file):
            try:
                fh.close()
            except Exception:
                pass

    def graceful_terminate(self, timeout: float = 5.0) -> None:
        """Send a catchable shutdown signal (`CTRL_BREAK_EVENT` on Windows) before tree cleanup."""
        pre_descendants = list_child_pids(self.pid)
        if self.is_alive():
            try:
                if os.name == "nt":
                    self.proc.send_signal(signal.CTRL_BREAK_EVENT)  # type: ignore[attr-defined]
                else:
                    self.proc.send_signal(signal.SIGINT)
                self.proc.wait(timeout=timeout)
            except Exception:
                pass

        if self.is_alive():
            self.terminate(timeout=2.0)
            return

        # Give inner child processes (e.g. behind .venv launcher shim) a brief grace window to finish exiting.
        grace_deadline = time.monotonic() + min(1.0, max(0.2, timeout * 0.2))
        while time.monotonic() < grace_deadline:
            if not any(_is_pid_alive(cpid) for cpid in pre_descendants):
                break
            time.sleep(0.05)

        seen = {self.pid}
        for child_pid in [*pre_descendants, *list_child_pids(self.pid)]:
            if child_pid in seen:
                continue
            seen.add(child_pid)
            if _is_pid_alive(child_pid):
                terminate_process_tree(child_pid, timeout=2.0)

        for fh in (self._stdout_file, self._stderr_file):
            try:
                fh.close()
            except Exception:
                pass

    def __enter__(self) -> "ManagedProcess":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.terminate()


def spawn_process(
    cmd: Sequence[str],
    cwd: Path,
    env: Mapping[str, str],
    log_dir: Path,
    name: str = "proc",
) -> ManagedProcess:
    """Launch a `ManagedProcess`."""
    return ManagedProcess(cmd=cmd, cwd=cwd, env=env, log_dir=log_dir, name=name)
