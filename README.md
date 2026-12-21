# wecheat

> **⚠️ 使用前必看（macOS 必须先关闭 SIP）**：在 macOS 上获取微信数据库密钥（`sudo wecheat db-key`）或图片解密密钥（`sudo wecheat image-key`）需要读取本机微信进程内存，必须先关闭系统完整性保护（`csrutil disable`）。
>
> 1. 终端先检查状态：`csrutil status`（显示 `System Integrity Protection status: disabled.` 即已就绪）
> 2. 如未关闭：关机后进入 macOS 恢复模式（Apple 芯片长按电源键 / Intel 开机按住 `Command + R`）→ 顶部菜单「实用工具 → 终端」执行 `csrutil disable` → 重启电脑（详见 [docs/INSTALL.md](docs/INSTALL.md)）

只读查询本机微信聊天记录的命令行工具，自带 TUI，并提供 Skill 让 AI Agent 直接调用。

**严格只读**：不发送消息、不修改微信数据库、不注入或暂停微信进程。所有查询连接均强制 `mode=ro` + `PRAGMA query_only`；密钥仅在用户本机显式确认后通过只读内存扫描独立获取。

## 特性

- 独立闭环获取密钥：内置原生只读扫描器，自主提取 SQLCipher 4 数据库密钥（`sudo wecheat db-key`，HMAC-SHA512 零误报校验）与 V2 图片解密密钥（`sudo wecheat image-key`，PKCS7 零误报校验），不依赖任何第三方工具
- 三种用法：命令行、TUI、Agent Skill（不需要 MCP）
- 6 套深浅主题（Tokyo Night / Flexoki / Catppuccin / GitHub Light），按终端背景自动适配，可手动切换
- 所有命令支持全局参数 `--json`（放在子命令前，如 `wecheat --json list`），方便程序与 Agent 处理
- 内置版本检查与升级提示

## 快速开始（直接装 Release 包，无需克隆源码）

