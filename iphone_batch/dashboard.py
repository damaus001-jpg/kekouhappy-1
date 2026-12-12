"""Run up to ten USB viewers with one active control and clipboard owner."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import hmac
import time
import urllib.request
from urllib.parse import urlsplit, parse_qs
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import contextmanager, nullcontext
from concurrent.futures import ThreadPoolExecutor, wait
import controller
from workspace_access import AccessVerifier, HEADER, signed_opener
from cpu_metrics import create_cpu_reader
from device_marks import DeviceMarks

ROOT = Path(__file__).resolve().parent

# Keep the implementation available, but preserve SMS task starting positions
# when switching devices and avoid background Home-screen badge queries.
AUTO_HOME_ON_DESELECT = False
UNREAD_ICON_BADGES_ENABLED = False
CONTINUOUS_BANNER_MONITOR_ENABLED = False


def launch_admin(executable, arguments):
    import ctypes
    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [
            ('cbSize', ctypes.c_ulong), ('fMask', ctypes.c_ulong),
            ('hwnd', ctypes.c_void_p), ('lpVerb', ctypes.c_wchar_p),
            ('lpFile', ctypes.c_wchar_p), ('lpParameters', ctypes.c_wchar_p),
            ('lpDirectory', ctypes.c_wchar_p), ('nShow', ctypes.c_int),
            ('hInstApp', ctypes.c_void_p), ('lpIDList', ctypes.c_void_p),
            ('lpClass', ctypes.c_wchar_p), ('hkeyClass', ctypes.c_void_p),
            ('dwHotKey', ctypes.c_ulong), ('hIcon', ctypes.c_void_p),
            ('hProcess', ctypes.c_void_p),
        ]
    info = ShellExecuteInfo()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x00000040  # SEE_MASK_NOCLOSEPROCESS
    info.lpVerb = 'runas'
    info.lpFile = str(executable)
    info.lpParameters = subprocess.list2cmdline(arguments)
    info.lpDirectory = str(ROOT)
    info.nShow = 1  # Show the console so its explanations are readable.
    shell = ctypes.WinDLL('shell32', use_last_error=True)
    shell.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
    shell.ShellExecuteExW.restype = ctypes.c_int
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        error = ctypes.get_last_error()
        if error == 1223:
            raise ValueError('已取消管理员授权；未做任何修改')
        raise ctypes.WinError(error)
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.GetProcessId.argtypes = [ctypes.c_void_p]
    kernel.GetProcessId.restype = ctypes.c_ulong
    kernel.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel.CloseHandle.restype = ctypes.c_int
    try:
        pid = kernel.GetProcessId(info.hProcess)
    finally:
        kernel.CloseHandle(info.hProcess)
    if not pid:
        raise ValueError('管理员脚本未成功启动')
    return pid


def discover_for_dashboard():
    """Keep the workbench available when the local Apple USB service is down."""
    try:
        return controller.discover(), None
    except (OSError, RuntimeError, ValueError) as error:
        return [], ('无法连接 Apple USB 设备服务（127.0.0.1:27015）。'
                    '请检查 Apple 官方设备软件及 Apple Mobile Device Service 是否已安装并运行，'
                    '恢复后点击“刷新设备”。详细错误：' + str(error))


def reveal_developer_mode(udid):
    if udid not in {row['udid'] for row in controller.discover()}:
        raise ValueError('手机已断开，请重新连接后重试')
    result = subprocess.run(
        controller.command_for(udid, ['amfi', 'reveal-developer-mode']),
        env=controller.device_environment(udid), capture_output=True, timeout=25,
        creationflags=0x08000000 if os.name == 'nt' else 0)
    if result.returncode:
        raise ValueError('显示入口失败，请解锁手机、确认信任此电脑后重试')
    return {'device': udid, 'message': '已请求显示入口。请重新打开手机“设置 → 隐私与安全性”，滑到最底部打开“开发者模式”，按提示重启并确认开启。'}


def play_notification_sound(device):
    """Play the Windows notification sound without browser autoplay restrictions."""
    if os.name=='nt':
        import winsound
        winsound.PlaySound('SystemNotification',winsound.SND_ALIAS | winsound.SND_ASYNC)


class CpuUsage:
    """Cache whole-computer load; HTTP threads never take blocking CPU samples."""
    def __init__(self, reader=None):
        self.sample = (None, 0)
        self.reader = reader

    def run(self, stopping):
        primed = False
        reader = self.reader
        try:
            while not stopping.is_set():
                try:
                    if reader is None:
                        reader = create_cpu_reader()
                    percent = reader()
                    # The first read only establishes this thread's baseline.
                    self.sample = (round(percent, 1), time.monotonic()) if primed else (None, 0)
                    primed = True
                except Exception:
                    self.sample = (None, 0)
                    primed = False
                stopping.wait(3)
        finally:
            close = getattr(reader, 'close', None)
            if close:
                close()

    def snapshot(self):
        percent, sampled_at = self.sample
        return percent if time.monotonic() - sampled_at <= 5 else None


class FocusManager:
    def __init__(self, devices, token, transport=None):
        self.devices = devices
        self.token = token
        self.active = None
        self.selected = None
        self.lock = threading.Lock()
        self.notification_users = {}
        self.transport = transport or self._transport

    def _transport(self, device, active):
        request = urllib.request.Request(f"http://127.0.0.1:{device['port']}/control-mode",
            data=json.dumps({'active':active}).encode(),
            headers={'Content-Type':'application/json', 'X-Control-Token':self.token}, method='POST')
        opener = signed_opener()
        with opener.open(request, timeout=5) as response:
            data=json.load(response)
        if data.get('active') is not active:
            raise RuntimeError('Device control state did not match requested state')

    def select(self, udid, *, ready=True):
        with self.lock:
            target = next((device for device in self.devices if device['udid']==udid),None)
            if target is None:
                raise ValueError('Unknown device')
            # All phones start read-only. Disable the previous owner before
            # enabling the next one; failed transitions leave no new owner.
            previous = self.active
            if previous == udid and ready:
                self.selected = udid
                return
            if previous is not None:
                old = next(device for device in self.devices if device['udid']==previous)
                if not self.notification_users.get(previous):
                    self.transport(old, False)
            self.active = None
            if not ready:
                # Selecting a USB phone for setup must not require a running viewer.
                self.selected = udid
                return
            try:
                if not self.notification_users.get(udid):
                    self.transport(target, True)
            except Exception:
                # If a reply was lost, revoke the possibly enabled target too.
                try:
                    self.transport(target, False)
                except Exception:
                    pass
                raise
            self.active = udid
            self.selected = udid

    @contextmanager
    def notification_lease(self, udid):
        """Grant background gestures independently for each device."""
        with self.lock:
            target=next((d for d in self.devices if d['udid']==udid),None)
            if target is None:raise ValueError('Unknown device')
            if not self.notification_users.get(udid) and self.active!=udid:
                try:self.transport(target,True)
                except Exception:
                    try:self.transport(target,False)
                    except Exception:pass
                    raise
            self.notification_users[udid]=self.notification_users.get(udid,0)+1
        try:
            yield
        finally:
            with self.lock:
                self.notification_users[udid]-=1
                if not self.notification_users[udid] and self.active!=udid:
                    self.transport(target,False)


def main():
    from host_access import require_dashboard_launch
    require_dashboard_launch()
    parser=argparse.ArgumentParser()
    parser.add_argument('--udid',action='append')
    parser.add_argument('--port',type=int,default=8070)
    parser.add_argument('--base-port',type=int,default=8080)
    parser.add_argument('--device-map',default=str(ROOT/'.device-data'/'workspace'/'device-map.json'))
    args=parser.parse_args()
    access=AccessVerifier()
    from device_policy import (load_enabled, load_transport, load_readonly, save_access,
                               connection_allowed, require_connection, save_sms_input_blocks,
                               sms_input_blocked)
    policy_path=ROOT/'.device-data'/'workspace'/'device-policy.json'
    sms_input_path=policy_path.with_name('sms-input-blocks.json')
    enabled=load_enabled(policy_path)
    readonly=load_readonly(policy_path)
    load_transport(policy_path)
    def control_allowed(device):
        return connection_allowed(device, enabled) and device['udid'] not in readonly
    def require_control(device):
        require_connection(device, enabled)
        if device['udid'] in readonly:raise ValueError('该设备仅监看，请先允许操作')
    discovered, device_discovery_error=discover_for_dashboard()
    requested=args.udid or [row['udid'] for row in discovered]
    # Do not query a known unavailable USB service again before HTTP startup.
    udids=controller.resolve_devices(requested) if requested and not device_discovery_error else []
    if not 1024 <= args.port <= 65535 or not 1024 <= args.base_port <= 65535-len(udids)+1:
        raise ValueError('Invalid ports')
    if args.port in range(args.base_port,args.base_port+len(udids)):
        raise ValueError('Dashboard and device ports must be different')
    token=secrets.token_urlsafe(32)
    devices=[{'udid':udid,'name':f'iPhone {index+1}', 'port':args.base_port+index}
             for index,udid in enumerate(udids)]
    from device_registry import DeviceRegistry
    registry=DeviceRegistry(devices,args.base_port,args.port,state_path=args.device_map)
    manager=FocusManager(devices,token)
    original_transport=manager.transport
    def guarded_transport(device, active):
        if active:require_control(device)
        return original_transport(device, active)
    manager.transport=guarded_transport
    children={}
    from viewer_retry import ViewerRetryPolicy
    retry_policy=ViewerRetryPolicy()
    generations={}
    from translation import TranslationError
    from workspace_service import WorkspaceService
    workspace_service=WorkspaceService()
    stopping=threading.Event()
    health_pool=ThreadPoolExecutor(max_workers=8,thread_name_prefix='viewer-health')
    input_readiness_pool=ThreadPoolExecutor(max_workers=4,thread_name_prefix='input-readiness')
    input_readiness_lock=threading.Lock()
    input_readiness={}
    trust_pending=set()
    trust_lock=threading.Lock()
    from device_reconnect import DeviceReconnects, reset_phone_session, repair_phone_trust, reboot_phone
    notification_monitor=None
    if CONTINUOUS_BANNER_MONITOR_ENABLED:
        from notification_monitor import NotificationMonitor
        notification_monitor=NotificationMonitor(devices,workspace_service.phone_lock,
            lambda device: nullcontext(),workspace_service.banner_notifications,
            lambda d: control_allowed(d) and not reconnects.pending(d['udid']) and viewer_ready(d),stopping,
            interval=2,lock_for=workspace_service.device_lock,manual_device=lambda: manager.selected,
            on_new_cards=play_notification_sound)
    unread_badge_monitor=None
    if UNREAD_ICON_BADGES_ENABLED:
        from unread_badge import UnreadBadgeMonitor
        unread_badge_monitor=UnreadBadgeMonitor(devices,workspace_service.unread_icon_badge,
            lambda d: connection_allowed(d,enabled) and not reconnects.pending(d['udid']) and viewer_ready(d),
            stopping,lambda:manager.selected,workspace_service.device_lock,interval=2)
    # Banner discovery has no legacy scan-policy or gesture-control lease.
    workspace_service.notification_runner.set_enabled(CONTINUOUS_BANNER_MONITOR_ENABLED)
    if notification_monitor is not None:notification_monitor.set_enabled(True)

    def start_viewer_now(device):
        if not connection_allowed(device, enabled):
            device['error']='已停用，未建立连接'
            return
        port=device['port']
        generations[device['udid']]=generations.get(device['udid'],0)+1
        with input_readiness_lock:
            input_readiness.pop(device['udid'],None)
        env={**os.environ,'PYTHONIOENCODING':'utf-8','PYTHONUTF8':'1','IPHONE_BATCH_CONTROL_TOKEN':token,'IPHONE_BATCH_TRANSLATION_URL':f'http://127.0.0.1:{args.port}/internal/translation'}
        logs=ROOT/'.device-data'/'diagnostics'
        logs.mkdir(parents=True,exist_ok=True)
        with (logs/f'dashboard-{port}.log').open('ab') as output:
            children[device['udid']]=subprocess.Popen(
                [sys.executable,str(ROOT/'controller.py'),'screen','--udid',device['udid'],'--port',str(port)],
                env=env,stdout=output,stderr=subprocess.STDOUT,
                creationflags=0x08000000 if os.name=='nt' else 0)

    def launch_viewer(device):
        if not connection_allowed(device,enabled):
            device['error']='已手动断开，画面与操作均已关闭'
            return
        if startup_queue.request(device):device['error']='排队等待接入，逐台准备画面…'

    def stop_viewer(device):
        workspace_service.notification_runner.retire(device['udid'])
        child=children.get(device['udid'])
        if child is None or child.poll() is not None:return
        from owned_viewer_process import stop_tree
        stop_tree(child.pid,ROOT/'controller.py',device['udid'])
        if children.get(device['udid']) is child:children.pop(device['udid'],None)

    def change_device_access(device, changes):
        nonlocal enabled, readonly
        with registry.lock:
            if device not in devices:raise ValueError('该手机已断开，请刷新设备列表')
            if reconnects.pending(device['udid']) or device['udid'] in trust_pending:
                raise ValueError('该手机正在连接或确认信任，请稍后操作')
            if not workspace_service.phone_lock.acquire(blocking=False):
                raise ValueError('手机任务正在执行，完成后再切换，草稿保持不变')
            lock=workspace_service.device_lock(device['udid'])
            acquired=False
            try:
                acquired=lock.acquire(blocking=False)
                if not acquired:raise ValueError('该手机正在处理任务，请稍后再切换')
                next_enabled=set(enabled if enabled is not None else registry.known)
                next_readonly=set(readonly)
                target=device['udid']
                if 'enabled' in changes:
                    if changes['enabled']:next_enabled.add(target)
                    else:next_enabled.discard(target)
                if 'readonly' in changes:
                    if changes['readonly']:next_readonly.add(target)
                    else:next_readonly.discard(target)
                save_access(policy_path, next_enabled, next_readonly)
                enabled,readonly=frozenset(next_enabled),frozenset(next_readonly)
                generations[target]=generations.get(target,0)+1
                with input_readiness_lock:input_readiness.pop(target,None)
                if not control_allowed(device):
                    with manager.lock:
                        if manager.active==target:
                            try:manager.transport(device,False)
                            except Exception:stop_viewer(device)
                            manager.active=None
                if not connection_allowed(device, enabled):
                    startup_queue.cancel(target)
                    stop_viewer(device)
                    retry_policy.reset(target)
                    device['error']='已手动断开，画面与操作均已关闭'
                    message='已断开此台，停止画面、解码和操作；不会自动重连'
                else:
                    child=children.get(target)
                    if child is None or child.poll() is not None:
                        retry_policy.reset(target)
                        device['error']='正在接入此台…'
                        launch_viewer(device)
                        message='已请求接入此台，正在准备画面'
                    else:
                        message='仅监看，鼠标、键盘、粘贴和手机操作已锁定' if target in readonly else '已允许操作'
                        if manager.selected==target and control_allowed(device):manager.select(target,ready=True)
                return {'ok':True,'enabled':connection_allowed(device,enabled),
                        'readonly':target in readonly,'message':message}
            finally:
                if acquired:lock.release()
                workspace_service.phone_lock.release()

    def refresh_connected_devices():
        nonlocal device_discovery_error
        discovered, device_discovery_error=discover_for_dashboard()
        if device_discovery_error:
            # An unavailable service is not proof that existing phones detached.
            raise ValueError(device_discovery_error)
        with registry.lock, workspace_service.phone_lock:
            # Preserve the row/selection while an intentional reboot temporarily
            # removes the phone from USB discovery. Its worker owns recovery.
            online={row['udid'] for row in discovered}
            discovered += [{'udid':d['udid']} for d in devices if d['udid'] not in online
                and reconnects.pending(d['udid']) and reconnects.snapshot(d['udid'])['reconnect_operation']=='reboot']
            with manager.lock:
                added,removed=registry.refresh(discovered)
                if manager.active not in {d['udid'] for d in devices}:manager.active=None
                if manager.selected not in {d['udid'] for d in devices}:manager.selected=None
            if notification_monitor is not None:notification_monitor.update_devices(devices)
            if unread_badge_monitor is not None:unread_badge_monitor.update_devices(devices)
            for device in removed:
                startup_queue.cancel(device['udid'])
                # A USB re-plug is a cold start: forget the previous readiness
                # so the first reconnect gets the initial startup timeout.
                startup_queue.discard_ready(device['udid'])
                stop_viewer(device)
            for device in devices:
                if device['udid'] in trust_pending or reconnects.pending(device['udid']) or startup_queue.pending(device['udid']):continue
                child=children.get(device['udid'])
                if child is not None and child.poll() is None:continue
                with input_readiness_lock:
                    input_readiness.pop(device['udid'],None)
                retry_policy.reset(device['udid'])
                try:launch_viewer(device)
                except OSError:device['error']='投屏启动失败，正在重试'
            return {'count':len(devices),'added':len(added),'removed':len(removed),'active':manager.active}

    def watch_viewers():
        while not stopping.wait(3):
          with registry.lock:
            for device in list(devices):
                if not connection_allowed(device, enabled):continue
                if startup_queue.pending(device['udid']):continue
                if startup_queue.terminal_failure(device['udid']):continue
                if device['udid'] in trust_pending or reconnects.pending(device['udid']):continue
                child=children.get(device['udid'])
                if child is not None and child.poll() is None:
                    continue
                with manager.lock:
                    if manager.active==device['udid']:
                        manager.active=None
                now=time.monotonic()
                last_error=None
                try:
                    path=ROOT/'.device-data'/'diagnostics'/f"dashboard-{device['port']}.log"
                    with path.open('rb') as log:
                        log.seek(max(0,path.stat().st_size-4096))
                        line=log.read().splitlines()[-1]
                        try:text=line.decode('utf-8')
                        except UnicodeDecodeError:text=line.decode('gb18030',errors='replace')
                        row=json.loads(text)
                        if row.get('status')=='error':last_error=str(row.get('message',''))[:240]
                except (OSError,ValueError,IndexError):
                    pass
                allowed=retry_policy.should_retry(device['udid'],generations.get(device['udid'],0),last_error,now)
                if not allowed:
                    device['error']=last_error or '投屏连接中断，稍后重试；也可点击设备列表刷新'
                    if retry_policy.requires_refresh(device['udid']):
                        device['error']+='；处理后点击设备列表刷新重试'
                    continue
                device['error']=last_error or '投屏进程退出，正在恢复；恢复后请重新选择手机'
                if stopping.is_set():
                    return
                try:launch_viewer(device)
                except OSError:device['error']='投屏启动失败，正在重试'

    def viewer_ready(device):
        return viewer_video_ready(device)

    viewer_ready_cache={}
    viewer_ready_cache_lock=threading.Lock()
    def viewer_ready_cached(device, ttl=2.0):
        """Reuse the last health probe for fast state polls; a disconnected or
        fresh viewer is naturally re-probed after the short ttl."""
        now=time.monotonic()
        with viewer_ready_cache_lock:
            cached=viewer_ready_cache.get(device['udid'])
            if cached and now-cached[0]<ttl:
                return cached[1]
        ready=viewer_ready(device)
        with viewer_ready_cache_lock:
            viewer_ready_cache[device['udid']]=(now,ready)
        return ready

    def viewer_video_ready(device):
        """A device is connected only after it supplies a decodable video config."""
        if not connection_allowed(device, enabled):return False
        child=children.get(device['udid'])
        if child is None or child.poll() is not None:return False
        try:
            opener=signed_opener()
            with opener.open(f"http://127.0.0.1:{device['port']}/codec",timeout=1) as response:
                info=json.load(response)
            ready=bool(info.get('codec') and info.get('description'))
            if ready and children.get(device['udid']) is child:retry_policy.reset(device['udid'])
            return ready
        except (OSError,ValueError,TypeError):
            return False

    def record_input_readiness(udid, future, generation=None):
        if generation is not None and generation!=generations.get(udid,0):return
        if not control_allowed({'udid':udid}):return
        now=time.monotonic()
        try:
            result=future.result()
        except Exception:
            result={'ok':False,'state':'unavailable'}
        with input_readiness_lock:
            if generation is not None and generation!=generations.get(udid,0):return
            if not control_allowed({'udid':udid}):return
            previous=input_readiness.get(udid,{})
            if result.get('state')=='busy':
                last_success=previous.get('last_success',0)
                input_age=result.get('input_confirmed_age')
                if type(input_age) in (int,float) and 0<=input_age<30:
                    last_success=max(last_success,now-input_age)
                ready=bool(last_success and now-last_success<30)
            else:
                ready=result.get('ok') is True and result.get('state')=='ready'
                last_success=now if ready else 0
            input_readiness[udid]={
                'ready':ready,'state':result.get('state','unavailable'),
                'checked_at':now,'last_success':last_success,
                'probe':result.get('probe')}

    def probe_input_readiness(device):
        require_control(device)
        request=urllib.request.Request(
            f"http://127.0.0.1:{device['port']}/input-readiness", data=b'{}',
            headers={'Content-Type':'application/json','X-Control-Token':token}, method='POST')
        opener=signed_opener()
        with opener.open(request,timeout=6) as response:
            return json.load(response)

    def input_readiness_snapshot(udid):
        now=time.monotonic()
        with input_readiness_lock:
            value=dict(input_readiness.get(udid,{ }))
        last_success=value.get('last_success',0)
        ready=bool(value.get('ready') and last_success and now-last_success<30)
        return {'control_ready':ready,
                'control_state':value.get('state','unknown') if ready else ('stale' if last_success else value.get('state','unknown')),
                'control_checked_age':round(now-value['checked_at'],1) if value.get('checked_at') else None}

    def watch_input_readiness():
        # Probe in small batches so a 15-phone hub is not hit with 15 new HID
        # handshakes at once. Idle-state reports contain no pressed keys/touches.
        while not stopping.is_set():
            current=[device for device in devices if control_allowed(device) and device['udid'] not in trust_pending and not reconnects.pending(device['udid']) and children.get(device['udid']) is not None and children[device['udid']].poll() is None]
            for offset in range(0,len(current),4):
                if stopping.is_set():return
                batch=current[offset:offset+4]
                futures=[]
                for device in batch:
                    future=input_readiness_pool.submit(probe_input_readiness,device)
                    future.add_done_callback(lambda result, device=device, generation=generations.get(device['udid'],0): record_input_readiness(device['udid'],result,generation))
                    futures.append(future)
                wait(futures,timeout=7)
            stopping.wait(3)

    def rebuild_device(device, reboot=False):
        require_connection(device, enabled)
        if reboot:require_control(device)
        lock=workspace_service.device_lock(device['udid'])
        acquired=False
        try:
            with registry.lock:
                if device not in devices:raise ValueError('手机已断开，请重新接入后刷新')
                if device['udid'] in trust_pending:raise ValueError('该手机正在等待信任确认')
                if not workspace_service.phone_lock.acquire(blocking=False):
                    raise ValueError('手机任务正在执行，请完成后再重新连接')
                try:
                    acquired=lock.acquire(blocking=False)
                    if not acquired:raise ValueError('该手机正在处理任务，请稍后重试')
                    if reboot:require_control(device)
                    with manager.lock:
                        startup_queue.cancel(device['udid'])
                        stop_viewer(device)
                        if manager.active==device['udid']:manager.active=None
                    with input_readiness_lock:input_readiness.pop(device['udid'],None)
                finally:workspace_service.phone_lock.release()
            # Only this explicit reconnect repairs trust. Keep the target's
            # lock while other phones remain usable during confirmation.
            if reboot:
                reconnects.stage(device['udid'],'rebooting')
                device['error']='正在重启手机；开机后工作台会自动重建画面'
                # Reboot takes longer than a warm reconnect (measured ~75 s).
                # Treat its next startup as a first setup so the queue gives
                # the initial timeout instead of the short ready-device one.
                startup_queue.discard_ready(device['udid'])
                reboot_phone(device,stopping,stage=lambda value:reconnects.stage(device['udid'],value))
            else:
                reconnects.stage(device['udid'],'trusting')
                device['error']='正在检查并修复信任连接；若手机弹出提示，请确认信任'
                repair_phone_trust(device,stopping=stopping)
                # Rebuilt trust means the phone was reset or re-flashed. Treat
                # its next startup as a first setup so the queue grants the
                # initial timeout for developer-image preparation.
                startup_queue.discard_ready(device['udid'])
            if stopping.is_set():raise ValueError('工作台正在关闭，设备恢复已停止')
            reset_error=None
            if not reboot:
                reconnects.stage(device['udid'],'resetting')
                device['error']='正在清理手机端远程会话…'
                try:
                    reset_phone_session(device,stopping=stopping)
                except Exception as error:
                    # A stale tunnel may reject cleanup; try a fresh viewer.
                    reset_error=str(error)[:320]
            with registry.lock:
                if device not in devices:raise ValueError('手机已断开，请重新接入后刷新')
                if stopping.is_set():raise ValueError('工作台正在关闭，设备恢复已停止')
                reconnects.stage(device['udid'],'starting')
                device['error']=('会话清理未确认，正在直接重建投屏：'+reset_error
                    if reset_error else '正在重建画面与操控连接…')
                retry_policy.reset(device['udid'])
                launch_viewer(device)
        except Exception as error:
            device['error']=str(error) if isinstance(error,(ValueError,RuntimeError)) else '重新连接未完成，请检查手机状态后重试'
            raise
        finally:
            if acquired:lock.release()

    def finish_reconnect(device):
        reconnects.stage(device['udid'],'checking')
        with registry.lock:
            if device not in devices:raise ValueError('手机已断开，请重新接入后刷新')
            if not workspace_service.phone_lock.acquire(blocking=False):return False
            try:
                # A user may have switched to another phone while this one
                # reconnects. Never steal that phone's control ownership.
                if manager.selected==device['udid']:manager.select(device['udid'],ready=True)
            finally:workspace_service.phone_lock.release()
        if manager.selected!=device['udid']:
            # Only the control owner needs an input-readiness verdict. An
            # unselected phone is legitimately in standby media mode; the
            # select path re-probes it when the user switches to it.
            device.pop('error',None)
            return True
        future=input_readiness_pool.submit(probe_input_readiness,device)
        record_input_readiness(device['udid'],future)
        if not input_readiness_snapshot(device['udid'])['control_ready']:
            raise ValueError('画面已恢复，但操控检查未通过，请检查手机或重试重新连接')
        device.pop('error',None)
        return True

    reconnects=DeviceReconnects(rebuild_device,viewer_video_ready,finish_reconnect,stopping,
        queued=lambda device:startup_queue.pending(device['udid']))

    from sms_tasks import SmsTaskRunner, SmsTaskWait
    def sms_task_devices():
        return {row['udid']: row for row in devices}
    def deliver_sms_task_unit(udid, job, item, unit_path):
        target=next((row for row in devices if row['udid']==udid),None)
        if target is None or not control_allowed(target):raise SmsTaskWait('等待所选手机重新接入并允许操作')
        if reconnects.pending(udid) or not viewer_ready(target) or udid in trust_pending:
            raise SmsTaskWait('等待所选手机画面与操控恢复')
        with workspace_service.device_lock(udid):
            with manager.notification_lease(udid):
                manager.transport(target, True)
                return workspace_service.send_campaign_unit(
                    udid,f"http://127.0.0.1:{target['port']}",unit_path)
    sms_task_runner=SmsTaskRunner(ROOT/'.device-data',sms_task_devices,
                                  deliver_sms_task_unit,stopping,
                                  publish_input_blocks=lambda blocked: save_sms_input_blocks(sms_input_path, blocked))

    def resume_sms_device(identifier, udid):
        target = next((row for row in devices if row['udid'] == udid), None)
        if target is None:
            raise ValueError('任务设备已不存在')
        require_control(target)

        def verify():
            lock = workspace_service.device_lock(udid)
            if not lock.acquire(blocking=False):
                raise ValueError('手机正在处理其他操作，设备仍保持暂停，请稍后重试')
            try:
                if reconnects.pending(udid) or udid in trust_pending or not viewer_ready(target):
                    raise ValueError('请等手机重新上线，再继续自动发送')
                try:
                    with manager.lock:
                        if manager.active == udid:
                            manager.transport(target, True)
                    page = workspace_service.native(udid, 'page', f"http://127.0.0.1:{target['port']}")
                except Exception as exc:
                    raise ValueError('未能确认短信列表，设备仍保持暂停，请检查手机后重试') from exc
                if page.get('page_type') != 'message_list' or not page.get('compose_available'):
                    raise ValueError('请先处理草稿并手动返回短信列表，再继续自动发送')
            finally:
                lock.release()

        return sms_task_runner.resume_device(identifier, udid, verify)

    def require_manual_input(udid):
        if sms_input_blocked(udid, sms_input_path):
            raise ValueError('此设备正在自动发送或交接，请先接管')
    device_marks=DeviceMarks(ROOT/'.device-data')

    cpu_usage = CpuUsage()
    from foreground_reader import ForegroundReader
    foreground_reader = ForegroundReader(workspace_service, lambda udid:
        manager.active == udid and manager.selected == udid
        and any(d['udid'] == udid and control_allowed(d) for d in devices)
        and not sms_input_blocked(udid, sms_input_path)
        and not reconnects.pending(udid))

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*unused):
            pass

        def respond(self, code, data, content_type='application/json; charset=utf-8'):
            body=data if isinstance(data,bytes) else json.dumps(data,ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header('Content-Type',content_type)
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def allowed(self):
            host=self.headers.get('Host','')
            return (self.client_address[0]=='127.0.0.1'
                and host==f'127.0.0.1:{args.port}'
                and self.headers.get('Origin') in (None,'http://'+host)
                and self.headers.get('Sec-Fetch-Site')!='cross-site'
                and access.verify(self.command,args.port,self.path,self.headers.get(HEADER)))

        def do_GET(self):
            if not self.allowed():
                return self.respond(403,{'error':'请从授权客户端打开短信工作台'})
            if self.path=='/':
                return self.respond(200,(ROOT/'web/workspace.html').read_bytes(),'text/html; charset=utf-8')
            assets = {'/dashboard.css': 'text/css; charset=utf-8', '/dashboard.js': 'text/javascript; charset=utf-8',
                      '/foreground.js': 'text/javascript; charset=utf-8',
                      '/workspace_theme.js': 'text/javascript; charset=utf-8',
                      '/workspace.js': 'text/javascript; charset=utf-8', '/gpt_export.js': 'text/javascript; charset=utf-8', '/contact_profile.js': 'text/javascript; charset=utf-8', '/electric-doodles.svg':'image/svg+xml', '/brand-logo.jpg': 'image/jpeg'}
            if self.path in assets:
                path = ROOT/'web'/self.path.lstrip('/')
                if path.is_file():
                    return self.respond(200, path.read_bytes(), assets[self.path])
                return self.respond(404, {'error': 'asset not found'})
            parsed = urlsplit(self.path)
            if parsed.path == '/api/apple-usb-hosts':
                from apple_usb_hosts import status
                try:
                    with registry.lock:
                        known_devices = list(registry.known.values())
                    return self.respond(200, status(known_devices))
                except (OSError, ValueError) as exc:
                    return self.respond(503, {'error': str(exc)})
            if parsed.path == '/api/sms-tasks':
                query=parse_qs(parsed.query)
                identifier=query.get('id',[''])[0]
                try:
                    if identifier:return self.respond(200,sms_task_runner.snapshot(identifier))
                    limit=int(query.get('limit',['20'])[0])
                    return self.respond(200,{'tasks':sms_task_runner.list(limit)})
                except (ValueError,TypeError):
                    return self.respond(404,{'error':'短信任务不存在或查询参数无效'})
            if parsed.path == '/api/sms-tasks/daily':
                return self.respond(200,{'tasks':sms_task_runner.daily_summary()})
            if parsed.path == '/api/cpu':
                return self.respond(200, {'cpu_percent': cpu_usage.snapshot()})
            if parsed.path == '/api/daily-stats':
                from daily_stats import daily_stats
                try:
                    return self.respond(200, daily_stats(ROOT / '.device-data', [d['udid'] for d in devices]))
                except (OSError, ValueError, TypeError):
                    return self.respond(200, {'day': None, 'sent_today': 0, 'replied_today': 0})
            if parsed.path == '/api/device-marks':
                return self.respond(200, device_marks.snapshot())
            if parsed.path == '/api/contact-profile':
                query = parse_qs(parsed.query)
                device = query.get('device', [''])[0]
                if device not in {d['udid'] for d in devices}:
                    return self.respond(400, {'error':'请选择有效的手机'})
                try:
                    if query.get('phone', [''])[0]:
                        return self.respond(200,workspace_service.contact_profile_by_phone(device,query['phone'][0]))
                    return self.respond(200,workspace_service.contact_profile(device,query.get('conversation',[''])[0]))
                except (ValueError,KeyError,OSError,TypeError):
                    return self.respond(400,{'error':'联系人资料读取失败，请刷新记录后重试'})
            if parsed.path == '/api/number-history':
                number = parse_qs(parsed.query).get('number', [''])[0]
                try:
                    from number_history import lookup
                    result = lookup(ROOT / '.device-data', number)
                    matched_devices = {row['device'] for row in [*result['conversations'], *result['sends']]}
                    labels = device_marks.snapshot().get('labels') or {}
                    with registry.lock:
                        result['device_numbers'] = {
                            udid: label for udid in matched_devices if udid
                            if (label := (labels.get(udid) or {}).get('number')
                                or registry.known.get(udid, {}).get('number'))
                        }
                    return self.respond(200, result)
                except ValueError as exc:
                    return self.respond(400, {'error': str(exc)})
                except (OSError, TypeError):
                    return self.respond(503, {'error': '号码查询暂不可用，请稍后重试'})
            if parsed.path == '/api/messages':
                device = parse_qs(parsed.query).get('device', [''])[0]
                if device not in {d['udid'] for d in devices}:
                    return self.respond(400, {'error': '请选择有效的手机'})
                from message_archive import conversations
                return self.respond(200, {'device': device, 'conversations': conversations(device)})
            if self.path!='/api/state':
                return self.respond(404,{'error':'not found'})
            rows=[]
            current_devices=list(devices)
            readiness=[viewer_ready_cached(device) for device in current_devices]
            sms_states=sms_task_runner.active_device_status()
            for device,ready in zip(current_devices,readiness):
                sms = sms_states.get(device['udid'], {})
                try:notifications=notification_monitor.snapshot(device['udid']) if notification_monitor is not None else {'state':'disabled','items':[],'card_count':0,'enabled':False}
                except KeyError:notifications={'state':'waiting','items':[],'card_count':0,'enabled':False}
                if ready:
                    device.pop('error',None)
                if not connection_allowed(device, enabled):
                    device['error']='已手动断开，画面与操作均已关闭'
                rows.append({**device,'ready':ready and not reconnects.pending(device['udid']),'active':manager.active==device['udid'],
                             'enabled':connection_allowed(device, enabled),
                             'readonly':device['udid'] in readonly,
                             'sms_task_busy':sms.get('busy', False),
                             'sms_task_active':bool(sms),
                             'sms_task_id':sms.get('id'),
                             'sms_paused':sms.get('paused', False),
                             'sms_resuming':sms.get('resuming', False),
                             **reconnects.snapshot(device['udid']),
                             **input_readiness_snapshot(device['udid']), 'trust_pending':device['udid'] in trust_pending,
                             'unread_badge':unread_badge_monitor.snapshot(device['udid']) if unread_badge_monitor is not None
                                 else {'state':'disabled','count':None,'updated_at':None,'error':None},
                             'notifications':notifications})
            return self.respond(200,{'devices':rows,'active':manager.active,'selected':manager.selected,'device_discovery_error':device_discovery_error,'scan_enabled':bool(notification_monitor and notification_monitor.enabled),'translation_enabled':False,'cpu_percent':cpu_usage.snapshot()})

        def do_POST(self):
            if not self.allowed():
                return self.respond(403,{'error':'请从授权客户端打开短信工作台'})
            if self.path == '/api/device-marks':
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=1*1024*1024:raise ValueError('标记数据为空或过大')
                    body=json.loads(self.rfile.read(length).decode('utf-8'))
                    return self.respond(200,device_marks.replace(body))
                except ValueError:
                    return self.respond(400,{'error':'标记数据保存失败，请刷新页面后重试'})
            if self.path == '/api/sms-tasks':
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=4*1024*1024:raise ValueError('短信任务请求为空或过大')
                    self.connection.settimeout(20)
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict):raise ValueError('短信任务格式无效')
                    selected=body.get('devices')
                    if not isinstance(selected,dict):raise ValueError('设备设置无效')
                    for udid in selected:
                        target=next((row for row in devices if row['udid']==udid),None)
                        if target is None:raise ValueError('所选设备已不存在，请刷新后重试')
                        require_control(target)
                        if body.get('startMode')=='immediate' and (
                                reconnects.pending(udid) or not viewer_ready(target)):
                            raise ValueError('立即发送所选设备尚未就绪，请恢复画面后重试')
                    result=sms_task_runner.create(body)
                    return self.respond(202,result)
                except (ValueError,TypeError,KeyError) as exc:
                    return self.respond(400,{'error':str(exc)})
                except Exception:
                    return self.respond(503,{'error':'短信任务未创建，请刷新设备状态后重试；没有发送短信'})
            if self.path in ('/api/sms-tasks/active/device-pause','/api/sms-tasks/active/device-resume'):
                try:
                    identifier=sms_task_runner.active_identifier()
                    if identifier is None:raise ValueError('当前没有正在运行的短信任务')
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=1024:raise ValueError('无效请求')
                    self.connection.settimeout(15)
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict):raise ValueError('无效请求')
                    device=body.get('device')
                    if not device:raise ValueError('缺少设备')
                    task=sms_task_runner.snapshot(identifier)
                    if device not in {row['udid'] for row in task.get('devices',[])}:
                        raise ValueError('任务中不存在该设备')
                    pausing=self.path.endswith('/device-pause')
                    if not pausing:
                        target=next((row for row in devices if row['udid']==device),None)
                        if target is None:raise ValueError('任务设备已不存在')
                        require_control(target)
                        return self.respond(200,resume_sms_device(identifier,device))
                    return self.respond(200,sms_task_runner.pause_device(identifier,device))
                except ValueError as exc:
                    return self.respond(400,{'error':str(exc)})
            if self.path.startswith('/api/sms-tasks/') and self.path.endswith('/resume'):
                try:
                    identifier=self.path.removeprefix('/api/sms-tasks/').removesuffix('/resume')
                    length=int(self.headers.get('Content-Length','0'))
                    body={}
                    if 0<length<=1024:
                        self.connection.settimeout(15)
                        parsed=json.loads(self.rfile.read(length))
                        if not isinstance(parsed,dict):raise ValueError('无效请求')
                        body=parsed
                    task=sms_task_runner.snapshot(identifier)
                    device=body.get('device')
                    if device is not None:
                        if device not in {row['udid'] for row in task.get('devices',[])}:
                            raise ValueError('任务中不存在该设备')
                        target=next((row for row in devices if row['udid']==device),None)
                        if target is None:raise ValueError('任务设备已不存在')
                        require_control(target)
                        return self.respond(200,resume_sms_device(identifier,device))
                    needed={item['device'] for item in task.get('items',[]) if item.get('status')=='queued'}
                    for configured in task['devices']:
                        if configured['udid'] not in needed:continue
                        target=next((row for row in devices if row['udid']==configured['udid']),None)
                        if target is None:raise ValueError('任务设备已不存在')
                        require_control(target)
                    if task.get('status')=='paused':
                        return self.respond(200,sms_task_runner.resume_paused(identifier))
                    return self.respond(200,sms_task_runner.resume_unsent(identifier))
                except ValueError as exc:
                    return self.respond(400,{'error':str(exc)})
            if self.path.startswith('/api/sms-tasks/') and self.path.endswith('/pause'):
                try:
                    identifier=self.path.removeprefix('/api/sms-tasks/').removesuffix('/pause')
                    length=int(self.headers.get('Content-Length','0'))
                    body={}
                    if 0<length<=1024:
                        self.connection.settimeout(15)
                        parsed=json.loads(self.rfile.read(length))
                        if not isinstance(parsed,dict):raise ValueError('无效请求')
                        body=parsed
                    device=body.get('device')
                    if device is None:
                        return self.respond(200,sms_task_runner.pause(identifier))
                    task=sms_task_runner.snapshot(identifier)
                    if device not in {row['udid'] for row in task.get('devices',[])}:
                        raise ValueError('任务中不存在该设备')
                    return self.respond(200,sms_task_runner.pause_device(identifier,device))
                except ValueError as exc:
                    return self.respond(400,{'error':str(exc)})
            if self.path.startswith('/api/sms-tasks/') and self.path.endswith('/cancel'):
                try:
                    identifier=self.path.removeprefix('/api/sms-tasks/').removesuffix('/cancel')
                    length=int(self.headers.get('Content-Length','0'))
                    body={}
                    if 0<length<=1024:
                        self.connection.settimeout(15)
                        parsed=json.loads(self.rfile.read(length))
                        if not isinstance(parsed,dict):raise ValueError('无效请求')
                        body=parsed
                    device=body.get('device')
                    if device is None:
                        return self.respond(200,sms_task_runner.cancel(identifier))
                    task=sms_task_runner.snapshot(identifier)
                    if device not in {row['udid'] for row in task.get('devices',[])}:
                        raise ValueError('任务中不存在该设备')
                    return self.respond(200,sms_task_runner.cancel_device(identifier,device))
                except ValueError as exc:
                    return self.respond(400,{'error':str(exc)})
            if self.path in ('/api/apple-usb-hosts/isolate', '/api/apple-usb-hosts/restore'):
                try:
                    if os.name != 'nt':
                        raise ValueError('此功能仅支持 Windows')
                    script = ROOT / 'apple_usb_hosts.py'
                    if not script.is_file():
                        raise ValueError('苹果 USB 宿主配置程序缺失，请重新安装工作台')
                    mode = self.path.rsplit('/', 1)[-1]
                    launch_admin(sys.executable, ['-I', '-B', '-S', str(script), mode])
                    return self.respond(202, {'message': '请查看管理员窗口。设置完成后，重启 Windows 使配置生效。'})
                except (ValueError, OSError) as exc:
                    return self.respond(400, {'error': str(exc)})
            if self.path == '/api/usb-stability/run':
                try:
                    script = ROOT / 'usb_stability.ps1'
                    if not script.is_file():
                        raise ValueError('USB 稳定性脚本缺失，请重新安装工作台')
                    if os.name != 'nt':
                        raise ValueError('此功能仅支持 Windows')
                    pid = launch_admin('powershell.exe',
                                       ['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script)])
                    return self.respond(200, {'ok': True, 'pid': pid,
                        'message': '已请求管理员运行设备掉线防护脚本，请在弹窗中点“是”，并按脚本窗口说明操作。'})
                except (ValueError, OSError) as exc:
                    return self.respond(400, {'error': str(exc)})
            if self.path == '/api/foreground':
                try:
                    length = int(self.headers.get('Content-Length', '0'))
                    if not 0 < length <= 4096:
                        raise ValueError('自动读取请求无效')
                    self.connection.settimeout(15)
                    body = json.loads(self.rfile.read(length))
                    if not isinstance(body, dict):
                        raise ValueError('自动读取请求无效')
                    if body.get('action') == 'cancel':
                        return self.respond(200, foreground_reader.cancel(body))
                    if body.get('action') == 'release':
                        return self.respond(200, foreground_reader.release(body))
                    device = next((d for d in devices if d['udid'] == body.get('device')), None)
                    action = body.get('action')
                    if action not in ('prepare', 'rebuild', 'probe', 'tick', 'sent_tail', 'progress', 'wall_presentation') or device is None:
                        raise ValueError('自动读取设备无效')
                    require_control(device)
                    if action == 'wall_presentation':
                        foreground_reader.identity(body)
                        foreground_reader.timing.record_presentation(device['udid'], body)
                        result = {'phase': 'presentation_recorded'}
                    elif action == 'progress':
                        result = foreground_reader.progress(body, device['udid'])
                    elif action in ('prepare', 'rebuild'):
                        result = foreground_reader.prepare(body, device['udid'], rebuild=action == 'rebuild')
                    elif action == 'probe':
                        result = foreground_reader.probe(body, device['udid'], f"http://127.0.0.1:{device['port']}")
                    elif action == 'sent_tail':
                        result = foreground_reader.verify_sent(body, device['udid'], f"http://127.0.0.1:{device['port']}")
                    else:
                        result = foreground_reader.tick(body, device['udid'], f"http://127.0.0.1:{device['port']}")
                    return self.respond(200, result)
                except (ValueError, TypeError, KeyError) as error:
                    return self.respond(400, {'error': str(error)})
            if self.path=='/api/devices/access':
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=1024:raise ValueError('无效请求')
                    self.connection.settimeout(15)
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict) or set(body)-{'device','enabled','readonly'}:raise ValueError('无效请求')
                    changes={key:body[key] for key in ('enabled','readonly') if key in body}
                    if not changes or any(type(value) is not bool for value in changes.values()):raise ValueError('开关状态无效')
                    device=next((d for d in devices if d['udid']==body.get('device')),None)
                    if device is None:raise ValueError('请选择已连接 USB 的手机')
                    return self.respond(200,change_device_access(device,changes))
                except (ValueError,TypeError) as error:return self.respond(400,{'error':str(error)})
                except Exception:return self.respond(503,{'error':'设备开关未完成，请检查状态；没有发送短信'})
            if self.path=='/api/notification-scan':
                return self.respond(410,{'error':'旧通知中心遍历已移除，现使用通知横幅发现'})
            if self.path in ('/api/devices/reconnect','/api/devices/reboot'):
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=1024:raise ValueError('无效请求')
                    self.connection.settimeout(10)
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict):raise ValueError('无效请求')
                    device=next((d for d in devices if d['udid']==body.get('device')),None)
                    if device is None:raise ValueError('请选择已连接的手机')
                    require_connection(device, enabled)
                    if device['udid'] in trust_pending:raise ValueError('该手机正在等待信任确认')
                    reboot=self.path=='/api/devices/reboot'
                    if reboot:
                        require_control(device)
                        if body.get('confirm')!=device['udid']:raise ValueError('请确认要重启的手机')
                    identifier=reconnects.begin(device,operation='reboot' if reboot else 'reconnect')
                    return self.respond(202,{'ok':True,'job':identifier,'message':
                        '正在重启此手机，开机后工作台会自动重连' if reboot else '正在重新连接此设备，请稍候'})
                except (ValueError,TypeError) as exc:return self.respond(400,{'error':str(exc)})
            if self.path=='/api/devices/trust':
                device=None
                acquired=False
                lock=None
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=1024:raise ValueError('无效请求')
                    self.connection.settimeout(100)
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict):raise ValueError('无效请求')
                    device=next((d for d in devices if d['udid']==body.get('device')),None)
                    if device is None:raise ValueError('请选择已连接的手机')
                    require_control(device)
                    if reconnects.pending(device['udid']):raise ValueError('该手机正在重新连接，请稍候')
                    if viewer_ready(device):raise ValueError('手机投屏已就绪，无需重新建立信任')
                    lock=workspace_service.device_lock(device['udid'])
                    acquired=lock.acquire(blocking=False)
                    if not acquired:raise ValueError('该手机正在处理其他任务，请稍后重试')
                    with trust_lock:
                        if device['udid'] in trust_pending:raise ValueError('该手机正在等待信任确认')
                        trust_pending.add(device['udid'])
                    device['error']='正在检查并修复信任连接；若手机弹出提示，请确认信任'
                    with manager.lock:
                        if manager.active==device['udid']:manager.active=None
                    stop_viewer(device)
                    result=repair_phone_trust(device,stopping=stopping)
                    with registry.lock:
                        if device['udid'] not in {d['udid'] for d in devices}:raise ValueError('信任已建立，但手机已断开，请重新连接')
                        retry_policy.reset(device['udid'])
                        # Rebuilt trust means the phone was reset or re-flashed:
                        # grant the initial startup timeout for image preparation.
                        startup_queue.discard_ready(device['udid'])
                        device['error']='信任已建立，正在检查开发者模式并启动投屏…'
                        launch_viewer(device)
                    return self.respond(200,{'ok':True,'message':result['message']+'；正在检查开发者模式并启动投屏'})
                except subprocess.TimeoutExpired:
                    if device:device['error']='信任确认超时，请解锁手机后重试'
                    return self.respond(504,{'error':'信任确认超时，请解锁手机后重试'})
                except (ValueError,TypeError) as exc:
                    if device and acquired:device['error']=str(exc)
                    return self.respond(400,{'error':str(exc)})
                except Exception:
                    return self.respond(503,{'error':'建立信任未完成，请检查手机连接后重试'})
                finally:
                    if acquired:
                        with trust_lock:trust_pending.discard(device['udid'])
                        lock.release()
            if self.path=='/api/devices/refresh':
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=1024:raise ValueError('无效请求')
                    self.connection.settimeout(10)
                    if not isinstance(json.loads(self.rfile.read(length)),dict):raise ValueError('无效请求')
                    return self.respond(200,refresh_connected_devices())
                except (ValueError,TypeError) as exc:
                    return self.respond(400,{'error':str(exc)})
                except Exception:
                    return self.respond(503,{'error':'USB 设备刷新未完成，请稍后重试'})
            if self.path=='/api/message-translation':
                return self.respond(410,{'error':'8070 已移除翻译功能'})
            if self.path=='/api/developer-mode/reveal':
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=1024:raise ValueError('无效请求')
                    self.connection.settimeout(10)
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict):raise ValueError('无效请求')
                    udid=body.get('device')
                    with workspace_service.phone_lock:
                        if not isinstance(udid,str) or udid not in {d['udid'] for d in devices} or manager.selected!=udid:
                            raise ValueError('请先选中要操作的手机')
                        # AMFI uses USB before Developer Mode can start the viewer.
                        if udid in readonly:
                            raise ValueError('该设备仅监看，请先允许操作')
                        with workspace_service.device_lock(udid):
                            require_manual_input(udid)
                            result=reveal_developer_mode(udid)
                    return self.respond(200,result)
                except (ValueError,TypeError) as exc:
                    return self.respond(400,{'error':str(exc)})
                except subprocess.TimeoutExpired:
                    return self.respond(504,{'error':'显示入口超时，请检查手机解锁与连接状态后重试'})
                except Exception:
                    return self.respond(503,{'error':'无法连接手机，请解锁并确认信任此电脑后重试'})
            if self.path=='/api/contact-profile':
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=128*1024:raise ValueError('联系人资料过长')
                    self.connection.settimeout(15)
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict) or not isinstance(body.get('fields'),dict):raise ValueError('联系人资料格式无效')
                    if body.get('device') not in {d['udid'] for d in devices}:raise ValueError('请选择有效的手机')
                    return self.respond(200,workspace_service.contact_profile(body['device'],body.get('conversation'),body['fields']))
                except (ValueError,TypeError,KeyError,OSError) as exc:
                    return self.respond(400,{'error':'联系人资料保存失败，请检查内容或刷新后重试'})
            if self.path=='/api/gpt-summary':
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=4*1024*1024:raise ValueError('汇总内容为空或过长')
                    self.connection.settimeout(15)
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict):raise ValueError('汇总请求无效')
                    from gpt_bridge import open_gpt_draft
                    return self.respond(200,open_gpt_draft(body.get('text')))
                except (ValueError,TypeError) as exc:
                    return self.respond(400,{'error':str(exc)})
                except Exception:
                    return self.respond(500,{'error':'复制或打开 ChatGPT 失败，请重试；没有发送任何内容'})
            if self.path=='/api/notification-policy':
                if notification_monitor is None:return self.respond(410,{'error':'横幅通知监控已关闭'})
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<4096:raise ValueError('无效请求')
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body.get('protected'),bool):raise ValueError('无效草稿状态')
                    notification_monitor.protect(body['device'],body['protected'])
                    return self.respond(200,{'ok':True})
                except (ValueError,KeyError,TypeError) as exc:
                    return self.respond(400,{'error':str(exc)})
            if self.path=='/api/workspace':
                try:
                    length=int(self.headers.get('Content-Length','0'))
                    if not 0<length<=32768: raise ValueError('请求过大')
                    self.connection.settimeout(15)
                    body=json.loads(self.rfile.read(length))
                    if not isinstance(body,dict): raise ValueError('请求格式无效')
                    device=next((d for d in devices if d['udid']==body.get('device')),None)
                    with workspace_service.phone_lock:
                        if device is None or manager.active!=device['udid']: raise ValueError('请先选中要操作的手机')
                        require_control(device)
                        if reconnects.pending(device['udid']):raise ValueError('该手机正在重新连接，请稍候')
                        with workspace_service.device_lock(device['udid']):
                            require_manual_input(device['udid'])
                            result=workspace_service.dispatch(device['udid'],body,f"http://127.0.0.1:{device['port']}")
                        if body.get('action')=='notifications':
                            if notification_monitor is not None:notification_monitor.record(device['udid'],result)
                        if body.get('action')=='open_notification':
                            if notification_monitor is not None:notification_monitor.acknowledge(device['udid'],body['notification_id'])
                    return self.respond(200,result)
                except (ValueError, TranslationError) as exc:
                    return self.respond(400,{'error':str(exc)})
                except subprocess.TimeoutExpired:
                    return self.respond(504,{'error':'手机操作超时，请核对手机状态，不自动重试发送'})
                except Exception:
                    return self.respond(500,{'error':'工作台操作失败，请刷新记录；发送结果不明时请先核对手机'})
            if self.path=='/internal/translation':
                return self.respond(410,{'error':'8070 已移除翻译功能','disabled':True})
            if self.path!='/api/select':
                return self.respond(404,{'error':'not found'})
            try:
                length=int(self.headers.get('Content-Length','0'))
                if not 0 < length <= 1024:
                    raise ValueError('Invalid request size')
                body=json.loads(self.rfile.read(length))
                with workspace_service.phone_lock:
                    target=next((d for d in devices if d['udid']==body['udid']),None)
                    if target is None:raise ValueError('Unknown device')
                    if reconnects.pending(target['udid']):raise ValueError('该手机正在重新连接，请稍候')
                    if target['udid'] in trust_pending:raise ValueError('该手机正在等待信任确认')
                    previous=manager.selected
                    if AUTO_HOME_ON_DESELECT and previous and previous!=target['udid']:
                        old=next((row for row in devices if row['udid']==previous),None)
                        if old and manager.active==previous and control_allowed(old) and viewer_ready(old) and not reconnects.pending(previous):
                            with workspace_service.device_lock(previous):
                                if manager.active==previous and control_allowed(old) and viewer_ready(old):
                                    request=urllib.request.Request(f"http://127.0.0.1:{old['port']}/manual-home",
                                        data=b'{}',headers={'Content-Type':'application/json'},method='POST')
                                    try:
                                        with signed_opener().open(request,timeout=5) as response:
                                            if response.status!=200:raise RuntimeError('Home action rejected')
                                    except Exception:
                                        # Selection remains available; the badge reader will
                                        # report unavailable until the device is on Home.
                                        pass
                    manager.select(body['udid'],ready=control_allowed(target) and viewer_ready(target))
                    readiness=input_readiness_snapshot(body['udid'])
                    if (not readiness['control_ready'] and control_allowed(target)
                            and viewer_ready(target) and not reconnects.pending(target['udid'])
                            and target['udid'] not in trust_pending):
                        # Stale readiness: refresh it in the background so the
                        # next state poll sees the control channel promptly
                        # instead of waiting for the next watch cycle.
                        future=input_readiness_pool.submit(probe_input_readiness,target)
                        future.add_done_callback(lambda result, udid=target['udid'],
                            generation=generations.get(target['udid'],0):
                            record_input_readiness(udid,result,generation))
                return self.respond(200,{'active':manager.active,'selected':manager.selected,**readiness})
            except (ValueError, KeyError, TypeError):
                return self.respond(400,{'error':'invalid device selection'})
            except Exception:
                return self.respond(503,{'error':'设备切换未完成，请稍后重试','active':manager.active})

    from viewer_start_queue import ViewerStartQueue
    import psutil
    def queued_start(device,ticket):
        with registry.lock:
            if device not in devices or not startup_queue.valid(device['udid'],ticket) or not connection_allowed(device,enabled):return False
            start_viewer_now(device)
            return True
    def startup_failed(device,error,ticket):
        with registry.lock:
            if not startup_queue.valid(device['udid'],ticket) or not connection_allowed(device,enabled):return
            stop_viewer(device)
            if (startup_queue.attempt(device['udid']) or 0)>0:
                device['error']='请重连此设备'
            elif isinstance(error,TimeoutError) and str(error).startswith('连接超过'):
                device['error']=str(error)+'；30秒后重试一次'
            else:
                device['error']='本次连接失败，已跳过；30秒后重试一次'
    def startup_ready(device):
        if not viewer_video_ready(device):
            child=children.get(device['udid'])
            if child is not None and child.poll() is not None:raise RuntimeError('该台接入进程已退出')
            return False
        return True
    startup_queue=ViewerStartQueue(queued_start,startup_ready,
        lambda device:connection_allowed(device,enabled),startup_failed,stopping,
        initial_startup_timeout=360,
        busy=lambda:psutil.cpu_percent(interval=.2)>75)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
    server.daemon_threads=True
    cpu_thread=threading.Thread(target=cpu_usage.run,args=(stopping,),name='system-cpu',daemon=True)
    try:
        cpu_thread.start()
        for device in devices:
            launch_viewer(device)
        threading.Thread(target=watch_viewers,daemon=True).start()
        threading.Thread(target=watch_input_readiness,daemon=True).start()
        if notification_monitor is not None:
            threading.Thread(target=notification_monitor.run,daemon=True).start()
        if unread_badge_monitor is not None:
            threading.Thread(target=unread_badge_monitor.run,name='unread-icon-badges',daemon=True).start()
        threading.Thread(target=sms_task_runner.run,name='sms-task-scheduler',daemon=True).start()
        def _warm_stats_caches():
            try:
                from daily_stats import warm_caches
                from message_archive import persist_anchored
                warm_caches(ROOT / '.device-data')
                for pattern in ('sms-live-*-reading.json', 'sms-live-*-translated.json'):
                    for path in (ROOT / '.device-data' / 'diagnostics').glob(pattern):
                        persist_anchored(path)
            except Exception:
                pass
        threading.Thread(target=_warm_stats_caches,name='daily-stats-warm',daemon=True).start()
        controller.emit({'status':'dashboard_ready','url':f'http://127.0.0.1:{args.port}/','devices':devices})
        server.serve_forever(poll_interval=0.25)
    finally:
        stopping.set()
        workspace_service.notification_runner.set_enabled(False)
        foreground_reader.close()
        if cpu_thread.is_alive():cpu_thread.join(timeout=2)
        startup_queue.close()
        health_pool.shutdown(wait=False,cancel_futures=True)
        input_readiness_pool.shutdown(wait=False,cancel_futures=True)
        server.server_close()
        # Stop children and their upstream viewers even when the parent exits.
        import psutil
        for child in list(children.values()):
            try:
                process=psutil.Process(child.pid)
                descendants=process.children(recursive=True)
                for descendant in reversed(descendants):
                    descendant.terminate()
                if child.poll() is None:
                    child.terminate()
                child.wait(timeout=5)
            except (psutil.NoSuchProcess,subprocess.TimeoutExpired):
                pass


if __name__=='__main__':
    try:
        main()
    except KeyboardInterrupt:
        pass
