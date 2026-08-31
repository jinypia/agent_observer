@echo off
rem Launch Agent Observer. Pass -Setup on first run to build the venv.
setlocal
pushd "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0run.ps1" %*
popd
endlocal
