# # SPDX-License-Identifier: GPL-3.0-or-later
# bridge.py
# ──────────────────────────────────────────────────────────────────────────
#  ZeroScript Bridge
#  Local WebSocket <-> MCP servers (including the local PC agent).
#  The browser extension talks to this over ws://127.0.0.1:<PORT>.
#
#  What this bridge exposes to the AI (aggregated into one tools/list):
#    - Every MCP server declared in config.json (by default: pc, the local
#      PC agent that can read/write files and run shell commands), each
#      spawned as a stdio child and routed by tool name.
#    - Any MCP server declared in config.json can contribute tools.
#
#  Design goals (robustness first):
#   - Each MCP stdio process is read by ONE dedicated thread; responses are
#     matched by JSON-RPC id (no "read the next line and hope" races).
#   - stderr is drained so a child never blocks on a full pipe.
#   - A dead server is auto-restarted and the failing call retried once.
#   - Tool calls are locked PER SERVER, so a slow server never blocks another.
#   - Every call ALWAYS produces a reply: a result OR a structured error.
#     Nothing ever hangs the agentic loop silently.
# ──────────────────────────────────────────────────────────────────────────
import asyncio
import hmac
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from mod_loader import (
    APPROVAL_FILE,
    MODS_DIR,
    ask_mod_approval,
    discover_active_mods,
    find_external_tool,
    mod_digest,
    refresh_mod_approval,
    show_mod_errors,
)
from skill_loader import (
    SKILLS_DIR,
    ask_skill_approval,
    discover_active_skills,
    show_skill_errors,
)

try:
    import websockets
except ImportError:
    print("[bridge] Missing dependency. Run:  pip install websockets")
    sys.exit(1)

# Windows consoles often default to a legacy codepage (cp1252): printing
# non-ASCII text then raises UnicodeEncodeError INSIDE the WS handler, which
# kills the connection. Force UTF-8 (best effort). We also keep all console
# output strictly ASCII (no arrows / dots) so nothing garbles on a console that
# stayed on a legacy codepage anyway.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# pythonw.exe on Windows has sys.stdout/sys.stderr = None
# Provide safe no-op write/flush so print() and log() never crash.
class _NullStream:
    def write(self, s): return len(s) if s else 0
    def flush(self): pass
    def isatty(self): return False
    def fileno(self): raise OSError("no console")
    encoding = "utf-8"
    errors = "replace"
    def __getattr__(self, name):
        # Delegate any other attribute access to a dummy
        return getattr(sys.__stdout__, name, lambda *a, **k: None)

if sys.stdout is None:
    sys.stdout = _NullStream()
if sys.stderr is None:
    sys.stderr = _NullStream()
# On pythonw.exe, sys.stdin exists but may be connected to a broken pipe
# from the launcher (VBScript/WScript.Shell). Replace it unconditionally
# on Windows when running under pythonw to avoid "redirection not supported" errors.
if os.name == "nt" and getattr(sys, "executable", "").lower().endswith("pythonw.exe"):
    class _NullStdin:
        def read(self, n=-1): return ""
        def readline(self): return ""
        def readlines(self): return []
        def __iter__(self): return iter([])
        def close(self): pass
        def fileno(self): raise OSError("no console")
        encoding = "utf-8"
        errors = "replace"
        def isatty(self): return False
    sys.stdin = _NullStdin()
elif sys.stdin is None:
    # fallback for other cases
    class _NullStdin:
        def read(self, n=-1): return ""
        def readline(self): return ""
        def readlines(self): return []
        def __iter__(self): return iter([])
        def close(self): pass
        def fileno(self): raise OSError("no console")
        encoding = "utf-8"
        errors = "replace"
        def isatty(self): return False
    sys.stdin = _NullStdin()


def _enable_ansi_colors():
    """On Windows, turn on ANSI escape processing so color codes render instead
    of printing as literal gibberish like "<ESC>[92m". Returns True on success."""
    if sys.platform != "win32":
        return True
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        if h is None or h == 0 or h == -1:
            return False
        mode = ctypes.c_uint32()
        if not k.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        return bool(k.SetConsoleMode(h, mode.value | 0x0004))
    except Exception:
        return False


HOST = "127.0.0.1"
# Keep in sync with zeroscript-extension/manifest.json "version" - printed at
# startup so a user's terminal output alone tells us which build they're on.
BRIDGE_VERSION = "2.2.0"
PORT = int(os.environ.get("ZS_BRIDGE_PORT", "17613"))
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(HERE, "config.json")

# The primary server: the local PC agent (filesystem + shell). It is added by
# the installer and can never be edited/removed through the extension.
PRIMARY_SERVER_ID = "pc"
if _enable_ansi_colors():
    C = {
        "reset": "\033[0m", "dim": "\033[2m", "gr": "\033[92m",
        "yl": "\033[93m", "rd": "\033[91m", "cy": "\033[96m",
        # Bold white-on-red: for a non-technical user, an "ACTION NEEDED" step
        # must look nothing like the routine cyan/yellow status noise around
        # it, or it gets scrolled past unread (seen live 2026-07-13 - the
        # toggle instruction and the boot banner's own yellow re-explanation
        # of the SAME step were visually indistinguishable). Bright-yellow-bg
        # with black text was tried first but reads as low-contrast/washed
        # out on several real terminal color schemes (also seen live) - white
        # on red is the universal high-contrast "act now" pairing.
        "act": "\033[1m\033[97m\033[41m",
    }
else:
    C = {k: "" for k in ("reset", "dim", "gr", "yl", "rd", "cy", "act")}

# Every run appends here (never truncated), so a whole test session - across
# multiple restarts - stays in one file the user can just send us. Each
# process start writes a banner (see main()) so restarts are easy to spot.
LOGS_DIR = os.path.join(HERE, "logs")
os.makedirs(LOGS_DIR, exist_ok=True)
LOG_PATH = os.path.join(LOGS_DIR, "bridge_debug.log")
try:
    _log_file = open(LOG_PATH, "a", encoding="utf-8", errors="replace")
except Exception:
    _log_file = None


class _Spinner:
    """Terminal-only progress indicator for waits that can run several seconds
    (server launch/handshake) so the console never
    just sits there looking dead - the #1 thing that makes a user assume the
    bridge hung and close the window. Purely cosmetic: writes over its own line
    with \\r, never touches bridge_debug.log, and is skipped entirely when
    stdout isn't a real console (redirected to a file, no ANSI)."""
    FRAMES = "|/-\\"
    # Only ONE spinner may animate at a time: server launches now run in
    # PARALLEL (see MCPManager.start_all), and several spinners fighting over
    # the same console line with \r produced interleaved garbage. Whoever
    # acquires this lock animates; the others silently skip (the log lines
    # around them still tell the story).
    _active = threading.Lock()

    def __init__(self, label):
        self.label = label
        self._stop = threading.Event()
        self._thread = None
        self._owns_lock = False

    def __enter__(self):
        if sys.stdout.isatty() and _Spinner._active.acquire(blocking=False):
            self._owns_lock = True
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
            # Wipe the spinner line so the next log() line doesn't get glued
            # onto trailing spinner characters.
            _safe_print("\r" + " " * (len(self.label) + 4) + "\r", end="", flush=True)
        if self._owns_lock:
            _Spinner._active.release()

    def _run(self):
        i = 0
        while not self._stop.is_set():
            frame = self.FRAMES[i % len(self.FRAMES)]
            _safe_print(f"\r{C['dim']}{self.label} {frame}{C['reset']}", end="", flush=True)
            i += 1
            self._stop.wait(0.15)


def _safe_print(*args, **kwargs):
    """Print that never crashes even if stdout is None (pythonw.exe)."""
    try:
        print(*args, **kwargs)
    except Exception:
        pass


def _clear_spinner_line():
    """Wipe whatever a live _Spinner (running on its own thread, mid-frame) left
    on the current console line via bare \\r writes, so the next print() below
    doesn't get glued onto its trailing characters - seen live 2026-07-14: an
    action_banner() fired while a server-start spinner was still mid-line and
    the red box rendered smashed onto it instead of starting on a fresh line.
    \\033[K (clear to end of line) doesn't depend on knowing the spinner's label
    length the way Spinner.__exit__'s own wipe does."""
    if sys.stdout.isatty():
        _safe_print("\r\033[K", end="", flush=True)


def log(msg, color="dim", terminal=True):
    """terminal=False: written to bridge_debug.log only, not the console. Use
    for noisy/technical detail (raw stderr from child MCP servers, per-call
    traces) that would bury the handful of lines a non-technical user actually
    needs to read. Nothing is ever lost - it all still lands in the file."""
    if terminal:
        _clear_spinner_line()
        ts = time.strftime("%H:%M:%S")
        _safe_print(f"{C['dim']}{ts}{C['reset']} {C.get(color,'')}{msg}{C['reset']}", flush=True)
    if _log_file:
        try:
            _log_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
            _log_file.flush()
        except Exception:
            pass


def action_banner(lines):
    """Print a step the USER must physically go do, styled so it cannot be
    mistaken for routine status/warning noise (see the 'act' color above).
    Framed with blank lines so it visually stands alone in a scrolling
    terminal - a non-technical user should be able to glance at the window
    and immediately spot this without reading everything above it.

    Every line (header, content, footer) is padded to the SAME width so the
    yellow block renders as one clean rectangle - an earlier version padded
    each line to a fixed guess independently, which produced a ragged block
    with mismatched edges on a real console (seen live 2026-07-13)."""
    header = "ACTION NEEDED"
    width = max([len(header) + 8] + [len(ln) for ln in lines]) + 2
    top = f">>> {header} " + ">" * max(0, width - len(header) - 5)
    _clear_spinner_line()
    _safe_print()
    _safe_print(f"{C['act']}  {top.ljust(width)}{C['reset']}")
    for ln in lines:
        _safe_print(f"{C['act']}  {ln.ljust(width)}{C['reset']}")
    _safe_print(f"{C['act']}  {'>' * width}{C['reset']}")
    _safe_print()
    if _log_file:
        try:
            _log_file.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} ACTION NEEDED: "
                             f"{' | '.join(lines)}\n")
            _log_file.flush()
        except Exception:
            pass


