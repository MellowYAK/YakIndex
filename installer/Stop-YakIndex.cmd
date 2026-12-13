@echo off
start "" /wait "%~dp0YakIndex.exe" --close-existing %*
if errorlevel 1 exit /b %errorlevel%
"%~dp0venv\Scripts\python.exe" -m yakindex.launcher stop %*
