#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_NAME="Crossby Usage.app"
DIST_DIR="${SCRIPT_DIR}/dist"
APP_DIR="${DIST_DIR}/${APP_NAME}"
CONTENTS_DIR="${APP_DIR}/Contents"
MACOS_DIR="${CONTENTS_DIR}/MacOS"
RESOURCES_DIR="${CONTENTS_DIR}/Resources"

cd "${SCRIPT_DIR}"

echo "Building CrossbyUsageBar (release)..."
swift build -c release

BIN_DIR="$(swift build -c release --show-bin-path)"
BIN_PATH="${BIN_DIR}/CrossbyUsageBar"

if [[ ! -x "${BIN_PATH}" ]]; then
    echo "Expected executable not found at ${BIN_PATH}" >&2
    exit 1
fi

echo "Assembling ${APP_DIR}..."
rm -rf "${APP_DIR}"
mkdir -p "${MACOS_DIR}" "${RESOURCES_DIR}"

cp "${BIN_PATH}" "${MACOS_DIR}/CrossbyUsageBar"
chmod +x "${MACOS_DIR}/CrossbyUsageBar"
cp "${SCRIPT_DIR}/Info.plist" "${CONTENTS_DIR}/Info.plist"
if [[ -d "${SCRIPT_DIR}/Resources" ]]; then
    cp -R "${SCRIPT_DIR}/Resources/." "${RESOURCES_DIR}/"
fi
printf "APPL????" > "${CONTENTS_DIR}/PkgInfo"

if command -v codesign >/dev/null 2>&1; then
    echo "Ad-hoc signing ${APP_NAME}..."
    codesign --force --sign - --deep "${APP_DIR}"
fi

echo "Built: ${APP_DIR}"
