"""Opt-in MuMu vendor SDK touch transport, never selected automatically.

Independent 1..10 contact IDs; down on an existing contact updates its position
(as implemented by MaaFramework MuMuPlayerExtras::touch_move). Vendor API has
no batch/commit primitive: commit() calls are serial, NOT an atomic chord.
Only reviewed, signed NetEase installed SDK hashes are loadable. No DLL is
bundled. No screenshot, root, DLL injection, or gameplay operation at import.
"""
import ctypes,hashlib,math,struct,sys
from pathlib import Path
from device import DeviceError

KNOWN_SDK_SHA256={
 '1e7f7eed471225b76372eab1646707499bc9a533ab56e96733412ad1422293ff',
 '599eb71f2313f52a924071585ae2e824ca64ccd1154782f8c521e6294ad4ce8c',
}
MOVE_EVIDENCE='https://github.com/MaaXYZ/MaaFramework/blob/main/source/MaaAdbControlUnit/EmulatorExtras/MuMuPlayerExtras.cpp'


def verified_sdk(install_root):
    root=Path(install_root).resolve()
    choices=('nx_main/sdk/external_renderer_ipc.dll','nx_device/12.0/shell/sdk/external_renderer_ipc.dll','shell/sdk/external_renderer_ipc.dll')
    path=next((root/p for p in choices if (root/p).is_file()),None)
    if path is None:raise DeviceError('未找到MuMu安装目录中的公开SDK')
    path=path.resolve()
    if not path.is_relative_to(root):raise DeviceError('SDK路径不在指定MuMu目录中')
    data=path.read_bytes();digest=hashlib.sha256(data).hexdigest()
    if digest not in KNOWN_SDK_SHA256:raise DeviceError('MuMu SDK未通过已审阅官方SHA256；更新后请重新核验，未加载DLL')
    offset=struct.unpack_from('<I',data,0x3c)[0]
    if data[offset:offset+4]!=b'PE\0\0' or struct.unpack_from('<H',data,offset+4)[0]!=0x8664:raise DeviceError('MuMu SDK必须为已核验x64 PE')
    return path,digest


