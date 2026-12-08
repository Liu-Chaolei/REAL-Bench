"""Unit tests for voice usage records and aggregation.

No network access: provider payloads are synthetic fixtures matching each
provider's wire format.
"""

from realbench.adapters.nova.events import NovaUsageEvent, parse_nova_event
from realbench.data_model.usage import UsageRecord, aggregate_usage

# =============================================================================
# Parsing: provider payloads -> UsageRecord
# =============================================================================


class TestOpenAIStyleParsing:
    """OpenAI realtime usage dicts (also Qwen / xAI wire format)."""

    OPENAI_USAGE = {
        "total_tokens": 1500,
        "input_tokens": 1000,
        "output_tokens": 500,
        "input_token_details": {
            "text_tokens": 300,
            "audio_tokens": 700,
            "cached_tokens": 200,
            "cached_tokens_details": {"text_tokens": 150, "audio_tokens": 50},
        },
        "output_token_details": {"text_tokens": 100, "audio_tokens": 400},
    }

    def test_ga_payload(self):
        record = UsageRecord.from_openai_realtime_usage(
            self.OPENAI_USAGE,
            provider="openai",
            model="gpt-realtime-1.5",
            scope_id="resp_1",
        )
        assert record.provider == "openai"
        assert record.component == "realtime"
        assert record.semantics == "delta"
        assert record.input_tokens == 1000
        assert record.output_tokens == 500
        assert record.input_text_tokens == 300
        assert record.input_audio_tokens == 700
        assert record.input_cached_tokens == 200
        assert record.input_cached_text_tokens == 150
        assert record.input_cached_audio_tokens == 50
        assert record.output_text_tokens == 100
        assert record.output_audio_tokens == 400
        assert record.raw == self.OPENAI_USAGE

    def test_plural_details_spelling(self):
        """DashScope/older APIs use input_tokens_details (plural)."""
        usage = {
            "input_tokens": 100,
            "output_tokens": 20,
            "input_tokens_details": {"text_tokens": 40, "audio_tokens": 60},
            "output_tokens_details": {"text_tokens": 5, "audio_tokens": 15},
        }
        record = UsageRecord.from_openai_realtime_usage(
            usage, provider="qwen", model="qwen3-omni-flash-realtime"
        )
        assert record.input_text_tokens == 40
        assert record.input_audio_tokens == 60
        assert record.output_audio_tokens == 15

    def test_missing_details(self):
        record = UsageRecord.from_openai_realtime_usage(
            {"input_tokens": 10, "output_tokens": 5},
            provider="xai",
            model="xai-realtime",
        )
        assert record.input_tokens == 10
        assert record.input_text_tokens is None


class TestGeminiParsing:
    def test_modality_details(self):
        record = UsageRecord.from_gemini_usage_metadata(
            model="gemini-3.1-flash-live-preview",
            prompt_token_count=1000,
            response_token_count=200,
            thoughts_token_count=30,
            prompt_tokens_details=[
                {"modality": "TEXT", "token_count": 400},
                {"modality": "AUDIO", "token_count": 600},
            ],
            response_tokens_details=[
                {"modality": "TEXT", "token_count": 50},
                {"modality": "AUDIO", "token_count": 150},
            ],
        )
        assert record.provider == "gemini"
        assert record.input_text_tokens == 400
        assert record.input_audio_tokens == 600
        # thoughts are billed as text output
        assert record.output_text_tokens == 50 + 30
        assert record.output_audio_tokens == 150
        assert record.output_tokens == 230

    def test_enum_repr_modality_normalized(self):
        record = UsageRecord.from_gemini_usage_metadata(
            model="m",
            prompt_tokens_details=[
                {"modality": "MediaModality.AUDIO", "token_count": 10}
            ],
        )
        assert record.input_audio_tokens == 10


class TestNovaParsing:
    WIRE_EVENT = {
        "event": {
            "usageEvent": {
                "completionId": "comp-1",
                "sessionId": "sess-1",
                "promptName": "p",
                "totalInputTokens": 500,
                "totalOutputTokens": 300,
                "totalTokens": 800,
                "details": {
                    "delta": {"input": {"speechTokens": 5, "textTokens": 1}},
                    "total": {
                        "input": {"speechTokens": 450, "textTokens": 50},
                        "output": {"speechTokens": 250, "textTokens": 50},
                    },
                },
            }
        }
    }

    def test_camelcase_wire_parsing(self):
        """Regression: camelCase fields were silently dropped (extra=ignore)."""
        event = parse_nova_event(self.WIRE_EVENT)
        assert isinstance(event, NovaUsageEvent)
        assert event.completion_id == "comp-1"
        assert event.total_input_tokens == 500
        assert event.total_output_tokens == 300
        assert event.details["total"]["input"]["speechTokens"] == 450

    def test_usage_record_is_cumulative(self):
        event = parse_nova_event(self.WIRE_EVENT)
        record = UsageRecord.from_nova_usage_event(
            model="amazon.nova-2-sonic-v1:0",
            completion_id=event.completion_id,
            total_input_tokens=event.total_input_tokens,
            total_output_tokens=event.total_output_tokens,
            details=event.details,
        )
        assert record.semantics == "cumulative"
        assert record.scope_id == "comp-1"
        assert record.input_audio_tokens == 450
        assert record.input_text_tokens == 50
        assert record.output_audio_tokens == 250


# =============================================================================
# Aggregation
# =============================================================================


class TestAggregation:
    def _delta(self, n, **kw):
        defaults = dict(provider="openai", model="m", component="realtime")
        defaults.update(kw)
        return UsageRecord(input_tokens=n, semantics="delta", **defaults)

    def _cumulative(self, n, scope, **kw):
        defaults = dict(provider="nova", model="m", component="realtime")
        defaults.update(kw)
        return UsageRecord(
            input_tokens=n, semantics="cumulative", scope_id=scope, **defaults
        )

    def test_delta_records_sum(self):
        result = aggregate_usage([self._delta(10), self._delta(20)])
        assert len(result) == 1
        assert result[0].input_tokens == 30

    def test_cumulative_last_wins_per_scope(self):
        records = [
            self._cumulative(100, "c1"),
            self._cumulative(250, "c1"),  # running total, supersedes 100
            self._cumulative(40, "c2"),
        ]
        result = aggregate_usage(records)
        assert len(result) == 1
        assert result[0].input_tokens == 250 + 40
        assert result[0].semantics == "delta"

    def test_groups_by_provider_model_component(self):
        records = [
            self._delta(10),
            self._delta(5, component="llm"),
            self._delta(7, provider="deepgram", component="stt"),
        ]
        result = aggregate_usage(records)
        assert len(result) == 3

    def test_billable_grouped_separately(self):
        records = [
            self._delta(10, provider="xai", billable=False),
            UsageRecord(
                provider="xai",
                model="m",
                component="realtime",
                semantics="cumulative",
                scope_id="s1",
                audio_input_seconds=60.0,
            ),
        ]
        result = aggregate_usage(records)
        assert len(result) == 2
        billables = {r.billable for r in result}
        assert billables == {True, False}

    def test_none_meters_stay_none(self):
        result = aggregate_usage([self._delta(10)])
        assert result[0].characters is None
        assert result[0].audio_input_seconds is None
