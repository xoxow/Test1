#!/usr/bin/env python3
"""안드로이드 앱이 받아 갈 데이터 묶음을 lab/dist/에 만든다 (build_lab.py 다음에 실행).

  lab/dist/lab-data.js.gz, lab-pit.js.gz, lab-ev.js.gz   gzip 압축본
  lab/dist/lab-manifest.json   {version, built, files: {이름: {sha256(압축 전), size}}}

GitHub Actions가 이것을 릴리스 "lab-data"(사전 릴리스, 매일 덮어씀)에 올린다.
version은 내용 해시라서 데이터가 그대로면 앱은 다시 받지 않는다.
"""
import datetime as dt
import gzip
import hashlib
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILES = ["lab-data.js", "lab-pit.js", "lab-ev.js"]


def main():
    out = os.path.join(ROOT, "lab", "dist")
    os.makedirs(out, exist_ok=True)
    files = {}
    for name in FILES:
        raw = open(os.path.join(ROOT, "lab", name), "rb").read()
        files[name] = {"sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}
        with open(os.path.join(out, name + ".gz"), "wb") as f:
            f.write(gzip.compress(raw, compresslevel=9, mtime=0))
    version = hashlib.sha256("".join(files[n]["sha256"] for n in FILES).encode()).hexdigest()[:16]
    built = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    with open(os.path.join(out, "lab-manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"version": version, "built": built, "files": files}, f, indent=1)
    gz = sum(os.path.getsize(os.path.join(out, n + ".gz")) for n in FILES)
    print(f"lab/dist version {version} · 압축 {gz / 1e6:.1f}MB (원본 {sum(v['size'] for v in files.values()) / 1e6:.1f}MB)")


if __name__ == "__main__":
    main()
