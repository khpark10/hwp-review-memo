@echo off
rem Run claude-ollama.ps1 even when the PowerShell execution policy blocks .ps1 files.
rem Usage: claude-ollama.cmd -Model gemma4:31b   /   claude-ollama.cmd -CheckOnly
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0claude-ollama.ps1" %*
