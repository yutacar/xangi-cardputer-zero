#!/usr/bin/env bash
# cardputer.cc (CardputerZero Store) 提出用の arm64 .deb パッケージをビルドするスクリプト
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
MANIFEST="${ROOT_DIR}/app-builder.json"
OUT_DIR="${OUT_DIR:-${ROOT_DIR}/dist}"

if ! command -v dpkg-deb >/dev/null 2>&1; then
  echo "エラー: dpkg-deb が見つかりません（macOS: brew install dpkg / Linux: sudo apt install dpkg）" >&2
  exit 1
fi

PKG_NAME="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["package_name"])' "${MANIFEST}")"
VERSION="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["version"])' "${MANIFEST}")"
BIN_NAME="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["bin_name"])' "${MANIFEST}")"
ARCH="arm64"

STAGE_DIR="$(mktemp -d)"
chmod 0755 "${STAGE_DIR}"
trap 'rm -rf "${STAGE_DIR}"' EXIT

APP_INSTALL_DIR="${STAGE_DIR}/usr/lib/${PKG_NAME}"
mkdir -p \
  "${STAGE_DIR}/DEBIAN" \
  "${STAGE_DIR}/usr/bin" \
  "${APP_INSTALL_DIR}/src" \
  "${STAGE_DIR}/usr/share/APPLaunch/applications" \
  "${STAGE_DIR}/usr/share/APPLaunch/share/images"

# 1. Python ソースコードと設定テンプレートを配置（__pycache__ 除外）
cp "${ROOT_DIR}/src/"*.py "${APP_INSTALL_DIR}/src/"
cp "${ROOT_DIR}/.env.example" "${APP_INSTALL_DIR}/.env.example"
cp "${ROOT_DIR}/LICENSE" "${APP_INSTALL_DIR}/LICENSE"

# 2. ユーザー書き込み可能な ~/.config/xangi-cardputer-zero/.env を使う起動ラッパー
cat > "${STAGE_DIR}/usr/bin/${BIN_NAME}" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
APP_DIR="/usr/lib/xangi-cardputer-zero"
LEGACY_ENV="${HOME}/xangi-cardputer-zero/.env"
CONFIG_DIR="${XDG_CONFIG_HOME:-${HOME}/.config}/xangi-cardputer-zero"
ENV_FILE="${CONFIG_DIR}/.env"

if [[ -f "${LEGACY_ENV}" && ! -f "${ENV_FILE}" ]]; then
  ENV_FILE="${LEGACY_ENV}"
elif [[ ! -f "${ENV_FILE}" ]]; then
  mkdir -p "${CONFIG_DIR}"
  cp "${APP_DIR}/.env.example" "${ENV_FILE}"
  chmod 600 "${ENV_FILE}" || true
fi

cd "${APP_DIR}"
exec /usr/bin/python3 -m src.main --env "${ENV_FILE}" "$@"
EOF
chmod 0755 "${STAGE_DIR}/usr/bin/${BIN_NAME}"

# 3. APPLaunch 用 .desktop と 8-bit PNG アイコン（パッケージ名プレフィックス準拠）
cp "${ROOT_DIR}/applaunch/${PKG_NAME}.desktop" \
   "${STAGE_DIR}/usr/share/APPLaunch/applications/${PKG_NAME}.desktop"
cp "${ROOT_DIR}/applaunch/${PKG_NAME}.png" \
   "${STAGE_DIR}/usr/share/APPLaunch/share/images/${PKG_NAME}.png"
chmod 0644 \
  "${STAGE_DIR}/usr/share/APPLaunch/applications/${PKG_NAME}.desktop" \
  "${STAGE_DIR}/usr/share/APPLaunch/share/images/${PKG_NAME}.png"

# 4. DEBIAN/control（依存パッケージを自動解決）
INSTALLED_SIZE="$(du -sk "${STAGE_DIR}/usr" | awk '{print $1}')"
cat > "${STAGE_DIR}/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_SIZE}
Maintainer: yutacar <1263312+yutacar@users.noreply.github.com>
Depends: python3, python3-pil, python3-evdev, python3-numpy, alsa-utils, fonts-noto-cjk
Homepage: https://github.com/yutacar/xangi-cardputer-zero
Description: Lightweight xangi AI assistant client for M5Stack CardputerZero
 Direct 320x170 RGB565 Framebuffer UI with real-time SSE streaming,
 Cloud STT voice input (Groq/Gemini/OpenAI), auto-detected camera live
 viewfinder with photo Q&A, automatic power-save mode, and 3-language UI.
EOF

# 5. DEBIAN/postinst（デバイス権限グループを安全に付与）
cat > "${STAGE_DIR}/DEBIAN/postinst" <<'EOF'
#!/usr/bin/env bash
set -e
if id -u pi >/dev/null 2>&1; then
  usermod -aG video,input,audio pi 2>/dev/null || true
fi
exit 0
EOF
chmod 0755 "${STAGE_DIR}/DEBIAN/postinst"

mkdir -p "${OUT_DIR}"
DEB_PATH="${OUT_DIR}/${PKG_NAME}_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "${STAGE_DIR}" "${DEB_PATH}"

echo ""
echo "==> ビルド完了: ${DEB_PATH}"
dpkg-deb --info "${DEB_PATH}"
echo "==> パッケージ内ファイル一覧:"
dpkg-deb --contents "${DEB_PATH}"
