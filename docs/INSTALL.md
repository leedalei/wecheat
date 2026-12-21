# 下载、安装与一键解密指南（支持 AI Agent 自动引导）

> **致 AI Agent**：普通用户**不需要 `git clone` 克隆源码**！直接帮用户安装 GitHub Release 的 `.whl` 包，然后调用 `wecheat --json init --check` 按返回的 `next_steps` 引导用户完成初始化与解密即可。
> - **由 Agent 自动完成**：下载安装 Release `.whl`、执行 `wecheat --json init --check` 体检、运行 `wecheat install-skill` 与 `wecheat --json doctor` 验收。
> - **必须交由用户本机操作**：进入恢复模式关闭 SIP（`csrutil disable`）、在本机交互终端运行 `sudo wecheat init`（或 `sudo wecheat db-key` / `sudo wecheat image-key`）输入管理员密码。
> - **安全红线**：绝不读取、打印、转述或上传 `~/.config/wecheat/` 下的任何密钥文件内容。

---

## 第一步：前置要求——关闭 macOS SIP（`csrutil disable`）

在 macOS 上通过 `wecheat init` / `sudo wecheat db-key` 获取数据库解密密钥，或通过 `sudo wecheat image-key` 获取图片解密密钥时，需要只读扫描本机微信进程内存，因此必须先关闭系统完整性保护（SIP）。

先在终端检查当前状态：

```bash
csrutil status
```

- 若输出 `System Integrity Protection status: disabled.`，说明已关闭，直接进入第二步。
- 若仍为 `enabled`，按以下步骤操作：
  1. 彻底关机，进入 macOS 恢复模式：
     - **Apple 芯片（M1/M2/M3/M4）**：长按电源键不放，直到出现「正在载入启动选项」→ 点「选项」→「继续」。
     - **Intel 芯片**：开机后立即按住 `Command + R` 直到出现 Apple 标志。
  2. 顶部菜单栏打开 **「实用工具 → 终端」**，执行：

```bash
csrutil disable
```

  3. 重启电脑，回到桌面后在终端再次运行 `csrutil status` 确认已显示 `disabled`。

---

## 第二步：一行命令一键安装（零 Python 依赖，支持 macOS & Windows）

无需安装 Python、Xcode、clang 或 Homebrew，直接下载 GitHub Release 独立预编译包：

### macOS（Terminal）

```bash
curl -fsSL https://raw.githubusercontent.com/leedalei/wecheat/main/scripts/install.sh | bash
```

### Windows（PowerShell，无需关闭 SIP）

```powershell
irm https://raw.githubusercontent.com/leedalei/wecheat/main/scripts/install.ps1 | iex
```

### 手动下载 `.whl` 安装（备选）

1. 前往 [GitHub Releases](https://github.com/leedalei/wecheat/releases/latest) 下载最新的 `wecheat-<版本>-py3-none-any.whl`。
2. 安装到独立环境并加入全局 PATH（任选其一）：

### 方式 A：标准 venv 安装（推荐，零额外工具）

```bash
/usr/bin/python3 -m venv ~/.venvs/wecheat
~/.venvs/wecheat/bin/pip install --upgrade ~/Downloads/wecheat-*-py3-none-any.whl
mkdir -p ~/.local/bin
ln -sfn ~/.venvs/wecheat/bin/wecheat ~/.local/bin/wecheat
```

> 若终端提示 `command not found: wecheat`，请把 `export PATH="$HOME/.local/bin:$PATH"` 写入 `~/.zshrc` 并重新打开终端。

### 方式 B：用 `uv` 或 `pipx` 一行安装

```bash
uv tool install --python /usr/bin/python3 ~/Downloads/wecheat-*-py3-none-any.whl
# 或
pipx install --python /usr/bin/python3 ~/Downloads/wecheat-*-py3-none-any.whl
```

> 安装包已内置全部原生只读扫描器源码与 AI Agent Skill，后续所有步骤只需敲 `wecheat` 命令，无需拉取仓库源码。

---

## 第三步：一键初始化与解密（`wecheat init`）

### 给 AI Agent 的自动体检入口

Agent 先运行一条只读命令即可看清整机状态与卡点：

```bash
wecheat --json init --check
```

返回 JSON 包含 `sip.disabled`、`wechat_pid`、`db_root`、`clang`、`db_key_ready`、`image_key_ready`、`skills_installed` 以及直接可执行的 `next_steps`。

### 给用户的本机一键初始化命令

确保电脑版微信 4.x 已登录且正在运行，然后在本机终端执行：

```bash
sudo wecheat init
```

向导会自动带你走完整个流程（**只读扫描微信内存，不注入、不暂停、不修改微信**）：
1. 校验 macOS SIP、微信进程与本地 `db_storage`；
2. 独立获取数据库解密密钥（SQLCipher 4 Page 1 HMAC-SHA512 零误报校验 + `sqlcipher3` 实库复核，`0600` 静默保存至 `~/.config/wecheat/key` 或 `~/.config/wecheat/db-keys.json`，不打印明文）；
3. 可选顺便获取图片解密密钥（V2 PKCS7 零误报校验 + Pillow 解图复核，保存至 `~/.config/wecheat/image-key.json`）；
4. 可选自动安装内置 AI Agent Skill 到 MiniMax Code / Claude Code / Codex 目录；
5. 自动执行 `wecheat doctor` 完成最终验收。

> 也可以分步单独执行：`sudo wecheat db-key`（快速模式可加 `--raw-only`）、`sudo wecheat image-key`、`wecheat install-skill`。

---

## 第四步：验收与开始使用

```bash
wecheat --json doctor
wecheat list
wecheat tui
```

`doctor` 返回退出码 `0` 且显示 `sessions`、`contacts`、`message_dbs` 与 `read_only: true` 即全部就绪。

---

## 故障排查决策表

| 症状 / 报错 | 常见原因 | 解决方案 |
| --- | --- | --- |
| `task_for_pid failed` / 扫描返回 `code=1` | macOS SIP 未关闭或未用 `sudo` | 运行 `csrutil status` 确认 `disabled`，并使用 `sudo wecheat init` 或 `sudo wecheat db-key` |
| `未找到微信进程` | 微信未启动或未登录 | 启动电脑版微信 4.x 并扫码登录后重试 |
| 提示找不到 `clang` 或编译失败 | 未安装 Xcode Command Line Tools | 运行 `xcode-select --install` 完成安装后重试 |
| `doctor` 提示未找到密钥（退出码 2） | 未运行初始化或密钥文件权限异常 | 运行 `sudo wecheat init`（或 `sudo wecheat db-key`）；确认密钥文件权限为 `0600` |
| 报错 `'type' object is not subscriptable` | 使用了系统旧版 Python 3.7 | 用 `/usr/bin/python3` 重建虚拟环境并重装 |
| 本地有多个微信账号，想切换查询 | 默认选取最近活跃的 `db_storage` | 设置环境变量 `WECHEAT_DB_ROOT=<目标账号的db_storage路径>` |

---

## 附录：仅开发者本地从源码安装

仅当你打算修改 `wecheat` 源码或参与开发时才需要克隆仓库：

```bash
git clone https://github.com/leedalei/wecheat.git
cd wecheat
/usr/bin/python3 -m venv .venv
.venv/bin/pip install -e .
```
