"""页面注册表。新增页面：写一个 Page 子类，然后加进 PAGE_GROUPS 对应分组。"""
from .ap_streak import ApStreakPage
from .calibrate import CalibratePage
from .charts import ChartsPage
from .cp_drain import CpDrainPage
from .device import DevicePage
from .logs import LogsPage
from .micro import MicroPage
from .perform import PerformPage
from .results import ResultsPage
from .settings import SettingsPage

# (导航分组标题, [页面类]) —— 顺序即导航顺序，也决定 Ctrl+1…9、Ctrl+0（第 10 页）。
PAGE_GROUPS = [
    ('连接与准备', [DevicePage, ChartsPage]),
    ('演出', [PerformPage, CpDrainPage, ResultsPage]),
    ('工具', [CalibratePage, ApStreakPage, SettingsPage, MicroPage, LogsPage]),
]
