#!/usr/bin/env python3
"""
setup_local_llm.py - Set up and run a local LLM on Linux or Windows using Ollama.

Steps performed:
  1. Detect OS, RAM, GPU (NVIDIA VRAM) and free disk space.
  2. Install Ollama if it is not already installed.
       Linux  : official script  -> curl -fsSL https://ollama.com/install.sh | sh
                (needs sudo; creates the 'ollama' systemd service)
                or a no-sudo user install into ~/.local (--user-install)
       Windows: winget           -> winget install --id Ollama.Ollama
                fallback         -> irm https://ollama.com/install.ps1 | iex
  3. Make sure the Ollama server is running (http://localhost:11434).
  4. Pick a model that fits your hardware (or use --model) and pull it.
  5. Run a smoke test, then optionally drop into an interactive chat.

Only the Python standard library is used (Python 3.8+).

Usage:
  python setup_local_llm.py                  # full setup, auto-pick model
  python setup_local_llm.py --model qwen3:8b # full setup with a chosen model
  python setup_local_llm.py --list-models    # show the recommended catalog
  python setup_local_llm.py --chat           # skip setup, just chat
  python setup_local_llm.py --yes            # don't ask for confirmation
  python setup_local_llm.py --user-install   # Linux: install without sudo
"""

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_PORT = 11434
DOWNLOAD_BASE = "https://ollama.com/download"
LINUX_INSTALL_CMD = "curl -fsSL https://ollama.com/install.sh | sh"
WINDOWS_WINGET_CMD = [
    "winget", "install", "--id", "Ollama.Ollama", "-e",
    "--accept-source-agreements", "--accept-package-agreements",
]
WINDOWS_PS_CMD = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                  "-Command", "irm https://ollama.com/install.ps1 | iex"]

# Model catalog (tags from https://ollama.com/library, sizes are download sizes, GB).
# min_mem_gb = memory (RAM, or VRAM for GPU) recommended to run it comfortably.
CATALOG = [
    # tag,            size, min_mem_gb, description
    ("qwen3:1.7b",     1.4,  4,  "Tiny, very fast; basic Q&A on low-end machines"),
    ("llama3.2:3b",    2.0,  6,  "Meta Llama 3.2 3B; solid small general assistant"),
    ("qwen3:4b",       2.5,  8,  "Best all-rounder for 8 GB RAM laptops (256K ctx)"),
    ("qwen3:8b",       5.2,  12, "Sweet spot for 16 GB RAM / 8 GB VRAM"),
    ("gemma4:12b",     7.6,  16, "Google Gemma 4 12B; text + image input"),
    ("qwen3:14b",      9.3,  20, "Stronger reasoning; 24 GB RAM or 12 GB VRAM"),
    ("qwen3:30b",      19.0, 32, "MoE 30B; 32+ GB RAM or 24 GB VRAM"),
]
# Auto-pick only walks this ladder (one family keeps behaviour predictable).
AUTO_LADDER = ["qwen3:1.7b", "qwen3:4b", "qwen3:8b", "qwen3:14b", "qwen3:30b"]

IS_WINDOWS = platform.system() == "Windows"
IS_LINUX = platform.system() == "Linux"


def client_url(host):
    """Turn an OLLAMA_HOST value (as accepted by 'ollama serve') into a client base URL.

    Accepts '0.0.0.0', 'host', 'host:port', 'http://host:port', '[::1]:port', ...
    Bind-all addresses are replaced by loopback since we connect as a client.
    """
    host = (host or "").strip() or f"127.0.0.1:{DEFAULT_PORT}"
    if host.count(":") > 1 and "[" not in host and "://" not in host:
        host = f"[{host}]"  # bare IPv6 literal such as '::1'
    if "://" not in host:
        host = "http://" + host
    u = urllib.parse.urlsplit(host)
    hostname = u.hostname or "127.0.0.1"
    if hostname in ("0.0.0.0", "::"):
        hostname = "127.0.0.1"
    try:
        port = u.port
    except ValueError:
        port = None
    if port is None:
        port = 443 if u.scheme == "https" else DEFAULT_PORT
    if ":" in hostname:  # IPv6 literal
        hostname = f"[{hostname}]"
    return f"{u.scheme}://{hostname}:{port}{u.path.rstrip('/')}"


OLLAMA_HOST = client_url(os.environ.get("OLLAMA_HOST"))

