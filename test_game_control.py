"""All commands are simulated; these tests cannot launch/stop a real game."""
from unittest import TestCase, main
from unittest.mock import patch
from game_control import GameControl, DeviceError


class GameControlTests(TestCase):
    def setUp(self):
        with patch('game_control._assets', return_value=('offline-adb', None)):
            self.game = GameControl('.', 'offline-device')

    def test_region_switch_is_configuration_only(self):
        with patch.object(self.game, '_adb') as adb:
            self.assertEqual(self.game.switch_region('jp'), 'jp.co.craftegg.band')
            adb.assert_not_called()
        with self.assertRaises(ValueError):
            self.game.set_region('unknown')

    def test_recovery_only_from_resolved_home_with_absent_game(self):
        with patch.object(self.game,'current_foreground',return_value='com.android.launcher'):
            for processes,expected in [('USER PID NAME\nu0 1 system_server','launcher_closed'),
                                       ('USER PID NAME\nu0 7 com.bilibili.star.bili','other'),
                                       ('USER PID NAME\nu0 7 com.bilibili.star.bili:service','other'),
                                       ('unrecognized output','other')]:
                with patch.object(self.game,'_adb',side_effect=['com.android.launcher/.Home',processes]):
                    self.assertEqual(self.game.recovery_surface(),expected)
        for foreground in (None,'jp.co.craftegg.band','com.mail.client'):
            with patch.object(self.game,'current_foreground',return_value=foreground),patch.object(self.game,'_adb',return_value='com.android.launcher/.Home'):
                self.assertEqual(self.game.recovery_surface(),'other')
        self.game.set_region('jp')
        with patch.object(self.game,'current_foreground',return_value='jp.co.craftegg.band'),patch.object(self.game,'_adb') as adb:
            self.assertEqual(self.game.recovery_surface(),'game');adb.assert_not_called()

    def test_installed(self):
        with patch.object(self.game, '_adb', return_value='package:com.bilibili.star.bili\n'):
            self.assertTrue(self.game.is_installed())
        with patch.object(self.game, '_adb', return_value=''):
            self.assertFalse(self.game.is_installed())

    def test_foreground_activity(self):
        for label in ('mResumedActivity', 'topResumedActivity'):
            with patch.object(self.game, '_adb', return_value=label +
                ': ActivityRecord{12 u0 com.bilibili.star.bili/com.unity3d.player.UnityPlayerActivity t12}'):
                self.assertTrue(self.game.selected_is_foreground())

    def test_foreground_window_and_history_are_not_authority(self):
        with patch.object(self.game, '_adb', side_effect=['',
                'mCurrentFocus=Window{000 u0 jp.co.craftegg.band/.Main}']) as adb:
            self.assertIsNone(self.game.current_foreground())
            self.assertEqual(adb.call_count, 1)
        for text in ('* Hist #0: ActivityRecord{1 u0 com.bilibili.star.bili/.Main t1}',
                     'log says topResumedActivity=ActivityRecord{1 u0 com.bilibili.star.bili/.Main t1}',
                     'History #0:\n mResumedActivity: ActivityRecord{1 u0 com.bilibili.star.bili/.Main t1}',
                     'ResumedActivity: ActivityRecord{1 u0 com.bilibili.star.bili/.Main t1}'):
            with patch.object(self.game, '_adb', return_value=text):
                self.assertIsNone(self.game.current_foreground())

    def test_foreground_filters_display_and_refuses_ambiguity(self):
        text = ('Display #0 (activities from top to bottom):\n'
            ' topResumedActivity=ActivityRecord{1 u0 com.bilibili.star.bili/.Main t1}\n'
            'Display #1 (activities from top to bottom):\n'
            ' topResumedActivity=ActivityRecord{2 u0 unrelated.app/.Main t2}')
        with patch.object(self.game, '_adb', return_value=text):
            self.assertEqual(self.game.current_foreground(), 'com.bilibili.star.bili')
        text += '\nDisplay #0:\n mResumedActivity: ActivityRecord{3 u0 other.app/.Main t3}'
        with patch.object(self.game, '_adb', return_value=text):
            self.assertIsNone(self.game.current_foreground())

    def test_launch_only_resolved_package(self):
        with patch.object(self.game, '_adb', side_effect=[
                'package:com.bilibili.star.bili', 'com.bilibili.star.bili/.Main', 'Starting']) as adb:
            self.game.launch()
            self.assertEqual(adb.call_args.args,
                ('shell', 'am', 'start', '-n', 'com.bilibili.star.bili/.Main'))

    def test_restart_requires_opt_in_or_manual(self):
        with patch.object(self.game, '_adb') as adb:
            with self.assertRaises(DeviceError):
                self.game.restart()
            adb.assert_not_called()
        for manual in (True, False):
            self.game.set_auto_restart(not manual)
            with patch.object(self.game, '_adb', side_effect=[
                    'package:com.bilibili.star.bili', 'com.bilibili.star.bili/.Main', '', 'Starting']) as adb,patch.object(self.game,'current_foreground',return_value=self.game.package),patch.object(self.game,'recovery_surface',return_value='launcher_closed'):
                self.game.restart(manual=manual)
                self.assertEqual(adb.call_args_list[2].args,
                    ('shell', 'am', 'force-stop', 'com.bilibili.star.bili'))

    def test_auto_restart_rechecks_after_resolution_before_force_stop(self):
        self.game.set_auto_restart(True)
        with patch.object(self.game,'_launch_component',return_value='com.bilibili.star.bili/.Main'),patch.object(self.game,'current_foreground',return_value='mail.app'),patch.object(self.game,'_adb') as adb:
            with self.assertRaisesRegex(DeviceError,'失去前台'):self.game.restart()
            adb.assert_not_called()

    def test_auto_restart_does_not_pull_user_back_after_force_stop(self):
        self.game.set_auto_restart(True)
        with patch.object(self.game,'_launch_component',return_value='com.bilibili.star.bili/.Main'),patch.object(self.game,'current_foreground',return_value=self.game.package),patch.object(self.game,'recovery_surface',return_value='other'),patch.object(self.game,'_adb') as adb:
            with self.assertRaisesRegex(DeviceError,'前台已变化'):self.game.restart()
            self.assertEqual(adb.call_args_list[0].args,('shell','am','force-stop',self.game.package))
            self.assertEqual(adb.call_count,1)

    def test_launcher_recovery_detects_switch_during_process_query(self):
        with patch.object(self.game,'current_foreground',side_effect=['com.android.launcher','mail.app']),patch.object(self.game,'_adb',side_effect=['com.android.launcher/.Home','USER PID NAME\nu0 1 system_server']):
            self.assertEqual(self.game.recovery_surface(),'other')

    def test_missing_game_never_stops_anything(self):
        with patch.object(self.game, '_adb', return_value='') as adb:
            with self.assertRaises(DeviceError):
                self.game.restart(manual=True)
            self.assertEqual(adb.call_count, 1)


if __name__ == '__main__':
    main()
