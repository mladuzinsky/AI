#!/usr/bin/env python3
"""
install_grok.py - Install xAI's Grok Build CLI (`grok`) on macOS, Windows or any Linux.

What it does:
  1. Detects the OS and CPU: macOS (including Rosetta), Linux (distro, glibc or musl,
     WSL), Windows (native, or Git Bash / MSYS2 / Cygwin).
  2. Checks what the official installer needs:
       macOS / Linux / Git Bash : bash, curl or wget, gzip or zstd
       Windows                  : PowerShell (5.1 or 7+)
     If something is missing, it prints the install command for your package manager.
  3. Downloads xAI's official installer and runs it:
       macOS / Linux : https://x.ai/cli/install.sh
       Windows       : https://x.ai/cli/install.ps1
     The installer puts `grok` in ~/.grok/bin (%USERPROFILE%\\.grok\\bin) and adds it
     to PATH. It needs no admin or sudo.
  4. Checks that `grok --version` runs, then offers to run `grok login`
     (device-code sign-in over SSH or without a display).

Only the Python standard library is used (Python 3.8+).

Usage:
  python install_grok.py                 # install, or update if already installed
  python install_grok.py --check         # only detect the OS and report; change nothing
  python install_grok.py --dry-run       # show what would run; change nothing
  python install_grok.py --version 0.1.42
  python install_grok.py --channel alpha
  python install_grok.py --reinstall     # run the installer even if grok is present
  python install_grok.py --yes           # don't ask for confirmation
  python install_grok.py --login         # sign in right after installing
"""

import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request

INSTALL_SH_URL = "https://x.ai/cli/install.sh"
INSTALL_PS1_URL = "https://x.ai/cli/install.ps1"
CHANNELS = ("stable", "alpha", "enterprise")

USE_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
if USE_COLOR and os.name == "nt":
    os.system("")  # switches on ANSI escape handling in Windows 10+ consoles
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="replace", line_buffering=True)
    except (AttributeError, ValueError):
        pass


def _c(code, msg):
    return f"\033[{code}m{msg}\033[0m" if USE_COLOR else msg


def info(msg):
    print(f"[*] {msg}")


def ok(msg):
    print(_c("32", f"[+] {msg}"))


def warn(msg):
    print(_c("33", f"[!] {msg}"), file=sys.stderr)


def fail(msg, code=1):
    print(_c("31", f"[x] {msg}"), file=sys.stderr)
    sys.exit(code)


# --------------------------------------------------------------------------- #
# OS detection
# --------------------------------------------------------------------------- #
class SystemInfo:
    """What the installer needs to know about this machine."""

    def __init__(self):
        self.kind = ""        # "windows", "macos", "linux", "posix-on-windows"
        self.arch = ""        # "x64", "arm64" or the raw machine name if unsupported
        self.pretty = ""      # human-readable description
        self.distro_id = ""   # Linux: ID from /etc/os-release
        self.distro_like = ""  # Linux: ID_LIKE
        self.libc = ""        # Linux: "glibc", "musl" or ""
        self.wsl = False
        self.rosetta = False

    @property
    def uses_powershell(self):
        return self.kind == "windows"

    def __str__(self):
        bits = [self.pretty, self.arch]
        if self.libc:
            bits.append(self.libc)
        if self.wsl:
            bits.append("WSL")
        if self.rosetta:
            bits.append("Rosetta: the native arm64 build will be installed")
        return ", ".join(b for b in bits if b)


def normalize_arch(machine):
    m = (machine or "").lower()
    if m in ("x86_64", "amd64", "x64"):
        return "x64"
    if m in ("arm64", "aarch64", "armv8", "armv8l"):
        return "arm64"
    return m or "unknown"


def read_os_release(path="/etc/os-release"):
    data = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    data[k] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return data


def detect_libc():
    """Return "musl", "glibc" or "" on Linux."""
    libc, _ = platform.libc_ver()
    if libc == "glibc":
        return "glibc"
    if os.path.isdir("/lib") and any(n.startswith("ld-musl") for n in os.listdir("/lib")):
        return "musl"
    try:
        out = subprocess.run(["ldd", "--version"], capture_output=True, text=True, timeout=5)
        text = (out.stdout + out.stderr).lower()
        if "musl" in text:
            return "musl"
        if "glibc" in text or "gnu libc" in text:
            return "glibc"
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def is_wsl():
    if os.environ.get("WSL_DISTRO_NAME") or os.environ.get("WSL_INTEROP"):
        return True
    try:
        with open("/proc/version", encoding="utf-8", errors="replace") as fh:
            return "microsoft" in fh.read().lower()
    except OSError:
        return False


