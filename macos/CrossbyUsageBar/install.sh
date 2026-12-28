#!/usr/bin/env bash
set -euo pipefail

REPO_URL="https://github.com/ivanviragine/crossby.git"
SUBDIR="macos/CrossbyUsageBar"
APP_NAME="Crossby Usage.app"
REF="main"
DEST="/Applications"
OPEN_APP=1
SOURCE_DIR=""

usage() {
    cat <<'EOF'
Usage: install.sh [--ref <branch-or-tag>] [--dest <dir>] [--source <dir>] [--no-open]

Builds and installs Crossby Usage.app for the macOS menu bar.
EOF
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --ref)
            [[ $# -ge 2 ]] || { echo "Missing value for --ref" >&2; exit 2; }
            REF="$2"
            shift 2
            ;;
        --dest)
            [[ $# -ge 2 ]] || { echo "Missing value for --dest" >&2; exit 2; }
            DEST="$2"
            shift 2
            ;;
        --source)
            [[ $# -ge 2 ]] || { echo "Missing value for --source" >&2; exit 2; }
            SOURCE_DIR="$2"
            shift 2
            ;;
        --no-open)
            OPEN_APP=0
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
done

if [[ "$(uname -s)" != "Darwin" ]]; then
    echo "Crossby Usage requires macOS." >&2
    exit 1
fi

MACOS_VERSION="$(sw_vers -productVersion)"
MACOS_MAJOR="${MACOS_VERSION%%.*}"
if [[ ! "$MACOS_MAJOR" =~ ^[0-9]+$ ]] || (( MACOS_MAJOR < 14 )); then
    echo "Crossby Usage requires macOS 14 or newer (detected ${MACOS_VERSION})." >&2
    exit 1
fi

if ! command -v swift >/dev/null 2>&1; then
    echo "Swift Command Line Tools are required. Run: xcode-select --install" >&2
    exit 1
fi

if [[ -z "$SOURCE_DIR" ]]; then
    if [[ ! "$REF" =~ ^[A-Za-z0-9._/-]{1,120}$ ]] || [[ "$REF" == -* ]] || [[ "$REF" == *..* ]]; then
        echo "Invalid --ref value: ${REF}" >&2
        exit 2
    fi
    if ! command -v git >/dev/null 2>&1; then
        echo "git is required to fetch Crossby Usage sources." >&2
        exit 1
    fi
fi

WORKDIR="$(mktemp -d "${TMPDIR:-/tmp}/crossby-bar-XXXXXX")"
cleanup() {
    rm -rf "$WORKDIR"
}
trap cleanup EXIT

if [[ -n "$SOURCE_DIR" ]]; then
    if [[ ! -f "${SOURCE_DIR}/build-app.sh" ]]; then
        echo "Could not find build-app.sh in ${SOURCE_DIR}" >&2
        exit 1
    fi
    BUILD_DIR="${WORKDIR}/src"
    cp -R "$SOURCE_DIR" "$BUILD_DIR"
else
    echo "Fetching ${SUBDIR} from ${REPO_URL} (${REF})..."
    REPO_DIR="${WORKDIR}/repo"
    git clone --depth 1 --filter=blob:none --sparse --branch "$REF" -- "$REPO_URL" "$REPO_DIR"
    git -C "$REPO_DIR" sparse-checkout set "$SUBDIR"
    BUILD_DIR="${REPO_DIR}/${SUBDIR}"
fi

bash "${BUILD_DIR}/build-app.sh"
BUILT_APP="${BUILD_DIR}/dist/${APP_NAME}"
if [[ ! -d "$BUILT_APP" ]]; then
    echo "Build succeeded but ${BUILT_APP} was not found." >&2
    exit 1
fi

mkdir -p "$DEST"
TARGET_APP="${DEST%/}/${APP_NAME}"
STAGED_APP="${DEST%/}/.${APP_NAME}.installing.$$"

rm -rf "$STAGED_APP"
cp -R "$BUILT_APP" "$STAGED_APP"

if pgrep -fx "${TARGET_APP}/Contents/MacOS/CrossbyUsageBar" >/dev/null 2>&1; then
    pkill -fx "${TARGET_APP}/Contents/MacOS/CrossbyUsageBar" || true
    sleep 0.6
fi

rm -rf "$TARGET_APP"
mv "$STAGED_APP" "$TARGET_APP"

echo "Installed: ${TARGET_APP}"

if ! command -v crossby >/dev/null 2>&1; then
    echo "Note: 'crossby' CLI was not found on PATH. Install it with: uv tool install crossby" >&2
fi

if (( OPEN_APP == 1 )); then
    open -a "$TARGET_APP"
    echo "Launched Crossby Usage."
fi