def _port_owner(port):
    """(pid, name, path) of the process LISTENING on `port`, or None. Win32 only."""
    if sys.platform != "win32":
        return None
    # Prefer Get-NetTCPConnection (locale-independent, covers IPv4 + IPv6 in one
    # call on Windows 10/11) and resolve PID + Name + Path in a single PowerShell
    # invocation.
    try:
        ps_cmd = (
            f"$c = Get-NetTCPConnection -LocalPort {int(port)} -State Listen "
            "-ErrorAction SilentlyContinue | Select-Object -First 1; "
            "if ($c) { "
            "$p = Get-Process -Id $c.OwningProcess -ErrorAction SilentlyContinue; "
            "$c.OwningProcess; "
            "if ($p) { $p.Name } else { '?' }; "
            "if ($p -and $p.Path) { $p.Path } else { '' } }"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=8,
        )
        if res.returncode == 0:
            lines = [l.strip() for l in (res.stdout or "").splitlines()]
            if lines and lines[0].isdigit():
                pid = lines[0]
                name = lines[1] if len(lines) > 1 and lines[1] else "?"
                path = lines[2] if len(lines) > 2 else ""
                return (pid, name, path)
    except Exception:
        pass
    # Fallback to netstat across BOTH stacks (IPv4 + IPv6), matching English and
    # common localized LISTENING labels on Windows.
    out = ""
    for proto in ("TCP", "TCPv6"):
        try:
            out += subprocess.run(
                ["netstat", "-ano", "-p", proto],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=8,
            ).stdout
        except Exception:
            pass
    if not out:
        return None
    pid = None
    needle = f":{port} "
    listen_tokens = ("LISTENING", "ESCUCHANDO", "ABH", "ECOUTE", "OUVINDO")
    for line in out.splitlines():
        upper = line.upper()
        if needle in line and any(tok in upper for tok in listen_tokens):
            parts = line.split()
            if parts and parts[-1].isdigit():
                pid = parts[-1]
                break
    if not pid:
        return None
    name, path = "?", ""
    try:
        ps = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             f"$p=Get-Process -Id {pid} -ErrorAction SilentlyContinue; "
             f"if($p){{$p.Name; $p.Path}}"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=8,
        ).stdout.splitlines()
        ps = [l.strip() for l in ps if l.strip()]
        if ps:
            name = ps[0]
            path = ps[1] if len(ps) > 1 else ""
    except Exception:
        pass
    return (pid, name, path)


def _process_cmdline(pid):
    """Full command line of `pid`, or "" if it can't be read. Win32 only.

    Used to tell OUR OWN kind of process (a python running bridge.py) apart
    from an unrelated app that merely happens to listen on the same port -
    the process NAME is just "python"/"py"/"pythonw", far too generic to kill
    on. The command line is what proves it is a leftover bridge."""
    if sys.platform != "win32":
        return ""
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-CimInstance Win32_Process -Filter \"ProcessId={pid}\" "
             f"-ErrorAction SilentlyContinue).CommandLine"],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=8,
        ).stdout
    except Exception:
        return ""
    return (out or "").strip()


def _reclaim_bridge_port():
    """Free OUR OWN listen port (17613) from a leftover bridge before we bind.

    The common failure (reported live, WinError 10048 on bind): the user
    relaunches start.bat while an earlier bridge.py is still running - window
    closed with the X instead of Ctrl+C, a previous crash that left a detached
    python, or a double double-click. The old process still holds the port, so
    websockets.serve() dies on bind with a cryptic (localised) OSError and the
    whole bridge exits code 1.

    We reuse _port_owner (already generic over the port) and only ever kill a
    process we can PROVE is another bridge.py - never a same-name innocent
    (some unrelated python listening on 17613): the guard is the command line
    containing "bridge.py", plus an explicit self-exclusion by PID. Anything
    else (a non-python app, or a python whose cmdline we can't read) is left
    alone and surfaced to the user by the caller's friendly bind-error path.
    Returns True if a leftover bridge was killed."""
    owner = _port_owner(PORT)
    if not owner:
        return False
    pid, name, path = owner
    try:
        pid_i = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_i == os.getpid():
        return False  # never kill ourselves (defensive; we haven't bound yet)
    # Must look like a python interpreter AND be running bridge.py. Killing on
    # the port alone would murder whatever legitimately owns 17613.
    if "python" not in (name or "").lower() and "py" != (name or "").lower():
        return False
    cmdline = _process_cmdline(pid_i)
    if "bridge.py" not in cmdline.lower():
        log(f"port {PORT} is held by pid {pid_i} ('{name}') but it does not look "
            f"like a ZeroScript bridge - leaving it alone.", "yl")
        return False
    log(f"port {PORT} is held by a leftover ZeroScript bridge (pid {pid_i}) from a "
        "previous session - killing it so this one can start.", "yl")
    try:
        subprocess.run(["taskkill", "/F", "/PID", str(pid_i)],
                       capture_output=True, text=True, timeout=8)
    except Exception as e:
        log(f"could not kill the leftover bridge (pid {pid_i}): {e}", "rd")
        return False
    log(f"killed the leftover bridge (pid {pid_i}); the port is free now.", "cy")
    return True


def _read_config(path=CONFIG_PATH):
    path = str(path)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            if isinstance(cfg, dict):
                cfg.setdefault("mcpServers", {})
                return cfg
        except Exception as e:
            log(f"{os.path.basename(path)} unreadable ({e}) - starting from a fresh one", "yl")
    return {"mcpServers": {
        PRIMARY_SERVER_ID: {"command": "pc_agent_mcp.py", "args": []},
    }}


def _write_config(cfg, path=CONFIG_PATH):
    """Atomic write so a crash mid-write never leaves a truncated config.json."""
    path = str(path)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, path)


def config_add_server(server_id, command, args=None, env=None):
    """Add/replace an addon server in config.json. Refuses to touch the primary
    (pc) server. Returns (ok, error)."""
    sid = (server_id or "").strip()
    if not sid:
        return False, "server id is required"
    if sid == PRIMARY_SERVER_ID:
        return False, f"'{PRIMARY_SERVER_ID}' is the primary server and cannot be edited"
    if not (command or "").strip():
        return False, "a command is required"
    cfg = _read_config()
    spec = {"command": command.strip(), "args": list(args or [])}
    if env:
        spec["env"] = dict(env)
    cfg["mcpServers"][sid] = spec
    try:
        _write_config(cfg)
    except Exception as e:
        return False, f"could not write config.json: {e}"
    return True, None


def config_remove_server(server_id):
    """Remove an addon server from config.json. Refuses the primary server."""
    sid = (server_id or "").strip()
    if sid == PRIMARY_SERVER_ID:
        return False, f"'{PRIMARY_SERVER_ID}' is the primary server and cannot be removed"
    cfg = _read_config()
    if sid not in cfg.get("mcpServers", {}):
        return False, f"server '{sid}' is not in the config"
    del cfg["mcpServers"][sid]
    try:
        _write_config(cfg)
    except Exception as e:
        return False, f"could not write config.json: {e}"
    return True, None


def restart_self():
    """Replace this process with a fresh one so config.json is reloaded from
    scratch. Children are killed first to free their stdio pipes / ports before
    the new instance claims them. Never returns on success."""
    log("restarting bridge to load new server config...", "yl")
    _shutdown_all("restart_self", stop_chat=False)
    if os.environ.get("ZS_MANAGED_BY_START_BAT") == "1":
        # start.bat mantiene la ventana CMD abierta y relanza bridge.py en codigo 42
        os._exit(42)
    # sys.argv[0] may be relative ('bridge.py'); make it absolute so the restart
    # works regardless of the current working directory.
    argv = list(sys.argv)
    script = os.path.abspath(argv[0]) if argv else os.path.abspath(__file__)
    argv = [script] + argv[1:]
    try:
        os.execv(sys.executable, [sys.executable] + argv)
    except Exception as e:
        # execv failed (rare) - fall back to spawning a detached copy and exiting
        # so the user still ends up with a running, up-to-date bridge.
        log(f"in-place restart failed ({e}); spawning a fresh bridge...", "rd")
        try:
            creationflags = 0
            if os.name == "nt":
                creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen([sys.executable] + argv, cwd=HERE, creationflags=creationflags)
        except Exception as e2:
            log(f"could not spawn a fresh bridge: {e2} - please restart it manually", "rd")
        os._exit(0)


def _default_bridge_python():
    py_exe = sys.executable
    if os.name == "nt" and os.path.basename(py_exe).lower() == "pythonw.exe":
        sibling_py = os.path.join(os.path.dirname(py_exe), "python.exe")
        if os.path.isfile(sibling_py):
            py_exe = sibling_py
    return py_exe


def _select_python_for_script(script_path, workdir, mod_folder=None):
    """Usa el .venv local del mod si existe; si no, el Python del bridge."""
    rel_candidates = (
        os.path.join(".venv", "Scripts", "python.exe"),
        os.path.join("venv", "Scripts", "python.exe"),
    ) if os.name == "nt" else (
        os.path.join(".venv", "bin", "python"),
        os.path.join("venv", "bin", "python"),
    )
    roots = []
    for base in (workdir, os.path.dirname(os.path.abspath(script_path)), mod_folder):
        if base:
            abs_base = os.path.abspath(base)
            if abs_base not in roots:
                roots.append(abs_base)
    mod_root = os.path.abspath(mod_folder) if mod_folder else None
    for base in roots:
        for rel in rel_candidates:
            cand = os.path.join(base, rel)
            if not os.path.isfile(cand) or os.path.islink(cand):
                continue
            if mod_root:
                try:
                    if os.path.commonpath([ os.path.realpath(cand), os.path.realpath(mod_root) ]) != os.path.realpath(mod_root):
                        continue
                except ValueError:
                    continue
            return cand
    return _default_bridge_python()


