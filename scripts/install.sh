#!/usr/bin/env bash
# wecheat macOS 零依赖一键安装脚本（直接安装独立预编译包，无需 Python / Xcode / Homebrew）
# 用法: curl -fsSL https://raw.githubusercontent.com/leedalei/wecheat/main/scripts/install.sh | bash
set -euo pipefail

REPO="${WECHEAT_REPO:-leedalei/wecheat}"
INSTALL_ROOT="${WECHEAT_HOME:-$HOME/.local/share/wecheat}"
BIN_DIR="${WECHEAT_BIN_DIR:-$HOME/.local/bin}"
VERSION="${WECHEAT_VERSION:-latest}"

OS="$(uname -s)"
ARCH="$(uname -m)"
if [ "$OS" != "Darwin" ]; then
  echo "提示：当前脚本用于 macOS；Windows 请在 PowerShell 运行：" >&2
  echo "  irm https://raw.githubusercontent.com/${REPO}/main/scripts/install.ps1 | iex" >&2
  exit 1
fi

ASSET_NAME="wecheat-macos-arm64.tar.gz"
if [ "$ARCH" != "arm64" ]; then
  echo "提示：检测到架构 $ARCH，将尝试下载预编译包（若为 Intel Mac 请确认已启用 Rosetta 2）。"
fi

TMP_DIR="$(mktemp -d)"
trap 'rm -rf "$TMP_DIR"' EXIT

if [ "$VERSION" = "latest" ]; then
  API_URL="https://api.github.com/repos/${REPO}/releases/latest"
else
  API_URL="https://api.github.com/repos/${REPO}/releases/tags/${VERSION}"
fi

echo "=> 正在查询 ${REPO} (${VERSION}) 最新独立安装包..."
JSON_BODY="$(curl -fsSL -H 'Accept: application/vnd.github+json' "$API_URL")"
ASSET_URL="$(printf '%s' "$JSON_BODY" | tr ',' '\n' | grep '"browser_download_url"' | grep "${ASSET_NAME}" | head -n 1 | sed -E 's/.*"browser_download_url"[[:space:]]*:[[:space:]]*"([^"]+)".*/\1/')"

if [ -z "$ASSET_URL" ]; then
  echo "错误：未在 Release 中找到 ${ASSET_NAME}，请访问 https://github.com/${REPO}/releases 查看发布状态。" >&2
  exit 1
fi

ARCHIVE="$TMP_DIR/${ASSET_NAME}"
echo "=> 正在下载 ${ASSET_NAME}（零 Python 依赖独立包）..."
curl -fL --progress-bar "$ASSET_URL" -o "$ARCHIVE"

echo "=> 正在安装到 ${INSTALL_ROOT} ..."
rm -rf "$INSTALL_ROOT"
mkdir -p "$(dirname "$INSTALL_ROOT")"
tar -xzf "$ARCHIVE" -C "$TMP_DIR"
mv "$TMP_DIR/wecheat" "$INSTALL_ROOT"
xattr -dr com.apple.quarantine "$INSTALL_ROOT" >/dev/null 2>&1 || true

mkdir -p "$BIN_DIR"
ln -sfn "$INSTALL_ROOT/wecheat" "$BIN_DIR/wecheat"

# 自动安装内置 AI Agent Skill（MiniMax Code / Claude Code / Codex）
"$BIN_DIR/wecheat" install-skill >/dev/null 2>&1 || true

echo ""
echo "✓ wecheat 安装完成（零 Python 依赖）：$BIN_DIR/wecheat"
if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
  echo "提示：$BIN_DIR 尚未加入 PATH，执行以下一行即可全局使用 wecheat："
  echo "  echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.zshrc && source ~/.zshrc"
fi
echo ""
echo "下一步："
echo "  1. 环境体检：  $BIN_DIR/wecheat init --check"
echo "  2. 一键初始化：sudo $BIN_DIR/wecheat init"
echo "  3. 开始使用：  wecheat list  或  wecheat tui"
