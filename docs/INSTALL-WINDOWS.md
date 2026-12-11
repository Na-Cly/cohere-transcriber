# Install on Windows

This guide installs Cohere Transcriber on Windows 10 or Windows 11, 64-bit. It takes about
10 minutes. You do not need programming experience.

You need:

- Windows 10 or Windows 11, 64-bit
- 6 GB of free disk space (11 GB if you pick the full 2B model)
- An internet connection. The first start downloads the model once.
- About 0.9 GB of extra download for the model (4.3 GB for the full 2B model)

The installer script does every command for you. Read the messages it prints. If a step fails, the
script prints the reason and the fix.

## Step 1: Install Python

Cohere Transcriber needs Python 3.11 or newer. Python is the language the app is written in. You
install it once.

1. Open https://www.python.org/downloads/windows/ in a browser.
2. Click **Download Windows installer (64-bit)** for Python 3.12.
3. Run the downloaded file.
4. **Tick the box "Add python.exe to PATH"** on the first screen. This box is easy to miss.
5. Click **Install Now**. Wait for the message "Setup was successful".
6. Click **Close**.

Check the install. Press the **Windows key**, type `cmd`, and press **Enter**. In the black window,
type this line and press Enter:

```
py --version
```

You must see `Python 3.12.x`. If you see an error, or nothing, install Python again and tick the
PATH box.

> Do not install Python from the Microsoft Store. That version hides itself behind a stub file and
> the installer cannot find it.

## Step 2: Download the app

Option A, no git needed:

1. Open https://github.com/Na-Cly/cohere-transcriber
2. Click the green **Code** button, then **Download ZIP**.
3. Open your **Downloads** folder.
4. Right-click `cohere-transcriber-main.zip`, then **Extract All**, then **Extract**.
5. Open the new folder `cohere-transcriber-main`.

Option B, with git:

```
git clone https://github.com/Na-Cly/cohere-transcriber.git
cd cohere-transcriber
```

Keep the whole folder. Do not move single files out of it.

## Step 3: Run the installer

1. Open the `scripts` folder inside `cohere-transcriber-main`.
2. Double-click **install-windows.bat**.

A black window opens and prints five steps:

```
[1/5] Looking for Python 3.11 or newer
[2/5] Creating the virtual environment in .venv
[3/5] Installing pip, then the CPU build of torch (about 200 MB)
[4/5] Installing Cohere Transcriber
[5/5] Checking the installation
```

The download can take 5 to 20 minutes. Let the window stay open.

A good finish looks like this:

```
Installation finished

 Start the app any time with:
   .venv\Scripts\transcriber.exe
```

If Windows shows a blue box "Windows protected your PC", click **More info**, then **Run anyway**.

## Step 4: Start the app

Double-click **run-windows.bat** in the project folder. A small floating bar appears at the top of
the screen, and an icon appears in the system tray.

The first start downloads 0.9 GB of model weights (Nano). The bar shows the download. Wait for the word
**Ready**.

Press **Ctrl+Alt+Space**, say one sentence, and press it again. Your words appear in the
window that had focus.

Start the app with `run-windows.bat` every time. You can right-click that file and choose
**Send to → Desktop (create shortcut)**.

## Step 5: Allow the microphone

Windows asks once. Click **Yes** on the microphone prompt.

If you clicked **No**, or the app records silence:

1. Open **Settings → Privacy & security → Microphone**.
2. Turn on **Microphone access**.
3. Turn on **Let desktop apps access your microphone**.

## Add a Start Menu shortcut (optional)

1. Start the app with `run-windows.bat`.
2. Open **Settings** with the tray icon, then the **Audio & Model** tab.
3. Click **Create Shortcut** in the **Application Shortcut** box.

The app appears in the Start Menu as "Cohere Transcriber". Right-click that entry and choose
**Pin to Start** to keep it on the Start screen.

## Check the install yourself

Open a Command Prompt in the project folder and run:

```
.venv\Scripts\python scripts\check_install.py
```

Every line must start with `[ ok ]`. A failed line prints a `fix:` command. Run that command and
run the check again.

## Update the app later

1. Download the new ZIP from GitHub and extract it over the old folder.
2. Run `scripts\install-windows.bat` again.

`install-windows.bat` reuses the existing `.venv` folder, so it is fast.

If you cloned with git instead of downloading the ZIP, skip both steps: open
**Settings → Audio & Model → Updates** and click **Check for Updates**, then
**Download and Install**, then **Restart Now**.

## Uninstall

1. Delete the `cohere-transcriber-main` folder.
2. Optional: delete `%APPDATA%\cohere-transcriber` to remove your settings and your replacement list.
3. Optional: delete `%USERPROFILE%\.cache\huggingface` to remove the downloaded model (0.9 GB, or
   4.3 GB with the full model).

## If something goes wrong

| Message | What it means | Fix |
| --- | --- | --- |
| `Python 3.11 or newer was not found` | Python is missing, or PATH has no Python | Install Python 3.12 from python.org, tick **Add python.exe to PATH** |
| `py --version` opens the Microsoft Store | The Store stub is first on PATH | Install Python from python.org, or open Settings → Apps → Advanced app settings → App execution aliases and turn off `python.exe` |
| `The virtual environment could not be created` | The folder is read-only, or Python is broken | Move the folder to `C:\Users\<your name>\` and try again |
| `pip could not be upgraded` | No internet, or a firewall | Test https://pypi.org in a browser, turn off the VPN, try again |
| `torch could not be installed` | The download stopped | Free disk space, then run the installer again |
| `The installation check found a problem` | A package is missing or broken | Run the `fix:` command the check printed |
| Nothing happens when you double-click the `.bat` | The file was blocked | Right-click the `.bat`, choose **Properties**, tick **Unblock**, click **OK** |
| `running scripts is disabled on this system` | PowerShell blocks scripts | Use `install-windows.bat`, not `install-windows.ps1`. The `.bat` bypasses the block. |
| The app opens, but no text is typed | The target window runs as administrator | Run Cohere Transcriber at the same level, or do not run the target as administrator |
| Text is typed into the wrong window | The window lost focus | Click the text field first, then press the shortcut |
| The first sentence takes 10 seconds | The model loads into memory once | Normal. Later sentences are faster. |
| The model download stops at 0% | The Hugging Face Xet backend stalls | Set `HF_HUB_DISABLE_XET=1` in the window before you start the app, then start it again |
| The model download fails again and again | A VPN, a proxy, or a firewall | Turn off the VPN, then run `.venv\Scripts\python -m pip install -U huggingface_hub` and start the app again |
| Model load stops with `OSError: Could not load this library: ..._torchaudio...` | torchaudio is a CUDA build, but torch is the CPU build | Run `scripts\install-windows.bat` again. The installer installs the matched CPU pair. |

Still stuck? Open a Command Prompt in the project folder, run
`.venv\Scripts\python scripts\check_install.py`, and copy the whole output.
