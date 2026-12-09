"""Paths for bundled read-only data; mutable user data remains separate."""
from pathlib import Path
import os
import sys

APP_ROOT = Path(__file__).resolve().parent
BUNDLED_RESOURCES = APP_ROOT / 'runtime_assets'
PUBLIC_LIBRARY = (BUNDLED_RESOURCES / 'public-library.json').is_file()
USER_ROOT = (Path(os.environ['BANDORI_DATA_ROOT']).expanduser().resolve()
             if os.environ.get('BANDORI_DATA_ROOT') else
             (Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else APP_ROOT) / '本地数据')
RESOURCE_ROOT = USER_ROOT / '游戏资源' if PUBLIC_LIBRARY else BUNDLED_RESOURCES


def use_data_directory(directory):
    global USER_ROOT, RESOURCE_ROOT
    USER_ROOT = Path(directory).expanduser().resolve()
    RESOURCE_ROOT = USER_ROOT / '游戏资源' if PUBLIC_LIBRARY else BUNDLED_RESOURCES