1. 从 [GitHub Releases](https://github.com/leedalei/wecheat/releases/latest) 下载最新的 `wecheat-<版本>-py3-none-any.whl` 并安装：

```bash
/usr/bin/python3 -m venv ~/.venvs/wecheat
~/.venvs/wecheat/bin/pip install --upgrade ~/Downloads/wecheat-*-py3-none-any.whl
mkdir -p ~/.local/bin && ln -sfn ~/.venvs/wecheat/bin/wecheat ~/.local/bin/wecheat
```

2. 一键完成环境检查、数据库/图片解密与 Skill 安装：

```bash
sudo wecheat init                     # 一站式向导：体检 -> 数据库取密 -> 图片取密 -> 装 Skill -> 验收
wecheat list                          # 查看最近会话
wecheat tui                           # 打开终端界面
```

> **让 AI Agent 带你走全流程**：如果你在用 MiniMax Code / Claude Code / Codex，直接把 [docs/INSTALL.md](docs/INSTALL.md) 发给它说「帮我安装 wecheat 并通过 `wecheat init` 引导我完成本机微信解密」即可；Agent 会通过 `wecheat --json init --check` 自动诊断卡点并逐步引导你。

## 文档

- 下载、安装与 Agent 引导解密 SOP：[docs/INSTALL.md](docs/INSTALL.md)
- Agent 介入与查询规范：[docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md)
- Agent Skill 定义：[skills/wecheat/SKILL.md](skills/wecheat/SKILL.md)

## 命令速查

```bash
sudo wecheat init                     # 一键体检、独立解密并安装 Agent Skill
wecheat --json init --check           # 纯只读体检（输出 JSON 与下一步建议，供 Agent 调用）
wecheat install-skill                 # 从安装包直接安装内置 Agent Skill（无需克隆源码）
wecheat doctor                        # 只读校验（密钥、库、统计）
wecheat list                          # 最近会话
wecheat list chats -q 关键字          # 过滤会话
wecheat list contacts -q 关键字       # 联系人
wecheat list groups                   # 群聊与成员数
wecheat list labels                   # 微信标签
wecheat messages "会话名" -n 50       # 某个会话的消息
wecheat search "关键词" -n 50         # 全库搜索
wecheat search "关键词" -c "会话名"   # 限定会话搜索
sudo wecheat db-key                   # 独立获取数据库解密密钥（SQLCipher 4 零误报校验）
sudo wecheat image-key                # 独立获取图片解密密钥（V2 PKCS7 零误报校验）
wecheat media "会话名" -n 10 -o out   # 导出并解密图片（V1/V2/明文）
wecheat tui                           # 终端界面
wecheat version --check               # 版本与更新检查
wecheat update                        # 给出升级方式（--apply 直接升级）
```

时间参数 `--since` / `--until` 支持 `YYYY-MM-DD`、`YYYY-MM-DD HH:MM` 或时间戳。

## 主题

TUI 默认按终端背景自动选择：终端上报浅色背景（`COLORFGBG` 的 bg 为 7 或 15）用 GitHub Light，否则用 Tokyo Night。

```bash
wecheat tui --theme tokyo-night
WECHEAT_THEME=catppuccin-mocha wecheat tui
```

TUI 内按 `ctrl+t` 循环切换主题。可选预设：`tokyo-night`、`flexoki-dark`、`catppuccin-mocha`、`github-light`、`flexoki-light`、`catppuccin-latte`，以及 `auto` / `light` / `dark`。

## 终端界面

```bash
wecheat tui
```

- 左侧默认展示「私聊」分组（每页 20 条）；按 `[` / `]` 或 `c` 切换分组（私聊/群聊/公众号/企微/全部），按 `p` / `n` 或 PageUp/PageDown 翻页
- 右侧消息按 IM 左右气泡排列（右=我、左=对方、中=系统），最新在底部，向上滚动加载更早一页，已隐藏滚动条
- 数字键 + Enter 序号跳转；PageUp / PageDown 翻页
- `/` 弹出搜索框，Esc 关闭
- 图片消息固定尺寸展示：支持明文与 V1/V2 .dat 终端真图渲染，缺密钥时显示占位框
- `q` 退出，`r` 刷新，`ctrl+t` 切换主题

## 版本与更新

```bash
wecheat version            # 当前版本
wecheat version --check    # 对比 GitHub Release（私有仓库会自动用 gh 鉴权）
wecheat update             # 有新版本时给出升级命令
wecheat update --apply     # 直接升级
```

## 发布

推送 `v*` 标签后，GitHub Actions 会在 macOS 与 Windows 上各跑一次自测，并由 macOS 构建 wheel 后直接发布 Release。不使用 artifact 存储，产物只有一个几十 KB 的纯 Python wheel。本地发版用：

```bash
scripts/release.sh 0.2.0          # 改版本号 + 提交 + 打标签
scripts/release.sh 0.2.0 --push   # 同上并推送
```

## 限制与隐私

- 只覆盖已同步到本机且可读的数据，不含离线期间未同步的手机消息
- 压缩存储的消息拉取时会自动 zstd 解码，但 `search` 全文搜索不覆盖压缩内容
- 导出或终端预览解密后的 V1/V2 `.dat` 图片需先运行 `sudo wecheat image-key`
- 聊天内容只在你本机处理；密钥文件请保持 0600，不要提交到仓库

## 目录结构

```
wecheat/
  config.py    路径与密钥发现
  keys.py      主口令派生与 SQLCipher 4 HMAC-SHA512 校验
  setup.py     一键初始化向导（init）、环境体检与内置 Skill 安装
  dbkeyscan.py 原生数据库密钥只读扫描与落盘
  assets/      随包发布的内置 SKILL.md
  keyscan.py   原生图片密钥只读扫描与反混淆
  native/      C 原生只读内存扫描器（dbkeys.c / memkeys.c）
  db.py        只读连接
  store.py    查询层（会话/联系人/消息/搜索/统计）
  theme.py    TUI 主题（6 套预设 + 自动判定）
  cli.py      命令行
  tui.py      终端界面
skills/wecheat/SKILL.md   Agent 调用说明
docs/                     安装与 Agent 指南
scripts/release.sh        发版脚本
tests/                    自测脚本
```
