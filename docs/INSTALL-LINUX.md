# Install on Linux

This guide installs Cohere Transcriber on Ubuntu 24.04, Debian 12, or a newer release of either. It
takes about 10 minutes. You do not need programming experience.

You need:

- A desktop session. The app draws a floating bar on the screen and cannot run from ssh.
- Python 3.11 or newer. Ubuntu 24.04 and Debian 12 have it.
- 6 GB of free disk space (11 GB if you pick the full 2B model)
- An internet connection. The first start downloads the model once.

Check your Python first:

```
python3 --version
```

You must see 3.11 or newer. On Ubuntu 22.04 you see 3.10, which is too old. Install Ubuntu 24.04
instead, or add a newer Python yourself.

## Step 1: Install the system packages

Open a terminal and run:

```
sudo apt update
sudo apt install -y python3-venv libportaudio2 libxcb-cursor0 libxkbcommon-x11-0 libgl1
```

Type your password when asked. What each package does:

- `python3-venv` creates the app environment. The install fails without it.
- `libportaudio2` opens the microphone.
- `libxcb-cursor0`, `libxkbcommon-x11-0`, `libgl1` are needed by the window toolkit. Without them
  the app stops with `Could not load the Qt platform plugin "xcb"`.

Optional, per session type:

| Session | Package | Why |
| --- | --- | --- |
| X11 | `sudo apt install xdotool` | More reliable typing into other windows |
| Wayland | `sudo apt install wtype wl-clipboard` | Native typing and clipboard |

Other distributions:

| Distribution | Command |
| --- | --- |
| Fedora | `sudo dnf install python3-devel portaudio libxcb libxkbcommon-x11 mesa-libGL` |
| Arch | `sudo pacman -S python portaudio libxcb libxkbcommon-x11 mesa` |

## Step 2: Download the app

Option A, no git needed:

1. Open https://github.com/Na-Cly/cohere-transcriber
2. Click the green **Code** button, then **Download ZIP**.
3. Extract it: right-click the file, then **Extract Here**.

Option B, with git:

```
git clone https://github.com/Na-Cly/cohere-transcriber.git
```

## Step 3: Open a terminal in the project folder

Right-click inside the `cohere-transcriber-main` folder and choose **Open in Terminal**.

Check that you are in the right place:

```
ls
```

You must see `README.md`, `pyproject.toml`, `src`, and `tests`.

## Step 4: Install the app

Copy these five lines together, paste them into the terminal, and press Enter:

```
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.9.1+cpu" "torchaudio==2.9.1+cpu"
python -m pip install -e .
```

The download can take 5 to 20 minutes. Text scrolls the whole time. This is normal.

Why the fourth line is long: `torch` and `torchaudio` must come from the same download index.
If you install them separately, `torchaudio` is a CUDA build and the app stops with
`libcudart.so.13: cannot open shared object file` when the model loads.

Your prompt now starts with `(.venv)`. That shows the app environment is active. Every later
command needs that prefix. If you open a new terminal, run `source .venv/bin/activate` again.

On a machine with an NVIDIA card, use the CUDA index instead. It is larger but faster:

```
python -m pip install --index-url https://download.pytorch.org/whl/cu128 "torch==2.9.1" "torchaudio==2.9.1"
python -m pip install -e .
```

## Step 5: Check the install

```
python scripts/check_install.py
```

Every line must start with `[ ok ]`. A failed line prints a `fix:` command. Run that command and
run the check again.

## Step 6: Start the app

```
transcriber
```

A small floating bar appears. The first start downloads 0.9 GB of model weights (Nano; 4.3 GB for the
full model, which you can pick later in Settings). Wait for the word
**Ready**.

Press **Ctrl+Alt+Space**, say one sentence, and press it again. Your words appear in the
window that had focus.

Start the app with `transcriber` every time, after you activate the environment with
`source .venv/bin/activate`.

## Wayland

On Wayland the app cannot type into other windows by itself. Install the two helpers from Step 1,
then use one of these:

- Press the shortcut as usual. The app uses `wtype` to type.
- Set the output to clipboard in **Settings**, then paste with **Ctrl+V**.

Some compositors block global shortcuts. In that case run the app with a terminal command instead:

```
transcriber-ctl toggle
```

## Add an app menu entry (optional)

1. Open **Settings** with the tray icon, then the **Audio & Model** tab.
2. Click **Create Shortcut** in the **Application Shortcut** box.

The entry appears in your application menu. If a `Desktop` folder exists, a copy lands there too.
On GNOME, right-click the Desktop copy and choose **Allow Launching**.

## Update the app later

1. Download the new ZIP and extract it.
2. Open a terminal in the new folder.
3. Run `python3 -m venv .venv`, then the three `pip` lines from Step 4.

If you cloned with git instead of downloading the ZIP, skip all three steps:
open **Settings → Audio & Model → Updates** and click **Check for Updates**,
then **Download and Install**, then **Restart Now**.

## Uninstall

1. Delete the `cohere-transcriber-main` folder.
2. Optional: delete `~/.config/cohere-transcriber` to remove your settings and your replacement
   list.
3. Optional: delete `~/.cache/huggingface` to remove the downloaded model (0.9 GB, or 4.3 GB with the
   full model).

## If something goes wrong

| Message | What it means | Fix |
| --- | --- | --- |
| `python3: command not found` | Python is not installed | `sudo apt install python3` |
| `ensurepip is not available` | The venv package is missing | `sudo apt install python3-venv` |
| `ERROR: Could not find a version that satisfies the requirement` | Python is older than 3.11 | Install Ubuntu 24.04 or Debian 12 |
| `Could not load the Qt platform plugin "xcb"` | Qt libraries are missing | `sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libgl1` |
| `qt.qpa.plugin: could not connect to display` | No desktop session | Start the app from a desktop terminal, not from ssh |
| `No module named sounddevice` after a working install | The environment is not active | Run `source .venv/bin/activate` first |
| PortAudio error or no input device | PortAudio is missing | `sudo apt install libportaudio2` |
| `command not found: transcriber` | The environment is not active | Run `source .venv/bin/activate` first |
| Model load stops with `libcudart.so.13: cannot open shared object file` | torchaudio is a CUDA build but torch is the CPU build | `python -m pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.9.1+cpu" "torchaudio==2.9.1+cpu"` |
| Model load stops with `Could not load this library: .../lib/_torchaudio.so` | Same cause: the two packages drifted apart | Install the matched pair on the line above |
| Download stops at `reconstructing file` and 0% | The Hugging Face Xet backend stalls | Run `export HF_HUB_DISABLE_XET=1` and start again |
| No text appears on Wayland | Wayland blocks synthetic typing | `sudo apt install wtype`, or use clipboard output |
| Nothing is typed into a window | X11 typing failed | `sudo apt install xdotool`, then restart the app |

Still stuck? Run `python scripts/check_install.py` in the project folder and copy the whole output.
