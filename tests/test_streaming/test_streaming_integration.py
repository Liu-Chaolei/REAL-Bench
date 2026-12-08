import pytest

from realbench import LLMAgent, Orchestrator, UserSimulator
from realbench.data_model.message import AssistantMessage, UserMessage
from realbench.orchestrator.full_duplex_orchestrator import FullDuplexOrchestrator
from realbench.orchestrator.modes import CommunicationMode


class TestBackwardCompatibility:
    """Test that existing code continues to work unchanged."""

    def test_orchestrator_defaults_to_half_duplex(self, mock_setup):
        """Verify orchestrator defaults to HALF_DUPLEX mode for backward compatibility."""
        agent, user, env, task = mock_setup

        orchestrator = Orchestrator(
            domain="gaia2",
            agent=agent,
            user=user,
            environment=env,
            task=task,
        )

        assert orchestrator.mode == CommunicationMode.HALF_DUPLEX

    def test_existing_message_creation_works(self):
        """Verify old message creation still works."""
        # Old code should work unchanged
        msg = UserMessage(role="user", content="Hello")
        assert msg.content == "Hello"
        assert msg.role == "user"

        # New fields should have defaults
        assert msg.chunk_id is None
        assert msg.is_final_chunk

    def test_message_has_text_content_still_works(self):
        """Verify has_text_content() method still works as before."""
        msg1 = UserMessage(role="user", content="Hello")
        assert msg1.has_text_content()

        msg2 = UserMessage(role="user", content="")
        assert not msg2.has_text_content()

        msg3 = UserMessage(role="user", content=None)
        assert not msg3.has_text_content()


class TestCommunicationModes:
    """Test communication mode selection and validation."""

    def test_half_duplex_mode_with_regular_agent(self, mock_setup):
        """Regular agents work in HALF_DUPLEX mode."""
        agent, user, env, task = mock_setup

        orchestrator = Orchestrator(
            domain="gaia2",
            agent=agent,
            user=user,
            environment=env,
            task=task,
        )

        assert orchestrator.mode == CommunicationMode.HALF_DUPLEX

    def test_full_duplex_requires_streaming_agent(self, mock_setup):
        """FullDuplexOrchestrator requires streaming-capable agent."""
        agent, user, env, task = mock_setup

        with pytest.raises(ValueError, match="get_next_chunk"):
            FullDuplexOrchestrator(
                domain="gaia2",
                agent=agent,  # Regular agent doesn't have get_next_chunk
                user=user,
                environment=env,
                task=task,
            )

    def test_full_duplex_requires_streaming_user(self, mock_setup):
        """FullDuplexOrchestrator requires a streaming-capable user."""
        _, user, env, task = mock_setup

        # Create a minimal mock that satisfies FullDuplexAgent's interface
        class _MockStreamingAgent:
            def get_next_chunk(self, state, chunk):
                pass

            def get_init_state(self, message_history=None):
                pass

        with pytest.raises(ValueError, match="get_next_chunk"):
            FullDuplexOrchestrator(
                domain="gaia2",
                agent=_MockStreamingAgent(),
                user=user,  # Regular user doesn't have get_next_chunk
                environment=env,
                task=task,
            )


class TestMessageEnhancements:
    """Test message model enhancements for streaming."""

    def test_message_chunking_fields(self):
        """Test chunk-related fields."""
        chunk = AssistantMessage(
            role="assistant",
            content="First chunk",
            chunk_id=0,
            is_final_chunk=False,
        )

        assert chunk.chunk_id == 0
        assert not chunk.is_final_chunk


# Fixtures


@pytest.fixture
def mock_setup():
    """Set up local orchestrator components on a Gaia2 task."""
    from realbench.domains.gaia2.environment import get_environment, get_tasks

    task = get_tasks("base")[0]
    env = get_environment(task=task)
    try:
        agent = LLMAgent(
            tools=env.get_tools(),
            domain_policy="Test domain policy",
            llm="gpt-4",
        )
        user = UserSimulator(instructions="Test user", llm="gpt-4")
        yield agent, user, env, task
    finally:
        env.close()
