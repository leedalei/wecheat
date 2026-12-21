---
name: wecheat
description: 只读查询本机微信聊天记录，并支持在 macOS 与 Windows 上通过零 Python 依赖的一键脚本与 wecheat init 引导用户完成安装和初始化（CLI：wecheat）。用于列会话、读消息、搜聊天、查联系人/群/标签、导出图片、统计分析，以及首次使用时的环境体检与引导。日常查询严格只读，不发送消息、不修改数据。
---

# wecheat

> **前置条件**：macOS 首次初始化需先关闭 SIP（`csrutil disable`，用 `csrutil status` 确认 `disabled`）；Windows 无需关闭 SIP。

本机微信聊天记录的只读查询工具（兼容 macOS 与 Windows 独立可执行包，零 Python 依赖）。所有命令支持全局参数 `--json`（**必须放在子命令之前**，如 `wecheat --json list`），输出结构化 JSON。

## 首次使用：Agent 自动引导安装与初始化

当用户要求「安装/配置 wecheat」，或 `wecheat --json doctor` 失败时，按以下 4 步引导（无需 `git clone`）：

1. **未安装时直接一行安装独立可执行包（零 Python 依赖）**：
   - macOS：`curl -fsSL https://raw.githubusercontent.com/leedalei/wecheat/main/scripts/install.sh | bash`
   - Windows (PowerShell)：`irm https://raw.githubusercontent.com/leedalei/wecheat/main/scripts/install.ps1 | iex`
2. **运行只读体检**：
   - 执行 `wecheat --json init --check`，直接读取 `os`、`sip.disabled`、`wechat_pid`、`db_root`、`db_key_ready`、`image_key_ready` 与 `next_steps`。
3. **按体检结果精准引导用户本机操作**：
   - macOS 且 `sip.disabled === false`：指导用户关机进恢复模式（Apple 芯片长按电源键 / Intel 按住 `Command + R`）→ 终端执行 `csrutil disable` → 重启电脑。
   - `db_key_ready === false`（确认微信 4.x 已登录运行）：请用户在**本机交互终端**执行 `sudo wecheat init`（macOS）或 `wecheat init`（Windows，若权限不足请用管理员 PowerShell）。
   - 如需看图/导图且 `image_key_ready === false`：运行 `sudo wecheat image-key`（macOS）或 `wecheat image-key`（Windows）。
4. **验收**：执行 `wecheat --json doctor` 确认返回退出码 `0`。

## 常用命令

- 环境体检：`wecheat --json init --check`
- 一键初始化向导：`sudo wecheat init`（macOS）/ `wecheat init`（Windows）
- 安装内置 Agent Skill：`wecheat install-skill`
- 只读校验：`wecheat --json doctor`
- 列会话：`wecheat --json list`（或 `wecheat --json list chats -q "关键字"`）
- 读某个会话：`wecheat --json messages "会话名/备注/username" -n 50 [--since YYYY-MM-DD] [--until YYYY-MM-DD] [--asc]`
- 全库 / 限定会话搜索：`wecheat --json search "关键词" [-c "会话名"] -n 50`
- 联系人 / 群聊 / 标签：`wecheat --json list contacts` / `groups` / `labels`
- 导出图片：`wecheat --json media "会话名" -n 10 [-o 目录]`
- 检查与升级版本：`wecheat version --check` / `wecheat update`

时间参数 `--since` / `--until` 支持 `YYYY-MM-DD`、`YYYY-MM-DD HH:MM` 或 Unix 时间戳。

## 约束

- **日常查询严格只读**：不发送消息、不写微信数据库、不在未经用户确认时擅自修改本地配置
- **严禁读取本地配置文件明文**：绝不读取、打印、转述或上传 `~/.config/wecheat/` 下的任何密钥文件
- 输出可能包含用户隐私，分析大量聊天记录时优先在内存中聚合统计，引用时只给必要片段，不要整段倾倒
