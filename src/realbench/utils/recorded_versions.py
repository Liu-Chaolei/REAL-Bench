"""Version aliases used when reading results saved before the rename."""


def recorded_version(value: str | None) -> str | None:
    """Compare identical schema revisions under the original and current names."""
    if isinstance(value, str) and value.startswith("tau-"):
        return "realbench-" + value.removeprefix("tau-")
    return value
