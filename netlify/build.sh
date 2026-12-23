#!/usr/bin/env bash
# Сборка главной для Netlify: страница, скрипты и фото — статикой; живые данные — с Render (см. _redirects).
set -e
cd "$(dirname "$0")/.."
rm -rf netlify-dist
mkdir -p netlify-dist/api netlify-dist/media
cp web/site.html netlify-dist/index.html
cp web/face.js web/karen3d.js web/intro3d.js netlify/_redirects netlify-dist/
if [ -d web/media ]; then
  find web/media -maxdepth 1 -type f \( -iname '*.jpg' -o -iname '*.jpeg' -o -iname '*.png' -o -iname '*.webp' -o -iname '*.gif' -o -iname '*.mp4' -o -iname '*.webm' \) -exec cp {} netlify-dist/media/ \;
fi
# список фото для галереи (тот же ответ, что /api/media на Render)
PY=python3; $PY -c '' 2>/dev/null || PY=python   # на Windows python3 бывает заглушкой
$PY -c 'import os,json; d="netlify-dist/media"; open("netlify-dist/api/media","w",encoding="utf-8").write(json.dumps(sorted(os.listdir(d)), ensure_ascii=False))'
