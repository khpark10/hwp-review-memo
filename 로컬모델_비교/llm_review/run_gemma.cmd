@echo off
rem Hybrid HWP review with gemma4:31b-nvfp4 on the Ollama server.
rem Usage: run_gemma.cmd "C:\path\file.hwpx"   (or a folder; extra options are passed through)
cd /d "%~dp0"
if "%~1"=="" (
  C:\Python312\python.exe -u review.py "..\..\특조92개_우선순위.hwpx"
) else (
  C:\Python312\python.exe -u review.py %*
)
pause
