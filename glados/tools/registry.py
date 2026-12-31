from typing import Callable

from ..config import GladosConfig
from ..memory.store import MemoryStore
from ..memory.tools import build_memory_tools
from .launcher import SystemLauncher, build_launcher_tools
from .process_control import build_process_tools
from .media_controller import build_media_tools
from .web_search import build_web_search_tools
from .science_feed import build_science_feed_tools
from .scheduler import ReminderScheduler, build_scheduler_tools
from .ksp_krpc import KRPCFlightMonitor, build_ksp_tools
from .watchlist import build_watchlist_tools


def build_all_tools(
    cfg: GladosConfig,
    memory_store: MemoryStore,
    *,
    ksp_monitor: KRPCFlightMonitor | None = None,
    on_kerbal_mode_change: Callable[[bool], None] | None = None,
) -> tuple[list, ReminderScheduler]:
    shortcuts_path = cfg.tools_data_dir / "shortcuts.json"
    news_feed_path = cfg.tools_data_dir / "news_feeds.json"
    reminders_path = cfg.tools_data_dir / "reminders.json"
    launcher = SystemLauncher(shortcuts_path)

    scheduler_tools, scheduler = build_scheduler_tools(reminders_path)
    
    tools: list = []
    tools.extend(build_memory_tools(memory_store))
    tools.extend(build_launcher_tools(shortcuts_path))
    tools.extend(
        build_process_tools(
            shortcuts_path,
            launcher.open_app,
            open_ksp_callback=lambda: launcher.open_app(
                "ksp",
                use_target_directory=True,
            ),
            on_kerbal_mode_change=on_kerbal_mode_change,
        )
    )
    if ksp_monitor is not None:
        tools.extend(build_ksp_tools(ksp_monitor))
    tools.extend(build_media_tools())
    tools.extend(build_web_search_tools())
    tools.extend(build_science_feed_tools(news_feed_path))
    tools.extend(build_watchlist_tools(cfg.tools_data_dir))
    tools.extend(scheduler_tools)
    
    return tools, scheduler