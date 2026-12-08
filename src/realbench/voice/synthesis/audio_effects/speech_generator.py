# Copyright Sierra
"""Out-of-turn speech generator for voice synthesis."""

import random
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

from loguru import logger

from realbench.config import DEFAULT_TELEPHONY_RATE
from realbench.data_model.audio import AudioData
from realbench.data_model.audio_effects import UserSpeechInsert
from realbench.voice.synthesis.audio_effects.effects import apply_constant_muffling
from realbench.voice.synthesis.synthesize import synthesize_voice
from realbench.voice.utils.audio_preprocessing import resample_audio
from realbench.voice.utils.probability import poisson_should_trigger


class OutOfTurnSpeechGenerator:
    """Pre-generates out-of-turn speech (vocal tics, non-directed phrases)."""

    def __init__(
        self,
        voice_id: str,
        provider: str = "elevenlabs",
        provider_config: Optional[object] = None,
        target_sample_rate: int = DEFAULT_TELEPHONY_RATE,
        seed: int = 42,
        speech_rate: float = 0.0,
    ):
        self.voice_id = voice_id
        self.provider = provider
        self.provider_config = provider_config
        self.target_sample_rate = target_sample_rate
        self.generated_audio: dict[str, AudioData] = {}

        self.speech_rate = speech_rate
        self.trigger_rng = random.Random(seed)
        self.selection_rng = random.Random(seed + 1)
        self.items: list[UserSpeechInsert] = []

    def should_trigger(self, chunk_duration_sec: float) -> Optional[UserSpeechInsert]:
        """Check if an out-of-turn speech effect should trigger for this chunk."""
        if not self.items or self.speech_rate <= 0:
            return None

        if poisson_should_trigger(
            self.speech_rate, chunk_duration_sec, self.trigger_rng
        ):
            return self.selection_rng.choice(self.items)
        return None

    def generate_all(self, items: list[UserSpeechInsert]) -> None:
        """Generate all items concurrently. Non-directed phrases are muffled."""
        if not items:
            return

        self.items = items
        logger.info(f"OutOfTurnSpeechGenerator: loading {len(items)} items")

        with ThreadPoolExecutor(max_workers=min(len(items), 10)) as executor:
            futures = [executor.submit(self._generate_item, item) for item in items]

            for future in as_completed(futures):
                item, audio = future.result()
                if audio is not None:
                    self.generated_audio[item.text] = audio

        logger.info(
            f"OutOfTurnSpeechGenerator: loaded {len(self.generated_audio)} items"
        )

    def _generate_item(
        self, item: UserSpeechInsert
    ) -> tuple[UserSpeechInsert, Optional[AudioData]]:
        """Generate a single item."""
        try:
            audio = synthesize_voice(
                text=item.text,
                provider=self.provider,
                provider_config=self.provider_config,
            )
            if audio.format.sample_rate != self.target_sample_rate:
                audio = resample_audio(audio, self.target_sample_rate)
            if item.is_muffled:
                audio = apply_constant_muffling(audio)
            return (item, audio)
        except Exception as e:
            logger.warning(f"Failed to generate '{item.text}': {e}")
            return (item, None)

    def get_audio(self, item: UserSpeechInsert) -> Optional[AudioData]:
        """Get pre-generated audio for an item."""
        return self.generated_audio.get(item.text)

    def has_audio(self, item: UserSpeechInsert) -> bool:
        """Check if audio has been generated for an item."""
        return item.text in self.generated_audio
