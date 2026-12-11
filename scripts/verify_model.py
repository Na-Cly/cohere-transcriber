"""Prove that the app downloads and runs a Cohere Transcribe 2 checkpoint, with no token.

Usage, from the repository root, inside the virtual environment:

    python scripts/verify_model.py                Nano: download if needed, load, transcribe
    python scripts/verify_model.py --model full    the full 2B model instead of Nano
    python scripts/verify_model.py --offline      load from the cache only, no network
    python scripts/verify_model.py --download     download only, do not load the model

To prove a clean download, point the cache at an empty folder first:

    HF_HOME=~/hf_verify python scripts/verify_model.py

The script prints each stage, the cache location, the resolved revision, every file with
its size, and the text the model produces for a known sample.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

DEFAULT_MODEL_ID = "CohereLabs/cohere-transcribe-2.0-nano"
SAMPLE = "tests/audio/en_us-1671__row_000110.wav"

# Set from --model in main(); every helper below reads it.
MODEL_ID = DEFAULT_MODEL_ID


def stage(number: int, text: str) -> None:
    print(f"\n[{number}] {text}")


def human(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def cache_dir() -> Path:
    root = os.environ.get("HF_HOME") or str(Path.home() / ".cache" / "huggingface")
    return Path(root) / "hub" / ("models--" + MODEL_ID.replace("/", "--"))


def show_cache() -> None:
    folder = cache_dir()
    print(f"       cache root : {folder}")
    if not folder.is_dir():
        print(f"       state      : empty, the next stage downloads {download_size_text()}")
        return

    ref = folder / "refs" / "main"
    if ref.is_file():
        print(f"       revision   : {ref.read_text().strip()}")
        snapshot = folder / "snapshots" / ref.read_text().strip()
    else:
        snapshot = None

    total = 0
    files = 0
    if snapshot and snapshot.is_dir():
        for path in sorted(snapshot.rglob("*")):
            if path.is_file():
                size = path.stat().st_size
                total += size
                files += 1
                if size > 1_000_000 or path.suffix in {".json", ".wav"}:
                    print(f"       {human(size):>9}  {path.relative_to(snapshot)}")
    print(f"       total      : {files} files, {human(total)}")


def download_size_text() -> str:
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
        from transcriber.models import get_model_spec

        spec = get_model_spec(MODEL_ID)
    except Exception:
        spec = None
    return f"about {spec.download_gb:g} GB" if spec is not None else "the weights"


def download_only() -> None:
    from huggingface_hub import hf_hub_download

    started = time.time()
    for name in ("config.json", "processor_config.json", "tokenizer.json", "model.safetensors"):
        path = hf_hub_download(MODEL_ID, name)
        print(f"       {human(Path(path).stat().st_size):>9}  {name}")
    print(f"       took       : {time.time() - started:.1f} s")


def load_and_transcribe() -> None:
    from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
    from transformers.utils import logging as hf_logging

    hf_logging.disable_progress_bar()
    hf_logging.set_verbosity_error()

    started = time.time()
    processor = AutoProcessor.from_pretrained(MODEL_ID)
    model = AutoModelForSpeechSeq2Seq.from_pretrained(
        MODEL_ID, dtype="float32", low_cpu_mem_usage=True
    )
    model.eval()
    print(f"       loaded in  : {time.time() - started:.1f} s")

    import soundfile as sf
    from huggingface_hub import hf_hub_download

    wav = hf_hub_download(MODEL_ID, SAMPLE)
    audio, rate = sf.read(wav, dtype="float32", always_2d=False)
    print(f"       sample     : {SAMPLE}")
    print(f"       audio      : {len(audio) / rate:.2f} s at {rate} Hz")

    if rate != 16000:
        import numpy as np

        count = int(len(audio) * 16000 / rate)
        audio = np.interp(
            np.linspace(0, len(audio) - 1, count), np.arange(len(audio)), audio
        ).astype("float32")
        rate = 16000

    started = time.time()
    inputs = processor.apply_transcription_request(audio, language="en", transcript_mode="clean")
    inputs = inputs.to(model.device, dtype=model.dtype)
    import torch

    with torch.inference_mode():
        outputs = model.generate(**inputs)
    text = processor.decode(outputs, skip_special_tokens=True)
    if isinstance(text, list):
        text = text[0] if text else ""
    elapsed = time.time() - started

    print(f"       decode     : {elapsed:.1f} s for {len(audio) / 16000:.2f} s of audio")
    print(f"       speed      : {(len(audio) / 16000) / elapsed:.1f}x real time")
    print(f"       text       : {str(text).strip()!r}")


def resolve_model(value: str) -> str:
    """Accept nano, full, or a Hugging Face id (the app's own resolution table)."""
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
        from transcriber.models import get_model_spec

        spec = get_model_spec(value)
        if spec is not None:
            return spec.repo_id
    except Exception:
        pass
    return value


def main() -> int:
    global MODEL_ID

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="use the cache only, no network")
    parser.add_argument("--download", action="store_true", help="download only, do not load")
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL_ID,
        metavar="ID",
        help="nano (default), full, or any compatible Hugging Face model id",
    )
    args = parser.parse_args()
    MODEL_ID = resolve_model(args.model)

    if args.offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
        os.environ["TRANSFORMERS_OFFLINE"] = "1"

    print("Cohere Transcriber - model verification")
    print("-" * 72)
    print(f"model       : {MODEL_ID}")
    print(f"HF_HOME     : {os.environ.get('HF_HOME') or 'default (~/.cache/huggingface)'}")
    print(f"offline     : {'yes' if args.offline else 'no'}")

    stage(1, "Cache before the run")
    show_cache()

    stage(2, "Download")
    if args.download:
        download_only()
    else:
        print("       performed by the loader in stage 3")

    if not args.download:
        stage(3, "Load the model and transcribe a known sample")
        load_and_transcribe()

        stage(4, "Cache after the run")
        show_cache()

        stage(5, "Offline check")
        print("       run this command to prove no network is needed:")
        print(f"       HF_HUB_OFFLINE=1 python {Path(__file__).as_posix()} --offline")
    return 0


if __name__ == "__main__":
    sys.exit(main())