def _prepare_spawn_command(cmd_parts, workdir, mod_folder=None):
    """Resuelve interpretes Python/.venv, herramientas CLI y envoltorios .bat/.cmd en Windows."""
    parts = list(cmd_parts)
    if not parts:
        raise ValueError("empty command")
    first = parts[0]
    if first.lower().endswith(".py"):
        script = first if os.path.isabs(first) else os.path.join(workdir, first)
        py_exe = _select_python_for_script(script, workdir, mod_folder=mod_folder)
        parts = [py_exe, script] + parts[1:]
    elif not os.path.isabs(first) and "/" not in first and "\\" not in first:
        resolved_tool = find_external_tool(first)
        if resolved_tool:
            parts[0] = resolved_tool

    display = " ".join(parts)
    if sys.platform == "win32":
        base = os.path.basename(parts[0]).lower()
        if base in ("npx", "npm", "yarn", "pnpm", "bunx") or base.endswith((".bat", ".cmd")):
            inner = subprocess.list2cmdline(parts)
            return f'cmd.exe /d /s /c "{inner}"', inner
    return parts, display


# ══════════════════════════════════════════════════════════════════════════
#  HARDENED MCP CLIENT  (one per server in config.json)
# ══════════════════════════════════════════════════════════════════════════
class MCPClient:
    def __init__(self, server_id, command, args, env=None, cwd=None,
                 bootstrap=None, bootstrap_cwd=None, mod_folder=None, approval_path=None):
        self.id = server_id
        self.command = command
        self.args = list(args or [])
        self.env = env or {}
        self.cwd = str(cwd) if cwd else None
        self.bootstrap = tuple(tuple(step) for step in (bootstrap or ()))
        self.bootstrap_cwd = str(bootstrap_cwd) if bootstrap_cwd else None
        self.mod_folder = str(mod_folder) if mod_folder else None
        self.approval_path = str(approval_path) if approval_path else None
        self._bootstrapped = False
        self.proc = None
        self.req_id = 1
        self.write_lock = threading.Lock()
        self.pending = {}                    # id -> queue.Queue (one slot)
        self.pend_lock = threading.Lock()
        self.tools_cache = []
        self.start_lock = threading.Lock()
        self.restart_lock = threading.Lock()
        self._reader_thread = None
        # Crash-loop forensics (read by server_watch). The auto-restart used to
        # hide a server that something else kills over and over: the terminal
        # showed an endless quiet restart cycle with no explanation at all. We
        # keep just enough state to NAME the problem in the terminal instead:
        #  - last_exit: exit code from the final _reader EOF (crash vs kill hint)
        #  - stderr_tail: the last few stderr lines (usually the actual reason -
        #    port bind failure, missing dependency, crash trace)
        #  - restart_times: recent auto-restart timestamps (loop detector input)
        #  - loop_warned_at: throttle so the big red banner prints once per
        #    cooldown, not every 5s poll
        self.last_exit = None
        self.stderr_tail = []
        self.restart_times = []
        self.loop_warned_at = 0.0
        # Set when the configured command itself couldn't be launched at all
        # (e.g. 'uvx' not installed / not on PATH). This is NOT a crash - the
        # process never existed, so last_exit/stderr_tail stay empty and the
        # generic crash-loop banner used to print "the server printed no error
        # output before dying", which is misleading for a config problem the
        # user can fix in seconds. Kept across restarts so the banner can name
        # the real cause instead.
        self.start_error = None
    # ── lifecycle ─────────────────────────────────────────────────────────
    def _resolve(self, s):
        return os.path.expandvars(os.path.expanduser(str(s)))

    def start(self):
        with self.start_lock:
            if self.is_alive():
                return
            workdir = HERE
            if self.cwd:
                resolved_cwd = self._resolve(self.cwd)
                if not os.path.isabs(resolved_cwd):
                    resolved_cwd = os.path.join(HERE, resolved_cwd)
                if not os.path.isdir(resolved_cwd):
                    self.start_error = (
                        f"working directory not found: '{resolved_cwd}' "
                        f"(configured for server '{self.id}')"
                    )
                    log(f"[{self.id}] {self.start_error}", "rd")
                    raise FileNotFoundError(resolved_cwd)
                workdir = resolved_cwd
            raw_cmd = [self._resolve(self.command)] + [self._resolve(a) for a in self.args]
            env = dict(os.environ)
            for k, v in self.env.items():
                env[k] = self._resolve(v)
            if self.bootstrap and not self._bootstrapped:
                self._run_bootstrap(workdir, env)
            popen_cmd, display_cmd = _prepare_spawn_command(raw_cmd, workdir, mod_folder=self.mod_folder)
            log(f"[{self.id}] launching  ({display_cmd})", "cy")
            with _Spinner(f"    [{self.id}] starting..."):
                try:
                    creationflags = 0
                    if os.name == "nt":
                        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    self.proc = subprocess.Popen(
                        popen_cmd,
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        bufsize=1,
                        encoding="utf-8",
                        errors="replace",
                        cwd=workdir,
                        env=env,
                        creationflags=creationflags,
                    )
                except FileNotFoundError:
                    # The OS couldn't find raw_cmd[0] at all - this is a config
                    # problem (missing dependency, typo, not on PATH), not a
                    # transient crash. Auto-restart will keep retrying (the
                    # user may install it later), but name the real cause so
                    # it doesn't just look like an endless silent restart loop.
                    self.start_error = (
                        f"command not found: '{raw_cmd[0]}' - is it installed and on PATH? "
                        f"(configured for server '{self.id}')"
                    )
                    log(f"[{self.id}] {self.start_error}", "rd")
                    raise
                except OSError as e:
                    self.start_error = f"could not launch '{raw_cmd[0]}': {e}"
                    log(f"[{self.id}] {self.start_error}", "rd")
                    raise
                else:
                    self.start_error = None
                with self.pend_lock:
                    self.pending.clear()
                self._reader_thread = threading.Thread(target=self._reader, args=(self.proc,), daemon=True)
                self._reader_thread.start()
                threading.Thread(target=self._stderr_drain, args=(self.proc,), daemon=True).start()

                # MCP handshake.
                self._request("initialize", {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "zeroscript-bridge", "version": "1.0"},
                }, timeout=30)
                self._notify("notifications/initialized")
                # Some MCP servers advertise tools asynchronously after the stdio
                # handshake. Retry briefly before accepting an empty catalogue.
                # Short per-attempt timeout so the bridge never looks frozen if the
                # server stays silent; ~12s total budget.
                for _ in range(12):
                    if self.refresh_tools(timeout=3):
                        break
                    if not self.is_alive():
                        break
                    time.sleep(1.0)
            log(f"[{self.id}] MCP server up  ({len(self.tools_cache)} tools advertised)", "cy")

    def _run_bootstrap(self, workdir, env):
        boot_dir = workdir
        if self.bootstrap_cwd:
            resolved_boot = self._resolve(self.bootstrap_cwd)
            if not os.path.isabs(resolved_boot):
                resolved_boot = os.path.join(HERE, resolved_boot)
            if os.path.isdir(resolved_boot):
                boot_dir = resolved_boot
        pre_digest = None
        if self.mod_folder:
            try:
                pre_digest = mod_digest(Path(self.mod_folder))
            except Exception:
                pre_digest = None
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        for step in self.bootstrap:
            resolved_step = [self._resolve(item) for item in step]
            popen_cmd, disp = _prepare_spawn_command(resolved_step, boot_dir, mod_folder=self.mod_folder)
            log(f"[{self.id}] preparing mod  ({disp})", "cy")
            try:
                res = subprocess.run(
                    popen_cmd,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    cwd=boot_dir,
                    env=env,
                    timeout=300,
                    creationflags=creationflags,
                )
            except FileNotFoundError as exc:
                self.start_error = (
                    f"mod preparation tool not found ('{resolved_step[0]}'): "
                    f"install it and press Restart MCP"
                )
                log(f"[{self.id}] {self.start_error}", "rd")
                raise RuntimeError(self.start_error) from exc
            except subprocess.TimeoutExpired as exc:
                self.start_error = f"mod preparation timed out after 300s ({disp})"
                log(f"[{self.id}] {self.start_error}", "rd")
                raise RuntimeError(self.start_error) from exc
            if res.returncode != 0:
                combined = "\n".join(
                    ln.strip() for ln in ((res.stderr or "") + "\n" + (res.stdout or "")).splitlines() if ln.strip()
                )
                tail = combined[-320:] if combined else f"exit code {res.returncode}"
                self.start_error = f"mod preparation failed ({disp}): {tail}"
                log(f"[{self.id}] {self.start_error}", "rd")
                raise RuntimeError(self.start_error)
        self._bootstrapped = True
        if self.mod_folder:
            try:
                appr = Path(self.approval_path) if self.approval_path else APPROVAL_FILE
                refresh_mod_approval(
                    self.id,
                    Path(self.mod_folder),
                    approval_path=appr,
                    expected_previous_digest=pre_digest,
                )
            except Exception as exc:
                log(f"[{self.id}] could not refresh post-build approval digest: {exc}", "yl")

    def is_alive(self):
        return self.proc is not None and self.proc.poll() is None

    def restart(self):
        with self.restart_lock:
            log(f"[{self.id}] restarting...", "yl")
            self.stop()
            time.sleep(0.4)
            self.start()

    def stop(self):
        with self.pend_lock:
            for q in self.pending.values():
                try:
                    q.put_nowait(None)
                except Exception:
                    pass
            self.pending.clear()
        proc = self.proc
        self.proc = None
        if proc:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            # proc.terminate() (TerminateProcess on Windows) only kills THIS
            # pid. A configured server command may spawn child processes, so
            # taskkill /T avoids leaving them behind when restarting the server.
            try:
                if sys.platform == "win32":
                    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                        capture_output=True, timeout=8, creationflags=creationflags,
                    )
                else:
                    proc.terminate()
            except Exception:
                pass
            try:
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass
            for stream in (proc.stdout, proc.stderr):
                try:
                    if stream:
                        stream.close()
                except Exception:
                    pass
            reader = self._reader_thread
            if reader is not None and reader.is_alive() and reader is not threading.current_thread():
                reader.join(timeout=1.0)

    # ── io threads ────────────────────────────────────────────────────────
    def _reader(self, proc):
        stream = proc.stdout
        while True:
            try:
                line = stream.readline()
            except Exception:
                break
            if line == "":  # EOF -> process exited
                break
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except Exception:
                continue  # stray non-JSON log on stdout
            mid = msg.get("id")
            if mid is None:
                continue  # server notification, nothing waits on it
            with self.pend_lock:
                q = self.pending.get(mid)
            if q is not None:
                try:
                    q.put_nowait(msg)
                except Exception:
                    pass
        code = proc.poll()
        self.last_exit = code  # kept for the crash-loop banner in server_watch
        log(f"[{self.id}] stdout closed (process ended, exit code {code})", "rd")
        with self.pend_lock:
            for q in self.pending.values():
                try:
                    q.put_nowait(None)
                except Exception:
                    pass

    def _stderr_drain(self, proc):
        # Surface the child's stderr instead of silently discarding it - this
        # is often the ONLY clue why a server died (crash trace, port bind
        # failure, missing dependency, etc).
        try:
            for line in iter(proc.stderr.readline, ""):
                line = line.rstrip()
                if line:
                    # Ring buffer of the last stderr lines: when the server
                    # enters a crash loop, these are printed in the terminal
                    # banner - they are usually the only real explanation
                    # (port already in use, module not found, crash trace).
                    self.stderr_tail.append(line)
                    if len(self.stderr_tail) > 8:
                        self.stderr_tail.pop(0)
                    log(f"[{self.id}] stderr: {line}", "yl", terminal=False)
        except Exception:
            pass

    # ── jsonrpc ───────────────────────────────────────────────────────────
    def _next_id(self):
        with self.write_lock:
            rid = self.req_id
            self.req_id += 1
            return rid

    def _notify(self, method, params=None):
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        with self.write_lock:
            self.proc.stdin.write(json.dumps(payload) + "\n")
            self.proc.stdin.flush()

    def _request(self, method, params, timeout):
        if not self.is_alive():
            raise RuntimeError(f"server '{self.id}' is not running")
        rid = self._next_id()
        q = queue.Queue(maxsize=1)
        with self.pend_lock:
            self.pending[rid] = q
        try:
            payload = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}}
            with self.write_lock:
                self.proc.stdin.write(json.dumps(payload) + "\n")
                self.proc.stdin.flush()
            try:
                return q.get(timeout=timeout)
            except queue.Empty:
                return None
        finally:
            with self.pend_lock:
                self.pending.pop(rid, None)

    # ── high-level ────────────────────────────────────────────────────────
    def is_roblox(self):
        """Recognised by its tools, not by its id in config.json."""
        return any(t.get("name") == ROBLOX_MARKER_TOOL for t in (self.tools_cache or []))

    def refresh_tools(self, timeout=20):
        msg = self._request("tools/list", {}, timeout=timeout)
        if msg and "result" in msg:
            self.tools_cache = msg["result"].get("tools", [])
        return self.tools_cache

    def call_tool(self, name, arguments, timeout):
        """Returns {"text":..., "images":[...]}. Raises on error/timeout.

        Concurrent calls on the same MCPClient share one stdio pipe safely:
        write_lock guards stdin writes and _reader routes replies by JSON-RPC id.
        """
        for attempt in (1, 2):
            if not self.is_alive():
                with self.restart_lock:
                    if not self.is_alive():
                        self.start()
            msg = self._request("tools/call",
                                {"name": name, "arguments": arguments}, timeout)
            if msg is None:
                if not self.is_alive():
                    self.restart()
                    msg = self._request("tools/call",
                                        {"name": name, "arguments": arguments}, timeout)
                if msg is None:
                    raise TimeoutError(
                        f"No response from server '{self.id}' after {timeout}s.")
            if msg.get("error"):
                err = msg["error"]
                err_text = err.get("message", json.dumps(err))
                raise RuntimeError(err_text)
            content = msg.get("result", {}).get("content", [])
            text = "\n".join(it.get("text", "") for it in content if it.get("type") == "text")
            images = [{"data": it["data"], "mimeType": it.get("mimeType", "image/jpeg")}
                      for it in content if it.get("type") == "image" and it.get("data")]
            if not text and not images and content:
                text = json.dumps(content)[:4000]
            # StudioMCP reports tool failures as a normal result with isError;
            # surface them as errors so the AI does not read them as output.
            if msg.get("result", {}).get("isError") and self.is_roblox():
                raise RuntimeError(_LUAU_FRAMES_RE.sub("", text).strip()
                                   or "Roblox Studio reported an error without details")
            return {"text": text, "images": images}


