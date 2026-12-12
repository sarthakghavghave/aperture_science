# glados/__main__.py
from .config import get_config
from .loop import run_assistant


def main() -> None:
    cfg = get_config()
    run_assistant(cfg)


if __name__ == "__main__":
    main()