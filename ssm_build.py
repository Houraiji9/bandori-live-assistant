"""Explicit offline-helper build. Private Go/cache; never touches an Android device."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import urllib.request
import zipfile

ROOT=Path(__file__).resolve().parent
CACHE=ROOT/'tmp/upstream-ssm'
COMMIT='8682c11e80d58e711332d6f192547fb587438986'
VERSION='v0.3.3-0.20260925115047-8682c11e80d5'
MODULE_SUM='h1:YMklNDTC5Up/BTOOV/3EJ4GHxdqPFmRA99oOry3mlno='
GO_FILE='go1.27.4.windows-amd64.zip'
GO_SHA='178ab98950ac69ab25069307dc6ade79f3816e414cce95b4da166a115cde1e7e'
BINARY=ROOT/'vendor/ssm/ssm-helper.exe'
FLAGS=getattr(subprocess,'CREATE_NO_WINDOW',0)|getattr(subprocess,'BELOW_NORMAL_PRIORITY_CLASS',0)


def _sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def environment():
    env=dict(os.environ)
    env.update(GOMAXPROCS='2',CGO_ENABLED='0',GOTOOLCHAIN='local',GOWORK='off',
        GOMODCACHE=str(CACHE/'modcache'),GOPATH=str(CACHE/'gopath'),GOCACHE=str(CACHE/'build-cache'),
        GOPROXY='https://proxy.golang.org|https://goproxy.cn|direct',GOSUMDB='sum.golang.org',GOFLAGS='-p=2')
    return env


def ensure_go():
    private=CACHE/'toolchain/go/bin/go.exe'
    if private.is_file():return private
    for candidate in (shutil.which('go.exe'),r'C:\Program Files\Go\bin\go.exe',r'I:\Go\bin\go.exe'):
        if candidate and Path(candidate).is_file():
            output=subprocess.check_output([str(candidate),'version'],text=True,creationflags=FLAGS)
            import re
            match=re.search(r'go1\.(\d+)',output)
            if match and int(match[1])>=25:return Path(candidate)
    CACHE.mkdir(parents=True,exist_ok=True);archive=CACHE/GO_FILE
    if not archive.exists() or _sha(archive)!=GO_SHA:
        last=None
        for base in ('https://dl.google.com/go/','https://go.dev/dl/'):
            try:
                with urllib.request.urlopen(base+GO_FILE,timeout=60) as response,archive.with_suffix('.part').open('wb') as stream:
                    total=0
                    while True:
                        chunk=response.read(1024*1024)
                        if not chunk:break
                        total+=len(chunk)
                        if total>200_000_000:raise ValueError('Go archive exceeds limit')
                        stream.write(chunk)
                if _sha(archive.with_suffix('.part'))!=GO_SHA:raise ValueError('Official Go checksum mismatch')
                archive.with_suffix('.part').replace(archive);break
            except Exception as exc:last=exc
        else:raise RuntimeError('Official Go download failed') from last
    with zipfile.ZipFile(archive) as source:
        target=(CACHE/'toolchain').resolve()
        if any(not(target/name).resolve().is_relative_to(target) for name in source.namelist()):raise ValueError('Unsafe archive path')
        source.extractall(target)
    return private


def build():
    CACHE.mkdir(parents=True,exist_ok=True);go=ensure_go();env=environment()
    run=lambda args,cwd=CACHE:subprocess.run([str(go),*args],cwd=str(cwd),env=env,text=True,encoding='utf8',capture_output=True,check=True,creationflags=FLAGS)
    info=json.loads(run(['mod','download','-json','github.com/kvarenzn/ssm@'+VERSION]).stdout)
    if info.get('Origin',{}).get('Hash')!=COMMIT or info.get('Sum')!=MODULE_SUM or info.get('Version')!=VERSION:
        raise ValueError('Pinned upstream module identity/checksum mismatch')
    upstream=Path(info['Dir'])
    bridge=ROOT/'ssm_helper/bridge/ssmc_bridge.go.txt';main=ROOT/'ssm_helper/main.go'
    signature=hashlib.sha256(bridge.read_bytes()+main.read_bytes()).hexdigest()
    source=ROOT/'vendor/ssm/upstream';work=ROOT/'ssm_helper/build'
    source.parent.mkdir(parents=True,exist_ok=True)
    if not source.exists():shutil.copytree(upstream,source)
    # Original source files must remain unchanged. The only addition is the
    # explicitly identified format bridge in scores/local_ssmc_bridge.go.
    hashes={}
    for path in upstream.rglob('*'):
        if not path.is_file():continue
        relative=path.relative_to(upstream);digest=_sha(path)
        if _sha(source/relative)!=digest:raise ValueError('Upstream copied source modified: '+str(relative))
        hashes[str(relative).replace('\\','/')]=digest
    added=source/'scores/local_ssmc_bridge.go'
    unexpected=[str(path.relative_to(source)) for path in source.rglob('*.go')
                if path!=added and str(path.relative_to(source)).replace('\\','/') not in hashes]
    if unexpected:raise ValueError('Unexpected source added to upstream copy: '+repr(unexpected))
    # This explicitly owned local addition is updated on an explicit rebuild.
    # Every original upstream file was verified above and remains unchanged.
    shutil.copyfile(bridge,added)
    work.mkdir(exist_ok=True);shutil.copyfile(main,work/'main.go')
    mod='module local.bandori/ssm-offline-helper\n\ngo 1.25\n\nrequire github.com/kvarenzn/ssm '+VERSION+'\n\nreplace github.com/kvarenzn/ssm => '+json.dumps(source.as_posix(),ensure_ascii=False)+'\n'
    (work/'go.mod').write_text(mod,encoding='utf8')
    run(['mod','tidy'],work)
    BINARY.parent.mkdir(parents=True,exist_ok=True)
    run(['build','-p','2','-trimpath','-o',str(BINARY),'.'],work)
    license_source=upstream/'LICENSE';shutil.copyfile(license_source,ROOT/'ssm_helper/LICENSE.upstream')
    shutil.copyfile(license_source,BINARY.parent/'LICENSE.upstream')
    manifest=dict(upstream_url='https://github.com/kvarenzn/ssm',commit=COMMIT,module_version=VERSION,module_sum=MODULE_SUM,
        go_version=run(['version']).stdout.strip(),go_zip_sha256=GO_SHA,go_metadata_url='https://go.dev/dl/?mode=json',
        binary=str(BINARY),binary_sha256=_sha(BINARY),bridge_sha256=_sha(bridge),main_sha256=_sha(main),build_script_sha256=_sha(__file__),
        source=str(source),original_source_sha256=hashes,build_command='go build -p 2 -trimpath',
        licence='GPL-3.0-or-later; upstream LICENSE preserved',config_origin='pinned upstream main.go:769-775',
        limits=['SSMC does not carry Bestdori directional width; it is not reconstructed',
                'Isolated SSMC kind7 uses upstream tap semantics; default10ms, not degenerate1ms slide',
                'Duration/report intervals1..1000ms; finite FlickFactor(0,1], FlickPow[.1,8]; chart time0..86400s',
                'Upstream GenerateTouchEvent writes res.json; caller isolates this in a temporary CWD',
                'Graph colouring may rename equivalent pointers between runs; compare gestures modulo pointer names'])
    (BINARY.with_suffix('.build.json')).write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf8')
    (ROOT/'ssm_helper/SOURCE.json').write_text(json.dumps({k:v for k,v in manifest.items() if k not in ('original_source_sha256','binary','source')},ensure_ascii=False,indent=2),encoding='utf8')
    (BINARY.parent/'SOURCE.json').write_text(json.dumps({k:v for k,v in manifest.items() if k not in ('original_source_sha256','binary','source')},ensure_ascii=False,indent=2),encoding='utf8')
    print(json.dumps({key:manifest[key] for key in ('binary','binary_sha256','go_version','commit')},ensure_ascii=True),flush=True)
    return BINARY


if __name__=='__main__':build()
