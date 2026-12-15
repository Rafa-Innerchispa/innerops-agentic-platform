@echo off
REM Run AFTER login, with Cursor fully quit (no tray icon).
echo Enable Nexus Cursor harness — quit Cursor first, then press a key.
pause
"C:\Program Files\Git\bin\bash.exe" -lc "export PATH=$HOME/.local/bin:$PATH; nexus cursor"
echo Re-open Cursor and select model Auto (nexus/auto). Open-weight toggle: Nexus Desktop.
pause