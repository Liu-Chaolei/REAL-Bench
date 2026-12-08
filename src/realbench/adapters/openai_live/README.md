# OpenAI Live

Select `openai_live` for the GPT-Live-1 WebSocket protocol. The Provider sends
the spoken frontend instructions in `session.start` and the domain policy and
tool schemas in `delegation.responses`. The Adapter executes against the shared
media clock. The runner's PlaybackObserver transcribes the audio presented to
the caller.

Set `OPENAI_LIVE_API_KEY` for the Live gateway. It defaults to `OPENAI_API_KEY`.
Set `OPENAI_LIVE_BASE_URL` to the gateway base URL. The Provider appends
`/v1/live/sessions` and passes the frontend model in the query when a gateway
override is set. The default endpoint is `wss://api.openai.com/v1/live/sessions`.

```bash
UV_FROZEN=1 uv run realbench run --domain gaia2 --audio-native \
  --audio-native-provider openai_live --saasr-config /path/to/runtime.local.json \
  --num-tasks 3 --max-concurrency 1
```

The defaults are frontend `gpt-live-1`, backend `gpt-5.6-terra`, backend
reasoning and verbosity `low`, 1000 maximum backend output tokens, and the
`marin` voice. Live runs enable audio taps and use zero task retries by default.
Use `--live-config` with a JSON file to override backend and prompt settings.
