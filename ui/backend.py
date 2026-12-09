"""界面与正式程序之间的接口契约。

* 界面在主线程调用下面的方法；方法必须立即返回，耗时工作放进后台线程。
* 后台线程通过 ``self.emit(topic, value)`` 把结果放进队列，界面每 40 ms 取一次并
  写入 ``model.Store``。绝不在后台线程里直接碰 Tk 控件。
* topic 与 value 类型见 ``EVENTS``。value 交出后不要再修改（需要变化就重新 emit 一份）。

正式程序实现 ``Backend`` 的子类（建议放在 自用版/ui_backend.py），把 device.py、
engine.py、practice_streak.py、challenge_streak.py 等现有模块接进来；预览使用
``sample_backend.SampleBackend``。
"""
from __future__ import annotations

import queue
from typing import Any, Dict, List, Optional, Tuple

from .micro import ChartNote, MicroPlan
from .model import Song

# topic → value 类型（均定义在 model.py）
EVENTS = {
    'rescue_error': 'str（手动七轨点击未能完成）',
    'device': 'DeviceState',
    'chart': 'ChartRef | None',
    'catalog': 'CatalogInfo',
    'run': 'RunState',
    'round': 'RoundResult（新增或按 round 替换一局）',
    'rounds': 'List[RoundResult]（整体替换，例如开始新一轮时清空）',
    'sessions': 'List[Session]（记录目录，最新在前）',
    'cp': 'CpLedger',
    'log': 'LogEntry（追加一条）',
    'logs': 'List[LogEntry]（整体替换）',
    'settings': 'Dict[str, Any]（已保存的设置）',
    'templates': 'List[Template]',
    'frame': 'PIL.Image.Image | None（设备画面）',
    'resumable': 'Session | None（可继续核对的一局所在记录）',
    'micro': 'MicroState（微操方案列表与启用中的方案，见 micro.py）',
    'manual_song_pick': 'dict（国服协力准备页曲名未识别时的手动定位弹窗开关与候选载荷）',
}

Rect = Tuple[int, int, int, int]


