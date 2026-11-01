# -*- coding: utf-8 -*-
"""hwp_core.py — 한글 COM 제어의 공통 기반.

핵심: 한글은 파일을 열 때 '이 파일에 접근하려는 시도가 있습니다' 보안 확인창을
띄우는데, 이 창은 **모달**이라 h.Open() 호출이 그대로 블록된다. RPC 타임아웃 후
'-2147023170 (원격 프로시저를 호출하지 못했습니다)'로 실패하므로, 별도 스레드에서
확인창을 찾아 WM_COMMAND(IDOK)로 허용해 줘야 한다.

확인창은 다음 특징으로 식별한다(제목이 PUA 문자 '\uf53a글' 이라 문자열 매칭이 불안정).
  - 클래스: HwndWrapper[hwp.exe;;...]
  - 크기: 약 537x180 (1000x500 미만)
  - 제목: '한글'도 '.hwpx'도 포함하지 않음
"""
import os
import subprocess
import threading
import time

import pythoncom
import win32api
import win32com.client as win32
import win32con
import win32gui
import win32process

HWP_PROGID = "HWPFrame.HwpObject"


class _DialogWorker:
    """백그라운드에서 한글 확인창을 자동으로 허용/닫기."""

    def __init__(self, interval=0.08):
        self.interval = interval
        self._stop = threading.Event()
        self._thread = None
        self.log = []

    def start(self):
        self._stop.clear()
        del self.log[:]
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)

    def _hwp_pids(self):
        try:
            out = subprocess.run(
                ["tasklist", "/FI", "IMAGENAME eq Hwp.exe", "/FO", "CSV"],
                capture_output=True, text=True, timeout=5).stdout
        except Exception:
            return []
        pids = []
        for line in out.splitlines()[1:]:
            parts = line.split('","')
            if len(parts) > 1:
                try:
                    pids.append(int(parts[1].strip('"')))
                except ValueError:
                    pass
        return pids

    def _run(self):
        while not self._stop.is_set():
            try:
                pids = self._hwp_pids()
                if pids:
                    hwnds = []
                    def cb(h, r):
                        _, pid = win32process.GetWindowThreadProcessId(h)
                        if pid in pids and win32gui.IsWindowVisible(h):
                            r.append(h)
                        return True
                    win32gui.EnumWindows(cb, hwnds)
                    for h in hwnds:
                        if "HwndWrapper" not in win32gui.GetClassName(h):
                            continue
                        title = (win32gui.GetWindowText(h) or "").strip()
                        rect = win32gui.GetWindowRect(h)
                        wd, hg = rect[2] - rect[0], rect[3] - rect[1]
                        if wd >= 1000 or hg >= 500 or not title:
                            continue
                        if "한글" in title or ".hwpx" in title or ".hwp" in title:
                            continue
                        # 보안 확인창 -> 기본 버튼(접근 허용 / 모두 허용) 누르기
                        win32gui.PostMessage(h, win32con.WM_COMMAND, 1, 0)
                        win32gui.PostMessage(h, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                        win32gui.PostMessage(h, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
                        self.log.append(title[:20])
                        time.sleep(0.05)
            except Exception:
                pass
            time.sleep(self.interval)


def open_hwp(path, fmt="HWPX", visible=True, timeout=180, own_worker=True):
    """한글 문서를 연다. 보안 확인창은 자동 허용.

    own_worker=False 로 부르면 호출자가 이미 띄운 워커를 그대로 쓴다.
    (파일 열기 이후의 Save/SaveAs 구간까지 같은 워커로 덮고 싶을 때)

    Returns (hwp_object, ok)
    """
    pythoncom.CoInitialize()
    worker = _DialogWorker().start() if own_worker else None
    hwp = None
    try:
        hwp = win32.Dispatch(HWP_PROGID)
        try:
            hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule")
        except Exception:
            pass
        hwp.SetMessageBoxMode(0x10000)      # 대화상자 억제
        hwp.XHwpWindows.Item(0).Visible = visible
        time.sleep(0.6)
        ok = hwp.Open(os.path.abspath(path), fmt, "forceopen:true")
        return hwp, bool(ok)
    finally:
        if worker is not None:
            time.sleep(0.15)
            worker.stop()


def open_hwp_empty(visible=True):
    """빈 새 문서로 한글을 연다 (결과보고서 작성용)."""
    pythoncom.CoInitialize()
    hwp = None
    try:
        hwp = win32.Dispatch(HWP_PROGID)
        try:
            hwp.RegisterModule("FilePathCheckDLL", "FilePathCheckerModule")
        except Exception:
            pass
        hwp.SetMessageBoxMode(0x10000)
        hwp.XHwpWindows.Item(0).Visible = visible
        time.sleep(0.5)
        return hwp, True
    except Exception:
        if hwp is not None:
            try:
                hwp.Quit()
            except Exception:
                pass
        return None, False


def close_hwp(hwp):
    try:
        hwp.Quit()
    except Exception:
        pass


def hwp_is_installed():
    try:
        h = win32.Dispatch(HWP_PROGID)
        v = h.Version
        h.Quit()
        return True, v
    except Exception as e:
        return False, str(e)


def kill_stale_hwp():
    """이전 실행이 남긴 Hwp.exe 정리(같은 파일 잠금 방지)."""
    try:
        subprocess.run(["taskkill", "/F", "/IM", "Hwp.exe"],
                       capture_output=True, timeout=10)
        time.sleep(1.0)
    except Exception:
        pass