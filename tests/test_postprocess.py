"""Tests for the optional AI cleanup pass (no sockets are opened)."""

from __future__ import annotations

import json

import pytest

from transcriber.config import AppSettings
from transcriber.postprocess import (
    DEFAULT_SYSTEM_PROMPT,
    HttpRequest,
    HttpResponse,
    PostProcessConfig,
    PostProcessor,
    rules_as_glossary,
)


class _Recorder:
    """Transport stand-in that records requests and replays canned responses."""

    def __init__(self, *responses: HttpResponse) -> None:
        self.responses = list(responses)
        self.requests: list[HttpRequest] = []

    def __call__(self, request: HttpRequest) -> HttpResponse:
        self.requests.append(request)
        if not self.responses:
            raise AssertionError("unexpected extra request")
        return self.responses.pop(0)

    def decoded(self, index: int = 0) -> dict:
        return json.loads(self.requests[index].body.decode("utf-8"))


def _openai_ok(text: str) -> HttpResponse:
    return HttpResponse(status=200, body=json.dumps({"choices": [{"message": {"content": text}}]}))


def _processor(config: PostProcessConfig, *responses: HttpResponse) -> tuple[PostProcessor, _Recorder]:
    transport = _Recorder(*responses)
    return PostProcessor(config, transport=transport), transport


def _local_config(**overrides) -> PostProcessConfig:
    config = PostProcessConfig(
        enabled=True,
        preset="local",
        base_url="http://127.0.0.1:8080/v1",
        model="local-model",
        **overrides,
    )
    config.validate()
    return config


# ---------------------------------------------------------------------------
# Request shape
# ---------------------------------------------------------------------------


def test_openai_style_posts_chat_completions_with_glossary():
    config = _local_config()
    processor, transport = _processor(config, _openai_ok("Hello there."))

    result = processor.process(
        "hello there",
        glossary=[("charik", "Czarek"), ("new line", "\n")],
    )

    request = transport.requests[0]
    assert request.url == "http://127.0.0.1:8080/v1/chat/completions"
    assert request.timeout == pytest.approx(8.0)
    body = transport.decoded()
    assert body["model"] == "local-model"
    assert body["temperature"] == 0
    assert body["stream"] is False
    assert body["max_tokens"] == 512
    assert body["messages"][0]["role"] == "system"
    assert "Czarek" in body["messages"][0]["content"]
    # Spoken-formatting rules are not spellings and must stay out of the prompt.
    assert "new line" not in body["messages"][0]["content"]
    assert body["messages"][1]["content"] == "<dictation>\nhello there\n</dictation>"
    assert "Authorization" not in request.headers
    assert result.text == "Hello there."
    assert result.changed is True
    assert result.error is None


def test_anthropic_style_uses_messages_endpoint_and_api_key_header():
    config = PostProcessConfig(
        enabled=True,
        preset="anthropic",
        style="anthropic",
        base_url="https://api.anthropic.com/v1",
        model="claude-sonnet-4-5",
        api_key="sk-ant-test",
    )
    config.validate()
    response = HttpResponse(
        status=200,
        body=json.dumps({"content": [{"type": "text", "text": "Clean sentence."}]}),
    )
    processor, transport = _processor(config, response)

    result = processor.process("clean sentence")

    request = transport.requests[0]
    assert request.url == "https://api.anthropic.com/v1/messages"
    assert request.headers["x-api-key"] == "sk-ant-test"
    assert request.headers["anthropic-version"] == "2023-06-01"
    body = transport.decoded()
    assert body["system"] == DEFAULT_SYSTEM_PROMPT
    assert body["max_tokens"] == 512
    assert body["messages"] == [{"role": "user", "content": "<dictation>\nclean sentence\n</dictation>"}]
    assert result.text == "Clean sentence."


def test_env_var_key_wins_over_stored_key(monkeypatch):
    monkeypatch.setenv("MY_TEST_KEY", "from-env")
    config = PostProcessConfig(
        enabled=True,
        base_url="https://api.openai.com/v1",
        model="gpt-4.1-mini",
        api_key="stored-key",
        api_key_env="MY_TEST_KEY",
    )
    config.validate()
    processor, transport = _processor(config, _openai_ok("ok"))
    processor.process("ok")
    assert transport.requests[0].headers["Authorization"] == "Bearer from-env"


def test_retries_with_minimal_payload_when_provider_rejects_sampling_fields():
    config = _local_config()
    rejection = HttpResponse(
        status=400,
        body=json.dumps({"error": {"message": "Unsupported parameter: 'temperature'"}}),
    )
    processor, transport = _processor(config, rejection, _openai_ok("Fixed text."))

    result = processor.process("fixed text")

    assert len(transport.requests) == 2
    retry_body = transport.decoded(1)
    assert "temperature" not in retry_body
    assert "max_tokens" not in retry_body
    assert retry_body["messages"] == transport.decoded(0)["messages"]
    assert result.text == "Fixed text."
    assert result.error is None


# ---------------------------------------------------------------------------
# Failure handling: the raw transcript must always survive
# ---------------------------------------------------------------------------


def test_server_error_returns_raw_text_with_reason():
    config = _local_config()
    processor, transport = _processor(
        config,
        HttpResponse(status=500, body=json.dumps({"error": {"message": "boom"}})),
    )

    result = processor.process("keep me")

    assert len(transport.requests) == 1
    assert result.text == "keep me"
    assert result.changed is False
    assert "HTTP 500" in (result.error or "")
    assert "boom" in (result.error or "")


def test_transport_exception_returns_raw_text():
    config = _local_config()

    def _boom(_request: HttpRequest) -> HttpResponse:
        raise TimeoutError("timed out")

    processor = PostProcessor(config, transport=_boom)
    result = processor.process("still here")

    assert result.text == "still here"
    assert "Request failed" in (result.error or "")


