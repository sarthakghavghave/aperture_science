from ..config import GladosConfig
from ..memory.store import MemoryStore
from ..memory.tools import build_memory_tools
from .launcher import build_launcher_tools


def build_all_tools(cfg: GladosConfig, memory_store: MemoryStore) -> list:
    tools: list = []
    tools.extend(build_memory_tools(memory_store))
    tools.extend(build_launcher_tools(cfg.tools_data_dir / "shortcuts.json"))
    return tools