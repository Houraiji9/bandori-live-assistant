"""Archive an explicitly selected fresh portable build, never an installed copy.

This step does not certify third-party redistribution rights. The operator must
resolve the resource review separately before sharing the resulting archive.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from product_updates import validate_version


def sha256(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(block)
    return result.hexdigest()


def create(bundle, output, version, entrypoint, owner='', repo=''):
    bundle, output = Path(bundle).resolve(), Path(output).resolve()
    if not bundle.is_dir() or not (bundle / entrypoint).is_file():
        raise ValueError('Selected portable bundle/entrypoint does not exist')
    validate_version(version)
    if Path(entrypoint).name != entrypoint:
        raise ValueError('Entrypoint must be a basename')
    if output.exists() or output == bundle or bundle in output.parents:
        raise ValueError('Output must be a new directory outside the input bundle')
    if (bundle / '本地数据').exists():
        raise ValueError('Input contains mutable user data; use a fresh build')
    assets = bundle / '_internal/runtime_assets'
    if (bundle / '_internal/vendor/original-settlement').exists():
        raise ValueError('This build contains the personal installation modules')
    if not (assets / 'public-library.json').is_file():
        raise ValueError('Only a public-seed build may enter the friends release')
    for forbidden in ('assets', 'resources', 'optimizer'):
        if (assets / forbidden).exists():
            raise ValueError('Original runtime assets entered public package: ' + forbidden)
    game = bundle / '_internal/ui/resources/game'
    if game.exists() and any(p.is_file() and p.name != 'manifest.json' for p in game.rglob('*')):
        raise ValueError('Game artwork entered public package')
    if any(p.is_symlink() for p in bundle.rglob('*')):
        raise ValueError('Symlinks are not permitted in release input')
    if any(p.name.lower() == 'autobangdream.exe' for p in bundle.rglob('*')):
        raise ValueError('Original application must not be redistributed')
    install = output / '邦多利演出助手'
    stage = install / 'versions' / version
    shutil.copytree(bundle, stage)
    distribution = ROOT / 'packaging/generated/distribution'
    if not (distribution / 'THIRD_PARTY_NOTICES/README.txt').is_file():
        raise ValueError('Run prepare-distribution-notices.py before packaging')
    for directory in ('THIRD_PARTY_NOTICES', 'ssm-corresponding-source'):
        shutil.copytree(distribution / directory, stage / directory)
    manifest = {'product': 'bandori-helper', 'version': version, 'entrypoint': entrypoint, 'channel': 'public'}
    (stage / 'release-manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    asset_name = 'bandori-friends-windows.zip'
    (install / 'update-source.json').write_text(json.dumps(
        {'owner': owner, 'repo': repo, 'asset_name': asset_name}, indent=2), encoding='utf-8')
    (install / '使用说明.txt').write_text(
        '1. 首次安装选 bandori-friends-full-windows.zip，完整解压到一个新文件夹，\n'
        '   双击「启动邦多利.cmd」。无需安装 Python。\n'
        '2. 请保留整个文件夹，不能只复制 exe。每次从根目录启动入口进入。\n'
        '3. 首次使用时自行选择设备；本包不包含发布者的设置、微操或演出记录。\n'
        '4. 设置、微操及本地曲库存放在根目录「本地数据」，所有版本共享。更新前请备份此目录。\n'
        '   从旧便携版迁移：退出旧版，把自己的「本地数据」整体复制到本文件旁边。\n'
        '   不要把旧 _internal 复制到新版；保留旧目录和备份，确认新版正常后再自行清理。\n'
        '5. 系统页可从 GitHub 下载并校验新版本，再选择下次启动使用。关闭旧窗口后自行再次点击启动入口。\n'
        '   程序内升级使用 bandori-friends-windows.zip（及同名.sha256），不是首次安装包。\n'
        '   手动整包替换：退出程序，将新版首装包解压到原目录，保留原有「本地数据」，不要删除它。\n'
        '6. 在谱面页下载所需难度。新版本曲库、图像及计算资源取自 Bestdori，缓存保存在「本地数据」。\n'
        '   首次获取这些资源需要联网；这部分内容不从原版安装目录复制。\n'
        '7. 如遇环境不适配、连不上设备或打歌偏移，可交给本地 Agent 按同目录「AGENT自查手册.md」逐项自查。\n'
        '8. 包内第三方许可见对应版本目录的 THIRD_PARTY_NOTICES 及各组件 LICENSE。实机演出需自行验证。\n', encoding='utf-8-sig')
    manual = ROOT / 'docs/AGENT自查手册.md'
    if manual.is_file():
        shutil.copyfile(manual, install / 'AGENT自查手册.md')
        shutil.copyfile(manual, stage / 'AGENT自查手册.md')
    shutil.copyfile(ROOT / 'packaging/launch-friend.ps1', install / 'launch-friend.ps1')
    # Windows PowerShell 5.1 interprets UTF-8 Chinese correctly only with a BOM.
    launcher = install / 'launch-friend.ps1'
    launcher.write_text(launcher.read_text(encoding='utf-8-sig'), encoding='utf-8-sig')
    shutil.copyfile(ROOT / 'packaging/launch-friend.cmd', install / '启动邦多利.cmd')
    (install / 'active-version.json').write_text(json.dumps(
        {'version': version, 'entrypoint': 'versions/' + version + '/' + entrypoint},
        ensure_ascii=False, indent=2), encoding='utf-8')
    (install / '本地数据').mkdir()
    (stage / '权限与资源说明.txt').write_text(
        '文件权限：程序目录用于保存版本；根目录「本地数据」用于设置、微操、曲库、图像及计算缓存、运行日志。\n'
        '设备能力：通过随包 ADB、scrcpy 与触控辅助连接你选择的安卓设备/模拟器，读取画面并发送触控。\n'
        '联网来源：Bestdori 的公开 API、谱面、插图及官网计算资源；GitHub 仓库 Houraiji9/bandori-live-assistant 的版本与更新文件。\n'
        '更新处理：校验同名 SHA256 后解压到独立版本目录，明确选择下次启动版本；不自动关闭现有窗口。\n'
        '本包不含制作者的设备设置、微操、运行记录、原版程序、原发行包曲谱或游戏图像树。\n'
        '第三方组件有各自许可，SSM 对应源码和依赖已随包。MaaBanGDream 识别切片限许可允许的非商业用途。\n'
        'Qt/PySide/FFmpeg 等运行库保留各自许可；不得把本说明解释为 Bestdori 或游戏权利人的再分发授权。\n', encoding='utf-8-sig')
    archive = output / asset_name
    records = []
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as writer:
        for path in sorted(stage.rglob('*')):
            if path.is_file():
                relative = path.relative_to(stage).as_posix()
                if '本地数据' in path.relative_to(stage).parts:
                    raise ValueError('Mutable user data entered release stage')
                writer.write(path, relative)
                records.append({'path': relative, 'bytes': path.stat().st_size, 'sha256': sha256(path)})
    with zipfile.ZipFile(archive) as reader:
        if reader.testzip() is not None or entrypoint not in reader.namelist():
            raise ValueError('ZIP verification failed')
    digest = sha256(archive)
    (output / (asset_name + '.sha256')).write_text(digest + '  ' + asset_name + '\n', encoding='ascii')
    full_name = 'bandori-friends-full-windows.zip'
    full_archive = output / full_name
    with zipfile.ZipFile(full_archive, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as writer:
        for path in sorted(install.rglob('*')):
            relative = path.relative_to(install).as_posix()
            if path.is_file():
                writer.write(path, relative)
        writer.writestr('本地数据/', '')
    with zipfile.ZipFile(full_archive) as reader:
        if reader.testzip() is not None or '启动邦多利.cmd' not in reader.namelist():
            raise ValueError('Full ZIP verification failed')
    full_digest = sha256(full_archive)
    (output / (full_name + '.sha256')).write_text(full_digest + '  ' + full_name + '\n', encoding='ascii')
    report = {'archive': asset_name, 'sha256': digest, 'files': records,
              'archive_bytes': archive.stat().st_size,
              'full_archive': full_name, 'full_sha256': full_digest,
              'full_bytes': full_archive.stat().st_size,
              'user_data_included': False, 'entrypoint': entrypoint,
              'license_review': 'Separate resource/license review required before redistribution'}
    (output / 'release-verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return {'archive': str(archive), 'sha256': digest, 'full_archive': str(full_archive),
            'full_sha256': full_digest, 'files': len(records)}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle')
    parser.add_argument('output')
    parser.add_argument('--version', required=True)
    parser.add_argument('--entrypoint', default='邦多利自用版.exe')
    parser.add_argument('--owner', default='')
    parser.add_argument('--repo', default='')
    arguments = parser.parse_args()
    print(json.dumps(create(**vars(arguments)), ensure_ascii=False))