# ══════════════════════════════════════════════════════════════════════════
#  ROBLOX STUDIO (StudioMCP)
#  Every StudioMCP tool except list_roblox_studios requires `studio_id`, and a
#  ###LUA### block has no place to write it, so the bridge fills it in.
#  Do NOT kill StudioMCP.exe processes from here: several MCP clients (desktop
#  apps, this bridge) legitimately run their own proxy at the same time.
# ══════════════════════════════════════════════════════════════════════════
ROBLOX_MARKER_TOOL = "list_roblox_studios"
ROBLOX_NO_STUDIO = ("No Roblox Studio instances are connected. Open a place in Roblox "
                    "Studio and enable the MCP server (Assistant settings).")
ROBLOX_DATAMODEL_DEFAULTS = {
    "execute_luau": "Edit",
    "multi_edit": "Edit",
    "search_game_tree": "Edit",
    "user_keyboard_input": "Client",
    "user_mouse_input": "Client",
}
# Internal stack frames StudioMCP puts in front of the real Luau error.
_LUAU_FRAMES_RE = re.compile(r"^(?:\S*(?:ExecuteLuauTool|CommandExecution):\d+:\s*)+")


def roblox_public_schema(name, schema):
    """Copy of a StudioMCP schema with the auto-filled params marked optional."""
    schema = dict(schema or {})
    props = dict(schema.get("properties") or {})
    auto = set()
    if "studio_id" in props:
        props["studio_id"] = {"type": "string", "description": "auto if one Studio is open"}
        auto.add("studio_id")
    if "datamodel_type" in props and name in ROBLOX_DATAMODEL_DEFAULTS:
        auto.add("datamodel_type")
    schema["properties"] = props
    schema["required"] = [r for r in (schema.get("required") or []) if r not in auto]
    return schema


