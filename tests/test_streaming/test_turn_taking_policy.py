"""Tests for streaming speech and turn-taking decisions."""

from types import SimpleNamespace

import pytest

from realbench.agent.base.streaming import (
    StreamingState,
    basic_turn_taking_policy,
)
from realbench.data_model.message import AssistantMessage, UserMessage
from realbench.orchestrator.full_duplex_orchestrator import FullDuplexOrchestrator


def _make_state(
    output_queue_size: int = 0,
    input_buffer_speech_ticks: int = 0,
    time_since_last_talk: int = 0,
    time_since_last_other_talk: int = 0,
) -> StreamingState:
    """Build a StreamingState with the given overlap/timing configuration."""
    output_queue = [
        AssistantMessage(role="assistant", content=f"chunk_{i}", contains_speech=True)
        for i in range(output_queue_size)
    ]

    input_buffer = [
        UserMessage(role="user", content=f"speech_{i}", contains_speech=True)
        for i in range(input_buffer_speech_ticks)
    ]

    return StreamingState(
        output_streaming_queue=output_queue,
        input_turn_taking_buffer=input_buffer,
        time_since_last_talk=time_since_last_talk,
        time_since_last_other_talk=time_since_last_other_talk,
    )


class TestBasicTurnTakingActions:
    """Smoke tests for basic turn-taking action selection."""

    def test_wait_when_not_talking_and_below_threshold(self):
        """When not talking and other hasn't spoken long enough, wait."""
        state = _make_state(
            time_since_last_other_talk=0,
            time_since_last_talk=0,
        )

        action, _ = basic_turn_taking_policy(
            state,
            wait_to_respond_threshold_other=5,
            wait_to_respond_threshold_self=5,
        )
        assert action == "wait"

    def test_generate_when_thresholds_met(self):
        """When both wait thresholds are met, generate a message."""
        state = _make_state(
            input_buffer_speech_ticks=3,
            time_since_last_other_talk=10,
            time_since_last_talk=10,
        )

        action, _ = basic_turn_taking_policy(
            state,
            wait_to_respond_threshold_other=2,
            wait_to_respond_threshold_self=2,
        )
        assert action == "generate_message"

    def test_keep_talking_when_no_interruption(self):
        """When talking and other is silent, keep talking."""
        state = _make_state(
            output_queue_size=3,
        )

        action, _ = basic_turn_taking_policy(state)
        assert action == "keep_talking"


class TestCurrentSpeechTurnTaking:
    """Current speech drives decisions; historical speech stays in evidence."""

    @pytest.mark.parametrize("speech_ticks", [5, 7, 9])
    def test_0760_speech_ending_does_not_stop_active_user(self, speech_ticks):
        state = _make_state(
            output_queue_size=3,
            input_buffer_speech_ticks=speech_ticks,
        )
        state.input_turn_taking_buffer[-1].raw_data = {"speaking_now": False}
        before = state.model_dump()

        assert state.input_ongoing_speech_duration() == 0
        assert state.input_total_speech_duration() == speech_ticks
        assert basic_turn_taking_policy(state)[0] == "keep_talking"
        assert state.model_dump() == before

    def test_pause_then_new_agent_speech_keeps_the_user_talking(self):
        state = _make_state(
            output_queue_size=3,
            input_buffer_speech_ticks=9,
        )
        state.input_turn_taking_buffer[-1].raw_data = {"speaking_now": False}
        assert basic_turn_taking_policy(state)[0] == "keep_talking"
        for count in range(1, 6):
            state.update_input_turn_taking_buffer(
                UserMessage(
                    role="user", contains_speech=True, raw_data={"speaking_now": True}
                )
            )
            assert state.input_ongoing_speech_duration() == count
            assert basic_turn_taking_policy(state)[0] == "keep_talking"

    @pytest.mark.parametrize("contains_speech", [False, True])
    def test_legacy_messages_without_current_state_keep_their_semantics(
        self, contains_speech
    ):
        state = _make_state(output_queue_size=3)
        state.update_input_turn_taking_buffer(
            UserMessage(
                role="user", content="Legacy reply", contains_speech=contains_speech
            )
        )
        assert state.input_ongoing_speech_duration() == int(contains_speech)
        assert state.input_total_speech_duration() == int(contains_speech)


def test_live_caller_turn_boundary_and_barge_in_signals():
    calls = []
    orchestrator = FullDuplexOrchestrator.__new__(FullDuplexOrchestrator)
    orchestrator.agent = SimpleNamespace(
        signal_caller_speech=calls.append,
        cancel_in_progress_response=lambda: calls.append("cancel"),
        has_pending_output=True,
    )
    orchestrator.current_agent_chunk = AssistantMessage(
        role="assistant", contains_speech=True
    )
    orchestrator.current_user_chunk = UserMessage(
        role="user", contains_speech=True, raw_data={"speaking_now": True}
    )
    orchestrator._caller_speech_active = False
    orchestrator._caller_quiet_ticks = 0

    orchestrator._sync_caller_speech_signal()
    orchestrator._sync_caller_speech_signal()
    orchestrator.current_user_chunk.raw_data = {"speaking_now": False}
    orchestrator._sync_caller_speech_signal()
    orchestrator._sync_caller_speech_signal()
    assert calls == [True, "cancel"]
    orchestrator._sync_caller_speech_signal()

    assert calls == [True, "cancel", False]
