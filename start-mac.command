#!/bin/bash
cd "$(dirname "$0")"
if ! command -v python3 >/dev/null; then
  echo "Python 3.12 이상을 먼저 설치하세요: https://www.python.org/downloads/"; read -r; exit 1
fi
if [ ! -d .venv ]; then
  echo "처음 실행: 필요한 프로그램을 설치합니다. 1~2분 걸릴 수 있습니다."
  python3 -m venv .venv || exit 1
  .venv/bin/python -m pip install -q --upgrade pip
fi
.venv/bin/python -m pip install -q -e . || { read -r; exit 1; }
exec .venv/bin/python -m msa.cli
