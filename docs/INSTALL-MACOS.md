# Install on macOS

This guide installs Cohere Transcriber on macOS 13 or newer, on Apple Silicon or Intel. It takes
about 10 minutes. You do not need programming experience.

You need:

- macOS 13 (Ventura) or newer
- 6 GB of free disk space (11 GB if you pick the full 2B model)
- An internet connection. The first start downloads the model once.
- About 0.9 GB of extra download for the model (4.3 GB for the full 2B model)

## Step 1: Install Python

macOS includes an old Python 3.9. Cohere Transcriber needs 3.11 or newer. Install the newer one
next to the old one.

1. Open https://www.python.org/downloads/macos/ in a browser.
2. Download **Python 3.12** with the **macOS 64-bit universal2 installer**.
3. Open the downloaded `.pkg` file.
4. Click **Continue**, **Agree**, **Install**. Type your Mac password when asked.
5. Close the installer.

Check the install. Open the **Terminal** app, type this line, and press **Return**:

```
python3.12 --version
```

You must see `Python 3.12.x`. If Terminal says `command not found`, the installer did not finish.
Run it again.

## Step 2: Download the app

Option A, no git needed:

1. Open https://github.com/Na-Cly/cohere-transcriber in a browser.
2. Click the green **Code** button, then **Download ZIP**.
3. The file lands in your **Downloads** folder and macOS unpacks it for you.
4. Find the folder `cohere-transcriber-main` in Downloads.

Option B, with git:

```
git clone https://github.com/Na-Cly/cohere-transcriber.git
cd cohere-transcriber
```

If git is not installed, macOS offers to install the Command Line Tools. Click **Install** and wait.
This can take 10 minutes.

## Step 3: Open a Terminal in the project folder

1. Open the **Terminal** app.
2. Type `cd ` and then a space. Do not press Return yet.
3. Drag the `cohere-transcriber-main` folder from Finder into the Terminal window. The full path
   appears.
4. Press **Return**.

Check that you are in the right place:

```
ls
```

You must see `README.md`, `pyproject.toml`, `src`, and `tests`.

## Step 4: Install the app

Copy these five lines together, paste them into Terminal, and press **Return**:

```
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install "torch==2.9.1" "torchaudio==2.9.1"
python -m pip install -e .
```

The download can take 5 to 20 minutes. Text scrolls the whole time. This is normal.

Why torch and torchaudio have version numbers: they must be the same version. A mismatched pair
stops the app when the model loads. 2.9.1 is a version pair that is known to work.

Your prompt now starts with `(.venv)`. That shows the app environment is active. Every later
command needs that prefix. If you open a new Terminal window, run `source .venv/bin/activate`
again.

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

A small floating bar appears. An icon appears in the menu bar.

The first start downloads 0.9 GB of model weights (Nano). Wait for the word **Ready**.

Press **Control+Option+Space** (`⌃⌥Space`), say one sentence, and press it again. Your words
appear in the window that had focus.

Start the app with `transcriber` every time, after you activate the environment with
`source .venv/bin/activate`.

## Step 7: Allow the permissions

macOS needs three permissions. Do this once.

1. **Microphone.** macOS shows a prompt on the first start. Click **Allow**.
2. **Accessibility.** This is required to type into other apps.
   - A dialog may point you to it. If not, open **System Settings → Privacy & Security →
     Accessibility**.
   - Click the **+** button, then add **Terminal** (or iTerm, or your terminal app).
   - Turn the switch on.
3. **Input Monitoring.** Add the same terminal app under **System Settings → Privacy & Security →
     Input Monitoring**.

Quit Terminal with **Command+Q** and open it again after you change a permission. macOS applies the
new permission only to a fresh process.

If Accessibility stays off, Cohere Transcriber copies the text to the clipboard instead. Paste it
with **Command+V**.

## Add an app icon (optional)

1. Open **Settings** with the menu bar icon, then the **Audio & Model** tab.
2. Click **Create Shortcut** in the **Application Shortcut** box.

`Cohere Transcriber.app` appears in `~/Applications`. Drag it into the Dock to keep it there.
macOS may refuse the first launch because the app is unsigned: right-click the app in Finder and
choose **Open** once.

## Check the install yourself

```
python scripts/check_install.py
```

Run it in the project folder with the environment active.

## Update the app later

1. Download the new ZIP and extract it.
2. Open a Terminal in the new folder.
3. Run `python3.12 -m venv .venv`, then the three `pip` lines from Step 4.

If you cloned with git instead of downloading the ZIP, skip all three steps:
open **Settings → Audio & Model → Updates** and click **Check for Updates**,
then **Download and Install**, then **Restart Now**.

## Uninstall

1. Delete the `cohere-transcriber-main` folder.
2. Optional: delete `~/Library/Application Support/cohere-transcriber` to remove your settings and
   your replacement list.
3. Optional: delete `~/.cache/huggingface` to remove the downloaded model (0.9 GB, or 4.3 GB with the
   full model).

## If something goes wrong

| Message | What it means | Fix |
| --- | --- | --- |
| `command not found: python3.12` | Python 3.12 is not installed | Run the python.org installer from Step 1 |
| `command not found: transcriber` | The environment is not active | Run `source .venv/bin/activate` first |
| `xcrun: error: invalid active developer path` | git needs the Command Line Tools | Run `xcode-select --install` and wait |
| `ERROR: Could not find a version that satisfies the requirement` | Python is older than 3.11 | Use `python3.12 -m venv .venv`, not `python3` |
| `ERROR: File "setup.py" or "setup.cfg" not found` | pip is older than 21.3 | `python -m pip install -U pip` |
| `OSError: Can't load the model ... pytorch_model.bin` | transformers is older than 5.27.0 | `python -m pip install -U "transformers[torch,audio]>=5.27.0"` |
| Model load stops with `Could not load this library: ..._torchaudio...` | torch and torchaudio are different versions | `python -m pip install "torch==2.9.1" "torchaudio==2.9.1"` |
| Download stops at `reconstructing file` and 0% | The Hugging Face Xet backend stalls | Run `export HF_HUB_DISABLE_XET=1` and start the app again |
| The download stops again and again | iCloud Private Relay or a VPN | Turn off Private Relay in System Settings → Apple Account → iCloud |
| `zsh: killed` while the model loads | Not enough memory | Close other apps. The model needs about 2 GB of RAM. |
| No text appears in other apps | Accessibility permission is off | Add your terminal app under Privacy & Security → Accessibility, then restart Terminal |
| The bar appears, but the microphone stays silent | Microphone permission is off | System Settings → Privacy & Security → Microphone, enable your terminal app |

Still stuck? Run `python scripts/check_install.py` in the project folder and copy the whole output.
