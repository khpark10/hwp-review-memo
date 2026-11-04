@echo off
rem Web dashboard for llm_review: http://127.0.0.1:8765 opens in the browser.
rem Pick a file/folder, start, watch progress and logs, stop and resume.
rem Closing this window (or Ctrl+C) also stops a running review.
cd /d "%~dp0"
C:\Python312\python.exe -u webui.py %*
pause
