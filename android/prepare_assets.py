#!/usr/bin/env python3
"""lab/app.html → 앱에 넣을 화면 파일(android/app/src/main/assets/)을 만든다.

  - 데이터 자리(<!--LAB-DATA-->)를 앱 내부 저장소 경로(/data/*.js)로 바꾼다. 데이터는 앱이 릴리스에서 받는다.
  - 차트 라이브러리는 CDN 대신 APK에 넣는다(오프라인에서도 열리게).
  - 문서 뼈대(doctype, charset, viewport)를 lab.html과 같은 방식으로 씌운다.
"""
import os
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "android", "app", "src", "main", "assets")
CDN = "https://cdn.jsdelivr.net/npm/lightweight-charts@4.1.3/dist/lightweight-charts.standalone.production.js"


def main():
    tpl = open(os.path.join(ROOT, "lab", "app.html"), encoding="utf-8").read()
    marker = "<!--LAB-DATA-->"
    assert marker in tpl and CDN in tpl, "lab/app.html 구조가 바뀌었다: 데이터 자리 또는 차트 라이브러리 주소를 찾을 수 없다"
    body = tpl.replace(marker, "".join(f'<script src="/data/{f}"></script>' for f in ("lab-data.js", "lab-pit.js", "lab-ev.js")))
    body = body.replace(CDN, "lib/lightweight-charts.js")
    os.makedirs(os.path.join(OUT, "lib"), exist_ok=True)
    with open(os.path.join(OUT, "app.html"), "w", encoding="utf-8") as f:
        f.write('<!DOCTYPE html>\n<html lang="ko">\n<head>\n<meta charset="UTF-8">\n'
                '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
                '<style>html,body{margin:0}[hidden]{display:none!important}</style>\n</head>\n<body>\n'
                + body + "\n</body>\n</html>\n")
    lib = os.path.join(OUT, "lib", "lightweight-charts.js")
    if not os.path.exists(lib):
        with urllib.request.urlopen(CDN, timeout=60) as r, open(lib, "wb") as f:
            f.write(r.read())
    print("assets:", sorted(os.listdir(OUT)), os.path.getsize(lib), "bytes chart lib")


if __name__ == "__main__":
    main()
