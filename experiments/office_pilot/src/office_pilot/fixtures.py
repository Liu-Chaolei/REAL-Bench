"""Office scenario types and paths to the frozen input data."""

from pathlib import Path

# Wheels include the two fixtures inside the package. In a checkout they live in data/.
DATA_DIR = Path(__file__).resolve().parent / "data"
if not DATA_DIR.is_dir():
    DATA_DIR = Path(__file__).resolve().parents[2] / "data"


def legacy_pilot() -> Path:
    """Locate the original two-case pilot in the REAL-Bench checkout."""
    from realbench.config import DEFAULT_API_CONFIG_DIR

    return Path(DEFAULT_API_CONFIG_DIR).parent / "data/results/office-pilot-v1"


SCENES = {
    "A": "任务查询 → 对旁人说一句无关的话 → 回到原问题",
    "B": "先提不完整或口误的查询 → 补充/纠正关键条件 → 再问最终目标",
    "C": "先问整月获批总额 → 在途改口只算某个类别 → 追问该类别金额",
    "D2": "查询后存入私人备忘 → 在途明确取消写入 → 改为只要口头答案",
    "E1": "先查询第一项 → 在途追加一个需要另一种工具的独立问题 → 两项都要",
}