# Colours only on a real terminal (Windows 10+ consoles understand ANSI once VT
# processing is switched on, which os.system("") does as a side effect).
USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
if USE_COLOR and IS_WINDOWS:
    os.system("")
DIM, RESET = ("\033[2m", "\033[0m") if USE_COLOR else ("", "")

# Model output can contain characters a legacy Windows console codepage can't encode.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass


# --------------------------------------------------------------------------- #
# Output helpers
# --------------------------------------------------------------------------- #
def info(msg):
    print(f"[*] {msg}")


def ok(msg):
    print(f"[+] {msg}")


def warn(msg):
    print(f"[!] {msg}")


def die(msg, code=1):
    sys.stdout.flush()
    print(f"[x] {msg}", file=sys.stderr)
    sys.exit(code)


def ask(prompt, default=""):
    try:
        return input(prompt).strip() or default
    except EOFError:
        return default


def confirm(question, assume_yes):
    if assume_yes:
        return True
    return ask(f"[?] {question} [Y/n] ", "y").lower() in ("y", "yes")


# --------------------------------------------------------------------------- #
# Hardware detection
# --------------------------------------------------------------------------- #
def total_ram_gb():
    try:
        if IS_LINUX:
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        return int(line.split()[1]) / 1024 / 1024
        elif IS_WINDOWS:
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return stat.ullTotalPhys / 1024 ** 3
    except Exception:
        pass
    return 0.0


def nvidia_vram_gb():
    """Return VRAM (GB) of the largest NVIDIA GPU, or 0 if none detected."""
    if not shutil.which("nvidia-smi"):
        return 0.0
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        ).stdout
        values = []
        for v in out.split():
            try:
                values.append(float(v))
            except ValueError:  # e.g. "[N/A]" on some laptops
                pass
        return max(values) / 1024 if values else 0.0
    except Exception:
        return 0.0


def other_gpus():
    """Best-effort list of GPUs (informational only)."""
    try:
        if IS_LINUX and shutil.which("lspci"):
            out = subprocess.run(["lspci"], capture_output=True, text=True, timeout=10).stdout
            return [l.split(": ", 1)[-1] for l in out.splitlines()
                    if "VGA" in l or "3D controller" in l or "Display controller" in l]
        if IS_WINDOWS:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "(Get-CimInstance Win32_VideoController).Name"],
                capture_output=True, text=True, timeout=20).stdout
            return [l.strip() for l in out.splitlines() if l.strip()]
    except Exception:
        pass
    return []


def models_dir():
    """Where the Ollama server stores models (used for the free-space check)."""
    if os.environ.get("OLLAMA_MODELS"):
        return os.environ["OLLAMA_MODELS"]
    if IS_LINUX:
        # systemd service from install.sh runs as user 'ollama' (home /usr/share/ollama);
        # Arch's pacman package uses /var/lib/ollama.
        for d in ("/usr/share/ollama/.ollama/models", "/var/lib/ollama"):
            if os.path.isdir(d):
                return d
    return os.path.join(os.path.expanduser("~"), ".ollama", "models")


def free_disk_gb(path):
    """Free space on the filesystem holding 'path' (walks up to an existing parent)."""
    path = os.path.abspath(path)
    while not os.path.exists(path):
        parent = os.path.dirname(path)
        if parent == path:
            break
        path = parent
    try:
        return shutil.disk_usage(path).free / 1024 ** 3
    except Exception:
        return 0.0


def detect_hardware(igpu=False):
    hw = {
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "ram_gb": total_ram_gb(),
        "vram_gb": nvidia_vram_gb(),
        "gpus": other_gpus(),
        "models_dir": models_dir(),
    }
    hw["disk_gb"] = free_disk_gb(hw["models_dir"])
    info(f"OS        : {hw['os']}")
    info(f"RAM       : {hw['ram_gb']:.1f} GB" if hw["ram_gb"] else "RAM       : unknown")
    if hw["vram_gb"]:
        info(f"NVIDIA GPU: {hw['vram_gb']:.1f} GB VRAM")
    for g in hw["gpus"]:
        info(f"GPU       : {g}")
    if not hw["vram_gb"] and not hw["gpus"]:
        info("GPU       : none detected (CPU inference will be used)")
    elif not hw["vram_gb"] and not igpu:
        info("Tip       : Ollama ignores integrated GPUs by default. If yours is one, try "
             "--igpu (it was ~35% faster on a Radeon 760M).")
    info(f"Free disk : {hw['disk_gb']:.1f} GB at {hw['models_dir']}")
    return hw


