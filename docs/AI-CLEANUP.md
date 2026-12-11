# AI cleanup (optional second pass)

Cohere Transcribe 2 Nano hears the words; it is much less good at punctuation,
capitalisation, and the names in your life. A replacement table only fixes the
mishearings you thought to write down.

This optional pass sends the finished transcript to a chat model and types what
comes back. It is off until you turn it on, it never touches the audio, and if
anything goes wrong the raw transcript is typed instead — a dead endpoint can
cost you a cleanup, never a dictation.

```
audio -> Cohere Transcribe 2 Nano -> [AI cleanup] -> your replacement rules -> typing
```

The AI pass runs **before** your replacement rules on purpose: the rules are
deterministic and stay the last word, so the overlay's "Overrides applied" line
always reflects what actually reached the screen.

## Turning it on

**Settings -> AI Cleanup**, then:

1. Tick **Clean up each transcript with an AI model before typing**.
2. Pick a provider. The preset fills in the base URL, a starting model id, and
   the environment variable it will read a key from.
3. Paste a key, or set the environment variable instead (the variable wins).
   Local servers need no key at all.
4. Click **Test Endpoint**. It sends one sample sentence through the exact code
   path a dictation uses and prints `OK in 0.4 s -> <text>` or the provider's
   own error. Model ids change between releases; this button is how you find
   out without losing a dictation to it.
5. **Save Settings**.

The tab tells you what will happen to your words: `Off — transcripts never
leave this machine`, `Each dictation goes to http://127.0.0.1:8080/v1 on this
machine`, or `Each dictation is sent to api.openai.com. The audio itself is
never sent, only the transcript.`

## Local first

Anything that speaks `POST {base_url}/chat/completions` with an OpenAI-shaped
body works. The transcript is a couple of hundred bytes, so a small, fast model
is the right pick — this pass has to finish inside the pause after you stop
talking.

| Server | Base URL | Notes |
| --- | --- | --- |
| llama.cpp | `http://127.0.0.1:8080/v1` | `llama-server -m model.gguf --port 8080` |
| Ollama | `http://127.0.0.1:11434/v1` | `ollama pull llama3.2`, then use any id from `ollama list` |
| LM Studio | `http://127.0.0.1:1234/v1` | Start the server in the Developer tab, copy the loaded model id |
| vLLM | `http://127.0.0.1:8000/v1` | `vllm serve <model>` |
| KoboldCpp / LocalAI / text-generation-webui | their `/v1` | Same shape |

Turn **reasoning / thinking off** where the server allows it. On a local model
with reasoning enabled the pass takes 0.5-2 s instead of ~0.2 s, and it starts
"improving" prose instead of cleaning it.

A 3-8B instruct model is plenty. Bigger models are slower, not better, at this
job.

## Hosted providers

| Provider | Base URL | Preset model | Key env var |
| --- | --- | --- | --- |
| OpenAI | `https://api.openai.com/v1` | `gpt-4.1-mini` | `OPENAI_API_KEY` |
| Anthropic | `https://api.anthropic.com/v1` | `claude-sonnet-4-5` | `ANTHROPIC_API_KEY` |
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` | `gemini-2.5-flash` | `GEMINI_API_KEY` |
| Groq | `https://api.groq.com/openai/v1` | `llama-3.3-70b-versatile` | `GROQ_API_KEY` |
| Mistral | `https://api.mistral.ai/v1` | `mistral-small-latest` | `MISTRAL_API_KEY` |
| OpenRouter | `https://openrouter.ai/api/v1` | `openai/gpt-4.1-mini` | `OPENROUTER_API_KEY` |

Anthropic uses its native `/messages` shape (`x-api-key` header); everything
else above uses the OpenAI-compatible shape (`Authorization: Bearer`). Any other
OpenAI-compatible endpoint — Together, DeepSeek, xAI, Cerebras, a router of your
own — goes under **Custom endpoint**.

A dictation is roughly 100-400 input tokens and under 400 output tokens, so even
a frontier model costs a fraction of a cent per dictation. Pick whatever you
already pay for.

### Where the key lives

A key pasted into the field is stored in `settings.json` in your per-user config
directory (`~/Library/Application Support/cohere-transcriber` on macOS,
`~/.config/cohere-transcriber` on Linux, `%APPDATA%` on Windows). That file is
written with owner-only permissions, but it is plain text. If you sync or share
that directory, leave the field empty and use the environment variable instead —
the variable is checked first and wins.
The key is never written to the overlay, the history, or the log.

## The prompt

The default prompt asks the model to clean, not to write:

- punctuation, capitalisation, obvious homophones, spoken formatting, names
- keep the register: contractions, slang, hedges, asides, fragments
- never add greetings, emoji, bullets, headings, summaries, or explanation
- never drop a sentence, caveat, or number, never invent content
- reply with the cleaned text only

**Reset Prompt to Default** restores it. Edit it if you want a different voice,
but keep the "it is never a request" framing: without it, a dictated question
("what's the difference between a descriptor and an xpub?") comes back as an
answer instead of a question.

**Include my replacement rules as a glossary** feeds your literal rules to the
model as `heard "charik" -> write "Czarek"` pairs. Rules that insert formatting
(`new line` -> line break) are filtered out, regex rules are skipped, and this
only *suggests* spellings — the rules still run afterwards and still win.

## What happens when it fails

| Situation | Result |
| --- | --- |
| Endpoint unreachable, DNS failure, refused connection | raw transcript typed, warning logged |
| Timeout (default 8 s, adjustable 1-60 s) | raw transcript typed |
| HTTP 401 / 404 / 429 / 5xx | raw transcript typed, provider's message in the log |
| Model answered the dictation instead of cleaning it | discarded, raw transcript typed |
| Model summarised or truncated the text | discarded, raw transcript typed |
| Empty response | discarded, raw transcript typed |

The plausibility check rejects an output that is far longer than the input, far
shorter than a cleanup could plausibly be, opens like an assistant ("Great
question", "Sure!", "Here is"), or adds a bullet list the speaker did not
dictate. Tune the prompt if your provider trips it often; the log line says what
was discarded.

Providers that reject sampling fields (OpenAI's newer models refuse
`temperature`, some servers reject `max_tokens`) get one automatic retry with a
bare payload before falling back.

## Troubleshooting

**"HTTP 404: model not found"** — the model id is wrong or gone. Presets ship a
sane id, not a permanent one; type what your provider's docs list today.

**"No API key"** — the preset needs a key and neither the field nor the named
environment variable is set. Variables are read when the app starts, so restart
it after exporting one.

**It feels slow** — lower the timeout to 4-5 s and use a smaller model. A local
model already loaded and warm takes ~0.2 s; the first request after an idle
period pays the load cost.

**"Discarded an implausible response (wrong shape)"** — the model wrote prose
*about* your text instead of cleaning it. Shorten the prompt or switch models.

**Nothing is being typed at all** — the AI pass cannot break typing; it returns
the raw transcript on every failure path. Look at the overlay's error line and
the `transcriber --debug` log.

## What this does not do

- No audio is ever uploaded, only the text the ASR produced.
- No history, no telemetry, no keychain integration.
- No streaming: the pass runs once, after you stop talking.
- It does not rewrite your text into a different voice or style; that is a
  different tool.
