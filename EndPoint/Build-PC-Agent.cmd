@echo off
setlocal
pushd "%~dp0" || exit /b 1
dotnet --list-sdks 2>nul | findstr /B /L "10." >nul
if errorlevel 1 (
  echo Install the .NET 10 SDK from https://dotnet.microsoft.com/download/dotnet/10.0
  pause
  exit /b 1
)
powershell.exe -NoProfile -File "Agent\build\build-windows.ps1"
if errorlevel 1 (
  echo Build failed. Check the messages above.
  pause
  exit /b 1
)
if not exist "Agent\output\windows-installer\WatcherInstaller.exe" (
  echo Installer was not produced.
  pause
  exit /b 1
)
echo Build succeeded. Run WatcherInstaller.exe as administrator on the target PC.
explorer.exe /select,"%CD%\Agent\output\windows-installer\WatcherInstaller.exe"
popd