class Backend:
    is_preview = False

    def __init__(self) -> None:
        self.events: 'queue.Queue[Tuple[str, Any]]' = queue.Queue()

    def emit(self, topic: str, value: Any) -> None:
        self.events.put((topic, value))

    # ---- 生命周期 --------------------------------------------------------
    def start(self) -> None:
        """窗口建好前调用：emit 初始的 device / chart / catalog / settings / sessions / logs。"""
        raise NotImplementedError

    def shutdown(self) -> None:
        """窗口关闭：停止运行、释放触点、断开设备。"""

    # ---- 设备 -------------------------------------------------------------
    def scan(self, source: str) -> None: raise NotImplementedError
    def connect(self, serial: str, source: str) -> None: raise NotImplementedError
    def disconnect(self) -> None: raise NotImplementedError
    def set_region(self, region: str) -> None: raise NotImplementedError
    def launch_game(self, region: str) -> None: raise NotImplementedError

    # ---- 曲库 -------------------------------------------------------------
    def search(self, query: str) -> List[Song]:
        """同步返回，必须很快（本地索引）。"""
        raise NotImplementedError

    def select_chart(self, song_id: int, diff: str) -> None: raise NotImplementedError
    def recognize_song(self) -> None: raise NotImplementedError
    def update_catalog(self) -> None: raise NotImplementedError
    def download_chart(self, song_id: int, diff: str) -> None: raise NotImplementedError
    def import_chart(self, path: str) -> None: raise NotImplementedError

    # ---- 运行（同一时间只允许一个） ------------------------------------
    def start_perform(self, mode: str, options: Dict[str, Any]) -> None:
        """mode 为 model.MODES 的 key；options 只含该模式用到的键。"""
        raise NotImplementedError

    def start_ap_streak(self, route: str, goal: int, confirmed: bool) -> None:
        """route: practice（免费单人排练）| challenge（每局 200 CP）。"""
        raise NotImplementedError

    def start_activity(self, activity: str, cost: int, count: int, confirmed: bool, drain: bool = False, pending_ack: Optional[dict] = None, auto_restart: bool = False) -> None: raise NotImplementedError
    def start_cp_drain(self, confirmed: bool) -> None:
        """只能由使用者在「连续清 CP」页手动启动；confirmed 必须为 True。"""
        raise NotImplementedError

    def resume_pending(self, path: Optional[str] = None) -> None:
        """继续核对已扣点但结算读取中断的那一局，计入原记录目录。"""
        raise NotImplementedError

    def stop(self) -> None:
        """Esc / 停止：可重复调用，必须安全释放触点。"""
        raise NotImplementedError

    def adjust_offset(self, delta_ms: int) -> None: raise NotImplementedError
    def set_temp_ap(self, enabled: bool) -> bool:
        """预约或取消匹配模式的「仅本局临时 AP」，赛前可按，演奏一首后自动恢复。"""
        return False
    def set_temp_diff(self, diff: Optional[str]) -> bool:
        """预约或取消匹配模式的「仅本局临时难度」（easy/normal/hard/expert/special，空字符串=默认），选歌/赛前可切换，演奏一首后自动恢复。"""
        return False
    def trigger_manual_bailout(self) -> bool:
        """监管国服协力演奏时手动提前触发保体力跳车退房。"""
        return False
    def submit_manual_song_pick(self, token: str, song_id: int) -> bool:
        """国服协力准备页曲名未识别弹窗中提交手动定位的曲目 ID。"""
        return False
    def abort_manual_song_pick(self, token: str) -> bool:
        """国服协力准备页曲名未识别弹窗中选择立即关闭游戏并重启退房。"""
        return False
    def emergency_tap(self) -> None:
        """手动点一下已连接设备的全部七条轨道。"""
        raise NotImplementedError
    def reset_offset(self) -> None: raise NotImplementedError

    # ---- 画面与校准（坐标一律为设备像素） -------------------------------
    def snapshot(self) -> None: raise NotImplementedError
    def set_live(self, on: bool) -> None: raise NotImplementedError
    def tap(self, x: int, y: int) -> None: raise NotImplementedError
    def drag(self, x1: int, y1: int, x2: int, y2: int, ms: int) -> None: raise NotImplementedError
    def record_template(self, kind: str, name: str, rect: Rect, region: str) -> None: raise NotImplementedError
    def set_content_region(self, rect: Rect) -> None: raise NotImplementedError
    def reset_content_region(self) -> None: raise NotImplementedError
    def content_region(self) -> Rect: raise NotImplementedError
    def screen_size(self) -> Tuple[int, int]: return (1280, 720)

    # ---- 微操（逐键偏移） ----------------------------------------------
    def chart_notes(self, song_id: int, diff: str) -> List['ChartNote']:
        """同步返回该谱面的判定序列（1 起，顺序与 Bestdori 一致）。没有本地谱面返回 []。"""
        return []

    def save_micro_plan(self, plan: 'MicroPlan') -> None: raise NotImplementedError
    def delete_micro_plan(self, plan_id: str) -> None: raise NotImplementedError
    def set_active_micro(self, plan_id: Optional[str]) -> None:
        """演出时应用哪个方案；None 表示不应用。只在方案与当前谱面一致时才真正生效。"""
        raise NotImplementedError

    def open_url(self, url: str) -> None:
        """用系统浏览器打开网址（例如 Bestdori 歌曲最佳化）。"""
        import webbrowser
        webbrowser.open(url)

    # ---- 设置 -------------------------------------------------------------
    def save_settings(self, values: Dict[str, Any]) -> None: raise NotImplementedError
    def defaults(self, kind: str) -> Dict[str, Any]:
        """kind: emulator | phone。"""
        raise NotImplementedError

    def configure_mumu_sdk(self, root: str, index: str, confirmed: bool=False) -> None: raise NotImplementedError
    def mumu_sdk_roots(self) -> list: return []
    def apply_touch_backend(self, name: str) -> None: raise NotImplementedError

    # ---- 文件与素材 -------------------------------------------------------
    def open_path(self, path: str) -> None: raise NotImplementedError
    def log_dir(self) -> str: return ''

    def asset_dirs(self) -> Dict[str, str]:
        """素材目录：{'game_data': 自用版\\runtime_assets, 'user': 自用版\\本地数据\\素材}。见 assets.py。"""
        return {}

    # ---- 仅预览 -----------------------------------------------------------
    def scenarios(self) -> List[str]: return []
    def load_scenario(self, name: str) -> Optional[str]:
        """返回建议显示的页面 key。"""
        return None
