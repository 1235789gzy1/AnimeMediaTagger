@echo off
cd /d "%~dp0"
echo Starting AnimeMediaTagger Meme Frontend on http://127.0.0.1:8789 (API -> 127.0.0.1:8788)...
if not exist "dist\index.html" (
  echo Building dist first...
  call npm run build
)
call npx vite preview --host 0.0.0.0 --port 8789
pause
