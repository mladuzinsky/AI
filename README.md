# grok

Installs xAI's **Grok Build** CLI (`grok`) on **macOS, Windows or any Linux**. It detects the OS, checks prerequisites, runs xAI's official installer, checks that `grok` works and offers to sign you in.

## Quick start

| OS | Command |
|----|---------|
| macOS / Linux | `./install.sh` (or `python3 install_grok.py`) |
| Windows | double-click `install.bat` (or `py install_grok.py`) |
| Git Bash / MSYS2 / Cygwin / WSL | `./install.sh` |

You don't need Python. If Python 3.8+ is missing, the launchers run xAI's installer directly instead (`install.sh` uses curl or wget; `install.bat` uses PowerShell). Without Python you lose the extra checks.

## Options

```
python install_grok.py                  # install, or `grok update` if already installed
python install_grok.py --check          # detect the OS and report; change nothing
python install_grok.py --dry-run        # show the commands it would run
python install_grok.py --version 0.1.42 # a specific version
python install_grok.py --channel alpha  # stable (default) | alpha | enterprise
python install_grok.py --reinstall      # run the installer even if grok is present
python install_grok.py --yes            # no confirmation prompts
python install_grok.py --login          # run `grok login` right after installing
python install_grok.py --no-login       # don't offer to sign in
```

## What it does

1. **Detects the system**:
   - macOS version, Apple Silicon or Intel, and Rosetta (it installs the native arm64 build)
   - Linux distro (`/etc/os-release`), glibc or musl, and WSL
   - Windows: native, or Git Bash / MSYS2 / Cygwin

   It supports x86_64 and arm64 only.
2. **Checks prerequisites** and prints the install command for your package manager when one is missing. It knows apt, dnf, yum, pacman, zypper, apk, xbps, emerge, nix and brew.
   - macOS / Linux: `bash`, `curl` or `wget`, `gzip` or `zstd`
   - Windows: PowerShell 5.1 or 7+
3. **Installs or updates** `grok`:
   - If a working `grok` is already installed, it runs `grok update`.
   - Otherwise it downloads the official installer, checks that the download really is the installer (not a proxy or captive-portal page), and runs it:
     - macOS / Linux / Git Bash: <https://x.ai/cli/install.sh>
     - Windows: <https://x.ai/cli/install.ps1>
4. **Checks** that `grok --version` runs.
5. **Offers to sign in** with `grok login`. Over SSH, or on Linux with no display, it uses `grok login --device-auth`.

## Where things go

xAI's installer needs no sudo or admin rights. It puts:
- the binary and its links (`grok`, `agent`, `gork`) in `~/.grok/bin` (`%USERPROFILE%\.grok\bin` on Windows)
- a PATH block, marked `# >>> grok installer >>>`, in `~/.bashrc`, `~/.zshrc` or fish's `config.fish`. It backs the file up first.
- On Windows, the user `Path`, set with `[Environment]::SetEnvironmentVariable`.

Open a new terminal afterwards so the updated PATH applies.

## After installing

- `grok login`: sign in. You need a SuperGrok or X Premium+ plan.
- `grok` in a project folder: start the agent.
- `grok update`, `grok doctor` (checks your terminal), `grok --help`.

## Notes

- **Alpine / musl Linux**: xAI ships glibc builds. If `grok` won't start, run `sudo apk add gcompat`, or use a glibc distro or container.
- **WSL** gets the Linux build. To use grok from native Windows too, also run `install.bat` from Windows.
- **Proxy**: set `HTTPS_PROXY` before running.
- **Uninstall**: remove `~/.grok` and the `# >>> grok installer >>>` block from your shell rc file. On Windows, also remove `%USERPROFILE%\.grok\bin` from your user Path.

## Tests

```
python -m unittest discover -s tests -v
```

There are 21 offline tests, with no network and nothing installed. They cover:
- OS, CPU, Rosetta, Git Bash and 32-bit-Python-on-Windows detection
- unsupported platforms
- prerequisite hints
- the installer commands for bash and PowerShell
- rejecting a captive-portal download
- the install, update, dry-run and check paths
- picking device-code sign-in

Tested end to end on Garuda Linux (x64) with a throwaway `$HOME`:
- fresh install (grok 1.0.112)
- the re-run path (`grok update`)
- the `install.sh` fallback with no Python on PATH

Not run here: macOS and native Windows.
