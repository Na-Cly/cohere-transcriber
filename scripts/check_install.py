"""Check that every dependency of Cohere Transcriber is installed and can be imported.

Run it inside the project virtual environment:

    .venv/bin/python scripts/check_install.py        macOS and Linux
    .venv\\Scripts\\python scripts\\check_install.py   Windows

The script prints one line per check. A failed check prints the exact pip command that
fixes it. The exit code is 0 when nothing is broken and 1 when something must be fixed.

It does not download the model. It only reports whether the model is already cached.
"""

from __future__ import annotations

import importlib
import os
import platform
import sys

MIN_PYTHON = (3, 11)
MIN_TRANSFORMERS = (5, 27, 0)

PASS = "[ ok ]"
FAIL = "[FAIL]"
WARN = "[warn]"

failures: list[str] = []
warnings: list[str] = []


def width() -> int:
    try:
        return min(os.get_terminal_size().columns, 100)
    except OSError:
        return 80


def line(label: str, detail: str = "", status: str = PASS) -> None:
    text = label if not detail else f"{label}  {detail}"
    print(f"{status} {text}")


def fail(label: str, detail: str, fix: str) -> None:
    line(label, detail, FAIL)
    print(f"       fix: {fix}")
    failures.append(label)


def warn(label: str, detail: str, hint: str = "") -> None:
    line(label, detail, WARN)
    if hint:
        print(f"       note: {hint}")
    warnings.append(label)


