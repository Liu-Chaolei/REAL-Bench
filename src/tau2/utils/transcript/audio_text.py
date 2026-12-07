"""Utility functions for audio script gold processing.

These functions handle the marked-up audio_script_gold format used for tracking
which audio chunks were received during streaming.

Format:
- Original chunk:  <message uuid="..." active="0"><chunk id=0>A</chunk><chunk id=1>B</chunk></message>
- Merged result:   <message uuid="..." active="0,2"><chunk id=0>A</chunk><chunk id=1>B</chunk><chunk id=2>C</chunk></message>

The 'active' attribute contains a comma-separated list of chunk IDs that were received.
All chunks remain tagged in the template; missing chunks are identified by comparing
the 'active' list to all <chunk id=N> tags.
"""

import re


def extract_message_uuid(script_gold: str | None) -> str | None:
    """Extract the message UUID from a marked audio_script_gold string.

    Args:
        script_gold: The marked audio_script_gold string in format:
            <message uuid="..." active="...">...</message>

    Returns:
        The UUID string if found, None otherwise.
    """
    if not script_gold:
        return None
    match = re.search(r'<message uuid="([^"]+)"', script_gold)
    return match.group(1) if match else None


def extract_active_chunk_ids(script_gold: str) -> set[int]:
    """Extract the active (received) chunk IDs from a script_gold string.

    The 'active' attribute contains a comma-separated list of chunk IDs
    that were received.

    Args:
        script_gold: The audio_script_gold string to parse.

    Returns:
        Set of chunk IDs that were received, or empty set if no active attribute.
    """
    match = re.search(r'active="([^"]+)"', script_gold)
    if not match:
        return set()
    active_str = match.group(1)
    return {int(x) for x in active_str.split(",") if x}


def extract_all_chunk_ids(script_gold: str) -> set[int]:
    """Extract all chunk IDs from the template (both received and missing).

    Args:
        script_gold: The audio_script_gold string to parse.

    Returns:
        Set of all chunk IDs in the template.
    """
    return {int(m.group(1)) for m in re.finditer(r"<chunk id=(\d+)>", script_gold)}


def extract_delivered_text(script_gold: str) -> tuple[str, bool]:
    """Plain delivered text plus whether the template contains undelivered chunks.

    Streaming voice runs store ``audio_script_gold`` as a marked-up template —
    ``<message uuid=".." active="0,1"><chunk id=0>..</chunk>..</message>`` — where
    ``active`` lists the chunks whose audio was actually emitted. Downstream
    consumers receive plain text from delivered chunks only, excluding text
    that never aired.

    The second return value is True when any template chunk was undelivered.
    This is a delivery signal; it does not establish that the caller caused an
    interruption. Plain-text golds from non-streaming synthesis or older runs
    pass through unchanged.
    """
    if "<chunk id=" not in script_gold:
        return script_gold, False

    # Chunk ids restart at 0 per <message> block (merged golds may hold several
    # messages), so parse each block independently.
    blocks = re.findall(r"<message .*?</message>", script_gold, flags=re.DOTALL) or [
        script_gold
    ]
    delivered_parts: list[str] = []
    interrupted = False
    for block in blocks:
        active = extract_active_chunk_ids(block)
        all_ids = extract_all_chunk_ids(block)
        # Chunks split text mid-word (character-level), so join within a block
        # with no separator; blocks are distinct utterances, joined with a space.
        delivered_parts.append(
            "".join(
                text for cid, text in extract_chunks_with_text(block) if cid in active
            )
        )
        interrupted = interrupted or bool(all_ids - active)
    return " ".join(part for part in delivered_parts if part), interrupted