def macos_under_rosetta():
    try:
        out = subprocess.run(["sysctl", "-in", "sysctl.proc_translated"],
                             capture_output=True, text=True, timeout=5)
        return out.stdout.strip() == "1"
    except (OSError, subprocess.SubprocessError):
        return False


def detect_system():
    s = SystemInfo()
    system = platform.system()
    s.arch = normalize_arch(platform.machine())

    if system == "Windows":
        s.kind = "windows"
        # A 32-bit Python on 64-bit Windows reports x86; ask Windows instead.
        native = os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE")
        if native:
            s.arch = normalize_arch(native)
        s.pretty = f"Windows {platform.release()} (build {platform.version()})"
    elif system == "Darwin":
        s.kind = "macos"
        s.pretty = f"macOS {platform.mac_ver()[0] or platform.release()}"
        s.rosetta = macos_under_rosetta()
        if s.rosetta:
            s.arch = "arm64"
    elif system == "Linux":
        s.kind = "linux"
        rel = read_os_release()
        s.distro_id = rel.get("ID", "").lower()
        s.distro_like = rel.get("ID_LIKE", "").lower()
        s.pretty = rel.get("PRETTY_NAME") or f"Linux {platform.release()}"
        s.libc = detect_libc()
        s.wsl = is_wsl()
    elif system.startswith(("CYGWIN", "MSYS", "MINGW")) or sys.platform in ("cygwin", "msys"):
        s.kind = "posix-on-windows"
        s.pretty = f"{system} on Windows"
    else:
        s.kind = system.lower() or "unknown"
        s.pretty = system or "unknown OS"
    return s


# --------------------------------------------------------------------------- #
# Prerequisites
# --------------------------------------------------------------------------- #
# Linux package-manager hints: (command that must exist, install-command template).
PKG_MANAGERS = [
    ("apt-get", "sudo apt-get install -y {pkgs}"),
    ("dnf", "sudo dnf install -y {pkgs}"),
    ("yum", "sudo yum install -y {pkgs}"),
    ("pacman", "sudo pacman -S --needed {pkgs}"),
    ("zypper", "sudo zypper install -y {pkgs}"),
    ("apk", "sudo apk add {pkgs}"),
    ("xbps-install", "sudo xbps-install -y {pkgs}"),
    ("emerge", "sudo emerge {pkgs}"),
    ("nix-env", "nix-env -iA {pkgs}"),
    ("brew", "brew install {pkgs}"),
]


def install_hint(pkgs):
    for tool, template in PKG_MANAGERS:
        if shutil.which(tool):
            names = " ".join(f"nixpkgs.{p}" for p in pkgs) if tool == "nix-env" else " ".join(pkgs)
            return template.format(pkgs=names)
    return "install " + ", ".join(pkgs) + " with your package manager"


def find_powershell():
    for exe in ("pwsh", "powershell"):
        path = shutil.which(exe)
        if path:
            return path
    root = os.environ.get("SystemRoot", r"C:\Windows")
    legacy = os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return legacy if os.path.exists(legacy) else None


def missing_prereqs(sysinfo):
    """Return the list of missing package names (empty when ready)."""
    if sysinfo.uses_powershell:
        return [] if find_powershell() else ["PowerShell"]
    missing = []
    if not shutil.which("bash"):
        missing.append("bash")
    if not (shutil.which("curl") or shutil.which("wget")):
        missing.append("curl")
    if not (shutil.which("gzip") or shutil.which("zstd")):
        missing.append("gzip")
    return missing


def check_supported(sysinfo):
    """Fail with a helpful message on platforms the official installer rejects."""
    if sysinfo.kind not in ("windows", "macos", "linux", "posix-on-windows"):
        fail(f"{sysinfo.pretty} is not supported. Grok Build runs on macOS, Linux and Windows.")
    if sysinfo.kind == "windows":
        if sysinfo.arch not in ("x64", "arm64"):
            fail(f"Unsupported Windows CPU '{sysinfo.arch}'. Grok Build needs 64-bit Windows.")
        return
    if sysinfo.arch not in ("x64", "arm64"):
        fail(f"Unsupported CPU '{sysinfo.arch}'. Grok Build has builds for x86_64 and arm64 only.")
    if sysinfo.libc == "musl":
        warn("This Linux uses musl libc (e.g. Alpine). xAI's Linux build may need glibc; "
             "if `grok` won't start, install gcompat (`sudo apk add gcompat`) or use a "
             "glibc distro or container.")


