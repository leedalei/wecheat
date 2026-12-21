# 下载与安装指南

## 前置要求：关闭 macOS SIP（`csrutil disable`）

与 WeFlow 相同，在 macOS 上获取微信数据库密钥或运行 `sudo wecheat image-key` 读取微信进程内存获取图片密钥时，必须先关闭系统完整性保护（SIP）。

先在终端检查当前状态：

```bash
csrutil status
```

- 若输出 `System Integrity Protection status: disabled.`，说明已关闭，可直接跳过本节。
- 若仍为 `enabled`，按以下步骤关闭：
  1. 彻底关机，进入 macOS 恢复模式（Apple 芯片长按电源键直到出现「正在载入启动选项」→ 点「选项」；Intel 芯片开机按住 `Command + R`）
  2. 顶部菜单栏打开「实用工具 → 终端」
  3. 执行命令并输入管理员密码确认：

```bash
csrutil disable
```

  4. 重启电脑后，在终端再次执行 `csrutil status` 确认已变为 `disabled`。

## 环境要求

- **macOS 已关闭 SIP（`csrutil disable`）**，与 WeFlow 要求一致
- macOS（Apple 芯片），电脑版微信 4.x 已登录并同步过数据
- Python 3.9 及以上（用 `/usr/bin/python3`，不要用 Rosetta 下的 3.7）
- 需要一份数据库密钥（见下一步）

## 第一步：取得数据库密钥

wecheat 自己不获取密钥，需要你提供 **64 位十六进制主口令**。

1. 打开 WeFlow → 设置 → 「查看与复制密钥」→ 数据库解密密钥 → 点「复制」
2. 如果你的 WeFlow 版本没有这个面板（例如 1.6.0），可以让 Agent 通过 WeFlow 自带的桥接接口读出，或用其他工具导出
3. 把密钥写到本机私有文件：

```bash
mkdir -p ~/.config/wecheat
printf '%s' '<粘贴64位十六进制密钥>' > ~/.config/wecheat/key
chmod 600 ~/.config/wecheat/key
```

也可以改用环境变量 `WECHEAT_KEY` 或 `WECHEAT_KEY_FILE`。

## 第二步：安装

### 方式一：从 Release 下载（推荐）

1. 打开仓库 Releases 页，下载 `wecheat-<版本>-py3-none-any.whl`
2. 安装到独立环境：

```bash
/usr/bin/python3 -m venv ~/.venvs/wecheat
~/.venvs/wecheat/bin/pip install ~/Downloads/wecheat-<版本>-py3-none-any.whl
~/.venvs/wecheat/bin/wecheat doctor
```

### 方式二：源码安装

```bash
git clone <仓库地址> wecheat
cd wecheat
/usr/bin/python3 -m venv .venv
.venv/bin/pip install -e .
```

## 第三步：校验

```bash
wecheat doctor
```

看到会话数、联系人数、消息表数量就说明接通成功；之后 `wecheat list` 就能看到会话。

## 常见问题

- **无法获取数据库密钥或 `sudo wecheat image-key` 失败**：先运行 `csrutil status` 确认 SIP 已关闭（`disabled`）；未关闭时 macOS 会拦截进程内存读取
- **doctor 提示未找到密钥**：检查 `~/.config/wecheat/key` 是否存在、内容是否为 64 位十六进制、权限是否 0600
- **读不到消息**：确认微信已登录且数据已同步到本机；压缩消息不参与全文搜索
- **报 'type' object is not subscriptable**：说明用的是 Python 3.7，改用 `/usr/bin/python3` 重建环境
- **想换账号**：用 `WECHEAT_DB_ROOT` 指向另一个账号的 `db_storage`
