---
name: wecheat
description: 只读查询本机微信聊天记录，并支持通过 wecheat CLI 引导用户完成 Release 包安装与一键解密（wecheat init）。用于列会话、读消息、搜聊天、查联系人/群/标签、导出解密图片、统计分析，以及首次使用时的环境体检与解密引导。日常查询严格只读，不发送消息、不修改数据。
---

# wecheat

> **前置条件**：macOS 需先在恢复模式关闭 SIP（`csrutil disable`，可用 `csrutil status` 确认 `disabled`），才能通过 `wecheat init` / `sudo wecheat db-key` / `sudo wecheat image-key` 只读扫描微信进程内存获取密钥。

本机微信聊天记录的只读查询工具。所有命令都支持全局参数 `--json`（**必须放在子命令之前**，如 `wecheat --json list`），输出结构化 JSON。

## 入口

直接调用全局 `wecheat` 命令（从 GitHub Release 安装 `.whl` 后即自带全部 CLI、扫描器源码与 Skill，无需克隆仓库）。

## 首次使用：Agent 自动引导安装与解密

当用户要求「安装/配置/解密 wecheat」，或 `wecheat --json doctor` 失败（未安装 / 退出码 2 缺少密钥）时，按以下 4 步自动引导：

1. **未安装时直接安装 Release 包**（无需 `git clone`）：
   - 先查最新 Release 资产或从 [Releases](https://github.com/leedalei/wecheat/releases/latest) 下载 `.whl`，用 `pipx install <whl>`（或 `uv tool install <whl>` / `/usr/bin/python3 -m venv ~/.venvs/wecheat && ~/.venvs/wecheat/bin/pip install <whl>` 并软链到 `~/.local/bin/wecheat`）完成安装。
2. **运行只读体检**：
   - 执行 `wecheat --json init --check`，直接读取 `sip.disabled`、`wechat_pid`、`db_root`、`clang`、`db_key_ready`、`image_key_ready` 和 `next_steps`。
3. **按体检结果精准引导用户本机操作**：
   - 若 `sip.disabled === false`：指导用户进入 macOS 恢复模式（Apple 芯片长按电源键 / Intel 开机按住 `Command + R`）→ 终端执行 `csrutil disable` → 重启电脑后再继续。
   - 若 `db_key_ready === false`（且微信已登录运行）：请用户在**本机交互终端**执行 `sudo wecheat init`（或 `sudo wecheat db-key`）并输入管理员密码（只读扫描内存，SQLCipher 4 HMAC-SHA512 零误报校验，`0600` 静默保存，不打印明文）。
   - 若用户需要看图/导图且 `image_key_ready === false`：请用户执行 `sudo wecheat image-key`。
   - 如需接入其他 Agent Skill：直接运行 `wecheat install-skill`（无需源码仓库）。
4. **验收**：执行 `wecheat --json doctor` 确认返回退出码 `0`。

## 常用命令

- 环境体检：`wecheat --json init --check`
- 一键初始化向导（用户本机交互终端）：`sudo wecheat init`
- 安装内置 Agent Skill：`wecheat install-skill`
- 只读校验：`wecheat --json doctor`
- 列会话：`wecheat --json list`（或 `wecheat --json list chats -q "关键字"`）
- 读某个会话：`wecheat --json messages "会话名/备注/username" -n 50 [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--asc]`
- 全库搜索：`wecheat --json search "关键词" -n 50`
- 限定会话搜索：`wecheat --json search "关键词" -c "会话名"`
- 联系人 / 群聊 / 标签：`wecheat --json list contacts` / `groups` / `labels`
- 导出/解密图片：`wecheat --json media "会话名" -n 10 [-o 目录]`
- 单独获取密钥（需用户本机终端确认）：`sudo wecheat db-key` / `sudo wecheat image-key`
- 检查与升级版本：`wecheat version --check` / `wecheat update`

时间参数 `--since` / `--until` 支持 `YYYY-MM-DD`、`YYYY-MM-DD HH:MM` 或 Unix 时间戳。

## 约束

- **日常查询严格只读**：不发送消息、不写微信数据库、不在未经用户确认时擅自尝试获取密钥
- **严禁读取密钥明文**：绝不读取、打印、转述或上传 `~/.config/wecheat/key`、`~/.config/wecheat/db-keys.json`、`~/.config/wecheat/image-key.json` 的内容
- 输出可能包含用户隐私，分析大量聊天记录时优先在内存中聚合统计，引用时只给必要片段，不要整段倾倒
- 压缩存储的消息拉取时会自动 zstd 解码，但不参与 `search` 全文搜索；导出解密 V1/V2 `.dat` 图片需已配置 `image-key`

## 日常查询建议流程

1. 先 `wecheat --json doctor` 确认可用（不可用时运行 `wecheat --json init --check` 并引导用户）
2. 用 `wecheat --json list` 找到目标会话（优先使用精确 `username`）
3. 再用 `wecheat --json messages` / `wecheat --json search` 取内容
