import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch
import zipfile

import product_updates as u


class ProductUpdatesTests(unittest.TestCase):
    VERSION_CASES = [('1.0.0', True), ('v2.3.4-rc_1', True), ('a'*64, True),
                     ('a'*65, False), ('1..2', False), ('.1', False), ('1.', False),
                     ('CON', False), ('con.txt', False), ('AUX', False), ('NUL', False),
                     ('COM1', False), ('LPT9.zip', False), ('COM10', True),
                     ('', False), (None, False), (123, False), ('1.0\n', False)]

    def source(self):
        return u.UpdateSource('Houraiji9', 'bandori-live-assistant', 'bandori-friends-windows.zip')

    def metadata(self):
        source = self.source()
        base = f'https://github.com/{source.owner}/{source.repo}/releases/download/1.0.0/'
        return {'tag_name': '1.0.0', 'draft': False, 'prerelease': False, 'assets': [
            {'name': name, 'state': 'uploaded', 'browser_download_url': base + name}
            for name in (source.asset_name, source.asset_name + '.sha256')]}

    def bundle(self, extra=None):
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            archive.writestr('release-manifest.json', json.dumps({'product': u.PRODUCT, 'version': '1.0.0', 'entrypoint': 'helper.exe'}))
            archive.writestr('helper.exe', b'test executable placeholder - never launched')
            archive.writestr('_internal/resource.txt', b'resource')
            if extra:
                archive.writestr(extra, b'unsafe')
        return output.getvalue()

    def fetch(self, archive, bad_hash=False, fail=False):
        def fetch(url, limit, output=None):
            if url.endswith('/latest'):
                return json.dumps(self.metadata()).encode()
            if url.endswith('.sha256'):
                digest = ('0' * 64) if bad_hash else hashlib.sha256(archive).hexdigest()
                return (digest + '  ' + self.source().asset_name).encode()
            if fail:
                output.write(b'partial')
                raise OSError('simulated disconnect')
            output.write(archive)
            return len(archive)
        return fetch

    def test_personal_channel_rejects_public_even_with_matching_hashes(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'BANDORI_INSTALL_ROOT':temp}):
            root=Path(temp)
            old=root/'versions'/'1.0.31'
            old.mkdir(parents=True)
            (old/'release-manifest.json').write_text(json.dumps({'product':u.PRODUCT,'channel':'local-personal'}))
            pointer=root/'active-version.json'
            pointer.write_text(json.dumps({'version':'1.0.31'}))
            original=pointer.read_bytes()
            fetch=self.fetch(self.bundle())
            release=u.check_latest(self.source(),fetch)
            with self.assertRaisesRegex(u.ProductUpdateError,'公开版'):
                u.prepare_release(release,fetch=fetch)
            folder=root/'versions'/'1.0.32';folder.mkdir()
            entry=folder/'sample.exe';entry.write_bytes(b'sample')
            (folder/'release-manifest.json').write_text(json.dumps({'product':u.PRODUCT,'version':'1.0.32','entrypoint':entry.name}))
            u._atomic_json(folder/'.verified-update.json',{'files':u._tree_hashes(folder)})
            with self.assertRaisesRegex(u.ProductUpdateError,'渠道'):
                u.activate_next_launch(entry,root)
            self.assertEqual(original,pointer.read_bytes())
            # Even if release-manifest.json claims channel='public', private runtime file forces local-personal.
            (old/'release-manifest.json').write_text(json.dumps({'product':u.PRODUCT,'channel':'public'}))
            priv=old/'_internal/vendor/original-settlement/mode_worker.py'
            priv.parent.mkdir(parents=True,exist_ok=True);priv.write_text('# private')
            self.assertEqual(u.release_channel(root),'local-personal')

    def test_end_to_end_check_prepare_activate_shared_data(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'BANDORI_INSTALL_ROOT': temp, 'BANDORI_DATA_ROOT': str(Path(temp) / '本地数据')}):
            data = Path(temp) / '本地数据'
            data.mkdir()
            settings = data / '设置.json'
            settings.write_bytes(b'preserve-settings')
            old = Path(temp) / 'active-version.json'
            old.write_text('{"version":"old"}')
            fetch = self.fetch(self.bundle())
            release = u.check_latest(self.source(), fetch)
            u.save_source(self.source())
            self.assertEqual(u.load_source(), self.source())
            entry = u.prepare_release(release, fetch=fetch)
            self.assertEqual(entry, Path(temp).resolve() / 'versions' / '1.0.0' / 'helper.exe')
            self.assertEqual(json.loads(old.read_text())['version'], 'old')
            self.assertEqual(u.prepare_release(release, fetch=fetch), entry)
            u.activate_next_launch(entry)
            self.assertEqual(json.loads(old.read_text())['entrypoint'], 'versions/1.0.0/helper.exe')
            self.assertEqual(settings.read_bytes(), b'preserve-settings')
            entry.write_bytes(b'corrupt downloaded executable')
            with self.assertRaises(u.ProductUpdateError):
                u.prepare_release(release, fetch=fetch)

    def test_failures_leave_old_version_and_data_untouched(self):
        for bad_hash, fail, extra in ((True, False, None), (False, True, None), (False, False, '../escape'),
                                      (False, False, '本地数据/settings.json'), (False, False, 'NUL.txt'),
                                      (False, False, 'helper.exe:stream')):
            with self.subTest(extra=extra, bad_hash=bad_hash, fail=fail), tempfile.TemporaryDirectory() as temp:
                marker = Path(temp) / 'active-version.json'
                original = b'{"version":"old"}'
                marker.write_bytes(original)
                with patch.dict(os.environ, {'BANDORI_INSTALL_ROOT': temp, 'BANDORI_DATA_ROOT': str(Path(temp) / '本地数据')}):
                    fetch = self.fetch(self.bundle(extra), bad_hash, fail)
                    release = u.check_latest(self.source(), fetch)
                    with self.assertRaises(u.ProductUpdateError):
                        u.prepare_release(release, fetch=fetch)
                    self.assertEqual(marker.read_bytes(), original)
                    self.assertFalse((Path(temp) / 'versions' / '1.0.0').exists())
                    self.assertEqual(list((Path(temp) / 'versions').iterdir()), [])

    def test_bad_metadata_rejected(self):
        for mutation in ('missing', 'foreign', 'draft', 'version'):
            raw = self.metadata()
            if mutation == 'missing': raw['assets'].pop()
            if mutation == 'foreign': raw['assets'][0]['browser_download_url'] = 'https://example.com/app.zip'
            if mutation == 'draft': raw['draft'] = True
            if mutation == 'version': raw['tag_name'] = '../elsewhere'
            with self.subTest(mutation=mutation), self.assertRaises(u.ProductUpdateError):
                u.check_latest(self.source(), lambda *args: json.dumps(raw).encode())

    def test_digest_disagreement_rejected(self):
        raw = self.metadata()
        raw['assets'][0]['digest'] = 'sha256:' + '1' * 64
        release = u.check_latest(self.source(), lambda *args: json.dumps(raw).encode())
        with tempfile.TemporaryDirectory() as temp, self.assertRaises(u.ProductUpdateError):
            u.prepare_release(release, Path(temp) / 'new', self.fetch(self.bundle()))

    def test_redirect_and_activation_boundaries(self):
        self.assertFalse(u._allowed_url('http://github.com/a'))
        self.assertFalse(u._allowed_url('https://github.com.evil.test/a'))
        self.assertFalse(u._allowed_url('https://token@github.com/a'))
        self.assertTrue(u._allowed_url('https://release-assets.githubusercontent.com/a?token=short-lived'))
        with tempfile.TemporaryDirectory() as temp, self.assertRaises(u.ProductUpdateError):
            u.activate_next_launch(Path(temp) / 'arbitrary.exe', temp)

    def test_http_stream_transfer_and_truncation(self):
        class Response(io.BytesIO):
            status = 200
            def __init__(self, value, length):
                super().__init__(value)
                self.headers = {'Content-Length': str(length)}
        class Opener:
            def __init__(self, value, length):
                self.value, self.length = value, length
            def open(self, request, timeout):
                self.request = request
                return Response(self.value, self.length)
        opener = Opener(b'release bytes', 13)
        with patch('urllib.request.build_opener', return_value=opener):
            target = io.BytesIO()
            self.assertEqual(u._download('https://github.com/o/r/releases/download/1/a.zip', 100, target), 13)
            self.assertEqual(target.getvalue(), b'release bytes')
        with patch('urllib.request.build_opener', return_value=Opener(b'short', 100)), self.assertRaises(u.ProductUpdateError):
            u._download('https://api.github.com/repos/o/r/releases/latest', 100)

    def test_preview_dialog_never_reads_or_writes_update_config(self):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtWidgets import QApplication
        from qt_update_dialog import ProductUpdateDialog
        app = QApplication.instance() or QApplication([])
        with patch.object(u, 'load_source', side_effect=u.ProductUpdateError('not configured')), patch.object(u, 'save_source') as save, patch.object(u, '_download') as download:
            dialog = ProductUpdateDialog(preview=True)
            self.assertFalse(dialog.check.isEnabled())
            self.assertFalse(dialog.download.isEnabled())
            dialog.close()
            app.processEvents()
            save.assert_not_called()
            download.assert_not_called()

    def test_version_rule_matches_actual_windows_launcher(self):
        launcher = (Path(__file__).parent/'packaging/launch-friend.ps1').read_text('utf-8-sig')
        start = launcher.index('function Test-ReleaseVersion')
        end = launcher.index('\ntry {', start)
        # Evaluate only the real validation function, never the launch body.
        function = launcher[start:end]
        values = [value for value, _ in self.VERSION_CASES]
        script = function + "\n$values = ConvertFrom-Json -InputObject '" + json.dumps(values) + "'\n@($values | ForEach-Object { Test-ReleaseVersion $_ }) | ConvertTo-Json -Compress\n"
        system_root = os.environ.get('SystemRoot', r'C:\Windows')
        powershell = Path(system_root)/'System32/WindowsPowerShell/v1.0/powershell.exe'
        result = subprocess.run([str(powershell),'-NoProfile','-NonInteractive','-Command',script], capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout), [valid for _, valid in self.VERSION_CASES])
        for value, valid in self.VERSION_CASES:
            with self.subTest(version=value):
                if valid:self.assertEqual(u.validate_version(value), value)
                else:
                    with self.assertRaises(u.ProductUpdateError):u.validate_version(value)

    def test_all_update_stages_share_version_rule_and_rejection_preserves_pointer(self):
        for version, valid in self.VERSION_CASES:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as temp:
                root = Path(temp).resolve()
                pointer = root/'active-version.json'
                original_pointer = json.dumps({'version':'old'}).encode()
                pointer.write_bytes(original_pointer)
                raw = self.metadata()
                raw['tag_name'] = version
                if valid:
                    for asset in raw['assets']:
                        asset['browser_download_url'] = f'https://github.com/Houraiji9/bandori-live-assistant/releases/download/{version}/' + asset['name']
                    checked = u.check_latest(self.source(), lambda *args: json.dumps(raw).encode())
                    self.assertEqual(checked.version, version)
                    archive = io.BytesIO()
                    with zipfile.ZipFile(archive, 'w') as bundle:
                        bundle.writestr('release-manifest.json', json.dumps({'product':u.PRODUCT,'version':version,'entrypoint':'helper.exe'}))
                        bundle.writestr('helper.exe', b'fixture')
                    prepared = u.prepare_release(checked, root/'downloaded', self.fetch(archive.getvalue()))
                    self.assertEqual(prepared.parent.name, version)
                    self.assertEqual(pointer.read_bytes(), original_pointer)
                else:
                    with self.assertRaises(u.ProductUpdateError):u.check_latest(self.source(), lambda *args: json.dumps(raw).encode())
                release = u.Release(self.source(), version, '', '', '', None)
                if not valid:
                    with patch.object(u, '_download') as fetch, self.assertRaises(u.ProductUpdateError):
                        u.prepare_release(release, root/'versions')
                    fetch.assert_not_called()
                # Safe physical directory also lets Windows test rejected
                # device names without attempting to create a reserved path.
                physical_version = version if valid else 'safe-fixture'
                folder=root/'versions'/physical_version
                folder.mkdir(parents=True)
                entry=folder/'helper.exe';entry.write_bytes(b'fixture')
                (folder/'release-manifest.json').write_text(json.dumps({'product':u.PRODUCT,'version':version,'entrypoint':'helper.exe'}))
                u._atomic_json(folder/'.verified-update.json', {'files':u._tree_hashes(folder)})
                if valid:
                    u.activate_next_launch(entry, root)
                    self.assertEqual(json.loads(pointer.read_text())['version'], version)
                else:
                    with self.assertRaises(u.ProductUpdateError):u.activate_next_launch(entry, root)
                    self.assertEqual(pointer.read_bytes(), original_pointer)


if __name__ == '__main__':
    unittest.main()