def parse_version(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for chunk in text.split("."):
        digits = ""
        for char in chunk:
            if char.isdigit():
                digits += char
            else:
                break
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def fix_for(module: str, requirement: str, error: BaseException) -> str:
    """Choose the hint that matches the real cause, not the package name."""
    text = str(error)
    lowered = text.lower()
    if module == "sounddevice" and "portaudio" in lowered:
        if platform.system() == "Darwin":
            return "the PortAudio library is missing: brew install portaudio"
        if platform.system() == "Linux":
            return "the PortAudio library is missing: sudo apt install libportaudio2"
        return "the PortAudio library is missing from the system"
    if module == "pynput" and ("x connection" in lowered or "display" in lowered or "not supported" in lowered):
        return ("pynput needs a desktop session: run this check from a terminal in your desktop, "
                "not from ssh")
    if module == "PySide6" and "libgl" in lowered:
        return "the Qt system libraries are missing: sudo apt install libxcb-cursor0 libxkbcommon-x11-0 libgl1"
    return f'python -m pip install -U "{requirement}"'


def need(module: str, requirement: str, detail: str | None = None) -> object | None:
    """Import a module and print one line. Record a failure with the matching fix on error."""
    try:
        imported = importlib.import_module(module)
    except ImportError as error:
        fail(module, f"not importable ({error})", fix_for(module, requirement, error))
        return None
    except Exception as error:  # installed, but broken
        fail(module, f"import failed ({type(error).__name__}: {error})",
             fix_for(module, requirement, error))
        return None

    if detail is not None:
        line(module, detail)
    else:
        version = getattr(imported, "__version__", "")
        line(module, str(version) if version else "installed")
    return imported


def check_python() -> None:
    version = sys.version_info
    text = f"{version.major}.{version.minor}.{version.micro}"
    detail = f"{text} on {platform.system()} ({platform.machine()})"
    if version[:2] >= MIN_PYTHON:
        line("python", detail)
    else:
        fail("python", detail + f", need {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer",
             "install Python 3.12 from python.org, then create the venv again")

    if sys.prefix == getattr(sys, "base_prefix", sys.prefix):
        warn("virtual environment", "not active, you are using the system Python",
             "run this check inside .venv, see the install guide for your OS")


CPU_PAIR = ('python -m pip install --index-url https://download.pytorch.org/whl/cpu '
            '"torch==2.9.1+cpu" "torchaudio==2.9.1+cpu"')


def check_torchaudio(torch_module: object | None) -> None:
    """torchaudio must match torch, and it must not be a CUDA build on a CPU torch."""
    try:
        torchaudio = importlib.import_module("torchaudio")
    except Exception as error:
        text = str(error).lower()
        cuda_build = any(token in text for token in
                         ("libcudart", "libtorch_cuda", "libc10_cuda", "cudart64", "torch_cuda"))
        if cuda_build:
            fail("torchaudio", "this wheel is a CUDA build, but torch is the CPU build",
                 CPU_PAIR)
        else:
            fail("torchaudio", f"{type(error).__name__}: {error}", CPU_PAIR)
        return

    line("torchaudio", torchaudio.__version__)

    try:
        from torchaudio.functional import forced_align, merge_tokens  # noqa: F401

        line("torchaudio functions", "forced_align and merge_tokens present")
    except Exception as error:
        fail("torchaudio functions", f"{type(error).__name__}: {error}", CPU_PAIR)

    if torch_module is not None:
        torch_version = str(getattr(torch_module, "__version__", "0"))
        if parse_version(torch_version)[:2] != parse_version(str(torchaudio.__version__))[:2]:
            warn("torchaudio version",
                 f"{torchaudio.__version__} does not match torch {torch_version}",
                 "install both from one index: " + CPU_PAIR)


def check_packages() -> None:
    need("numpy", "numpy>=1.26")

    torch = need("torch", "torch>=2.4")
    if torch is not None:
        backend = "cuda" if torch.cuda.is_available() else "cpu"
        line("torch backend", backend)

    check_torchaudio(torch)

    transformers = need("transformers", "transformers[torch,audio]>=5.27.0")
    if transformers is not None:
        found = parse_version(str(transformers.__version__))
        if found < MIN_TRANSFORMERS:
            fail("transformers version", f"{transformers.__version__}, need 5.27.0 or newer",
                 'python -m pip install -U "transformers[torch,audio]>=5.27.0"')
        try:
            importlib.import_module("transformers.models.cohere_asr_v2")
            line("cohere_asr_v2 architecture", "present")
        except ImportError:
            fail("cohere_asr_v2 architecture", "missing from transformers",
                 'python -m pip install -U "transformers[torch,audio]>=5.27.0"')

    pyside = need("PySide6", "PySide6-Essentials>=6.7.0")
    if pyside is not None:
        try:
            importlib.import_module("PySide6.QtWidgets")
            line("Qt widgets", "importable")
        except Exception as error:
            fail("Qt widgets", f"{type(error).__name__}: {error}",
                 "reinstall PySide6: python -m pip install --force-reinstall PySide6-Essentials")

    need("sounddevice", "sounddevice>=0.5.0")
    need("pynput", "pynput>=1.7.7")
    need("platformdirs", "platformdirs>=4.2.0")
    need("huggingface_hub", "huggingface_hub")

    if platform.system() == "Darwin":
        need("AVFoundation", "pyobjc-framework-AVFoundation")
        need("ApplicationServices", "pyobjc-framework-ApplicationServices")


def check_audio() -> None:
    sounddevice = sys.modules.get("sounddevice")
    if sounddevice is None:
        return
    try:
        devices = sounddevice.query_devices()
    except Exception as error:
        fail("input devices", f"cannot list devices ({error})",
             "Linux: sudo apt install libportaudio2. macOS: brew install portaudio")
        return

    inputs = [d for d in devices if d.get("max_input_channels", 0) > 0]
    if not inputs:
        fail("input devices", "no microphone found", "connect a microphone, then run this check again")
        return
    line("input devices", f"{len(inputs)} found, default is '{inputs[0]['name']}'")

    try:
        import numpy as np

        with sounddevice.InputStream(channels=1, samplerate=16000, dtype="float32") as stream:
            block, _ = stream.read(4000)
        peak = float(np.abs(block).max())
        if peak > 0.0:
            line("microphone", f"works, peak level {peak:.3f}")
        else:
            warn("microphone", "opens but the signal is silent",
                 "grant microphone permission to your terminal app, or pick another device in Settings")
    except Exception as error:
        fail("microphone", f"cannot open a stream ({error})",
             "grant microphone permission to your terminal app, then run this check again")


def check_app() -> None:
    try:
        module = importlib.import_module("transcriber")
    except Exception as error:
        fail("transcriber package", f"{type(error).__name__}: {error}",
             "python -m pip install -e .   (run it in the repository root)")
        return
    line("transcriber package", str(getattr(module, "__version__", "installed")))

    model_id = str(getattr(module, "DEFAULT_MODEL_ID", ""))
    try:  # report the model this machine actually selected, not just the default
        from transcriber.config import load_settings

        model_id = load_settings().model_id or model_id
    except Exception:
        pass
    if model_id:
        line("model", model_id)

    cache_root = os.environ.get("HF_HOME") or os.path.join(os.path.expanduser("~"), ".cache", "huggingface")
    cache = os.path.join(cache_root, "hub", "models--" + model_id.replace("/", "--"))
    if model_id and os.path.isdir(cache):
        line("model cache", "downloaded")
    elif model_id:
        warn("model cache", "not downloaded yet, 0.9 GB (Nano) or 4.3 GB (full model) on the first run",
             "the app downloads whichever model is selected, or run: hf download " + model_id)


def main() -> int:
    print()
    print("Cohere Transcriber - install check")
    print("-" * width())

    check_python()
    check_packages()
    check_audio()
    check_app()

    print("-" * width())
    if failures:
        print(f"{len(failures)} check(s) failed. Run the fix commands above, then run this check again.")
        print()
        return 1
    if warnings:
        print(f"All checks passed, with {len(warnings)} warning(s).")
    else:
        print("All checks passed.")
    print()
    print("Start the app with:  transcriber")
    print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