def pick_model(hw):
    """Choose the largest model on the ladder that fits RAM (or NVIDIA VRAM) and disk."""
    budget = max(hw["ram_gb"], hw["vram_gb"] * 1.5)  # VRAM runs models much faster
    by_tag = {m[0]: m for m in CATALOG}
    choice = AUTO_LADDER[0]
    for tag in AUTO_LADDER:
        _, size, min_mem, _ = by_tag[tag]
        # +1 GB slack: "8 GB" machines usually report ~7.6 GB usable
        if min_mem <= budget + 1 and size + 2 <= hw["disk_gb"]:
            choice = tag
    return choice


def print_catalog(recommended=None):
    print(f"\n    {'MODEL':<14} {'DOWNLOAD':>9} {'MEM NEEDED':>11}  DESCRIPTION")
    for i, (tag, size, mem, desc) in enumerate(CATALOG, 1):
        mark = "  <- recommended" if tag == recommended else ""
        print(f"{i:>2}. {tag:<14} {size:>7.1f}GB {mem:>9}GB  {desc}{mark}")
    print("\nAny other tag from https://ollama.com/library also works with --model.\n")


def resolve_choice(text, default):
    """Map user input (blank, catalog number or tag) to a model tag."""
    text = text.strip()
    if not text:
        return default
    if text.isdigit() and 1 <= int(text) <= len(CATALOG):
        return CATALOG[int(text) - 1][0]
    return text


# --------------------------------------------------------------------------- #
# Ollama install
# --------------------------------------------------------------------------- #
def user_prefix():
    return os.path.join(os.path.expanduser("~"), ".local")


def find_ollama():
    exe = shutil.which("ollama")
    if exe:
        return exe
    if IS_WINDOWS:
        # Default per-user install location of OllamaSetup.exe
        candidates = [os.path.join(os.environ.get("LOCALAPPDATA", ""),
                                   "Programs", "Ollama", "ollama.exe")]
    else:
        candidates = ["/usr/local/bin/ollama", "/usr/bin/ollama",
                      os.path.join(user_prefix(), "bin", "ollama")]
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None


def linux_arch():
    machine = platform.machine().lower()
    if machine in ("x86_64", "amd64"):
        return "amd64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    die(f"Unsupported CPU architecture for Ollama: {machine}")


def pkg_hint(pkg):
    for mgr, cmd in (("apt-get", "sudo apt-get install"), ("dnf", "sudo dnf install"),
                     ("pacman", "sudo pacman -S"), ("zypper", "sudo zypper install")):
        if shutil.which(mgr):
            return f"'{cmd} {pkg}'"
    return f"your package manager ({pkg})"


def check_linux_tools():
    missing = [t for t in ("curl", "zstd", "tar") if not shutil.which(t)]
    if missing:
        die("Missing required tools: " + ", ".join(missing) + ". Install with "
            + pkg_hint(" ".join(missing)) + " and rerun.")


def install_linux_system():
    info("Installing Ollama system-wide with the official script (asks for sudo):")
    print(f"      {LINUX_INSTALL_CMD}")
    rc = subprocess.call(["sh", "-c", LINUX_INSTALL_CMD])
    if rc != 0:
        die(f"Install script failed (exit {rc}). Try --user-install (no sudo), "
            "or see https://docs.ollama.com/linux")


def install_linux_user(prefix):
    """Install the official Linux tarball into <prefix>/bin + <prefix>/lib/ollama (no sudo)."""
    url = f"{DOWNLOAD_BASE}/ollama-linux-{linux_arch()}.tar.zst"
    libdir = os.path.join(prefix, "lib", "ollama")
    os.makedirs(os.path.join(prefix, "bin"), exist_ok=True)
    if os.path.isdir(libdir):
        info(f"Removing old libraries in {libdir}")
        shutil.rmtree(libdir)
    with tempfile.TemporaryDirectory() as tmp:
        archive = os.path.join(tmp, "ollama.tar.zst")
        info(f"Downloading {url}")
        if subprocess.call(["curl", "-fL", "--progress-bar", "-o", archive, url]) != 0:
            die("Download failed. Check your internet connection and retry.")
        info(f"Extracting to {prefix}")
        zstd = subprocess.Popen(["zstd", "-dc", archive], stdout=subprocess.PIPE)
        tar_rc = subprocess.call(["tar", "-xf", "-", "-C", prefix], stdin=zstd.stdout)
        zstd.stdout.close()
        if zstd.wait() != 0 or tar_rc != 0:
            die("Extracting the Ollama archive failed.")
    exe = os.path.join(prefix, "bin", "ollama")
    if not os.path.isfile(exe):
        die(f"Extraction finished but {exe} is missing.")
    path_dirs = os.environ.get("PATH", "").split(os.pathsep)
    if os.path.dirname(exe) not in path_dirs:
        warn(f"{os.path.dirname(exe)} is not on your PATH. Add this to ~/.bashrc:")
        print(f'      export PATH="{os.path.dirname(exe)}:$PATH"')
    info("Note: a user install has no background service; this script starts "
         "'ollama serve' when needed (or run it yourself).")


