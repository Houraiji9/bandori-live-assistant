"""Explicit Android game selection and optional restart, independent of app core.

Read methods never launch, stop or switch apps. Selecting a region only changes
the target configuration; launch/restart are separate explicit operations.
Automatic restart is disabled by default and requires the user's opt-in.
"""
import re
from pathlib import Path

from device import (DeviceError, _assets, _run, _verify_vendor, adb_command,
                    local_emulator_serial, stable_mumu_endpoint)


PACKAGES = {'cn': 'com.bilibili.star.bili', 'jp': 'jp.co.craftegg.band'}


class GameControl:
    def __init__(self, data_root, serial, region='cn', auto_restart=False, *, mumu=None):
        self.data_root = Path(data_root)
        self.adb, _ = _assets(data_root)
        self.resource_verification = ('verified-vendor' if (self.data_root / '来源与SHA256.json').is_file()
                                      else 'unverified-compatibility-or-test-resource')
        self.serial = str(serial)
        self.mumu = (stable_mumu_endpoint(self.serial) if mumu is None else
                     mumu and local_emulator_serial(self.serial, tcp_only=True))
        self.auto_restart = bool(auto_restart)
        self.set_region(region)

    def _adb(self, *args, timeout=8):
        _verify_vendor(self.data_root)
        command = adb_command(self.adb, '-s', self.serial, *args, mumu=self.mumu)
        return _run(command, timeout).decode('utf-8', 'replace')

    @staticmethod
    def _package(region):
        try:
            return PACKAGES[region]
        except (KeyError, TypeError):
            raise ValueError('游戏区服必须是 cn 或 jp')

    @property
    def package(self):
        return self._package(self.region)

    def set_region(self, region):
        self._package(region)
        self.region = region
        return self.package

    def set_auto_restart(self, enabled):
        """Call only after user chooses whether automatic recovery is allowed."""
        self.auto_restart = bool(enabled)

    def is_installed(self, region=None):
        package = self._package(self.region if region is None else region)
        result = self._adb('shell', 'pm', 'list', 'packages', package)
        return ('package:' + package) in (line.strip() for line in result.splitlines())

    def installed_regions(self):
        return [region for region in PACKAGES if self.is_installed(region)]

    def current_foreground(self):
        """Only exact current resumed fields on display 0; ambiguous fails closed."""
        result = self._adb('shell', 'dumpsys', 'activity', 'activities')
        has_displays = bool(re.search(r'(?m)^\s*Display #\d+\b', result))
        display = None
        in_history = False
        packages = set()
        for line in result.splitlines():
            heading = re.match(r'^\s*Display #(\d+)\b', line)
            if heading:
                display = int(heading[1])
                in_history = False
                continue
            if re.match(r'^\s*\*\s*(?:Task|RootTask)\{', line):
                in_history = False
            if re.search(r'(?:\bHist\s*#|\bHistorical\b|\bHistory\b)', line):
                in_history = True
            if in_history:
                continue
            if has_displays and display != 0:
                continue
            match = re.fullmatch(r'\s*(?:mResumedActivity|topResumedActivity)\s*[:=]\s*'
                r'ActivityRecord\{[^{}\r\n]*\bu\d+\s+([A-Za-z0-9_.]+)/[A-Za-z0-9_.$]+'
                r'\s+[^{}\r\n]*\}\s*', line)
            if match:
                packages.add(match[1])
        return next(iter(packages)) if len(packages) == 1 else None

    def selected_is_foreground(self):
        return self.current_foreground() == self.package

    def recovery_surface(self):
        """Read-only: only the actual HOME launcher and absent game allow launch."""
        foreground = self.current_foreground()
        if foreground == self.package:
            return 'game'
        if not foreground or foreground in PACKAGES.values():
            return 'other'
        resolved = self._adb('shell', 'cmd', 'package', 'resolve-activity', '--brief',
                             '-a', 'android.intent.action.MAIN',
                             '-c', 'android.intent.category.HOME')
        components = [line.strip() for line in resolved.splitlines()
                      if re.fullmatch(r'[A-Za-z0-9_.]+/[A-Za-z0-9_.$]+', line.strip())]
        if len(components) != 1 or components[0].split('/')[0] != foreground:
            return 'other'
        processes = self._adb('shell', 'ps', '-A')
        lines = [line.split() for line in processes.splitlines() if line.strip()]
        if not lines or 'PID' not in lines[0] or lines[0][-1] not in ('NAME','CMD','CMDLINE'):
            return 'other'
        running = any(row[-1] == self.package or row[-1].startswith(self.package+':')
                      for row in lines[1:] if row)
        return 'launcher_closed' if not running and self.current_foreground()==foreground else 'other'

    def _launch_component(self):
        if not self.is_installed():
            raise DeviceError('所选区服尚未安装：' + self.package)
        result = self._adb('shell', 'cmd', 'package', 'resolve-activity', '--brief',
                           '-a', 'android.intent.action.MAIN', '-c',
                           'android.intent.category.LAUNCHER', self.package)
        for line in reversed(result.splitlines()):
            component = line.strip()
            if re.fullmatch(re.escape(self.package) + r'/[\w.$]+', component):
                return component
        raise DeviceError('找不到游戏启动入口：' + self.package)

    def launch(self):
        component = self._launch_component()
        result = self._adb('shell', 'am', 'start', '-n', component)
        if re.search(r'(?im)^\s*(Error|Exception)', result):
            raise DeviceError('启动游戏失败：' + result.strip())
        return result.strip()

    def restart(self, manual=False):
        """Explicit manual button uses manual=True; recovery obeys user opt-in."""
        if not manual and not self.auto_restart:
            raise DeviceError('自动重启未启用')
        # Validate installation/activity before stopping an existing app.
        component = self._launch_component()
        if not manual and self.current_foreground()!=self.package:
            raise DeviceError('自动重启前游戏已失去前台，未停止或启动应用')
        self._adb('shell', 'am', 'force-stop', self.package)
        if not manual and self.recovery_surface() not in ('game','launcher_closed'):
            raise DeviceError('停止游戏后前台已变化，未自动拉回游戏')
        result = self._adb('shell', 'am', 'start', '-n', component)
        if re.search(r'(?im)^\s*(Error|Exception)', result):
            raise DeviceError('重启游戏失败：' + result.strip())
        return result.strip()

    def switch_region(self, region, launch=False):
        self.set_region(region)
        return self.launch() if launch else self.package
