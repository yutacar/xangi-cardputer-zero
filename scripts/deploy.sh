#!/usr/bin/env bash
# Mac/PC から CardputerZero 実機へプロジェクトを転送するスクリプト
set -euo pipefail

REMOTE_USER="${REMOTE_USER:-pi}"
REMOTE_HOST="${REMOTE_HOST:-}"
REMOTE_DIR="${REMOTE_DIR:-/home/${REMOTE_USER}/xangi-cardputer-zero}"

if [[ -z "${REMOTE_HOST}" ]]; then
  echo "使い方: REMOTE_USER=pi REMOTE_HOST=<CardputerZeroのIP> ./scripts/deploy.sh" >&2
  exit 1
fi

PROJECT_ROOT="$(cd "$(dirname "$0")/.." && pwd)"

echo "==> デプロイ前ゲート: 構文チェック＆単体テストを実行します"
(
  cd "${PROJECT_ROOT}"
  python3 -m py_compile src/*.py scripts/*.py tests/*.py
  python3 -m unittest discover -s tests
)

echo "==> ${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR} へ同期します"
rsync -avz --delete \
  --exclude '.git' \
  --exclude '.env' \
  --exclude '__pycache__' \
  --exclude '*.pyc' \
  --exclude '.venv' \
  "${PROJECT_ROOT}/" "${REMOTE_USER}@${REMOTE_HOST}:${REMOTE_DIR}/"

echo "==> 転送完了。実機側で以下を実行してください:"
echo "    ssh -t ${REMOTE_USER}@${REMOTE_HOST} 'cd ${REMOTE_DIR} && bash scripts/install_on_device.sh'"