def install_ollama(assume_yes, force_user=False, prefix=None):
    if IS_LINUX:
        check_linux_tools()
        is_root = hasattr(os, "geteuid") and os.geteuid() == 0
        can_sudo = is_root or shutil.which("sudo")
        if force_user:
            mode = "user"
        elif not can_sudo:
            warn("sudo is not available - falling back to a user install in ~/.local.")
            mode = "user"
        elif assume_yes:
            mode = "system"
        else:
            print("    1. System install (official script, needs sudo, runs as a service)")
            print("    2. User install into ~/.local (no sudo, no service)")
            mode = "user" if ask("[?] Choose install type [1/2] (default 1): ", "1") == "2" \
                else "system"
        if not confirm(f"Proceed with the {mode} install of Ollama?", assume_yes):
            die("Installation cancelled.")
        if mode == "system":
            install_linux_system()
        else:
            install_linux_user(prefix or user_prefix())

    elif IS_WINDOWS:
        if not confirm("Install Ollama for Windows now?", assume_yes):
            die("Installation cancelled.")
        rc = 1
        if shutil.which("winget"):
            info("Installing via winget: " + " ".join(WINDOWS_WINGET_CMD))
            rc = subprocess.call(WINDOWS_WINGET_CMD)
        if rc != 0:
            info("Installing via PowerShell script: irm https://ollama.com/install.ps1 | iex")
            rc = subprocess.call(WINDOWS_PS_CMD)
        if rc != 0:
            die("Automatic install failed. Download OllamaSetup.exe from "
                "https://ollama.com/download/windows and run it, then rerun this script.")
    else:
        die("Unsupported OS. This script supports Linux and Windows "
            "(macOS: download from https://ollama.com/download).")

    exe = find_ollama() if not prefix else os.path.join(prefix, "bin", "ollama")
    if not exe or not os.path.isfile(exe):
        die("Ollama installed but not found on PATH. Open a new terminal and rerun.")
    ok(f"Ollama installed: {exe}")
    return exe


# --------------------------------------------------------------------------- #
# REST API
# --------------------------------------------------------------------------- #
class OllamaError(Exception):
    pass


def _http_error(e):
    """Extract Ollama's {"error": "..."} message from an HTTPError."""
    try:
        body = e.read().decode(errors="replace")
        return OllamaError(json.loads(body).get("error", body))
    except Exception:
        return OllamaError(str(e))


