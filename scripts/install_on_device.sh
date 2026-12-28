#!/usr/bin/env bash
# CardputerZero 実機上で依存パッケージ導入と APPLaunch アプリ登録を行うスクリプト
set -euo pipefail

APP_DIR="${APP_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
SERVICE_NAME="xangi-cardputer-zero.service"
TARGET_USER="${SUDO_USER:-$(whoami)}"
BIN_PATH="/usr/bin/xangi-cardputer-zero"
APPLAUNCH_APPS_DIR="/usr/share/APPLaunch/applications"
APPLAUNCH_IMAGES_DIR="/usr/share/APPLaunch/share/images"

echo "==> 1. 必要な OS パッケージを導入します（RAM 節約のため apt パッケージを優先）"
sudo apt-get update
sudo apt-get install -y \
  python3-pil \
  python3-evdev \
  python3-numpy \
  alsa-utils \
  fonts-noto-cjk

echo "==> 2. video / input / audio グループ権限を確認します (${TARGET_USER})"
sudo usermod -aG video,input,audio "${TARGET_USER}"

if [[ ! -f "${APP_DIR}/.env" ]]; then
  echo "==> 3. .env ファイルを作成します（後で XANGI_BASE_URL を編集してください）"
  cp "${APP_DIR}/.env.example" "${APP_DIR}/.env"
fi

echo "==> 4. APPLaunch と競合しないよう単独常駐サービスを削除します"
if systemctl list-unit-files | grep -q "^${SERVICE_NAME}"; then
  sudo systemctl disable --now "${SERVICE_NAME}" 2>/dev/null || true
fi
sudo rm -f "/etc/systemd/system/${SERVICE_NAME}"
sudo systemctl daemon-reload 2>/dev/null || true

echo "==> 5. 起動ラッパー (${BIN_PATH}) を配置します"
sudo tee "${BIN_PATH}" >/dev/null <<EOF
#!/usr/bin/env bash
set -euo pipefail
cd "${APP_DIR}"
exec /usr/bin/python3 -m src.main --env "${APP_DIR}/.env" "\$@"
EOF
sudo chmod +x "${BIN_PATH}"
sudo mkdir -p "/usr/share/APPLaunch/bin"
sudo ln -sf "${BIN_PATH}" "/usr/share/APPLaunch/bin/xangi-cardputer-zero-launch"

echo "==> 6. APPLaunch 用のアイコンと .desktop を登録します"
sudo mkdir -p "${APPLAUNCH_APPS_DIR}" "${APPLAUNCH_IMAGES_DIR}"
if [[ -f "${APP_DIR}/applaunch/xangi-cardputer-zero.png" ]]; then
  sudo cp "${APP_DIR}/applaunch/xangi-cardputer-zero.png" "${APPLAUNCH_IMAGES_DIR}/xangi-cardputer-zero.png"
elif [[ -f "${APP_DIR}/applaunch/xangi.png" ]]; then
  sudo cp "${APP_DIR}/applaunch/xangi.png" "${APPLAUNCH_IMAGES_DIR}/xangi-cardputer-zero.png"
else
  sudo /usr/bin/python3 "${APP_DIR}/scripts/generate_icon.py" "${APPLAUNCH_IMAGES_DIR}/xangi-cardputer-zero.png"
fi
sudo cp "${APP_DIR}/applaunch/xangi-cardputer-zero.desktop" "${APPLAUNCH_APPS_DIR}/xangi-cardputer-zero.desktop"

echo ""
echo "APPLaunch への登録が完了しました！"
echo "1) 接続先 URL を確認してください:"
echo "   cat ${APP_DIR}/.env"
echo "2) CardputerZero を再起動（または APPLaunch を再起動）するとランチャーに 'xangi' が表示されます:"
echo "   sudo reboot"
echo "3) アプリ終了してランチャーへ戻るには:"
echo "   Ctrl+Q または Tab -> 一番下の [Quit -> Launcher] を選択"
