# Cohere Transcriber

Cross-platform desktop dictation app with a floating text-replacement overlay, powered by Cohere Transcribe 2: the 450M [`nano`](https://huggingface.co/CohereLabs/cohere-transcribe-2.0-nano) checkpoint by default, or the full 2B [`cohere-transcribe-2.0`](https://huggingface.co/CohereLabs/cohere-transcribe-2.0) model on a machine with the headroom for it (Apache-2.0, 14 languages).

Speak naturally, toggle off, and your words are transcribed locally, passed through your custom text-replacement overrides, and typed directly into whichever window or text field currently has focus.

## Features

- **Local ASR with Cohere Transcribe 2**: Runs offline via Hugging Face `transformers>=5.27.0` with automatic `CUDA`, Apple Silicon `MPS` (native `bfloat16`), or `CPU` selection, plus `clean` (filler-free) or `verbatim` transcript modes across 14 languages.
- **Choose the model, per machine**: Nano (450M, 0.9 GB) by default for laptops, or the full 2B model (4.3 GB) on a desktop. The choice is saved in `settings.json` on each machine, so a studio and a laptop can differ, and `--model` overrides it for one launch.
- **Custom Text Replacements (Overrides)**: Define literal or regex rules (case-sensitive, whole-word, multi-word phrases, `\n` line breaks), reorder rules, import/export JSON, and preview changes with the built-in Override Tester.
- **Optional AI Cleanup**: An off-by-default second pass that fixes punctuation, casing, and names the ASR misheard, using a model on your own machine (llama.cpp, Ollama, LM Studio, vLLM) or a hosted API with your own key (OpenAI, Anthropic, Gemini, Groq, Mistral, OpenRouter, any OpenAI-compatible endpoint). Your replacement rules are fed to it as a glossary and still run afterwards, so a deterministic rule always has the last word. Every failure path types the raw transcript instead. See [docs/AI-CLEANUP.md](docs/AI-CLEANUP.md).
- **Non-Focus-Stealing Floating Overlay**: Always-on-top HUD showing recording status, elapsed timer, live audio level waveform, and transcribed text with applied-override badges without stealing focus from your editor or browser.
- **Global Keyboard Shortcuts**: Customizable shortcuts handled directly by the overlay (macOS Carbon `RegisterEventHotKey`, Windows `RegisterHotKey`, Linux X11 `GlobalHotKeys`), plus an optional fast local CLI (`transcriber-ctl`) for scripting or Wayland compositors.
- **Hide to Menu Bar / System Tray**: Hide the overlay with a shortcut (`Control+Option+H` / `Ctrl+Alt+H`) or the `–` button while keeping an always-visible pulsing status icon in your menu bar / system tray.
- **Cross-Platform Settings & Permission Checks**: Microphone selector with live input level meter, automatic first-run microphone permission prompting on macOS/Windows/Linux, and macOS Accessibility permission guidance.

## Install

Pick your operating system. Each guide assumes no experience, takes about 10 minutes, and ends with
a check that proves the install works.

| Operating system | Guide |
| --- | --- |
| Windows 10 or 11 | [Install on Windows](docs/INSTALL-WINDOWS.md) |
| macOS 13 or newer | [Install on macOS](docs/INSTALL-MACOS.md) |
| Ubuntu 24.04, Debian 12, or newer | [Install on Linux](docs/INSTALL-LINUX.md) |

You need on every system:

- Python 3.11 or newer
- 6 GB of free disk space (11 GB if you select the full 2B model)
- An internet connection. The first start downloads 0.9 GB of model weights (Nano), or 4.3 GB for the full model, once.

Windows has a one-click installer after you download the folder. Double-click
`scripts\install-windows.bat`. It finds Python, creates the environment, installs everything,
checks every dependency, and offers to start the app. A failed step prints the reason and the fix.

### Short version for experienced users

```bash
git clone https://github.com/Na-Cly/cohere-transcriber.git
cd cohere-transcriber
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
# Linux and Windows: the CPU index. macOS: plain PyPI, without the "+cpu" suffix below.
python -m pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.9.1+cpu" "torchaudio==2.9.1+cpu"
python -m pip install -e .
python scripts/check_install.py
transcriber
```

torch and torchaudio must be the same version. PyPI serves a CUDA build of torchaudio, so a CPU
torch needs both packages from the CPU index. See the OS guide if the model load fails with
`libcudart`.

On Windows, double-click `scripts\install-windows.bat` instead. It runs the steps above for you.

### Using uv

```bash
uv venv --python=3.12
source .venv/bin/activate
uv pip install -e .
```

### Check the install

```bash
python scripts/check_install.py
```

One line per dependency. A failed line prints the exact `pip` command that fixes it. Run it after
any change to the environment, and after a failed start.

To prove the model download and the transcription work without opening the window:

```bash
python scripts/verify_model.py
```

It downloads if needed, prints the cache path and the resolved revision, loads the model, and
transcribes a known English sample. `--offline` repeats the run with no network.

To measure how fast text injection is on your machine:

```bash
python scripts/measure_injection.py --live
```

It opens a window, types a 300-character sample into it, and prints the injection call time, the
delay before the first character, the delay before the last character, and whether the text
arrived intact.

## Usage

Launch the desktop app:

```bash
transcriber
```

Optional CLI flags:

- `transcriber --no-preload` — defer loading the model until your first dictation
- `transcriber --model full` — run with the full 2B model for this launch (`nano`, `full`, or any compatible Hugging Face id)
- `transcriber --settings` — open the Settings window on launch
- `transcriber --debug` — enable verbose logging

One copy runs at a time. Launching the app again brings the running copy's overlay back and exits, so a second copy cannot take the microphone or the hotkeys. A copy that crashes leaves a lock file behind, and the next launch clears it.

The overlay clears the finished transcript after a delay. Set it under **Settings → Audio & Model → Clear Transcript After** (default 8 seconds). Set it to 0 to keep the transcript until the next dictation. When the transcript clears, the status line returns to **Ready**.

### Choosing a speech model

Both checkpoints share one architecture and one code path; the difference is size
and accuracy. Figures below are measured with the app's own loader on an M-series
Mac, at bfloat16. Pick per machine under **Settings → Audio & Model → Speech model**,
or for one launch with `--model`.

| Model | Parameters | Download | RAM while loaded | Best for |
| --- | --- | --- | --- | --- |
| `Cohere Transcribe 2 Nano` (default) | 450M | 0.9 GB | ~2.5 GB | Laptops, fastest dictation (0.18 s for a 9 s dictation on Apple Silicon) |
| `Cohere Transcribe 2` | 2B | 4.3 GB | ~5 GB | Desktops with headroom; better sentence splitting and punctuation (0.34 s for the same 9 s) |

The selection lives in `settings.json` in your per-user config directory, so it is
per machine — run the full model on the studio and Nano on the laptop without
touching the same file. Switching models in Settings unloads the current one and
loads the other without a restart; the download happens on the first dictation
after the switch, and both stay in the Hugging Face cache. Type any compatible
Hugging Face id under **Custom** if you want a checkpoint that is not listed.

Removing the model cache (`~/.cache/huggingface`) reclaims whichever model you
downloaded, and `python scripts/verify_model.py --model full` proves a checkpoint
downloads and transcribes before you rely on it.

### Default Shortcuts

All shortcuts can be customized or disabled under **Settings → Shortcuts**:

| Action | macOS | Windows / Linux |
| --- | --- | --- |
| Toggle Dictation (Start / Stop) | `Control+Option+Space` (`⌃⌥Space`) | `Ctrl+Alt+Space` |
| Cancel Dictation | `Control+Option+Esc` (`⌃⌥Esc`) | `Ctrl+Alt+Esc` |
| Show / Hide Overlay | `Control+Option+H` (`⌃⌥H`) | `Ctrl+Alt+H` |

### Optional CLI Control (`transcriber-ctl`)

For OS scripting or Wayland compositors (Hyprland, Sway, GNOME), the app also exposes an authenticated loopback IPC controller:

```bash
transcriber-ctl toggle    # Start or stop dictation
transcriber-ctl start     # Start recording
transcriber-ctl stop      # Stop recording, transcribe, and type
transcriber-ctl cancel    # Cancel without typing
transcriber-ctl overlay   # Show or hide the floating overlay
transcriber-ctl status    # Print JSON status
transcriber-ctl settings  # Open Settings window
```

## Desktop shortcut

Open **Settings**, then the **Audio & Model** tab, and click **Create Shortcut**. The app writes
its own launcher:

- Windows: a Start Menu entry, named "Cohere Transcriber".
- macOS: `~/Applications/Cohere Transcriber.app`.
- Linux: an application-menu entry, plus a Desktop copy when that folder exists.

After that the app starts from the desktop, with no terminal.

## Updating

Open **Settings**, then **Audio & Model**, and look at the **Updates** box.

1. Click **Check for Updates**. It fetches from the repository you cloned and reports the commit count.
2. Click **Download and Install** when new commits appear. It pulls the code, and reinstalls the package when `pyproject.toml` changed.
3. Click **Restart Now**. A fresh copy starts, and this one closes.

Nothing else is needed. The button only works for a clone (`pip install -e .`). A wheel install has no checkout, and the box says so.

If the pull stops, the status line names the reason and the fix. The two usual ones:

- **Uncommitted changes**: commit or stash them in the checkout, then try again.
- **Git not installed**: install git from https://git-scm.com, then try again.

## OS Permissions

- **macOS**:
  - **Microphone**: Requested automatically when needed. Grant it to the terminal app you start the
    app from.
  - **Accessibility**: Required by macOS to type/paste into other applications (**System Settings →
    Privacy & Security → Accessibility**). If not yet enabled, transcribed text is copied to your
    clipboard as a fallback.
- **Windows**:
  - Ensure **Settings → Privacy & security → Microphone → Let desktop apps access your microphone**
    is enabled.
- **Linux**:
  - Requires a working PipeWire / PulseAudio / ALSA input device. On Wayland, installing `wtype` and
    `wl-clipboard` provides native typing/clipboard support.

Each install guide lists the exact click path for its system:
[Windows](docs/INSTALL-WINDOWS.md) · [macOS](docs/INSTALL-MACOS.md) ·
[Linux](docs/INSTALL-LINUX.md).

## Optional AI cleanup

Cohere Transcribe 2 Nano gets the words right and punctuation roughly right.
If you want the transcript to land with names, casing, and commas already
fixed, turn on **Settings → AI Cleanup**. Off by default; no audio is ever
uploaded, only the transcript; a local endpoint keeps it on your machine.

```
audio -> Cohere Transcribe 2 Nano -> [AI cleanup] -> your replacement rules -> typing
```

- Local: any `/v1/chat/completions` server — llama.cpp, Ollama, LM Studio, vLLM. No key.
- Hosted: OpenAI, Anthropic, Gemini, Groq, Mistral, OpenRouter, or a custom endpoint. Bring your own key.
- The **Test Endpoint** button sends one sample sentence through the real code path before you save.
- On any error, timeout, or implausible response the raw transcript is typed. No dictation is lost.

Full setup, provider table, prompt and glossary behaviour, failure matrix, and
troubleshooting: [docs/AI-CLEANUP.md](docs/AI-CLEANUP.md).

## Development & Tests

```bash
python -m pip install -e ".[dev]"
pytest -v
```

`pytest-qt` drives the UI tests. They need a display; use `xvfb-run -a pytest -v` on a headless
machine.

## License

Apache-2.0