def api(path, payload=None, timeout=10):
    """Call the Ollama REST API and return decoded JSON."""
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(OLLAMA_HOST + path, data=data,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        raise _http_error(e)


def api_stream(path, payload, timeout=600):
    """POST to a streaming endpoint and yield each NDJSON object.

    'timeout' applies per read, so it only fires if the server goes silent.
    """
    req = urllib.request.Request(OLLAMA_HOST + path, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    try:
        resp = urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise _http_error(e)
    with resp:
        for line in resp:
            line = line.strip()
            if line:
                obj = json.loads(line.decode())
                if "error" in obj:
                    raise OllamaError(obj["error"])
                yield obj


def server_up():
    try:
        return api("/api/version", timeout=3).get("version")
    except Exception:
        return None


def serve_log_path():
    d = os.path.join(os.path.expanduser("~"), ".ollama")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        d = tempfile.gettempdir()
    return os.path.join(d, "serve.log")


def systemd_unit_exists():
    if not (IS_LINUX and shutil.which("systemctl")):
        return False
    try:
        out = subprocess.run(["systemctl", "list-unit-files", "ollama.service"],
                             capture_output=True, text=True, timeout=10).stdout
        return "ollama.service" in out
    except Exception:
        return False


def wait_for_server(seconds, proc=None):
    for _ in range(seconds * 2):
        if server_up():
            return True
        if proc is not None and proc.poll() is not None:
            return False  # 'ollama serve' exited early
        time.sleep(0.5)
    return bool(server_up())


def ensure_server(exe):
    version = server_up()
    if version:
        ok(f"Ollama server running (v{version}) at {OLLAMA_HOST}")
        return

    if systemd_unit_exists():
        info("Starting systemd service 'ollama' (may ask for your sudo password)...")
        subprocess.call(["sudo", "systemctl", "start", "ollama"])
        wait_for_server(15)

    if not server_up():
        if not exe:
            die("Ollama server is not running and the 'ollama' program was not found.")
        log_path = serve_log_path()
        info(f"Starting 'ollama serve' in the background (log: {log_path})...")
        env = dict(os.environ)
        env.setdefault("OLLAMA_HOST", OLLAMA_HOST)
        kwargs = {"stdin": subprocess.DEVNULL, "env": env}
        if IS_WINDOWS:
            kwargs["creationflags"] = (getattr(subprocess, "DETACHED_PROCESS", 0x8)
                                       | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200))
        else:
            kwargs["start_new_session"] = True
        with open(log_path, "ab") as log:
            start = log.tell()
            proc = subprocess.Popen([exe, "serve"], stdout=log, stderr=log, **kwargs)
        if not wait_for_server(30, proc):
            tail = ""
            try:
                with open(log_path, "rb") as f:
                    f.seek(start)
                    tail = "".join(f.read().decode(errors="replace").splitlines(True)[-10:])
            except OSError:
                pass
            hint = ""
            if "address already in use" in tail or "Only one usage" in tail:
                hint = ("\nAnother program is using that port. Stop it, or pick another "
                        "port with e.g. OLLAMA_HOST=127.0.0.1:11435")
            die(f"Could not start the Ollama server at {OLLAMA_HOST}.\n"
                f"--- output of 'ollama serve' ({log_path}) ---\n{tail.rstrip()}{hint}")

    ok(f"Ollama server running (v{server_up()}) at {OLLAMA_HOST}")


IGPU_DROPIN = "/etc/systemd/system/ollama.service.d/igpu.conf"


def enable_igpu():
    """Let Ollama use an integrated GPU (it ignores them unless OLLAMA_IGPU_ENABLE=1).

    Returns True if an already-running server must be restarted by the user.
    """
    os.environ["OLLAMA_IGPU_ENABLE"] = "1"  # inherited by an 'ollama serve' we start
    if systemd_unit_exists():
        info(f"Enabling integrated GPU for the systemd service ({IGPU_DROPIN}, needs sudo)...")
        script = (f"mkdir -p {os.path.dirname(IGPU_DROPIN)} && "
                  f"printf '[Service]\\nEnvironment=OLLAMA_IGPU_ENABLE=1\\n' > {IGPU_DROPIN} && "
                  "systemctl daemon-reload && systemctl restart ollama")
        if subprocess.call(["sudo", "sh", "-c", script]) != 0:
            warn("Could not update the service; integrated GPU stays disabled.")
        wait_for_server(15)
        return False
    if IS_WINDOWS:
        subprocess.call(["setx", "OLLAMA_IGPU_ENABLE", "1"], stdout=subprocess.DEVNULL)
        if server_up():
            warn("Set OLLAMA_IGPU_ENABLE=1. Quit Ollama from the system tray and start it "
                 "again for this to take effect.")
            return True
        return False
    if server_up():
        warn("An Ollama server is already running without OLLAMA_IGPU_ENABLE=1. Stop it and "
             "rerun this script (or restart it with: OLLAMA_IGPU_ENABLE=1 ollama serve).")
        return True
    return False


# --------------------------------------------------------------------------- #
# Models
# --------------------------------------------------------------------------- #
def installed_models():
    try:
        return [m["name"] for m in api("/api/tags").get("models", [])]
    except Exception:
        return []


def is_installed(tag, installed=None):
    installed = installed_models() if installed is None else installed
    return tag in installed or (":" not in tag and f"{tag}:latest" in installed)


def model_capabilities(tag):
    try:
        return api("/api/show", {"model": tag}).get("capabilities", [])
    except Exception:
        return []


def check_disk_for(tag, hw):
    size = {m[0]: m[1] for m in CATALOG}.get(tag)
    if size and hw and hw["disk_gb"] and size + 1 > hw["disk_gb"]:
        warn(f"'{tag}' needs ~{size:.1f} GB but only {hw['disk_gb']:.1f} GB is free "
             f"at {hw['models_dir']}.")


def pull_model(tag):
    if is_installed(tag):
        ok(f"Model '{tag}' already downloaded")
        return
    info(f"Downloading model '{tag}' (this can take a while)...")
    last_status = None
    width = 0
    try:
        for ev in api_stream("/api/pull", {"model": tag, "stream": True}):
            status = ev.get("status", "")
            total, done = ev.get("total"), ev.get("completed")
            if total and done is not None:
                pct = done * 100 / total
                bar = "#" * int(pct // 4)
                line = (f"\r    {status[:28]:<28} [{bar:<25}] {pct:5.1f}% "
                        f"{done / 1e9:.2f}/{total / 1e9:.2f} GB")
                width = max(width, len(line))
                sys.stdout.write(line.ljust(width))
                sys.stdout.flush()
            elif status != last_status:
                sys.stdout.write(f"\n    {status}")
                sys.stdout.flush()
                width = 0
            last_status = status
    except (OllamaError, urllib.error.URLError, OSError) as e:
        print()
        hint = ""
        if "not exist" in str(e) or "not found" in str(e):
            hint = " Check the name at https://ollama.com/library"
        die(f"Failed to pull '{tag}': {e}.{hint}")
    print()
    ok(f"Model '{tag}' ready")


def smoke_test(tag):
    info("Loading the model and running a test prompt (first load can take a minute)...")
    payload = {
        "model": tag,
        "messages": [{"role": "user", "content": "Reply with exactly: Local LLM is working."}],
        "stream": True,
    }
    if "thinking" in model_capabilities(tag):
        payload["think"] = False  # keep the test quick on reasoning models
    t0 = time.time()
    answer, final = [], {}
    try:
        for ev in api_stream("/api/chat", payload):
            answer.append(ev.get("message", {}).get("content", ""))
            if ev.get("done"):
                final = ev
    except (OllamaError, urllib.error.URLError, OSError) as e:
        die(f"Test prompt failed: {e}")
    text = "".join(answer).strip()
    ok(f"Model replied in {time.time() - t0:.1f}s: {text!r}")
    if final.get("eval_count") and final.get("eval_duration"):
        info(f"Speed     : {final['eval_count'] / (final['eval_duration'] / 1e9):.1f} tokens/s")
    report_processor(tag)


def report_processor(tag):
    """Show whether the loaded model runs on GPU, CPU or both (from /api/ps)."""
    try:
        for m in api("/api/ps").get("models", []):
            if m.get("name") == tag or m.get("model") == tag:
                size, vram = m.get("size") or 0, m.get("size_vram") or 0
                if not size:
                    return
                gpu_pct = round(vram * 100 / size)
                where = ("100% GPU" if gpu_pct >= 100 else "100% CPU" if gpu_pct <= 0
                         else f"{100 - gpu_pct}% CPU / {gpu_pct}% GPU")
                info(f"Processor : {where} ({size / 1e9:.1f} GB in memory)")
    except Exception:
        pass


CHAT_HELP = """Commands:
  /bye          quit                 /clear        forget the conversation
  /think on|off toggle reasoning (thinking models only)
  /help         show this help"""


def chat(tag):
    thinking_model = "thinking" in model_capabilities(tag)
    think = None  # None = model default
    print(f"\nChatting with {tag}. Type /help for commands, /bye to quit.")
    if thinking_model:
        print(f"{DIM}(this model can reason before answering; its thoughts are shown dimmed){RESET}")
    print()
    history = []
    while True:
        try:
            user = input(">>> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not user:
            continue
        cmd = user.lower().split()
        if cmd[0] in ("/bye", "/exit", "/quit"):
            break
        if cmd[0] == "/help":
            print(CHAT_HELP)
            continue
        if cmd[0] == "/clear":
            history.clear()
            print("(conversation cleared)")
            continue
        if cmd[0] == "/think":
            if not thinking_model:
                print("(this model does not support thinking)")
            elif len(cmd) > 1 and cmd[1] in ("on", "off"):
                think = cmd[1] == "on"
                print(f"(thinking {cmd[1]})")
            else:
                print("usage: /think on|off")
            continue

        history.append({"role": "user", "content": user})
        payload = {"model": tag, "messages": history, "stream": True}
        if think is not None:
            payload["think"] = think
        reply, in_thought = [], False
        try:
            for ev in api_stream("/api/chat", payload):
                msg = ev.get("message", {})
                thought, piece = msg.get("thinking", ""), msg.get("content", "")
                if thought:
                    if not in_thought:
                        sys.stdout.write(DIM + "Thinking: ")
                        in_thought = True
                    sys.stdout.write(thought)
                if piece:
                    if in_thought:
                        sys.stdout.write(RESET + "\n\n")
                        in_thought = False
                    reply.append(piece)
                    sys.stdout.write(piece)
                sys.stdout.flush()
        except KeyboardInterrupt:
            sys.stdout.write(RESET)
            print("\n(interrupted)")
        except (OllamaError, urllib.error.URLError, OSError) as e:
            sys.stdout.write(RESET)
            print(f"\n[x] {e}")
            history.pop()
            continue
        if in_thought:
            sys.stdout.write(RESET)
        print("\n")
        history.append({"role": "assistant", "content": "".join(reply)})


# --------------------------------------------------------------------------- #
# Main
# --------------------------------------------------------------------------- #
def main(argv=None):
    p = argparse.ArgumentParser(description="Set up a local LLM (Ollama) on Linux or Windows.")
    p.add_argument("--model", "-m", help="Ollama model tag to use (default: auto-pick)")
    p.add_argument("--yes", "-y", action="store_true", help="Answer yes to all prompts")
    p.add_argument("--list-models", action="store_true", help="Show recommended models and exit")
    p.add_argument("--chat", action="store_true", help="Skip setup and start chatting")
    p.add_argument("--no-chat", action="store_true", help="Don't offer a chat after setup")
    p.add_argument("--user-install", action="store_true",
                   help="Linux: install Ollama into ~/.local without sudo")
    p.add_argument("--igpu", action="store_true",
                   help="Let Ollama use an integrated GPU (sets OLLAMA_IGPU_ENABLE=1)")
    p.add_argument("--prefix", help=argparse.SUPPRESS)  # user-install location (testing)
    args = p.parse_args(argv)

    if args.list_models:
        print_catalog()
        return

    print("=" * 60)
    print(" Local LLM setup (Ollama)")
    print("=" * 60)

    exe = find_ollama()
    if args.chat:
        if not exe and not server_up():
            die("Ollama is not installed. Run this script without --chat first.")
        ensure_server(exe)
        models = installed_models()
        tag = args.model or (models[0] if models else None)
        if not tag:
            die("No models installed. Run without --chat first.")
        if not is_installed(tag, models):
            die(f"Model '{tag}' is not downloaded. Installed: {', '.join(models) or 'none'}")
        chat(tag)
        return

    hw = detect_hardware(args.igpu)
    if hw["ram_gb"] and hw["ram_gb"] < 4:
        warn("Less than 4 GB RAM detected - only the tiniest models will run.")

    if exe and not args.prefix:
        ok(f"Ollama already installed: {exe}")
    else:
        if not exe:
            warn("Ollama not found.")
        exe = install_ollama(args.yes, args.user_install, args.prefix)

    if args.igpu:
        enable_igpu()
    ensure_server(exe)
    # The server decides where models live; re-check now that it is running.
    hw["models_dir"] = models_dir()
    hw["disk_gb"] = free_disk_gb(hw["models_dir"])

    tag = args.model or pick_model(hw)
    if not args.model:
        info(f"Recommended model for your hardware: {tag}")
        print_catalog(recommended=tag)
        if not args.yes:
            tag = resolve_choice(ask(f"[?] Press Enter for '{tag}', or type a number/tag: "), tag)
    check_disk_for(tag, hw)

    pull_model(tag)
    smoke_test(tag)

    print("\n" + "=" * 60)
    ok("Setup complete!")
    script = os.path.basename(__file__)
    print(f"""
  Chat in terminal : ollama run {tag}
  Chat via script  : python {script} --chat -m {tag}
  REST API         : {OLLAMA_HOST}/api/chat
  OpenAI-compatible: {OLLAMA_HOST}/v1  (api_key can be any string)
  List models      : ollama list
  Remove a model   : ollama rm {tag}
""")
    if not (args.no_chat or args.yes) and confirm("Start a chat now?", False):
        chat(tag)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(f"{RESET}\nAborted.")
        sys.exit(130)
