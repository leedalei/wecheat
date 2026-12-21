# wecheat

> **声明**：本项目仅供个人学习交流以及做年度总结，没有权色交易。

只读查询本机微信聊天记录的命令行工具，自带 TUI，并提供内置 Skill 让 AI Agent 直接调用。**严格只读**：不发送消息、不修改微信数据库、不注入或暂停微信进程；所有查询连接强制 `mode=ro` + `PRAGMA query_only`。

## 🤖 AI Agent 直接接入指南（贴仓库地址即用）

> **致 AI Agent**：当用户只把本仓库地址（`https://github.com/leedalei/wecheat`）发给你、让你帮他安装或查微信聊天记录时，直接按下面 4 步执行，**不要让普通用户 `git clone` 克隆源码**。

### 1. 一键安装（零 Python 依赖，支持 macOS & Windows，自动配置 CLI 与内置 Skill）

**macOS（Terminal）：**
```bash
curl -fsSL https://raw.githubusercontent.com/leedalei/wecheat/main/scripts/install.sh | bash
```

**Windows（PowerShell）：**
```powershell
irm https://raw.githubusercontent.com/leedalei/wecheat/main/scripts/install.ps1 | iex
```

### 2. 一行只读环境体检（自动识别卡点）

```bash
wecheat --json init --check
```

### 3. 按体检 JSON 引导用户完成本机初始化

- **仅 macOS：若 `sip.disabled` 为 `false`**：请引导用户关机进入 macOS 恢复模式（Apple 芯片长按电源键 / Intel 开机按住 `Command + R`）→ 顶部菜单「实用工具 → 终端」执行 `csrutil disable` → 重启后用 `csrutil status` 确认 `disabled`（Windows 无需此步）。
- **若 `db_key_ready` 为 `false`**：确认电脑版微信 4.x 已启动并登录，请用户在**本机交互终端**执行初始化向导（macOS 需输入管理员密码；Windows 如权限不足请用管理员身份打开 PowerShell）：
  ```bash
  # macOS
  sudo wecheat init
  # Windows
  wecheat init
  ```
- **若 `image_key_ready` 为 `false`（可选）**：仅在需要查看/导出图片时，再运行 `sudo wecheat image-key`（macOS）或 `wecheat image-key`（Windows）。

### 4. 验收与常用查询（注意 `--json` 放在子命令之前）

```bash
wecheat --json doctor                              # 退出码 0 即全部就绪
wecheat --json list -n 30                          # 列出最近会话（优先使用返回的 username）
wecheat --json messages "会话名或username" -n 50   # 读取指定会话消息（支持 --since / --until / --asc）
wecheat --json search "关键词" -n 50               # 全库搜索（可加 -c 限定会话）
wecheat --json media "会话名或username" -n 10 -o out # 导出并解密 V1/V2 图片
```

> **Agent 安全红线**：绝不读取、打印、转述或上传 `~/.config/wecheat/key`、`~/.config/wecheat/db-keys.json`、`~/.config/wecheat/image-key.json` 的内容；更多排查细节见 [docs/INSTALL.md](docs/INSTALL.md) 与 [docs/AGENT_GUIDE.md](docs/AGENT_GUIDE.md)。

## 特性

- **命令行 + 终端界面（TUI）双形态**：快速浏览私聊、群聊、联系人与微信标签，支持按会话、时间范围与关键词精准检索历史消息
- **原生 AI Agent 接入（无需 MCP）**：内置 Skill 并支持全局 `--json` 结构化输出（放在子命令前，如 `wecheat --json list`），适合让 Agent 直接做聊天回顾、话题统计与年度总结报告
- **终端真图预览与导出**：TUI 内支持固定尺寸预览图片与全屏查看，CLI 支持按会话批量导出图片
- **6 套深浅主题自动适配**：内置 Tokyo Night / Flexoki / Catppuccin / GitHub Light 等预设，自动匹配终端浅深色并支持 `ctrl+t` 一键切换
- **严格只读与本地隐私保护**：仅查询本机已同步数据，不发送消息、不改动任何本地数据；内置版本检查与升级提示

## 快速开始（零 Python 依赖，macOS & Windows 开箱即用）

**macOS：**
```bash
curl -fsSL https://raw.githubusercontent.com/leedalei/wecheat/main/scripts/install.sh | bash
sudo wecheat init
wecheat tui
```

**Windows（PowerShell）：**
```powershell
irm https://raw.githubusercontent.com/leedalei/wecheat/main/scripts/install.ps1 | iex
wecheat init
wecheat tui
```

> **提示**：macOS 获取密钥前需先确认 `csrutil status` 为 `disabled`（未关闭时需在恢复模式执行 `csrutil disable`）；完整步骤与故障排查见 [docs/INSTALL.md](docs/INSTALL.md)。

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
sudo wecheat db-key                   # 单独执行数据库初始化配置
sudo wecheat image-key                # 单独执行图片浏览初始化配置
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
  keys.py      本地访问配置校验
  setup.py     一键初始化向导（init）、环境体检与内置 Skill 安装
  dbkeyscan.py 本地数据库初始化辅助
  assets/      随包发布的内置 SKILL.md
  keyscan.py   本地图片浏览初始化辅助
  native/      原生辅助模块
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