def merge_audio_script_gold(script_golds: list[str | None]) -> str | None:
    """Merge multiple audio_script_gold strings, handling multiple messages.

    Combine active chunk IDs only within the same UUID and text template.
    Older SAASR recordings reuse a playback UUID across sentence templates,
    each with its own chunk IDs. Keep these as separate message blocks, in
    first-delivery order. Already-merged inputs are parsed block by block.

    Format:
        <message uuid="..." active="0,1,2"><chunk id=0>A</chunk><chunk id=1>B</chunk><chunk id=2>C</chunk></message>

    Example:
        Input 1 (chunk 0): <message uuid="x" active="0"><chunk id=0>A</chunk><chunk id=1>B</chunk></message>
        Input 2 (chunk 1): <message uuid="x" active="1"><chunk id=0>A</chunk><chunk id=1>B</chunk></message>
        Merged output:     <message uuid="x" active="0,1"><chunk id=0>A</chunk><chunk id=1>B</chunk></message>

    Args:
        script_golds: List of audio_script_gold strings to merge.

    Returns:
        Merged audio_script_gold with combined active list, or None if empty.
    """
    message_data: dict[tuple[str, str], dict] = {}

    for script_gold in script_golds:
        if not script_gold:
            continue

        for block in re.findall(
            r"<message\b[^>]*>.*?</message>", script_gold, re.DOTALL
        ):
            msg_uuid = extract_message_uuid(block)
            if msg_uuid is None:
                continue
            header, body = block.split(">", 1)
            key = (msg_uuid, body)
            data = message_data.setdefault(
                key, {"header": header, "body": body, "active_ids": set()}
            )
            data["active_ids"] |= extract_active_chunk_ids(block)

    # Build merged output
    result_parts: list[str] = []

    for data in message_data.values():
        active_str = ",".join(str(x) for x in sorted(data["active_ids"]))
        header = re.sub(
            r'\bactive="[^"]*"', f'active="{active_str}"', data["header"], count=1
        )
        result_parts.append(header + ">" + data["body"])

    return "".join(result_parts) if result_parts else None


# ========================
# Display Utilities
# ========================


def extract_gold_text(script_gold: str) -> str:
    """Extract the plain text content from a script_gold string.

    Removes all XML tags and returns just the text content.

    Args:
        script_gold: The audio_script_gold string to parse.

    Returns:
        Plain text content without any tags.
    """
    # Remove <message> tags
    content = re.sub(r"<message[^>]*>", "", script_gold)
    content = re.sub(r"</message>", "", content)
    # Remove <chunk> tags but keep content
    content = re.sub(r"<chunk[^>]*>", "", content)
    content = re.sub(r"</chunk>", "", content)
    return content


def extract_chunks_with_text(script_gold: str) -> list[tuple[int, str]]:
    """Extract all chunks as (chunk_id, text) tuples in order.

    Args:
        script_gold: The audio_script_gold string to parse.

    Returns:
        List of (chunk_id, text) tuples in order of appearance.
    """
    return [
        (int(m.group(1)), m.group(2))
        for m in re.finditer(r"<chunk id=(\d+)>([^<]*)</chunk>", script_gold)
    ]


def format_transcript_comparison(
    transcription: str,
    script_gold: str,
    show_chunks: bool = True,
) -> str:
    """Format a comparison between transcription and gold script for display.

    Args:
        transcription: The ASR transcription text.
        script_gold: The audio_script_gold string with chunk info.
        show_chunks: Whether to show individual chunk breakdown.

    Returns:
        Formatted string for display.
    """
    lines = []

    # Header
    msg_uuid = extract_message_uuid(script_gold)
    if msg_uuid:
        lines.append(f"Message UUID: {msg_uuid[:8]}...")

    # Gold text
    gold_text = extract_gold_text(script_gold)
    lines.append(f"\n📝 Gold text:\n   {gold_text}")

    # Transcription
    lines.append(f"\n🎤 Transcription:\n   {transcription}")

    # Chunk stats
    all_ids = extract_all_chunk_ids(script_gold)
    active_ids = extract_active_chunk_ids(script_gold)
    missing_ids = all_ids - active_ids

    lines.append(f"\n📊 Chunks: {len(active_ids)}/{len(all_ids)} received")
    if missing_ids:
        lines.append(f"   ⚠️  Missing: {sorted(missing_ids)}")
    else:
        lines.append("   ✅ All chunks received")

    # Chunk breakdown
    if show_chunks:
        chunks = extract_chunks_with_text(script_gold)
        lines.append("\n📦 Chunk breakdown:")
        for chunk_id, text in chunks:
            status = "✓" if chunk_id in active_ids else "✗"
            # Escape text for display
            display_text = repr(text)[1:-1]  # Remove quotes from repr
            lines.append(f"   [{status}] {chunk_id:2d}: {display_text}")

    return "\n".join(lines)
