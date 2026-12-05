"""Find this workspace's existing application window on Windows."""

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QSysInfo


def activate_existing(lock, title):
    if sys.platform != "win32":
        return False
    pid, host, _application = lock.getLockInfo()
    if pid <= 0 or host.casefold() != QSysInfo.machineHostName().casefold():
        return False

    user32 = ctypes.WinDLL("user32")
    callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user32.EnumWindows.argtypes = [callback, wintypes.LPARAM]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetLastActivePopup.argtypes = [wintypes.HWND]
    user32.GetLastActivePopup.restype = wintypes.HWND
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]

    owner = wintypes.DWORD()
    caption = ctypes.create_unicode_buffer(256)
    found = False

    @callback
    def find_window(handle, _):
        nonlocal found
        user32.GetWindowThreadProcessId(handle, ctypes.byref(owner))
        if owner.value != pid or not user32.IsWindowVisible(handle):
            return True
        if not user32.GetWindowTextW(handle, caption, len(caption)) or caption.value != title:
            return True
        if user32.IsIconic(handle):
            user32.ShowWindowAsync(handle, 9)  # SW_RESTORE
        popup = user32.GetLastActivePopup(handle)
        user32.SetForegroundWindow(popup if popup and user32.IsWindowVisible(popup) else handle)
        found = True
        return False

    user32.EnumWindows(find_window, 0)
    return found
