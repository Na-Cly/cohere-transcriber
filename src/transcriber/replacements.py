"""Real-time text replacement engine for manual overrides."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from .config import MAX_PATTERN_LENGTH, ReplacementRule

# Heuristic guard against catastrophic nested quantifiers in user-supplied regexes.
_NESTED_QUANTIFIER_RE = re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)[+*{]")


@dataclass(frozen=True)
class AppliedOverride:
    """Records a single override substitution that occurred."""

    source: str
    matched_text: str
    replacement: str


@dataclass(frozen=True)
class ReplacementResult:
    """Result of applying manual overrides to a model transcript."""

    original_text: str
    text: str
    applied: tuple[AppliedOverride, ...] = field(default_factory=tuple)

    @property
    def changed(self) -> bool:
        return self.text != self.original_text


@dataclass(frozen=True)
class _CompiledRule:
    rule: ReplacementRule
    pattern: re.Pattern[str]


def validate_rule(rule: ReplacementRule) -> str | None:
    """Return an error message if a replacement rule is invalid, else None."""
    if not rule.source:
        return "Trigger phrase cannot be empty."
    if len(rule.source) > MAX_PATTERN_LENGTH:
        return f"Trigger phrase cannot exceed {MAX_PATTERN_LENGTH} characters."
    if rule.is_regex:
        if _NESTED_QUANTIFIER_RE.search(rule.source):
            return "Regex contains nested quantifiers which may cause slow matching."
        flags = 0 if rule.case_sensitive else re.IGNORECASE
        try:
            re.compile(rule.source, flags)
        except re.error as exc:
            return f"Invalid regex: {exc}"
    return None


def _build_literal_pattern(source: str, whole_word: bool, case_sensitive: bool) -> re.Pattern[str]:
    escaped = re.escape(source)
    if whole_word:
        prefix = r"\b" if re.match(r"^\w", source) else r"(?<!\w)"
        suffix = r"\b" if re.search(r"\w$", source) else r"(?!\w)"
        expr = f"{prefix}{escaped}{suffix}"
    else:
        expr = escaped
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(expr, flags)


class TextReplacementEngine:
    """Applies user-defined text replacements to model transcripts.

    Literal rules are compiled and sorted longest-first so multi-word phrases
    (e.g., "cohere transcribe nano") match before shorter prefixes ("cohere"),
    while preserving non-overlapping single-pass behavior across literal rules.
    Regex rules run sequentially in rule order afterward.
    """

    def __init__(self, rules: Iterable[ReplacementRule] = ()) -> None:
        self._rules: list[ReplacementRule] = []
        self._literal_rules: list[_CompiledRule] = []
        self._regex_rules: list[_CompiledRule] = []
        self.update_rules(rules)

    @property
    def rules(self) -> list[ReplacementRule]:
        return list(self._rules)

    def update_rules(self, rules: Iterable[ReplacementRule]) -> None:
        self._rules = list(rules)
        literal_compiled: list[_CompiledRule] = []
        regex_compiled: list[_CompiledRule] = []

        for rule in self._rules:
            if not rule.enabled or not rule.source:
                continue
            if validate_rule(rule) is not None:
                continue
            flags = 0 if rule.case_sensitive else re.IGNORECASE
            if rule.is_regex:
                pattern = re.compile(rule.source, flags)
                regex_compiled.append(_CompiledRule(rule=rule, pattern=pattern))
            else:
                pattern = _build_literal_pattern(rule.source, rule.whole_word, rule.case_sensitive)
                literal_compiled.append(_CompiledRule(rule=rule, pattern=pattern))

        literal_compiled.sort(key=lambda item: len(item.rule.source), reverse=True)
        self._literal_rules = literal_compiled
        self._regex_rules = regex_compiled

    def apply(self, text: str) -> ReplacementResult:
        """Apply all active overrides and return the transformed text plus match metadata."""
        if not text or (not self._literal_rules and not self._regex_rules):
            return ReplacementResult(original_text=text, text=text, applied=())

        applied: list[AppliedOverride] = []
        current = text

        if self._literal_rules:
            current = self._apply_literal_single_pass(current, applied)

        for compiled in self._regex_rules:
            def _regex_sub(match: re.Match[str], c: _CompiledRule = compiled) -> str:
                expanded = match.expand(c.rule.replacement)
                applied.append(
                    AppliedOverride(
                        source=c.rule.source,
                        matched_text=match.group(0),
                        replacement=expanded,
                    )
                )
                return expanded

            try:
                current = compiled.pattern.sub(_regex_sub, current)
            except re.error:
                continue

        if "\n" in current:
            current = re.sub(r"[ \t]+\n", "\n", current)
            current = re.sub(r"\n[ \t]+", "\n", current)

        return ReplacementResult(original_text=text, text=current, applied=tuple(applied))

    def _apply_literal_single_pass(self, text: str, applied: list[AppliedOverride]) -> str:
        candidates: list[tuple[int, int, int, _CompiledRule, str]] = []
        for priority, compiled in enumerate(self._literal_rules):
            for match in compiled.pattern.finditer(text):
                start, end = match.span()
                if start == end:
                    continue
                candidates.append((start, -(end - start), priority, compiled, match.group(0)))

        if not candidates:
            return text

        candidates.sort(key=lambda item: (item[0], item[1], item[2]))

        out_parts: list[str] = []
        cursor = 0
        for start, neg_len, _priority, compiled, matched_text in candidates:
            end = start - neg_len
            if start < cursor:
                continue
            out_parts.append(text[cursor:start])
            out_parts.append(compiled.rule.replacement)
            applied.append(
                AppliedOverride(
                    source=compiled.rule.source,
                    matched_text=matched_text,
                    replacement=compiled.rule.replacement,
                )
            )
            cursor = end

        out_parts.append(text[cursor:])
        return "".join(out_parts)