def test_empty_response_returns_raw_text():
    config = _local_config()
    processor, _ = _processor(config, _openai_ok("   "))
    result = processor.process("nothing back")
    assert result.text == "nothing back"
    assert result.error == "Endpoint returned no text."


def test_answer_instead_of_cleanup_is_rejected():
    config = _local_config()
    long_answer = (
        "Great question! Here is a detailed explanation of why releasing on Thursday is better: "
        "1. The team is unavailable Friday. 2. Testing needs another day. 3. Marketing copy is late. "
        "Let me know if you want me to draft the announcement as well."
    )
    processor, _ = _processor(config, _openai_ok(long_answer))
    result = processor.process("so um i think we should move the release to friday")
    assert result.text == "so um i think we should move the release to friday"
    assert "implausible" in (result.error or "")


def test_summarised_output_is_rejected():
    config = _local_config()
    processor, _ = _processor(config, _openai_ok("Release moved Thursday."))
    source = (
        "so um i think we should move the release to friday no wait thursday and uh let me know "
        "if that works for you because i want to give qa enough time to sign off on the payments flow"
    )
    result = processor.process(source)
    assert result.text == source
    assert result.error is not None


def test_disabled_processor_makes_no_request():
    config = _local_config()
    config.enabled = False
    transport = _Recorder()
    processor = PostProcessor(config, transport=transport)

    result = processor.process("untouched")

    assert transport.requests == []
    assert result.text == "untouched"
    assert result.skipped == "disabled"


def test_unconfigured_endpoint_is_reported_without_request():
    config = PostProcessConfig(enabled=True, base_url="", model="")
    config.validate()
    transport = _Recorder()
    processor = PostProcessor(config, transport=transport)

    result = processor.process("hello")

    assert transport.requests == []
    assert result.text == "hello"
    assert "No endpoint URL set" in (result.error or "")


def test_long_input_is_skipped():
    config = _local_config()
    transport = _Recorder()
    processor = PostProcessor(config, transport=transport)
    result = processor.process("word " * 5000)
    assert transport.requests == []
    assert result.skipped == "too long"


# ---------------------------------------------------------------------------
# Output hygiene
# ---------------------------------------------------------------------------


def test_wrapping_tags_and_quotes_are_unwrapped():
    config = _local_config()
    processor, _ = _processor(
        config,
        _openai_ok('<dictation>\n"Hello, Czarek."\n</dictation>'),
    )
    result = processor.process("hello charik")
    assert result.text == "Hello, Czarek."


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


def test_config_validation_clamps_and_defaults():
    config = PostProcessConfig(timeout_s=999, max_output_tokens=99999, style="nonsense", preset="nope")
    config.validate()
    assert config.timeout_s == 60.0
    assert config.max_output_tokens == 4096
    assert config.style == "openai"
    assert config.preset == "custom"

    low = PostProcessConfig(timeout_s=0.01, max_output_tokens=-5)
    low.validate()
    assert low.timeout_s == 1.0
    assert low.max_output_tokens == 0


def test_config_round_trip_through_settings(tmp_path):
    settings = AppSettings()
    settings.postprocess = PostProcessConfig(
        enabled=True,
        preset="openai",
        base_url="https://api.openai.com/v1",
        model="gpt-4.1-mini",
        api_key_env="OPENAI_API_KEY",
        timeout_s=5.0,
        max_output_tokens=256,
        include_rules_as_glossary=False,
        system_prompt="custom prompt",
    )
    payload = settings.to_dict()
    restored = AppSettings.from_dict(payload)
    assert restored.postprocess.enabled is True
    assert restored.postprocess.model == "gpt-4.1-mini"
    assert restored.postprocess.timeout_s == pytest.approx(5.0)
    assert restored.postprocess.include_rules_as_glossary is False
    assert restored.postprocess.system_prompt == "custom prompt"


def test_legacy_settings_without_postprocess_key_still_load():
    restored = AppSettings.from_dict({"language": "de", "replacements": []})
    assert restored.language == "de"
    assert restored.postprocess.enabled is False
    assert restored.postprocess.system_prompt == DEFAULT_SYSTEM_PROMPT


def test_readiness_requires_key_only_for_hosted_presets():
    hosted = PostProcessConfig(enabled=True, preset="openai", base_url="https://api.openai.com/v1", model="gpt-4.1-mini")
    hosted.validate()
    ready, reason = hosted.readiness()
    assert ready is False
    assert "OPENAI_API_KEY" in reason

    local = _local_config()
    assert local.readiness() == (True, "")
    assert local.is_loopback is True

    remote_no_key = PostProcessConfig(
        enabled=True,
        preset="custom",
        base_url="http://ai-box.example.net:8080/v1",
        model="qwen",
    )
    remote_no_key.validate()
    assert remote_no_key.readiness() == (True, "")
    assert remote_no_key.is_loopback is False


def test_glossary_ignores_regex_and_disabled_rules():
    from transcriber.config import ReplacementRule

    rules = [
        ReplacementRule(source="charik", replacement="Czarek"),
        ReplacementRule(source="mikola", replacement="Mykola", enabled=False),
        ReplacementRule(source=r"char+ik", replacement="Czarek", is_regex=True),
    ]
    assert rules_as_glossary(rules) == [("charik", "Czarek")]

    config = _local_config(include_rules_as_glossary=False)
    processor, _ = _processor(config, _openai_ok("ok"))
    processor.process("ok", glossary=[("charik", "Czarek")])
    assert "Czarek" not in processor.build_messages("ok", glossary=[("charik", "Czarek")])[0]["content"]
