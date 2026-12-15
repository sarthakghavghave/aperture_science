from ..config import GladosConfig
from ..memory.store import MemoryStore
from ..memory.tools import build_memory_tools
from .launcher import SystemLauncher, build_launcher_tools
from .process_control import build_process_tools
from .media_controller import build_media_tools
from .web_search import build_web_search_tools
from .science_feed import build_science_feed_tools


def build_all_tools(cfg: GladosConfig, memory_store: MemoryStore) -> list:
    shortcuts_path = cfg.tools_data_dir / "shortcuts.json"
    news_feed_path = cfg.tools_data_dir / "news_feeds.json"
    launcher = SystemLauncher(shortcuts_path)

    tools: list = []
    tools.extend(build_memory_tools(memory_store))
    tools.extend(build_launcher_tools(shortcuts_path))
    tools.extend(build_process_tools(shortcuts_path, launcher.open_app))
    tools.extend(build_media_tools())
    tools.extend(build_web_search_tools())
    tools.extend(build_science_feed_tools(news_feed_path))
    
    return tools