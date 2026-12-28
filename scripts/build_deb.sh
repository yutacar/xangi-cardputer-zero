#!/usr/bin/env bash
# cardputer.cc (CardputerZero Store) 提出用の arm64 .deb パッケージをビルドするスクリプト（Battleship 構成準拠）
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
ARCH="arm64"
MAINTAINER="yutacar <yutacar@users.noreply.github.com>"

STAGE_DIR="$(mktemp -d)"
chmod 0755 "${STAGE_DIR}"
trap 'rm -rf "${STAGE_DIR}"' EXIT

APPLAUNCH_DIR="${STAGE_DIR}/usr/share/APPLaunch"
APP_LIB_DIR="${STAGE_DIR}/usr/lib/${PKG_NAME}"
DOC_DIR="${STAGE_DIR}/usr/share/doc/${PKG_NAME}"

mkdir -p \
  "${STAGE_DIR}/DEBIAN" \
  "${STAGE_DIR}/usr/bin" \
  "${APP_LIB_DIR}/src" \
  "${APPLAUNCH_DIR}/bin" \
  "${APPLAUNCH_DIR}/applications" \
  "${APPLAUNCH_DIR}/share/images" \
  "${DOC_DIR}"

# 1. Python ソースコード・設定テンプレート・ドキュメントを配置
cp "${ROOT_DIR}/src/"*.py "${APP_LIB_DIR}/src/"
cp "${ROOT_DIR}/.env.example" "${APP_LIB_DIR}/.env.example"
cp "${ROOT_DIR}/README.md" "${DOC_DIR}/README.md"
cp "${ROOT_DIR}/LICENSE" "${DOC_DIR}/LICENSE"

# 2. APPLaunch ラッパー（Exec=bin/xangi-cardputer-zero-launch）と /usr/bin シンボリックリンク
cat > "${APPLAUNCH_DIR}/bin/${PKG_NAME}-launch" <<'EOF'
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
chmod 0755 "${APPLAUNCH_DIR}/bin/${PKG_NAME}-launch"
ln -s "/usr/share/APPLaunch/bin/${PKG_NAME}-launch" "${STAGE_DIR}/usr/bin/${PKG_NAME}"

# 3. APPLaunch 用 .desktop と 8-bit PNG アイコン（パッケージ名プレフィックス準拠）
cp "${ROOT_DIR}/applaunch/${PKG_NAME}.desktop" \
   "${APPLAUNCH_DIR}/applications/${PKG_NAME}.desktop"
cp "${ROOT_DIR}/applaunch/${PKG_NAME}.png" \
   "${APPLAUNCH_DIR}/share/images/${PKG_NAME}.png"
chmod 0644 \
  "${APPLAUNCH_DIR}/applications/${PKG_NAME}.desktop" \
  "${APPLAUNCH_DIR}/share/images/${PKG_NAME}.png" \
  "${DOC_DIR}/README.md" \
  "${DOC_DIR}/LICENSE"

# 4. DEBIAN/control（Battleship と同じ Maintainer メール規約・依存パッケージ定義）
INSTALLED_SIZE="$(du -sk "${STAGE_DIR}/usr" | awk '{print $1}')"
cat > "${STAGE_DIR}/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_SIZE}
Maintainer: ${MAINTAINER}
Depends: python3, python3-pil, python3-evdev, python3-numpy, alsa-utils, fonts-noto-cjk
Homepage: https://github.com/yutacar/xangi-cardputer-zero
Description: Lightweight xangi AI assistant client for M5Stack CardputerZero
 Direct 320x170 RGB565 Framebuffer UI with real-time SSE streaming,
 Cloud STT voice input (Groq/Gemini/OpenAI), auto-detected camera live
 viewfinder with photo Q&A, automatic power-save mode, and 3-language UI.
EOF

mkdir -p "${OUT_DIR}"
rm -f "${OUT_DIR}/${PKG_NAME}_"*".deb"
DEB_PATH="${OUT_DIR}/${PKG_NAME}_${VERSION}_${ARCH}.deb"
dpkg-deb --root-owner-group --build "${STAGE_DIR}" "${DEB_PATH}"

echo ""
echo "==> ビルド完了: ${DEB_PATH}"
dpkg-deb --info "${DEB_PATH}"
echo "==> パッケージ内ファイル一覧:"
dpkg-deb --contents "${DEB_PATH}"
