"""한컴오피스 한글(Windows COM) 변환기.

Linux 배포 기본값은 LibreOffice + H2Orestart지만, 한컴오피스가 설치된
Windows에서는 한글 자체로 PDF와 HWPX를 만든다. 서비스 본체는 COM을 몰라도
되도록 이 파일에만 Windows 의존을 가둔다.

한글은 파일을 열 때 보안 확인창(모달)을 띄우고, 그 창이 떠 있는 동안
Open()/SaveAs() 호출이 그대로 멈춘다. 따라서 별도 스레드에서 그 창을 찾아
허용해 줘야 한다.
"""
from __future__ import annotations

import os
import subprocess
import threading
import time
from pathlib import Path

PROGID = 'HWPFrame.HwpObject'
OLE = b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1'


class ComError(RuntimeError):
    pass


def _hwp_pids() -> list[int]:
    try:
        out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq Hwp.exe', '/FO', 'CSV'],
                             capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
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


def kill_hwp() -> None:
    """남은 한글 프로세스를 정리한다(취소·시간 초과·이전 실행 잔여물)."""
    try:
        subprocess.run(['taskkill', '/F', '/IM', 'Hwp.exe'], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        pass


class _DialogWorker:
    """백그라운드에서 한글 보안 확인창의 기본 버튼을 누른다."""

    def __init__(self, interval: float = 0.08):
        self.interval = interval
        self.log: list[str] = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=1.0)

    def _run(self):
        import win32con
        import win32gui
        import win32process
        while not self._stop.is_set():
            try:
                pids = set(_hwp_pids())
                if pids:
                    handles = []

                    def collect(hwnd, _):
                        _, pid = win32process.GetWindowThreadProcessId(hwnd)
                        if pid in pids and win32gui.IsWindowVisible(hwnd):
                            handles.append(hwnd)
                        return True

                    win32gui.EnumWindows(collect, None)
                    for hwnd in handles:
                        if 'HwndWrapper' not in win32gui.GetClassName(hwnd):
                            continue
                        title = (win32gui.GetWindowText(hwnd) or '').strip()
                        left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                        if right - left >= 1000 or bottom - top >= 500:
                            continue
                        if '한글' in title or '.hwp' in title.lower():
                            continue
                        win32gui.PostMessage(hwnd, win32con.WM_COMMAND, 1, 0)
                        win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, win32con.VK_RETURN, 0)
                        win32gui.PostMessage(hwnd, win32con.WM_KEYUP, win32con.VK_RETURN, 0)
                        self.log.append(title[:20])
                        time.sleep(0.05)
            except Exception:
                pass
            time.sleep(self.interval)


def available() -> tuple[bool, str]:
    """한글 COM을 쓸 수 있는지 (설치 여부·버전) 확인한다."""
    try:
        import pythoncom
        import win32com.client
    except ImportError:
        return False, 'pywin32가 설치되어 있지 않습니다.'
    pythoncom.CoInitialize()
    hwp = None
    try:
        hwp = win32com.client.Dispatch(PROGID)
        return True, str(getattr(hwp, 'Version', '?'))
    except Exception as exc:  # pywintypes.com_error 포함
        return False, str(exc)
    finally:
        if hwp is not None:
            try:
                hwp.Quit()
            except Exception:
                pass
        pythoncom.CoUninitialize()


def _open(hwp, path: Path, fmt: str):
    try:
        hwp.RegisterModule('FilePathCheckDLL', 'FilePathCheckerModule')
    except Exception:
        pass
    try:
        hwp.SetMessageBoxMode(0x10000)
    except Exception:
        pass
    try:
        hwp.XHwpWindows.Item(0).Visible = False
    except Exception:
        pass
    time.sleep(0.4)
    return bool(hwp.Open(str(path), fmt, 'forceopen:true'))


def convert(source: Path, pdf: Path, hwpx: Path | None, timeout: int) -> str:
    """한글로 PDF(필수)와 HWPX 구조 사본(선택)을 만든다. 로그 문자열을 돌려준다."""
    import pythoncom
    import win32com.client

    header = source.open('rb').read(8)
    fmt = 'HWP' if header == OLE else 'HWPX'
    if fmt == 'HWPX' and source.suffix.lower() == '.hwp':
        fmt = 'HWP'
    for path in (pdf, hwpx):
        if path is not None and path.exists():
            path.unlink()

    worker = _DialogWorker().start()

    def abort():
        kill_hwp()

    watchdog = threading.Timer(max(timeout, 5), abort)
    watchdog.daemon = True
    watchdog.start()
    log: list[str] = [f'source={source.name} fmt={fmt} timeout={timeout}s']
    hwp = None
    pythoncom.CoInitialize()
    try:
        try:
            hwp = win32com.client.Dispatch(PROGID)
        except Exception as exc:
            raise ComError(f'한글(HWPFrame.HwpObject)을 실행하지 못했습니다: {exc}') from exc
        if not _open(hwp, source.resolve(), fmt):
            raise ComError('한글에서 문서를 열지 못했습니다.')
        try:
            result = hwp.SaveAs(str(pdf.resolve()), 'PDF', '')
            log.append(f'PDF SaveAs={result} exists={pdf.is_file()} size={pdf.stat().st_size if pdf.is_file() else 0}')
        except Exception as exc:
            raise ComError(f'한글이 PDF로 저장하지 못했습니다: {exc}') from exc
        if not pdf.is_file() or pdf.stat().st_size < 100:
            raise ComError('한글 PDF 저장 결과가 비어 있습니다.')
        if hwpx is not None:
            try:
                result = hwp.SaveAs(str(hwpx.resolve()), 'HWPX', '')
                log.append(f'HWPX SaveAs={result} exists={hwpx.is_file()}')
            except Exception as exc:
                log.append(f'HWPX SaveAs 실패(구조 추출은 PDF로 대체): {exc}')
    finally:
        watchdog.cancel()
        if hwp is not None:
            try:
                hwp.Quit()
            except Exception:
                pass
        time.sleep(0.3)
        worker.stop()
        pythoncom.CoUninitialize()
    if worker.log:
        log.append('보안 확인창 자동 허용 %d회' % len(worker.log))
    return '\n'.join(log)