# ══════════════════════════════════════════════════════════════════════════
#  MANAGER  - aggregates every MCP server, routes by tool name.
# ══════════════════════════════════════════════════════════════════════════
class MCPManager:
    def __init__(self, config_path=CONFIG_PATH, mods_dir=MODS_DIR, mod_approve=ask_mod_approval,
                 approval_path=None, mod_error_notify=show_mod_errors,
                 skills_dir=None, skill_approve=ask_skill_approval,
                 skill_approval_path=None, skill_error_notify=show_skill_errors):
        self.clients = {}          # server_id -> MCPClient
        self.specs = {}            # server_id -> {command, args, env, ...}
        self.config_path = str(config_path)
        self.mods_dir = Path(mods_dir)
        self.approval_path = Path(approval_path) if approval_path else (self.mods_dir / ".approved.json")
        self.mod_approve = mod_approve
        self.mod_error_notify = mod_error_notify
        self.mod_errors = []
        if skills_dir is not None:
            self.skills_dir = Path(skills_dir) if skills_dir else None
        elif self.mods_dir.resolve() == MODS_DIR.resolve():
            self.skills_dir = SKILLS_DIR
        else:
            self.skills_dir = None
        self.skill_approval_path = (
            Path(skill_approval_path)
            if skill_approval_path
            else (self.skills_dir / ".approved.json" if self.skills_dir else None)
        )
        self.skill_approve = skill_approve
        self.skill_error_notify = skill_error_notify
        self.skills = {}
        self.skill_errors = []
        self.agent_clients = {}    # (server_id, agent_key) -> MCPClient dedicado por IA
        self.tab_agents = {}       # (server_id, tab_id) -> (agent_key, effective_agent_name)
        self.roblox_studio = {}    # str(tab_id) -> last studio_id that tab chose
        self.agent_lock = threading.Lock()
        self.index = {}            # advertised_name -> (holder, real_name)
        self.index_lock = threading.Lock()

    def load_config(self):
        self.clients.clear()
        self.specs.clear()
        servers = dict(_read_config(self.config_path).get("mcpServers", {}) or {})
        mods, self.mod_errors = discover_active_mods(
            self.mods_dir,
            approval_path=self.approval_path,
            approve=self.mod_approve,
        )
        for detail in self.mod_errors:
            log(f"[mods] skipped {detail}", "yl")
        if self.mod_error_notify:
            self.mod_error_notify(self.mod_errors)
        if self.skills_dir is not None:
            self.skills, self.skill_errors = discover_active_skills(
                self.skills_dir,
                approval_path=self.skill_approval_path,
                approve=self.skill_approve,
            )
            for detail in self.skill_errors:
                log(f"[skills] skipped {detail}", "yl")
            if self.skill_error_notify:
                self.skill_error_notify(self.skill_errors)
            if self.skills:
                log(f"loaded {len(self.skills)} approved skill(s): {', '.join(self.skills)}", "cy")
        for sid, mod in mods.items():
            if sid in servers:
                log(f"[mods] skipped {sid}: conflicts with config.json server id", "yl")
                continue
            servers[sid] = {
                "command": mod.command,
                "args": mod.args,
                "env": mod.env,
                "cwd": str(mod.cwd or mod.folder),
                "bootstrap": mod.bootstrap,
                "bootstrap_cwd": str(mod.bootstrap_cwd) if mod.bootstrap_cwd else None,
                "mod_folder": str(mod.folder),
                "approval_path": str(self.approval_path),
            }
        for sid, spec in servers.items():
            cmd = spec.get("command")
            args = list(spec.get("args") or [])
            env = dict(spec.get("env") or {})
            cwd = spec.get("cwd")
            bootstrap = tuple(spec.get("bootstrap") or ())
            bootstrap_cwd = spec.get("bootstrap_cwd")
            mod_folder = spec.get("mod_folder")
            appr_path = spec.get("approval_path")
            self.specs[sid] = {
                "command": cmd,
                "args": args,
                "env": env,
                "cwd": cwd,
                "bootstrap": bootstrap,
                "bootstrap_cwd": bootstrap_cwd,
                "mod_folder": mod_folder,
                "approval_path": appr_path,
            }
            self.clients[sid] = MCPClient(
                sid,
                cmd,
                args,
                env,
                cwd=cwd,
                bootstrap=bootstrap,
                bootstrap_cwd=bootstrap_cwd,
                mod_folder=mod_folder,
                approval_path=appr_path,
            )
        log(f"configured {len(self.clients)} MCP server(s): {', '.join(self.clients) or '(none)'}", "cy")

    def start_all(self):
        # Launch every configured server IN PARALLEL. A server may take several
        # seconds to start; it should not hold up the others.
        threads = []
        for sid, client in self.clients.items():
            def _run(sid=sid, client=client):
                try:
                    client.start()
                except Exception as e:
                    log(f"[{sid}] failed to start: {e}  (other servers continue)", "rd")
            t = threading.Thread(target=_run, daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
        self.rebuild_index()

    def rebuild_index(self):
        """Aggregate server tools. Collisions get a 'server/' prefix."""
        with self.index_lock:
            self.index = {}
            for sid, client in self.clients.items():
                for t in (client.tools_cache or []):
                    name = t.get("name")
                    if not name:
                        continue
                    advertised = name if name not in self.index else f"{sid}/{name}"
                    self.index[advertised] = (client, name)

    def list_tools(self, refresh=False):
        if refresh:
            for sid, client in self.clients.items():
                try:
                    if not client.is_alive():
                        client.start()
                    else:
                        client.refresh_tools()
                except Exception as e:
                    log(f"[{sid}] refresh failed: {e}", "yl")
            self.rebuild_index()
        out = []
        for sid, client in self.clients.items():
            for t in (client.tools_cache or []):
                name = t.get("name")
                advertised = name
                with self.index_lock:
                    # find the advertised key that maps to this (client, name)
                    for k, (holder, real) in self.index.items():
                        if holder is client and real == name:
                            advertised = k
                            break
                tt = dict(t)
                if client.is_roblox():
                    tt["inputSchema"] = roblox_public_schema(name, t.get("inputSchema"))
                tt["name"] = advertised
                tt["server"] = sid
                out.append(tt)
        return out

    @staticmethod
    def _clean_agent(raw):
        if not raw:
            return ""
        cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "", str(raw).strip()).strip("._-")
        return cleaned[:32]

    def _uses_pc_agent(self, sid):
        if sid == "pc":
            return True
        spec = self.specs.get(sid) or {}
        cmd = str(spec.get("command") or "").lower()
        args = " ".join(str(a).lower() for a in (spec.get("args") or []))
        return "pc_agent_mcp" in cmd or "pc_agent_mcp" in args

    def _resolve_tab_agent_locked(self, sid, clean_agent, tab_id):
        if tab_id is None:
            return clean_agent
        tkey = (sid, str(tab_id))
        old_Clients_to_stop = []
        existing = self.tab_agents.get(tkey)
        if existing is not None:
            old_key, old_name = existing
            base_low = clean_agent.casefold()
            if old_key == base_low or (
                old_key.startswith(base_low + "-") and old_key[len(base_low) + 1:].isdigit()
            ):
                return old_name
            # La pestaña cambio de modelo/IA en la pagina web -> liberar el anterior
            del self.tab_agents[tkey]
            still_used = any(k == old_key for (s, _t), (k, _n) in self.tab_agents.items() if s == sid)
            if not still_used:
                old_client = self.agent_clients.pop((sid, old_key), None)
                if old_client is not None:
                    old_Clients_to_stop.append(old_client)

        used_keys = {k for (s, _t), (k, _n) in self.tab_agents.items() if s == sid}
        candidate = clean_agent
        n = 2
        while candidate.casefold() in used_keys:
            suffix = f"-{n}"
            candidate = f"{clean_agent[:max(1, 32 - len(suffix))]}{suffix}"
            n += 1
        self.tab_agents[tkey] = (candidate.casefold(), candidate)
        for old_c in old_Clients_to_stop:
            threading.Thread(target=old_c.stop, daemon=True).start()
        return candidate

    def _client_for_agent(self, holder, agent, provider=None, tab_id=None):
        clean_agent = self._clean_agent(agent)
        if not clean_agent or not self._uses_pc_agent(holder.id):
            return holder
        clean_provider = self._clean_agent(provider)
        with self.agent_lock:
            effective_agent = self._resolve_tab_agent_locked(holder.id, clean_agent, tab_id)
            key = (holder.id, effective_agent.casefold())
            existing = self.agent_clients.get(key)
            if existing is not None:
                return existing
            spec = self.specs.get(holder.id)
            if not spec:
                return holder
            env = dict(spec.get("env") or {})
            env["ZS_PC_AGENT_NAME"] = effective_agent
            extra_args = list(spec.get("args") or []) + ["--agent", effective_agent]
            aliases = []
            if clean_provider and clean_provider.casefold() != effective_agent.casefold():
                aliases.append(clean_provider)
            if clean_agent.casefold() != effective_agent.casefold() and clean_agent.casefold() not in [a.casefold() for a in aliases]:
                aliases.append(clean_agent)
            for al in aliases:
                extra_args.extend(["--alias", al])
            if aliases:
                env["ZS_PC_AGENT_ALIASES"] = ",".join(aliases)
            dedicated = MCPClient(
                f"{holder.id}:{effective_agent}",
                spec.get("command"),
                extra_args,
                env,
                cwd=spec.get("cwd"),
                mod_folder=spec.get("mod_folder"),
                approval_path=spec.get("approval_path"),
            )
            self.agent_clients[key] = dedicated
            log(f"[{holder.id}] spawning dedicated MCP worker for AI '{effective_agent}'", "cy")
            return dedicated

    def ensure_agent(self, agent, provider=None, tab_id=None):
        clean_agent = self._clean_agent(agent)
        if not clean_agent:
            return
        for sid, holder in list(self.clients.items()):
            if not self._uses_pc_agent(sid):
                continue
            client = self._client_for_agent(holder, clean_agent, provider=provider, tab_id=tab_id)
            if client is not holder and not client.is_alive():
                try:
                    client.start()
                except Exception as e:
                    log(f"[{client.id}] failed to start dedicated worker: {e}", "yl")

    def release_tab(self, tab_id):
        if tab_id is None:
            return
        self.roblox_studio.pop(str(tab_id), None)
        to_stop = []
        with self.agent_lock:
            tkeys = [tk for tk in self.tab_agents if tk[1] == str(tab_id)]
            for tk in tkeys:
                sid, _ = tk
                old_key, old_name = self.tab_agents.pop(tk)
                still_used = any(k == old_key for (s, _t), (k, _n) in self.tab_agents.items() if s == sid)
                if not still_used:
                    client = self.agent_clients.pop((sid, old_key), None)
                    if client is not None:
                        to_stop.append((old_name, client))
        for old_name, client in to_stop:
            log(f"[{client.id}] stopping dedicated MCP worker for closed tab '{old_name}'", "yl")
            try:
                client.stop()
            except Exception:
                pass

    def _roblox_studios(self, client):
        res = client.call_tool(ROBLOX_MARKER_TOOL, {}, 20)
        try:
            return [s for s in json.loads(res["text"]).get("studios", []) if s.get("id")]
        except (ValueError, AttributeError, TypeError):
            raise RuntimeError(f"unexpected reply from {ROBLOX_MARKER_TOOL}: {res['text'][:200]}")

    def _prepare_roblox_args(self, client, name, arguments, tab_id=None):
        """Fill datamodel_type and studio_id when the AI left them out."""
        tool = next((t for t in (client.tools_cache or []) if t.get("name") == name), None)
        props = ((tool or {}).get("inputSchema") or {}).get("properties") or {}
        args = dict(arguments or {})
        if "datamodel_type" in props and not args.get("datamodel_type") and name in ROBLOX_DATAMODEL_DEFAULTS:
            args["datamodel_type"] = ROBLOX_DATAMODEL_DEFAULTS[name]
        if "studio_id" not in props:
            return args
        key = None if tab_id is None else str(tab_id)
        if args.get("studio_id"):
            self.roblox_studio[key] = args["studio_id"]
            return args
        studios = self._roblox_studios(client)
        ids = [s["id"] for s in studios]
        if not ids:
            raise RuntimeError(ROBLOX_NO_STUDIO)
        if len(ids) == 1:
            args["studio_id"] = ids[0]
        elif self.roblox_studio.get(key) in ids:
            args["studio_id"] = self.roblox_studio[key]
        else:
            listing = "; ".join(f"{s.get('name', '?')} -> {s['id']}" for s in studios)
            raise RuntimeError(
                f"Several Roblox Studio instances are open: {listing}. Ask the user which one, "
                'then run get_studio_state with that "studio_id"; it is remembered for this tab.')
        return args

    def call(self, name, arguments, timeout, agent=None, provider=None, tab_id=None):
        with self.index_lock:
            entry = self.index.get(name)
        if entry is None:
            # Maybe a freshly added tool - rebuild once and retry.
            self.rebuild_index()
            with self.index_lock:
                entry = self.index.get(name)
        if entry is None:
            raise RuntimeError(f"unknown tool '{name}'")
        holder, real_name = entry
        if holder.is_roblox():
            arguments = self._prepare_roblox_args(holder, real_name, arguments, tab_id)
        target = self._client_for_agent(holder, agent, provider=provider, tab_id=tab_id)
        return target.call_tool(real_name, arguments, timeout)

    def restart(self, server_id=None):
        if not server_id:
            # The popup's Restart MCP command is the explicit rescan point for
            # mods/: stop old children first, then validate and load the current
            # manifests. Invalid/unapproved folders produce no client, so the
            # watchdog cannot place them in an endless restart loop.
            self.stop_all_clients()
            self.roblox_studio.clear()
            self.load_config()
            self.start_all()
            return
        targets = [self.clients[server_id]] if server_id and server_id in self.clients else list(self.clients.values())
        for client in targets:
            try:
                client.restart()
            except Exception as e:
                log(f"[{client.id}] restart failed: {e}", "rd")
        with self.agent_lock:
            agent_targets = [
                c for (sid, _ag), c in self.agent_clients.items()
                if not server_id or sid == server_id
            ]
        for client in agent_targets:
            try:
                client.restart()
            except Exception as e:
                log(f"[{client.id}] restart failed: {e}", "rd")
        self.rebuild_index()

    def stop_all_clients(self):
        for c in list(self.clients.values()):
            try:
                c.stop()
            except Exception:
                pass
        with self.agent_lock:
            dedicated = list(self.agent_clients.values())
            self.agent_clients.clear()
            self.tab_agents.clear()
        for c in dedicated:
            try:
                c.stop()
            except Exception:
                pass

    def health(self):
        return [{"id": sid, "alive": c.is_alive(), "tools": len(c.tools_cache)}
                for sid, c in self.clients.items()]

    def any_alive(self):
        return any(c.is_alive() for c in self.clients.values())