def discover_sdk_roots():
    """Read installed-app registry only; unknown binaries are never loaded."""
    if sys.platform!='win32':return []
    import winreg
    roots=set()
    for hive in (winreg.HKEY_LOCAL_MACHINE,winreg.HKEY_CURRENT_USER):
        for flag in (winreg.KEY_WOW64_64KEY,winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(hive,r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',0,winreg.KEY_READ|flag) as base:
                    for n in range(winreg.QueryInfoKey(base)[0]):
                        try:
                            with winreg.OpenKey(base,winreg.EnumKey(base,n)) as key:
                                name=str(winreg.QueryValueEx(key,'DisplayName')[0])
                                if 'mumu' not in name.lower():continue
                                location=winreg.QueryValueEx(key,'InstallLocation')[0]
                                root=Path(location).resolve();verified_sdk(root);roots.add(str(root))
                        except (OSError,ValueError,DeviceError):continue
            except OSError:continue
    return sorted(roots)


class _NativeAPI:
    def __init__(self,root):
        if sys.platform!='win32' or ctypes.sizeof(ctypes.c_void_p)!=8:raise DeviceError('MuMu公开SDK仅用于Windows x64')
        self.path,self.sha256=verified_sdk(root)
        # Dependencies in the reviewed binaries are KERNEL32/RPCRT4 only.
        # Do not add CWD/PATH or arbitrary SDK directory dependencies to search.
        self.lib=ctypes.CDLL(str(self.path),winmode=0x800)
        def bind(name,args,result=ctypes.c_int):
            fn=getattr(self.lib,name);fn.argtypes=args;fn.restype=result;return fn
        integer=ctypes.c_int
        self.connect=bind('nemu_connect',[ctypes.c_wchar_p,integer])
        self.disconnect=bind('nemu_disconnect',[integer],None)
        self.display=bind('nemu_get_display_id',[integer,ctypes.c_char_p,integer])
        self.down=bind('nemu_input_event_finger_touch_down',[integer]*5)
        self.up=bind('nemu_input_event_finger_touch_up',[integer]*3)


class MuMuTouchBackend:
    def __init__(self,install_root,instance_index,package,display_size,*,api=None):
        if type(instance_index) is not int or instance_index<0:raise DeviceError('请明确指定MuMu实例编号')
        if not isinstance(package,str) or not package or not all(c.isalnum() or c in '._' for c in package):raise DeviceError('必须明确指定目标应用包名')
        if (not isinstance(display_size,(tuple,list)) or len(display_size)!=2 or
            any(type(v) is not int or v<=0 for v in display_size) or display_size[0]<=display_size[1]):raise DeviceError('SDK触控需要已确认的横屏逻辑尺寸')
        self.root=Path(install_root).resolve();self.index=instance_index;self.package=package;self.size=tuple(display_size)
        self.api=api;self.handle=0;self.display_id=None;self.closed=False;self.failed=False
        self.pending=[];self.planned={};self.active={};self.uncertain=set();self.unreleased_contacts=()
        self.capabilities=dict(contacts=10,finger_ids=(1,10),move='repeat_finger_down',atomic_commit=False,
            coordinate_space='logical-display-top-left-pixels',move_evidence=MOVE_EVIDENCE,
            cursor_coexistence_verified=False)
    def open(self):
        if self.handle:return self
        if self.closed:raise DeviceError('SDK会话已关闭，需明确新建')
        if self.api is None:self.api=_NativeAPI(self.root)
        self.handle=int(self.api.connect(str(self.root),self.index))
        if self.handle<=0:self.handle=0;raise DeviceError('MuMu SDK连接失败，未发送触控')
        try:
            self.display_id=int(self.api.display(self.handle,self.package.encode('utf-8'),0))
            if self.display_id<0:raise DeviceError('SDK无法确定目标应用display，未发送触控')
        except BaseException:
            self.api.disconnect(self.handle);self.handle=0;raise
        return self
    def touch(self,action,finger,x,y):
        if not self.handle or self.failed or self.closed:raise DeviceError('SDK触控已停止或未连接')
        if type(action) is not int or action not in (0,1,2) or type(finger) is not int or not 0<=finger<10:raise ValueError('无效SDK触点/动作')
        if not all(isinstance(v,(int,float)) and math.isfinite(v) and 0<=v<=1 for v in (x,y)):raise ValueError('SDK坐标必须在0至1')
        if (action==0)==(finger in self.planned):raise ValueError('SDK触点生命周期无效')
        if len(self.pending)>=4096:raise DeviceError('SDK待提交触控过多')
        self.pending.append((action,finger,float(x),float(y)))
        if action==1:self.planned.pop(finger)
        else:self.planned[finger]=(x,y)
    def commit(self):
        if not self.handle or self.failed:raise DeviceError('SDK提交不可用；不会自动换后端继续本局')
        events=self.pending;self.pending=[];width,height=self.size
        try:
            for action,finger,x,y in events:
                # Mark before call: a failure may have occurred after delivery.
                self.uncertain.add(finger)
                if action==1:ret=self.api.up(self.handle,self.display_id,finger+1)
                else:ret=self.api.down(self.handle,self.display_id,finger+1,round(x*(width-1)),round(y*(height-1)))
                if ret!=0:raise DeviceError('SDK触控返回错误码%s'%ret)
                self.uncertain.discard(finger)
                if action==1:self.active.pop(finger,None)
                else:self.active[finger]=(x,y)
        except Exception as exc:
            self.failed=True;self.release()
            raise DeviceError('MuMu SDK提交失败，本局停止；不自动回退续打') from exc
    def release(self):
        self.pending=[];self.planned={}
        if not self.handle:return not self.uncertain and not self.active
        for finger in sorted(set(self.active)|self.uncertain):
            try:ok=self.api.up(self.handle,self.display_id,finger+1)==0
            except Exception:ok=False
            if ok:self.active.pop(finger,None);self.uncertain.discard(finger)
            else:self.uncertain.add(finger);self.failed=True
        self.unreleased_contacts=tuple(sorted(set(self.active)|self.uncertain))
        return not self.unreleased_contacts
    def close(self):
        if self.closed:return not self.unreleased_contacts
        ok=self.release()
        if not ok:ok=self.release()  # One bounded cleanup retry, never a new down.
        if self.handle:
            try:self.api.disconnect(self.handle)
            except Exception:ok=False
        self.handle=0;self.closed=True
        return ok


if __name__=='__main__':
    # Static diagnostic only. No SDK loading, session, screenshot or input.
    import argparse,json
    parser=argparse.ArgumentParser(description='MuMu SDK静态核验，不连接实例/不发送触控')
    parser.add_argument('--inspect',metavar='INSTALL_ROOT')
    parser.add_argument('--discover',action='store_true')
    args=parser.parse_args()
    if args.inspect:
        path,digest=verified_sdk(args.inspect)
        print(json.dumps({'path':str(path),'sha256':digest,'loaded':False},ensure_ascii=False,indent=2))
    elif args.discover:print(json.dumps(discover_sdk_roots(),ensure_ascii=False,indent=2))
    else:parser.print_help()
