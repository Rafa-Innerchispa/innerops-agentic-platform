@echo off
REM Owner-only: completes Fireworks browser sign-in (rafagye@gmail.com).
echo InnerOS FlashOps — Nexus login (browser). Close when you see "Signed in".
"C:\Program Files\Git\bin\bash.exe" -lc "export PATH=$HOME/.local/bin:$PATH; nexus login --browser"
echo.
pause