# ══════════════════════════════════════════════════════════════════════════
#  WEBSOCKET SERVER
# ══════════════════════════════════════════════════════════════════════════
mgr = MCPManager()
clients = set()
_bg_tasks = set()


def _spawn_task(coro, label="task"):
    """Lanza una tarea asyncio con referencia fuerte y log de errores no capturados."""
    task = asyncio.create_task(coro)
    _bg_tasks.add(task)

    def _done(t):
        _bg_tasks.discard(t)
        if t.cancelled():
            return
        try:
            exc = t.exception()
        except Exception:
            return
        if exc is not None:
            log(f"background {label} error: {exc}", "yl")

    task.add_done_callback(_done)
    return task

def safe_call(name, arguments, timeout, agent=None, provider=None, tab_id=None):
    """Never raises. Always returns a dict the extension can feed back to the AI."""
    try:
        result = mgr.call(name, arguments, timeout, agent=agent, provider=provider, tab_id=tab_id)
        return {"ok": True, "text": result["text"], "images": result["images"]}
    except TimeoutError as e:
        return {"ok": False, "error": str(e), "kind": "timeout"}
    except Exception as e:
        return {"ok": False, "error": str(e), "kind": type(e).__name__}


async def run_tool_task(ws, name, args, timeout, rid, agent=None, provider=None, tab_id=None):
    """Execute one tool off the socket read loop and send its result back.

    Kept as a standalone task (not awaited inline in handler) so a long tool
    never starves the connection's ability to answer app-level pings - see the
    call_tool branch in handler() for the full rationale."""
    t0 = time.monotonic()
    res = await asyncio.to_thread(safe_call, name, args, timeout, agent, provider, tab_id)
    elapsed = time.monotonic() - t0
    tag = "gr" if res.get("ok") else "rd"
    summary = (res.get("text") or res.get("error") or "")[:80].replace("\n", " ")
    slow = "  [SLOW]" if elapsed > 5 else ""
    who = f"[{agent}] " if agent else ""
    log(f"<- {who}{name} ({elapsed:.1f}s){slow}: {summary}", tag, terminal=not res.get("ok") or elapsed > 5)
    try:
        await ws.send(json.dumps({"type": "tool_result", "id": rid, **res}))
    except websockets.ConnectionClosed:
        pass


async def broadcast_status():
    """Push a fresh status snapshot to every currently-connected extension tab.

    Needed because the socket now starts listening (see _boot_and_diagnose in
    main()) before every MCP server has necessarily finished launching in the
    background - an extension that connects in that window gets an early,
    incomplete "connected" snapshot (e.g. an addon server not started yet).
    The extension's own periodic poll only reads a passively cached copy of
    the LAST message it received (background.js never re-probes on its own),
    so without a follow-up push that stale snapshot can persist forever (seen
    live 2026-07-11: Blender not yet alive at connect-time froze the "Start
    agent" button in its fully-disabled, non-degraded state even long
    after Blender was actually up). background.js already handles a second
    "connected" message arriving at any time (updates its cache and re-renders
    the bar), so re-sending this exact shape once startup truly settles is
    enough to self-correct with zero extension-side changes needed.
    """
    if not clients:
        return
    try:
        payload = json.dumps({
            "type": "connected",
            "mcp_alive": mgr.any_alive(),
            "servers": mgr.health(),
            "tools": mgr.list_tools(),
            "port": PORT,
        })
    except Exception:
        return
    for ws in list(clients):
        try:
            await ws.send(payload)
        except Exception:
            pass


# -- [claude 1 / port] 2026-11-14: Origin check for the local WebSocket -------
# Before this, ANY web page open in the browser could connect to
# ws://127.0.0.1:PORT and send call_tool (pc_shell, pc_write...) or add_server.
# A browser always sends the real page Origin in the handshake and a page cannot
# forge it, so the bridge now accepts only:
#   - chrome-extension:// or moz-extension:// origins (the ZeroScript service
#     worker). Pin one extension with ZS_BRIDGE_EXTENSION_ID=<extension id>;
#   - exact origins listed in ZS_BRIDGE_ALLOWED_ORIGINS (comma separated).
#   - Connections without Origin header are rejected (security hardening).
# ZS_BRIDGE_ALLOW_ANY_ORIGIN=1 turns the check off (not recommended).
def _ws_origin(ws):
    """Return (readable, origin). Works with the new and the legacy websockets API."""
    try:
        req = getattr(ws, "request", None)
        headers = getattr(req, "headers", None) if req is not None else None
        if headers is None:
            headers = getattr(ws, "request_headers", None)
        if headers is None:
            return False, None
        return True, headers.get("Origin")
    except Exception:
        return False, None


_AUTO_EXT_ID_CACHE = None


def _derive_extension_id():
    """Derive the Chrome extension ID from zeroscript-extension/manifest.json.

    Uses the static RSA public 'key' in manifest.json when present (same ID on
    every PC and folder), otherwise hashes the absolute path of the extension
    folder (how Chrome assigns IDs to unpacked extensions without 'key').
    """
    global _AUTO_EXT_ID_CACHE
    if _AUTO_EXT_ID_CACHE is not None:
        return _AUTO_EXT_ID_CACHE
    ext_dir = os.path.join(HERE, "zeroscript-extension")
    manifest_path = os.path.join(ext_dir, "manifest.json")
    try:
        import base64
        import hashlib
        raw_bytes = None
        if os.path.isfile(manifest_path):
            with open(manifest_path, "r", encoding="utf-8-sig") as f:
                m = json.load(f)
            key = (m.get("key") or "").strip() if isinstance(m, dict) else ""
            if key:
                raw_bytes = base64.b64decode(key)
        if raw_bytes is None and os.path.isdir(ext_dir):
            raw_bytes = os.path.abspath(ext_dir).encode("utf-16-le")
        if raw_bytes is not None:
            digest = hashlib.sha256(raw_bytes).hexdigest()[:32]
            _AUTO_EXT_ID_CACHE = "".join(chr(ord("a") + int(c, 16)) for c in digest)
            return _AUTO_EXT_ID_CACHE
    except Exception:
        pass
    _AUTO_EXT_ID_CACHE = ""
    return ""


def _origin_allowed(origin):
    if os.environ.get("ZS_BRIDGE_ALLOW_ANY_ORIGIN", "").strip().lower() in ("1", "true", "yes", "on"):
        return True
    # Reject connections without Origin header (security hardening)
    if origin is None:
        return False
    extra = [o.strip() for o in os.environ.get("ZS_BRIDGE_ALLOWED_ORIGINS", "").split(",") if o.strip()]
    if origin in extra:
        return True
    ext_id = os.environ.get("ZS_BRIDGE_EXTENSION_ID", "").strip() or _derive_extension_id()
    if ext_id:
        return origin in (f"chrome-extension://{ext_id}", f"moz-extension://{ext_id}")
    return origin.startswith(("chrome-extension://", "moz-extension://"))


