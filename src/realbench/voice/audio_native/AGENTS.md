# AGENTS.md — src/realbench/voice/audio_native/

> See `README.md` for architecture overview and provider list.

## Rules for Working in This Directory

1. **Use the template method.** New providers should implement `_execute_tick()` and `_flush_pending_tool_results()` on the `DiscreteTimeAdapter` base class, not their own `_async_run_tick()`. The base class handles buffering, playback timing, and state.

2. **Use `StreamingTelephonyConverter`.** Audio format conversion lives in `audio_converter.py`. Don't create per-provider converter classes.

3. **Import constants from `config.py` directly.** Don't re-declare them under new names in provider code.

4. **Run the provider suite after changes.** `uv run tests/test_voice/test_audio_native/run_provider_suite.py` tests all available providers through the `DiscreteTimeAdapter` interface.

5. **Provider-specific event handling goes in `_process_event()`.** The provider's `_execute_tick()` should call `_process_event()` for each event. Populate audio chunks, tool calls, and VAD events there. The shared evaluator transcribes actual playback.

6. **LiveKit is different.** It uses a cascaded pipeline (STT→LLM→TTS) with its own `run_tick()` and doesn't use the template method. This is intentional — the interaction model is fundamentally different from WebSocket-based providers.

## File Structure

```
adapter.py              — Compatibility imports for the adapter base class and factory
audio_converter.py      — StreamingTelephonyConverter (shared, parameterized by sample rates)
tick_result.py          — TickResult and shared audio buffering
async_loop.py           — BackgroundAsyncLoop (sync/async bridge for adapters)

../../adapters/
  base.py               — DiscreteTimeAdapter base class
  registry.py           — create_adapter() factory
  <provider>/
  provider.py           — API client (WebSocket, connect, send, receive)
  events.py             — Pydantic event models + parse function
  discrete_time_adapter.py — _execute_tick, _flush_pending_tool_results, connect/disconnect
```

Provider code must be imported from `realbench.adapters`. The `adapter.py` module in
this directory exists only for saved-result and downstream import compatibility.
