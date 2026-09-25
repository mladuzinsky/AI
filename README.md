# local_LLM

Sets up a local LLM on **Linux or Windows** using [Ollama](https://ollama.com): detects your hardware, installs Ollama, picks a model that fits, downloads it, tests it and opens a chat.

## Quick start

| OS | Command |
|----|---------|
| Linux | `./setup.sh` (or `python3 setup_local_llm.py`) |
| Windows | double-click `setup.bat` (or `py setup_local_llm.py`) |

Requirements:
- Python 3.8 or newer. The script uses only the standard library.
- On Linux, also `curl`, `zstd` and `tar`. The script checks for them and tells you the install command for your distro.

## Options

```
python setup_local_llm.py                   # full setup, auto-pick model
python setup_local_llm.py -m qwen3:8b       # choose the model yourself
python setup_local_llm.py --list-models     # show recommended models
python setup_local_llm.py --chat [-m TAG]   # just chat (after setup)
python setup_local_llm.py --yes             # non-interactive, no prompts
python setup_local_llm.py --user-install    # Linux: install without sudo
python setup_local_llm.py --igpu            # use an integrated GPU (see below)
```

## What it does

1. **Detects hardware**: RAM, NVIDIA VRAM, other GPUs, and free disk space where the Ollama server keeps its models.
2. **Installs Ollama** if it isn't installed yet:
   - **Linux, system install** (the default): the official `curl -fsSL https://ollama.com/install.sh | sh`. It needs sudo and creates the `ollama` systemd service, which starts at boot.
   - **Linux, user install** (`--user-install`, or automatically when sudo isn't available): unpacks the official tarball into `~/.local/bin` and `~/.local/lib/ollama`. It needs no root, but it doesn't run as a service.
   - **Windows**: `winget install --id Ollama.Ollama`. If winget isn't available, it uses `irm https://ollama.com/install.ps1 | iex`, which silently installs to `%LOCALAPPDATA%\Programs\Ollama`.
3. **Starts the server** at `http://localhost:11434`, through the systemd service or `ollama serve`. For `ollama serve`, the log goes to `~/.ollama/serve.log`. If the server fails to start, the script prints its error, for example that the port is already in use.
4. **Picks a model** that fits your RAM or VRAM and disk. You can press Enter, type a number from the list, or type any model tag.
5. **Downloads it** with a progress bar.
6. **Tests the model**: it reports the reply, the speed in tokens per second, and whether the model runs on the GPU or the CPU.
7. **Offers a chat**. In the chat, `/bye` quits, `/clear` resets the conversation and `/think on|off` turns reasoning on or off. For reasoning models such as qwen3, the reasoning is shown dimmed before the answer.

## Recommended models

| # | Model | Download | RAM/VRAM | Notes |
|---|-------|----------|----------|-------|
| 1 | `qwen3:1.7b` | 1.4 GB | 4 GB | tiny and fast |
| 2 | `llama3.2:3b` | 2.0 GB | 6 GB | small general assistant |
| 3 | `qwen3:4b` | 2.5 GB | 8 GB | best for 8 GB laptops |
| 4 | `qwen3:8b` | 5.2 GB | 12–16 GB | best balance for most PCs |
| 5 | `gemma4:12b` | 7.6 GB | 16 GB | reads images as well as text |
| 6 | `qwen3:14b` | 9.3 GB | 20–24 GB | stronger reasoning |
| 7 | `qwen3:30b` | 19 GB | 32 GB+ | the largest model it picks automatically |

Any tag from <https://ollama.com/library> works with `-m`.

## Integrated GPUs (`--igpu`)

Ollama 0.34 **ignores integrated GPUs by default**, such as AMD Radeon 7x0M or Intel Iris/Arc laptop graphics. `--igpu` sets `OLLAMA_IGPU_ENABLE=1` in the right place:
- **Script-started server:** passed in its environment.
- **systemd service:** a drop-in file, `/etc/systemd/system/ollama.service.d/igpu.conf`, after which the service is restarted.
- **Windows:** set with `setx`. Then restart Ollama from the system tray.

On a Ryzen laptop with a Radeon 760M (through Vulkan), `qwen3:1.7b` went from 45 to 62–70 tokens/s, with 100% of the model on the GPU.

## Using the model afterwards

- Terminal: `ollama run qwen3:8b`
- REST API: `POST http://localhost:11434/api/chat`
- OpenAI-compatible API: `http://localhost:11434/v1` (any API key works)
- Manage models: `ollama list`, `ollama rm <tag>`, `ollama ps`

```python
from openai import OpenAI
client = OpenAI(base_url="http://localhost:11434/v1", api_key="ollama")
r = client.chat.completions.create(model="qwen3:8b",
        messages=[{"role": "user", "content": "Hello!"}])
print(r.choices[0].message.content)
```

## Notes and troubleshooting

- **User install and reboots**: after a reboot there is no service, so start the server with `ollama serve`. Running `python setup_local_llm.py --chat` also starts it for you. To stop it, run `pkill -f "ollama serve"`.
- **Where models are stored**:
  - systemd service: `/usr/share/ollama/.ollama/models`
  - Arch package: `/var/lib/ollama`
  - otherwise: `~/.ollama/models` (`%USERPROFILE%\.ollama` on Windows)

  Set `OLLAMA_MODELS` to use a different location.
- **Arch, Garuda or Manjaro**: you can install Ollama from the distro packages instead: `sudo pacman -S ollama` (or `ollama-cuda` / `ollama-rocm`). Then run `sudo systemctl enable --now ollama` and rerun the script.
- **Different port or remote server**: set it before running, for example `OLLAMA_HOST=127.0.0.1:11435` (Linux) or `set OLLAMA_HOST=...` (Windows).
- **Windows** requires Windows 10 22H2 or newer. NVIDIA cards need driver 551.61 or newer.
- **Server logs**: `journalctl -u ollama` for the service; `~/.ollama/serve.log` when the script started the server.

## Tests

```
python -m unittest discover -s tests -v
```

The 30 offline tests use a fake Ollama server and mocks. They cover:
- host parsing
- model selection
- the Windows winget → PowerShell fallback
- choosing between the Linux system and user install
- `--igpu`
- pull progress and errors
- thinking-model handling
- chat commands

The script was also tested end to end on Linux (Garuda, Ollama 0.34.4):
- no-sudo user install
- server start
- model pull
- smoke test and chat
- `--igpu`
- bad model name
- port already in use

Sources: [Ollama Linux docs](https://docs.ollama.com/linux), [Ollama Windows docs](https://docs.ollama.com/windows), [Ollama API](https://docs.ollama.com/api), [Ollama library](https://ollama.com/library), [install.sh](https://ollama.com/install.sh), [install.ps1](https://ollama.com/install.ps1).