def _check_token(ws) -> bool:
    """Verifica token compartido ZS_BRIDGE_TOKEN.
    Acepta: query param ?token=xxx, header Authorization: Bearer xxx, o header X-ZS-Token: xxx.
    Si ZS_BRIDGE_TOKEN no está configurado, permite la conexión (compatibilidad)."""
    expected = os.environ.get("ZS_BRIDGE_TOKEN", "").strip()
    if not expected:
        return True  # Sin token configurado = compatibilidad hacia atrás
    try:
        req = getattr(ws, "request", None)
        headers = getattr(req, "headers", None) if req is not None else None
        if headers is None:
            headers = getattr(ws, "request_headers", None)
        if headers is None:
            return False
        # 1. Header Authorization: Bearer <token>
        auth = headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip()
            return hmac.compare_digest(token, expected)
        # 2. Header X-ZS-Token
        token = headers.get("X-ZS-Token", "").strip()
        if token:
            return hmac.compare_digest(token, expected)
        # 3. Query parameter ?token=xxx
        # websockets no expone query params directamente; intentamos leer de request.path
        path = getattr(req, "path", "") or getattr(ws, "path", "")
        if "token=" in path:
            import urllib.parse
            parsed = urllib.parse.urlparse(path)
            qs = urllib.parse.parse_qs(parsed.query)
            token = qs.get("token", [""])[0]
            return hmac.compare_digest(token, expected)
    except Exception:
        pass
    return False


async def handler(ws):
    peer = getattr(ws, "remote_address", ("?",))[0]
    _hdr_ok, _origin = _ws_origin(ws)
    if not _hdr_ok or not _origin_allowed(_origin):
        log(f"REJECTED connection from origin {_origin!r} ({peer}): not the ZeroScript "
            f"extension. See ZS_BRIDGE_ALLOWED_ORIGINS / ZS_BRIDGE_EXTENSION_ID.", "rd")
        try:
            await ws.close(1008, "origin not allowed")
        except Exception:
            pass
        return
    if not _check_token(ws):
        log(f"REJECTED connection from {peer} (origin={_origin!r}): invalid or missing token. "
            f"Set ZS_BRIDGE_TOKEN in bridge and extension.", "rd")
        try:
            await ws.close(1008, "invalid token")
        except Exception:
            pass
        return
    clients.add(ws)
    log(f"extension connected  ({peer})  origin={_origin!r}  [{len(clients)} client(s)]", "gr")
    try:
        await ws.send(json.dumps({
            "type": "connected",
            "mcp_alive": mgr.any_alive(),
            "servers": mgr.health(),
            "tools": mgr.list_tools(),
            "port": PORT,
        }))
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except Exception:
                continue
            mtype = msg.get("type")
            rid = msg.get("id")

            if mtype == "ping":
                await ws.send(json.dumps({"type": "pong", "id": rid}))

            elif mtype == "list_tools":
                agent = msg.get("agent") or ""
                provider = msg.get("provider") or ""
                tab_id = msg.get("tab_id")
                if agent:
                    _spawn_task(asyncio.to_thread(mgr.ensure_agent, agent, provider, tab_id), f"ensure_agent:{agent}")
                try:
                    tools = await asyncio.to_thread(mgr.list_tools, True)
                except Exception as e:
                    tools = mgr.list_tools()
                    log(f"list_tools error: {e}", "yl")
                await ws.send(json.dumps({
                    "type": "tools", "id": rid,
                    "tools": tools, "mcp_alive": mgr.any_alive(),
                    "servers": mgr.health(),
                }))

            elif mtype == "tab_closed":
                tab_id = msg.get("tab_id")
                if tab_id is not None:
                    _spawn_task(asyncio.to_thread(mgr.release_tab, tab_id), f"release_tab:{tab_id}")
                if rid is not None:
                    await ws.send(json.dumps({"type": "ack", "id": rid, "ok": True}))

            elif mtype == "call_tool":
                name = msg.get("name", "")
                args = msg.get("arguments") or {}
                agent = msg.get("agent") or ""
                provider = msg.get("provider") or ""
                tab_id = msg.get("tab_id")
                timeout = float(msg.get("timeout", 120000)) / 1000.0
                who = f"[{agent}] " if agent else ""
                log(f"-> tool  {who}{name}({', '.join(args.keys())})", "cy", terminal=False)
                # Run the tool as a BACKGROUND task instead of awaiting it here.
                _spawn_task(run_tool_task(ws, name, args, timeout, rid, agent=agent, provider=provider, tab_id=tab_id), f"tool:{name}")

            elif mtype in ("add_server", "remove_server"):
                # Adding/removing an addon MCP server rewrites config.json, which
                # the bridge only reads at launch - so we ack, then restart the
                # whole process to pick it up cleanly. The primary PC server is
                # protected inside config_add/remove_server.
                if mtype == "add_server":
                    ok, err = await asyncio.to_thread(
                        config_add_server,
                        msg.get("server_id"), msg.get("command"),
                        msg.get("args"), msg.get("env"))
                else:
                    ok, err = await asyncio.to_thread(
                        config_remove_server, msg.get("server_id"))
                await ws.send(json.dumps({
                    "type": "server_changed", "id": rid,
                    "ok": ok, "error": err, "restarting": ok,
                }))
                if ok:
                    # Give the ack a beat to flush over the socket, then restart.
                    async def _do_restart():
                        await asyncio.sleep(0.4)
                        restart_self()
                    _spawn_task(_do_restart(), "restart_self")

            elif mtype == "restart_mcp":
                sid = msg.get("server")
                try:
                    await asyncio.to_thread(mgr.restart, sid)
                    ok, err = True, None
                except Exception as e:
                    ok, err = False, str(e)
                await ws.send(json.dumps({
                    "type": "mcp_status", "id": rid,
                    "alive": mgr.any_alive(), "ok": ok, "error": err,
                    "servers": mgr.health(), "tools": mgr.list_tools(),
                }))
                await broadcast_status()

            else:
                await ws.send(json.dumps({
                    "type": "error", "id": rid,
                    "error": f"unknown message type: {mtype}",
                }))
    except websockets.ConnectionClosed:
        pass
    except Exception as e:
        log(f"handler error: {e}", "rd")
    finally:
        clients.discard(ws)
        log(f"extension disconnected  [{len(clients)} client(s)]", "yl")


async def server_watch():
    """Poll every MCP server and restart any that died unexpectedly."""
    # Crash-LOOP detection thresholds: LOOP_N deaths within LOOP_WINDOW seconds
    # means something is killing (or instantly crashing) the server every time
    # we bring it back - the silent restart cycle the auto-restart otherwise
    # hides completely. We still keep restarting (the cause may be transient,
    # e.g. the user is about to start Blender), but the terminal now NAMES the
    # problem: exit code, the child's last stderr lines, and - for a port-bound
    # server - who is squatting the port. Banner re-prints at most every
    # LOOP_WARN_COOLDOWN so the terminal stays readable.
    LOOP_N = 3
    LOOP_WINDOW = 60
    LOOP_WARN_COOLDOWN = 120
    while True:
        await asyncio.sleep(5)
        for sid, client in list(mgr.clients.items()):
            try:
                if not client.is_alive():
                    now = time.time()
                    # restart_times holds RESTART ATTEMPTS (appended just before
                    # each start below), never per-poll sightings - appending on
                    # every 5s poll would keep the window full forever and the
                    # "slow down" branch would then block restarts permanently.
                    client.restart_times = [t for t in client.restart_times if now - t < LOOP_WINDOW]
                    looping = len(client.restart_times) >= LOOP_N
                    if looping and now - client.loop_warned_at > LOOP_WARN_COOLDOWN:
                        client.loop_warned_at = now
                        log(f"[{sid}] CRASH LOOP: died {len(client.restart_times)} times in the last "
                            f"{LOOP_WINDOW}s (last exit code: {client.last_exit}). Something is killing it "
                            f"or it cannot start.", "rd")
                        if client.start_error:
                            log(f"[{sid}] {client.start_error}", "rd")
                        elif client.stderr_tail:
                            log(f"[{sid}] last error output (usually the real reason):", "rd")
                            for ln in client.stderr_tail:
                                log(f"[{sid}]   {ln}", "yl")
                        else:
                            log(f"[{sid}] the server printed no error output before dying.", "yl")
                        log(f"[{sid}] common causes: its app is not running (e.g. Blender + addon), a port "
                            f"conflict, an antivirus killing it, or a bad command in config.json. "
                            f"Auto-restart continues in the background.", "yl")
                    if looping and client.restart_times and now - client.restart_times[-1] < 15:
                        # Clearly hopeless right now: drop to a ~15s cadence so a
                        # broken command isn't hammer-spawned every 5 seconds,
                        # while still retrying forever (the cause may clear, e.g.
                        # the user finally opens Blender).
                        continue
                    client.restart_times.append(now)
                    log(f"[{sid}] found dead - auto-restarting...", "yl")
                    await asyncio.to_thread(client.start)
                    mgr.rebuild_index()
                    await broadcast_status()  # tell any connected extension right away
            except Exception as e:
                log(f"[{sid}] auto-restart failed: {e}", "rd")


async def _supervised(name, coro_factory):
    """Run a watcher coroutine forever, restarting it if it ever raises.

    Both watchers are designed to never raise. A crash in a watcher must never
    be silent or permanent: log it loudly, wait a beat, start a fresh instance.
    """
    while True:
        try:
            await coro_factory()
            return  # normal completion (doesn't happen today, but respect it)
        except Exception as e:
            log(f"{name} crashed: {type(e).__name__}: {e} - restarting it in 5s "
                f"(please report this).", "rd")
            await asyncio.sleep(5)