# --------------------------------------------------------------------------- #
# Existing install
# --------------------------------------------------------------------------- #
def grok_home_bin():
    return os.path.join(os.path.expanduser("~"), ".grok", "bin")


def find_grok():
    """Path of an installed grok binary, or None."""
    name = "grok.exe" if os.name == "nt" else "grok"
    candidate = os.path.join(os.environ.get("GROK_BIN_DIR") or grok_home_bin(), name)
    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
        return candidate
    return shutil.which("grok")


def grok_version(path):
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr).strip() else "unknown"


# --------------------------------------------------------------------------- #
# Install
# --------------------------------------------------------------------------- #
def download_installer(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": "install-grok/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = resp.read()
    except urllib.error.URLError as exc:
        fail(f"Could not download {url}: {exc}. Check your internet connection or proxy "
             f"(HTTPS_PROXY).")
    text = data.decode("utf-8", errors="replace")
    # A captive portal or proxy can return an HTML page with status 200.
    if "Grok CLI installer" not in text[:2000] or text.lstrip().startswith("<"):
        fail(f"{url} did not return the Grok installer script. A proxy or captive portal "
             f"may be blocking it.")
    # PowerShell 5.1 reads a BOM-less file as the ANSI codepage; write UTF-8 with BOM.
    encoding = "utf-8-sig" if dest.endswith(".ps1") else "utf-8"
    with open(dest, "w", encoding=encoding, newline="\n") as fh:
        fh.write(text)
    return dest


def build_command(sysinfo, script_path, version):
    if sysinfo.uses_powershell:
        cmd = [find_powershell() or "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
               "-File", script_path]
        if version:
            cmd += ["-Version", version]
        return cmd
    cmd = [shutil.which("bash") or "bash", script_path]
    if version:
        cmd.append(version)
    return cmd


def build_env(channel):
    env = dict(os.environ)
    if channel:
        env["GROK_CHANNEL"] = channel
    return env


def confirm(question, assume_yes):
    if assume_yes or not sys.stdin.isatty():
        return True
    try:
        answer = input(f"{question} [Y/n] ").strip().lower()
    except EOFError:
        return True
    return answer in ("", "y", "yes")


def print_next_steps(sysinfo, grok_path):
    bin_dir = os.path.dirname(grok_path) if grok_path else grok_home_bin()
    on_path = shutil.which("grok") is not None
    print()
    ok("Grok Build is installed.")
    print("Next steps:")
    if not on_path:
        if sysinfo.uses_powershell:
            print("  1. Open a new terminal (PATH was updated for new windows),")
            print(f"     or run now: \"{os.path.join(bin_dir, 'grok.exe')}\"")
        else:
            print("  1. Open a new terminal, or run:")
            print(f"       export PATH=\"{bin_dir}:$PATH\"")
    else:
        print("  1. `grok` is already on your PATH.")
    print("  2. Sign in: `grok login`  (on SSH or a machine with no browser:")
    print("     `grok login --device-auth`). Needs a SuperGrok or X Premium+ plan.")
    print("  3. Run `grok` in a project folder. `grok update` updates it,")
    print("     `grok doctor` checks your terminal, `grok --help` lists commands.")
    if sysinfo.wsl:
        print("  Note: this installed the Linux build inside WSL. For native Windows,")
        print("        run install.bat from Windows as well.")


def headless(sysinfo):
    """True when a browser login can't open a window here (SSH, no display)."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return True
    if sysinfo.kind == "linux" and not sysinfo.wsl:
        return not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return False


def login_command(sysinfo, grok_path):
    cmd = [grok_path, "login"]
    if headless(sysinfo):
        cmd.append("--device-auth")
    return cmd


def maybe_login(sysinfo, grok_path, args):
    if args.no_login or not sys.stdin.isatty() or (args.yes and not args.login):
        return
    if not (args.login or confirm("Sign in to Grok now?", False)):
        return
    cmd = login_command(sysinfo, grok_path)
    info("Running: grok " + " ".join(cmd[1:]))
    rc = subprocess.call(cmd)
    if rc != 0:
        warn(f"Sign-in did not finish (exit code {rc}). Run `{' '.join(['grok'] + cmd[2:])}` later.")


def run(args):
    sysinfo = detect_system()
    info(f"Detected: {sysinfo}")
    check_supported(sysinfo)

    missing = missing_prereqs(sysinfo)
    if missing:
        if sysinfo.uses_powershell:
            fail("PowerShell was not found. Install it with:  winget install Microsoft.PowerShell")
        if sysinfo.kind == "macos" and not shutil.which("brew"):
            hint = "xcode-select --install   (or install Homebrew, then: brew install " + " ".join(missing) + ")"
        else:
            hint = install_hint(missing)
        fail(f"Missing: {', '.join(missing)}. Install with:\n    {hint}\nThen run this again.")
    ok("Prerequisites found.")

    existing = find_grok()
    if existing:
        ver = grok_version(existing)
        info(f"grok is already installed: {existing} ({ver or 'version unknown, may be broken'})")

    url = INSTALL_PS1_URL if sysinfo.uses_powershell else INSTALL_SH_URL
    if args.check:
        info(f"Would install with: {url}")
        return 0

    # Already installed and working: use its own updater unless told otherwise.
    if existing and grok_version(existing) and not (args.reinstall or args.version or args.channel):
        cmd = [existing, "update"]
        if args.dry_run:
            info("Would run: " + " ".join(cmd))
            return 0
        if not confirm("Update grok to the latest version?", args.yes):
            info("Nothing changed.")
            return 0
        info("Running: grok update")
        rc = subprocess.call(cmd)
        if rc != 0:
            warn(f"`grok update` exited with code {rc}. Rerun with --reinstall to run the installer again.")
            return rc
        ok(f"Up to date: {grok_version(existing) or 'unknown version'}")
        return 0

    with tempfile.TemporaryDirectory(prefix="install-grok-") as tmp:
        script = os.path.join(tmp, "install.ps1" if sysinfo.uses_powershell else "install.sh")
        cmd = build_command(sysinfo, script, args.version)
        env = build_env(args.channel)
        what = f"Grok Build ({args.channel or 'stable'}{', ' + args.version if args.version else ''})"
        if args.dry_run:
            info(f"Would download {url}")
            info("Would run: " + " ".join(cmd) + (f"   with GROK_CHANNEL={args.channel}" if args.channel else ""))
            return 0
        if not confirm(f"Install {what} from {url}?", args.yes):
            info("Nothing changed.")
            return 0
        info(f"Downloading {url}")
        download_installer(url, script)
        info("Running the official installer...")
        print()
        rc = subprocess.call(cmd, env=env)
        print()
        if rc != 0:
            fail(f"The installer exited with code {rc}. See its messages above.", rc)

    grok_path = find_grok()
    ver = grok_version(grok_path) if grok_path else None
    if not ver:
        fail("The installer finished, but `grok --version` did not run. "
             + ("On musl Linux, try `sudo apk add gcompat`." if sysinfo.libc == "musl" else ""))
    ok(f"Verified: {grok_path} -> {ver}")
    print_next_steps(sysinfo, grok_path)
    maybe_login(sysinfo, grok_path, args)
    return 0


def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Detect the OS and install xAI's Grok Build CLI (grok).")
    p.add_argument("--check", action="store_true", help="only detect the OS and report; change nothing")
    p.add_argument("--dry-run", action="store_true", help="show what would run; change nothing")
    p.add_argument("--version", metavar="X.Y.Z", help="install a specific grok version")
    p.add_argument("--channel", choices=CHANNELS, help="release channel (default: stable)")
    p.add_argument("--reinstall", action="store_true", help="run the installer even if grok is installed")
    p.add_argument("-y", "--yes", action="store_true", help="don't ask for confirmation")
    login = p.add_mutually_exclusive_group()
    login.add_argument("--login", action="store_true", help="run `grok login` after installing, without asking")
    login.add_argument("--no-login", action="store_true", help="don't offer to sign in")
    return p.parse_args(argv)


def main(argv=None):
    if sys.version_info < (3, 8):
        fail("Python 3.8 or newer is required.")
    try:
        return run(parse_args(argv))
    except KeyboardInterrupt:
        print()
        fail("Cancelled.", 130)


if __name__ == "__main__":
    sys.exit(main())
