#!/usr/bin/env bash
# 用法: scripts/release.sh <版本号> [--push]
# 作用: 跑自测 -> 改版本号 -> 提交 -> 打标签；加 --push 才推送到远端
set -euo pipefail

version="$1"
if [ -z "$version" ]; then
  echo "用法: scripts/release.sh <版本号> [--push]"
  exit 2
fi

cd "$(dirname "$0")/.."

if [ -n "$(git status --porcelain)" ]; then
  echo "工作区不干净，请先提交或暂存"
  exit 1
fi

python tests/test_basic.py

sed -i '' "s/^__version__ = .*/__version__ = \"$version\"/" wecheat/__init__.py
sed -i '' "s/^version = .*/version = \"$version\"/" pyproject.toml

git add wecheat/__init__.py pyproject.toml
git commit -m "chore: release v$version"
git tag "v$version"

echo "已提交并打标签 v$version"
if [ "$2" = "--push" ]; then
  git push origin main
  git push origin "v$version"
  echo "已推送，GitHub Actions 会自动构建并发布 Release"
else
  echo "确认无误后执行: git push origin main && git push origin v$version"
fi
