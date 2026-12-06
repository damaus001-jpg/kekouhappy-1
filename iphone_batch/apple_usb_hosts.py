"""Inspect and configure Apple USB UMDF device pooling on Windows."""

import argparse
import ctypes
from ctypes import wintypes
import os
import sys
from contextlib import contextmanager

if os.name == 'nt':
    import winreg


DEBUG_KEY = r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\WUDF\DebugMode'
WORKBENCH_KEY = r'SOFTWARE\PhoneWorkbench8070'
OWNER = 'AppleUsbHostIsolation'
ENUM_KEY = r'SYSTEM\CurrentControlSet\Enum'


def settings():
    return {
        'DebugModeBinaries': (['AppleUsbFilter.dll'], winreg.REG_MULTI_SZ),
        'DebugModeFlags': (0x02, winreg.REG_DWORD),
    }


def read_values(path, names):
    values = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            for name in names:
                try:
                    values[name] = winreg.QueryValueEx(key, name)
                except FileNotFoundError:
                    pass
    except FileNotFoundError:
        return None
    return values


def host_configuration():
    target = settings()
    existing = read_values(DEBUG_KEY, target)
    values = existing or {}
    owner = (read_values(WORKBENCH_KEY, [OWNER]) or {}).get(OWNER)
    owned = owner in ((1, winreg.REG_DWORD), (2, winreg.REG_DWORD))
    if owned and all(target[name] == value for name, value in values.items()):
        mode = 'isolated' if values == target else 'incomplete'
    elif values or owner is not None:
        mode = 'external'
    else:
        mode = 'default'
    return mode, existing, owner


@contextmanager
def configuration_lock():
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    for function in (kernel.ReleaseMutex, kernel.CloseHandle):
        function.argtypes = (wintypes.HANDLE,)
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    handle = kernel.CreateMutexW(None, False, r'Global\PhoneWorkbench8070AppleUsbHosts')
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kernel.WaitForSingleObject(handle, 5000) not in (0, 0x80):
            raise ValueError('另一个宿主设置操作正在运行，请稍后重试')
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)


def configure(mode):
    if mode not in ('isolate', 'restore'):
        raise ValueError('无效的宿主设置操作')
    access = winreg.KEY_READ | winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY
    with configuration_lock():
        current, existing, owner = host_configuration()
        if current == 'external':
            raise ValueError('检测到其他程序设置的 UMDF 配置，请先核对系统配置')
        if mode == 'isolate':
            if current == 'isolated':
                return
            if current == 'default':
                with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, WORKBENCH_KEY, 0, access) as key:
                    winreg.SetValueEx(key, OWNER, 0, winreg.REG_DWORD, 2 if existing is None else 1)
            with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, DEBUG_KEY, 0, access) as key:
                for name, (value, kind) in settings().items():
                    winreg.SetValueEx(key, name, 0, kind, value)
            return
        if current == 'default':
            return
        remove_key = False
        if existing is not None:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, DEBUG_KEY, 0, access) as key:
                for name in reversed(settings()):
                    if name in existing:
                        winreg.DeleteValue(key, name)
                subkeys, values, _ = winreg.QueryInfoKey(key)
                remove_key = owner[0] == 2 and subkeys == values == 0
        if remove_key:
            winreg.DeleteKeyEx(winreg.HKEY_LOCAL_MACHINE, DEBUG_KEY, winreg.KEY_WOW64_64KEY)
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, WORKBENCH_KEY, 0, access) as key:
            winreg.DeleteValue(key, OWNER)


def apple_usb_interfaces(config):
    length = wintypes.ULONG()
    flags = 0x101  # Enumerator and present devices only.
    for _ in range(3):
        if config.CM_Get_Device_ID_List_SizeW(ctypes.byref(length), 'USB', flags):
            break
        buffer = ctypes.create_unicode_buffer(length.value)
        result = config.CM_Get_Device_ID_ListW('USB', buffer, length.value, flags)
        if result == 0:
            return [instance for instance in buffer[:].split('\0')
                    if instance.upper().startswith(r'USB\VID_05AC&')]
        if result != 0x1A:  # Another device arrived between the two calls.
            break
    raise ValueError('无法读取 Windows USB 设备列表，请重试')


def parent_serial(config, instance):
    node, parent, length = (wintypes.ULONG() for _ in range(3))
    if (config.CM_Locate_DevNodeW(ctypes.byref(node), instance, 0)
            or config.CM_Get_Parent(ctypes.byref(parent), node, 0)
            or config.CM_Get_Device_ID_Size(ctypes.byref(length), parent, 0)):
        return None
    buffer = ctypes.create_unicode_buffer(length.value + 1)
    if config.CM_Get_Device_IDW(parent, buffer, len(buffer), 0):
        return None
    return buffer.value.rsplit('\\', 1)[-1].replace('-', '').lower()


def status(devices):
    if os.name != 'nt':
        raise ValueError('此功能仅支持 Windows')
    import psutil

    config = ctypes.WinDLL('cfgmgr32')
    numbers = {row['udid'].replace('-', '').lower(): row.get('number') for row in devices}
    groups = {}
    unconfirmed = 0
    detected = 0
    for instance in apple_usb_interfaces(config):
        parameters = f'{ENUM_KEY}\\{instance}\\Device Parameters'
        driver_list, kind = (read_values(parameters + r'\WUDF', ['DriverList']) or {}).get('DriverList', ([], 0))
        if kind != winreg.REG_MULTI_SZ or 'appleusbfilter' not in {driver.lower() for driver in driver_list}:
            continue
        detected += 1
        diagnostic = read_values(parameters + r'\WUDFDiagnosticInfo', ['HostPid', 'LifetimeID']) or {}
        try:
            pid = diagnostic['HostPid'][0]
            if isinstance(pid, bytes):
                pid = int.from_bytes(pid, 'little')
            host = psutil.Process(pid)
            if host.name().lower() != 'wudfhost.exe' or not diagnostic['LifetimeID'][0]:
                raise ValueError('Host is unavailable')
        except (KeyError, TypeError, ValueError, psutil.Error):
            unconfirmed += 1
            continue
        group = groups.setdefault(pid, {'pid': pid, 'interfaces': 0, 'devices': []})
        group['interfaces'] += 1
        if '&MI_' in instance.upper().split('\\')[1]:
            serial = parent_serial(config, instance)
        else:
            serial = instance.rsplit('\\', 1)[-1].replace('-', '').lower()
        number = numbers.get(serial)
        if number:
            group['devices'].append(number)
    return {'configuration': host_configuration()[0], 'interfaces': detected,
            'unconfirmed': unconfirmed, 'hosts': sorted(groups.values(), key=lambda group: group['pid'])}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode', choices=('isolate', 'restore'))
    args = parser.parse_args()
    if os.name != 'nt':
        parser.error('此功能仅支持 Windows')
    try:
        if not ctypes.windll.shell32.IsUserAnAdmin():
            raise ValueError('请从工作台授权管理员后运行')
        configure(args.mode)
        print('已保存苹果 USB 驱动宿主设置。请在方便时重启 Windows，再到工作台查看实际宿主分布。')
    except (OSError, ValueError) as error:
        print(f'宿主设置未完成：{error}')
        return 1
    finally:
        if sys.stdin.isatty():
            input('按回车关闭此窗口。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