async def wake_watch():
    """Mensajero: vigila el buzon compartido y despierta a la IA destinataria.

    El bucle real vive en despertar.watch_loop() dentro de un hilo demonio.
    Se apaga con el bridge: al cancelarse esta corrutina se pone el evento de
    parada, se une el hilo y se terminan los CLI hijos que sigan vivos. No es
    un proceso aparte, asi que cerrar la ventana de start.bat no deja
    watchers huerfanos. Interruptores: ZS_WAKE_WATCH=0 o el archivo wake_off.
    """
    try:
        import despertar
    except Exception as e:
        log(f"mensajero: no se pudo importar despertar.py: {e}", "yl")
        return
    if os.environ.get("ZS_WAKE_WATCH", "").strip().lower() in ("0", "false", "no", "off"):
        log("mensajero: desactivado por ZS_WAKE_WATCH", "dim")
        return
    try:
        config = despertar.load_config(despertar.DEFAULT_CONFIG_FILE)
    except Exception as e:
        log(f"mensajero: despertar_config.json invalido: {e}", "yl")
        return
    watch = config.get("watch") or {}
    if not watch.get("enabled", True) or not config.get("enabled", True):
        log("mensajero: desactivado en despertar_config.json", "dim")
        return

    stop = threading.Event()
    thread = threading.Thread(
        target=despertar.watch_loop,
        kwargs={
            "stop_event": stop,
            "config_path": despertar.DEFAULT_CONFIG_FILE,
            "state_path": despertar.DEFAULT_STATE_FILE,
        },
        name="mensajero",
        daemon=True,
    )
    thread.start()
    targets = despertar.resolve_targets(
        config,
        watch.get("targets") or config.get("default_targets"),
        active_only=True,
    )
    log(f"mensajero: {despertar.DEFAULT_CONFIG_FILE.name} cada "
        f"{watch.get('interval_seconds', 2.5)} s; destinos: "
        f"{', '.join(str(t) for t in targets) or 'ninguno'}", "dim")
    died = False
    try:
        while thread.is_alive():
            await asyncio.sleep(2)
        died = True
    finally:
        stop.set()
        thread.join(5)
        despertar.terminate_active()
    if died:
        raise RuntimeError("mensajero thread stopped unexpectedly")


async def main():
    _safe_print(f"\n{C['cy']}  One Module Script Bridge v{BRIDGE_VERSION}{C['reset']}  {C['dim']}- local PC agent - ws://{HOST}:{PORT}{C['reset']}\n")
    log(f"===== BRIDGE START  v{BRIDGE_VERSION}  pid={os.getpid()}  log={LOG_PATH} =====", "cy")
    mgr.load_config()

    async def _boot_and_diagnose():
        try:
            await asyncio.to_thread(mgr.start_all)
        except Exception as e:
            log(f"server startup error: {e}", "rd")
            log("The bridge will keep running; it retries on the first tool call.", "yl")
        total = len(mgr.list_tools())
        log(f"ready {total} tools available from {len(mgr.clients)} MCP server(s).", "gr")
        await broadcast_status()

    async def _early_status_pushes():
        for interval in (2, 2, 4, 6, 6):
            await asyncio.sleep(interval)
            await broadcast_status()

    if await asyncio.to_thread(_reclaim_bridge_port):
        await asyncio.sleep(0.6)

    try:
        server_ctx = await websockets.serve(
            handler, HOST, PORT, ping_interval=20, ping_timeout=20,
            max_size=16 * 1024 * 1024)
    except OSError as e:
        if getattr(e, "errno", None) in (98, 10048) or "10048" in str(e):
            owner = await asyncio.to_thread(_port_owner, PORT)
            who = f" by '{owner[1]}' (pid {owner[0]})" if owner else ""
            log(f"could not start: port {PORT} is already in use{who}.", "rd")
            log(f"    A previous bridge may still be running, or another app took "
                f"the port. Close it, then relaunch. To find it:", "yl")
            log(f"      netstat -ano | findstr {PORT}", "yl")
            log(f"      taskkill /F /PID <the pid from the last column>", "yl")
            log(f"    Or set a different port before start.bat:  set ZS_BRIDGE_PORT=17614", "yl")
            return
        raise

    async with server_ctx:
        log(f"listening on ws://{HOST}:{PORT}  - load the extension and open a supported AI chat", "cy")
        asyncio.create_task(_supervised("server_watch", server_watch))
        asyncio.create_task(_supervised("wake_watch", wake_watch))
        asyncio.create_task(_boot_and_diagnose())
        asyncio.create_task(_early_status_pushes())
        await asyncio.Future()


_JOB_HANDLE = None
_CTRL_HANDLER_REF = None
_SHUTDOWN_LOCK = threading.Lock()
_SHUTDOWN_DONE = False


def _attach_kill_on_close_job():
    """Asigna bridge.py a un Windows Job Object con KILL_ON_JOB_CLOSE.

    Si la ventana de CMD se cierra o el proceso muere, el kernel de Windows
    termina automaticamente todos los procesos hijos (pc_agent_mcp.py, addons,
    CLIs de despertar) sin dejar procesos huerfanos.
    """
    global _JOB_HANDLE
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class IO_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("ReadOperationCount", ctypes.c_uint64),
                ("WriteOperationCount", ctypes.c_uint64),
                ("OtherOperationCount", ctypes.c_uint64),
                ("ReadTransferCount", ctypes.c_uint64),
                ("WriteTransferCount", ctypes.c_uint64),
                ("OtherTransferCount", ctypes.c_uint64),
            ]

        class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("PerProcessUserTimeLimit", ctypes.c_int64),
                ("PerJobUserTimeLimit", ctypes.c_int64),
                ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t),
                ("MaximumWorkingSetSize", ctypes.c_size_t),
                ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t),
                ("PriorityClass", wintypes.DWORD),
                ("SchedulingClass", wintypes.DWORD),
            ]

        class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
                ("IoInfo", IO_COUNTERS),
                ("ProcessMemoryLimit", ctypes.c_size_t),
                ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t),
                ("PeakJobMemoryUsed", ctypes.c_size_t),
            ]

        kernel32 = ctypes.windll.kernel32
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            return
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
        info.BasicLimitInformation.LimitFlags = 0x2000
        JobObjectExtendedLimitInformation = 9
        ok = kernel32.SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            kernel32.CloseHandle(job)
            return
        if not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
            kernel32.CloseHandle(job)
            return
        _JOB_HANDLE = job
    except Exception:
        pass


def _stop_chat_local():
    """Detiene chat-local\\server.py si start.bat lo arranco para esta sesion."""
    if os.environ.get("ZS_STOP_CHAT_ON_EXIT", "").strip() != "1":
        return
    try:
        chat_port = int(os.environ.get("CHAT_LOCAL_PORT", "8765") or "8765")
    except Exception:
        chat_port = 8765
    pid_path = os.path.join(HERE, "chat-local", f"chat-{chat_port}.pid")
    chat_pid = None
    try:
        if os.path.isfile(pid_path):
            with open(pid_path, "r", encoding="utf-8", errors="ignore") as fh:
                chat_pid = int(fh.read().strip())
    except Exception:
        chat_pid = None

    if chat_pid:
        verified = False
        try:
            import urllib.request
            with urllib.request.urlopen(f"http://127.0.0.1:{chat_port}/api/health", timeout=0.5) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
                verified = isinstance(data, dict) and data.get("app") == "chat-local"
        except Exception:
            verified = False
        if verified:
            try:
                if os.name == "nt":
                    subprocess.run(
                        ["taskkill", "/F", "/T", "/PID", str(chat_pid)],
                        capture_output=True,
                        timeout=3,
                    )
                else:
                    os.kill(chat_pid, 15)
                log(f"chat-local stopped (pid {chat_pid})", "yl")
            except Exception:
                pass
        try:
            if os.path.isfile(pid_path):
                os.remove(pid_path)
        except Exception:
            pass


def _shutdown_all(reason="shutdown", stop_chat=True):
    """Apaga de forma limpia todos los servidores MCP, el mensajero y el chat local."""
    global _SHUTDOWN_DONE
    with _SHUTDOWN_LOCK:
        if _SHUTDOWN_DONE:
            return
        _SHUTDOWN_DONE = True
    log(f"shutting down ({reason})...", "yl")
    try:
        mgr.stop_all_clients()
    except Exception:
        pass
    try:
        import despertar
        despertar.terminate_active()
    except Exception:
        pass
    if stop_chat:
        _stop_chat_local()
    log("===== BRIDGE STOP =====", "cy")
    if _log_file:
        try:
            _log_file.flush()
        except Exception:
            pass


def _install_console_close_handler():
    """Al cerrar la ventana de CMD con la X (CTRL_CLOSE_EVENT), apaga todo el MCP y chat."""
    global _CTRL_HANDLER_REF
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes

        HANDLER_ROUTINE = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
        CTRL_CLOSE_EVENT = 2
        CTRL_LOGOFF_EVENT = 5
        CTRL_SHUTDOWN_EVENT = 6

        def _on_ctrl(ctrl_type):
            if ctrl_type in (CTRL_CLOSE_EVENT, CTRL_LOGOFF_EVENT, CTRL_SHUTDOWN_EVENT):
                _shutdown_all("console closed", stop_chat=True)
                os._exit(0)
            return False

        _CTRL_HANDLER_REF = HANDLER_ROUTINE(_on_ctrl)
        ctypes.windll.kernel32.SetConsoleCtrlHandler(_CTRL_HANDLER_REF, True)
    except Exception:
        pass


if __name__ == "__main__":
    _attach_kill_on_close_job()
    _install_console_close_handler()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        _shutdown_all("Ctrl+C", stop_chat=True)
    except Exception as e:
        log(f"FATAL ERROR: {type(e).__name__}: {e}", "rd")
        import traceback
        log(traceback.format_exc(), "rd")
    finally:
        _shutdown_all("exit", stop_chat=True)
