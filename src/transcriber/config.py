"""Persistent configuration and text replacement rule management."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from platformdirs import user_config_dir, user_runtime_dir

from . import APP_NAME, DEFAULT_MODEL_ID
from .postprocess import PostProcessConfig

# Default overlay shortcuts. Three keys, because Alt+Space alone is the Windows window menu
# and clashes with many editors and window managers.
# Do not use Ctrl+Alt plus a letter: on Windows and Linux with an international layout that
# combination is AltGr, so the shortcut types a character instead of firing.
SHORTCUT_DEFAULTS: dict[str, str] = {
    "shortcut_toggle": "Ctrl+Alt+Space",
    "shortcut_cancel": "Ctrl+Alt+Escape",
    "shortcut_overlay": "Ctrl+Alt+H",
}

# Shortcuts written by version 0.1.0. A stored value that still equals one of these was never
# chosen by the user, so load_settings upgrades it to the new default.
LEGACY_SHORTCUT_DEFAULTS: dict[str, str] = {
    "shortcut_toggle": "Alt+Space",
    "shortcut_cancel": "Alt+Escape",
    "shortcut_overlay": "Alt+Shift+H",
}


def upgrade_legacy_shortcut(field_name: str, value: str) -> str:
    """Return the new default when value is an old default, else the value unchanged."""
    legacy = LEGACY_SHORTCUT_DEFAULTS.get(field_name)
    if legacy is not None and value.strip().lower() == legacy.lower():
        return SHORTCUT_DEFAULTS[field_name]
    return value

SUPPORTED_LANGUAGES: dict[str, str] = {
    "en": "English",
    "auto": "Auto-detect (best for clips >= 4s)",
    "ar": "Arabic",
    "de": "German",
    "el": "Greek",
    "es": "Spanish",
    "fr": "French",
    "it": "Italian",
    "ja": "Japanese",
    "ko": "Korean",
    "nl": "Dutch",
    "pl": "Polish",
    "pt": "Portuguese",
    "vi": "Vietnamese",
    "zh": "Chinese (Mandarin)",
}

MAX_IMPORT_FILE_BYTES = 2 * 1024 * 1024  # 2 MB cap for imported rule files
MAX_RULES = 2000
# Longest the overlay may hold a transcript before it clears it, in seconds.
MAX_TEXT_TIMEOUT_S = 600.0
MAX_PATTERN_LENGTH = 256


@dataclass
class ReplacementRule:
    """A single real-time text replacement override."""

    source: str
    replacement: str
    enabled: bool = True
    case_sensitive: bool = False
    whole_word: bool = True
    is_regex: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ReplacementRule:
        if not isinstance(data, dict):
            raise ValueError("Replacement rule must be a JSON object.")
        source = str(data.get("source", ""))
        replacement = str(data.get("replacement", ""))
        if not source:
            raise ValueError("Replacement rule 'source' cannot be empty.")
        if len(source) > MAX_PATTERN_LENGTH:
            raise ValueError(f"Replacement rule 'source' exceeds {MAX_PATTERN_LENGTH} characters.")
        return cls(
            source=source,
            replacement=replacement,
            enabled=bool(data.get("enabled", True)),
            case_sensitive=bool(data.get("case_sensitive", False)),
            whole_word=bool(data.get("whole_word", True)),
            is_regex=bool(data.get("is_regex", False)),
        )


def default_replacement_rules() -> list[ReplacementRule]:
    """Helpful starter overrides users can edit, toggle, or delete."""
    return [
        ReplacementRule(source="new line", replacement="\n", enabled=True, whole_word=True),
        ReplacementRule(source="new paragraph", replacement="\n\n", enabled=True, whole_word=True),
        ReplacementRule(source="cohere transcribe", replacement="Cohere Transcribe", enabled=True, whole_word=True),
    ]


@dataclass
class AppSettings:
    """Application settings persisted as JSON."""

    # Model & inference
    model_id: str = DEFAULT_MODEL_ID
    language: str = "en"
    transcript_mode: str = "clean"  # "clean" | "verbatim"
    device: str = "auto"  # "auto" | "cuda" | "mps" | "cpu"

    # Overlay global keyboard shortcuts
    hotkeys_enabled: bool = True
    shortcut_toggle: str = SHORTCUT_DEFAULTS["shortcut_toggle"]
    shortcut_cancel: str = SHORTCUT_DEFAULTS["shortcut_cancel"]
    shortcut_overlay: str = SHORTCUT_DEFAULTS["shortcut_overlay"]

    # Audio input
    microphone_name: str = ""  # Empty means system default input device

    # Text injection
    injection_method: str = "auto"  # "auto" | "paste" | "keystrokes"
    append_trailing_space: bool = True

    # Overlay UI
    overlay_x: int | None = None
    overlay_y: int | None = None
    overlay_opacity: float = 0.94
    overlay_text_timeout_s: float = 8.0  # 0 keeps the transcript until the next dictation
    hide_overlay_when_idle: bool = False
    mic_prompt_dismissed: bool = False

    # External IPC control
    ipc_port: int = 0  # 0 = ephemeral loopback port chosen automatically

    # Optional second pass through a local or hosted chat model
    postprocess: PostProcessConfig = field(default_factory=PostProcessConfig)

    # Real-time text replacement overrides
    replacements: list[ReplacementRule] = field(default_factory=default_replacement_rules)

    def validate(self) -> None:
        if not (self.model_id or "").strip():
            self.model_id = DEFAULT_MODEL_ID
        self.model_id = self.model_id.strip()
        if self.language not in SUPPORTED_LANGUAGES:
            self.language = "en"
        if self.transcript_mode not in ("clean", "verbatim"):
            self.transcript_mode = "clean"
        if self.device not in ("auto", "cuda", "mps", "cpu"):
            self.device = "auto"
        if self.injection_method not in ("auto", "paste", "keystrokes"):
            self.injection_method = "auto"
        self.overlay_opacity = max(0.4, min(1.0, float(self.overlay_opacity)))
        try:
            timeout = float(self.overlay_text_timeout_s)
        except (TypeError, ValueError):
            timeout = 8.0
        self.overlay_text_timeout_s = max(0.0, min(MAX_TEXT_TIMEOUT_S, timeout))
        if not (0 <= int(self.ipc_port) <= 65535):
            self.ipc_port = 0
        self.ipc_port = int(self.ipc_port)
        if isinstance(self.postprocess, dict):
            self.postprocess = PostProcessConfig.from_dict(self.postprocess)
        self.postprocess.validate()

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["replacements"] = [r.to_dict() for r in self.replacements]
        data["postprocess"] = self.postprocess.to_dict()
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppSettings:
        if not isinstance(data, dict):
            return cls()
        raw_rules = data.get("replacements")
        rules: list[ReplacementRule]
        if isinstance(raw_rules, list):
            rules = []
            for item in raw_rules[:MAX_RULES]:
                try:
                    rules.append(ReplacementRule.from_dict(item))
                except ValueError:
                    continue
        else:
            rules = default_replacement_rules()

        settings = cls(
            model_id=str(data.get("model_id", DEFAULT_MODEL_ID)) or DEFAULT_MODEL_ID,
            language=str(data.get("language", "en")),
            transcript_mode=str(data.get("transcript_mode", "clean")),
            device=str(data.get("device", "auto")),
            hotkeys_enabled=bool(data.get("hotkeys_enabled", True)),
            shortcut_toggle=upgrade_legacy_shortcut(
                "shortcut_toggle", str(data.get("shortcut_toggle", SHORTCUT_DEFAULTS["shortcut_toggle"]))
            ),
            shortcut_cancel=upgrade_legacy_shortcut(
                "shortcut_cancel", str(data.get("shortcut_cancel", SHORTCUT_DEFAULTS["shortcut_cancel"]))
            ),
            shortcut_overlay=upgrade_legacy_shortcut(
                "shortcut_overlay", str(data.get("shortcut_overlay", SHORTCUT_DEFAULTS["shortcut_overlay"]))
            ),
            microphone_name=str(data.get("microphone_name", "")),
            injection_method=str(data.get("injection_method", "auto")),
            append_trailing_space=bool(data.get("append_trailing_space", True)),
            overlay_x=data.get("overlay_x") if isinstance(data.get("overlay_x"), int) else None,
            overlay_y=data.get("overlay_y") if isinstance(data.get("overlay_y"), int) else None,
            overlay_opacity=float(data.get("overlay_opacity", 0.94)),
            overlay_text_timeout_s=float(data.get("overlay_text_timeout_s", 8.0)),
            hide_overlay_when_idle=bool(data.get("hide_overlay_when_idle", False)),
            mic_prompt_dismissed=bool(data.get("mic_prompt_dismissed", False)),
            ipc_port=int(data.get("ipc_port", 0)),
            postprocess=PostProcessConfig.from_dict(data.get("postprocess")),
            replacements=rules,
        )
        settings.validate()
        return settings


def get_config_dir() -> Path:
    path = Path(user_config_dir(APP_NAME))
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_runtime_dir() -> Path:
    try:
        path = Path(user_runtime_dir(APP_NAME))
    except Exception:
        path = get_config_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_settings_path() -> Path:
    return get_config_dir() / "settings.json"


def get_ipc_state_path() -> Path:
    return get_runtime_dir() / "ipc.json"


def load_settings(path: Path | None = None) -> AppSettings:
    target = path or get_settings_path()
    if not target.exists():
        return AppSettings()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        return AppSettings.from_dict(raw)
    except Exception:
        return AppSettings()


def _atomic_write_json(path: Path, payload: Any, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        if mode is not None and os.name != "nt":
            os.chmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def save_settings(settings: AppSettings, path: Path | None = None) -> Path:
    settings.validate()
    target = path or get_settings_path()
    _atomic_write_json(target, settings.to_dict())
    return target


def export_rules(rules: list[ReplacementRule], destination: Path) -> None:
    payload = {
        "version": 1,
        "replacements": [rule.to_dict() for rule in rules],
    }
    _atomic_write_json(destination, payload)


def import_rules(source_path: Path) -> list[ReplacementRule]:
    stat = source_path.stat()
    if stat.st_size > MAX_IMPORT_FILE_BYTES:
        raise ValueError(f"Rule file exceeds maximum allowed size ({MAX_IMPORT_FILE_BYTES // 1024} KB).")
    raw = json.loads(source_path.read_text(encoding="utf-8"))
    if isinstance(raw, dict) and isinstance(raw.get("replacements"), list):
        items = raw["replacements"]
    elif isinstance(raw, list):
        items = raw
    else:
        raise ValueError("Expected a JSON list of rules or an object with a 'replacements' list.")
    if len(items) > MAX_RULES:
        raise ValueError(f"Rule file exceeds maximum limit of {MAX_RULES} rules.")
    return [ReplacementRule.from_dict(item) for item in items]
