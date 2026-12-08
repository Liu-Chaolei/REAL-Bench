"""Run the canonical REAL-Bench Qwen image builder from the checkout."""

from pathlib import Path
from runpy import run_path

if __name__ == "__main__":
    builder = (
        Path(__file__).resolve().parents[1]
        / "integrations/qwen_audio_agent/build_image.py"
    )
    run_path(str(builder), run_name="__main__")
