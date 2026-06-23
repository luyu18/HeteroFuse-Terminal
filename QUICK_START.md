# HeteroFuse 快速上手指南

## 使用声明

本项目 **不是开源软件**。你可以免费下载和使用它，但 **不得用于任何商业目的**。
如需商业合作，请联系作者。

---


> 无论你是否有大模型 API Key，都能在 1 分钟内启动 HeteroFuse。

---

## 环境要求

| 项目 | 最低要求 | 推荐 |
|------|----------|------|
| 操作系统 | Windows 10/11 | Windows 11 |
| Python | 3.8+ | 3.11+ |
| 网络 | 能访问大模型 API 端点 | — |
| 依赖 | rich, requests, python-dotenv | — |

---

## 方式一：演示模式（无需 API Key，零成本启动）

即使没有任何大模型的 API Key，也可以立即体验 HeteroFuse 的完整终端界面。

```bash
# 1. 进入最新版本目录
cd versions/latest

# 2. 安装依赖（仅需一次）
pip install rich requests python-dotenv

# 3. 启动程序
python heterofuse_terminal.py
```

首次启动会弹出配置菜单：

```
┌─────────────────────────────────────────────┐
│           HeteroFuse 配置向导               │
│  [1] 快速配置（交互式填写 .env）            │
│  [2] 完整配置（含高级功能开关）              │
│  [3] 从现有 .env 加载                       │
│  [4] 演示模式（跳过 API 配置，仅体验终端）   │
└─────────────────────────────────────────────┘
```

**选择 [4] 演示模式**，即可进入交互终端。此时你可以：

- 输入 `:help` — 查看所有内置命令
- 输入 `:status` — 浏览系统状态面板
- 输入 `:model list` — 查看模型配置
- 输入 `:toggle stream` — 切换流式输出
- 输入 `:report` — 生成 Markdown 运行报告

> 演示模式下不会实际调用大模型，但终端 UI、命令系统、配置管理功能均可完整体验。

---

## 方式二：正式配置（接入真实大模型）

### 第一步：获取 API Key

注册以下任一（或全部）大模型平台，获取 API Key：

| 厂商 | 模型 | 获取地址 |
|------|------|----------|
| **火山方舟**（豆包） | Doubao 系列 | https://console.volcengine.com/ark |
| **月之暗面**（Kimi） | moonshot-v1 | https://platform.moonshot.cn |
| **DeepSeek** | deepseek-chat | https://platform.deepseek.com |

> 注册后在控制台的"API Key 管理"页面创建密钥，复制保存。

### 第二步：配置程序

**方法 A：使用配置向导（推荐）**

运行 `python heterofuse_terminal.py`，在配置菜单中选择 **[1] 快速配置**，按提示依次输入各模型的 API Key、模型名称等信息。程序会自动生成 `.env` 和 `models.json`。

**方法 B：手动编辑配置文件**

```bash
# 复制模板文件
copy .env.example .env        # Windows
cp .env.example .env           # macOS / Linux

# 用记事本或任意编辑器打开 .env，填入你的 API Key
notepad .env
```

`.env` 文件填写示例：

```ini
# 豆包（火山方舟）
DOUBAO_API_KEY=your-doubao-api-key      # ← 替换为真实 Key
DOUBAO_MODEL=your-endpoint-id            # ← 替换为推理端点 ID

# Kimi（月之暗面）
KIMI_API_KEY=your-kimi-api-key          # ← 替换为真实 Key
KIMI_MODEL=moonshot-v1-8k

# DeepSeek
DEEPSEEK_API_KEY=your-deepseek-api-key  # ← 替换为真实 Key
DEEPSEEK_MODEL=deepseek-chat
```

### 第三步：启动并使用

```bash
python heterofuse_terminal.py
```

看到 ASCII Logo 和 `>>>` 提示符后，输入任意问题即可启动多模型博弈流程。

---

## 方式三：从 EXE 使用（无需 Python）

适用于 Windows 用户，无需安装 Python 环境。

1. 下载 `dist/heterofuse-stable.exe`
2. 将 `.env` 文件（包含你的 API Key）放在 exe 同目录下
3. 双击 `heterofuse-stable.exe` 启动

首次启动会自动弹出配置菜单：
- 选择 **[4] 演示模式** → 零成本体验终端界面
- 选择 **[1] 快速配置** → 接入真实模型

> ⚠️ EXE 仅免去 Python 安装，大模型 API 仍需自行获取和配置。

---

## 常用命令速查

| 命令 | 功能 |
|------|------|
| `任意文本` | 发起多模型博弈对话 |
| `:help` | 显示完整命令索引 |
| `:status` | 查看模型配置与功能开关 |
| `:model list` | 列出所有模型 |
| `:model add <名称> <URL> <Key> <模型> <权重> <超时>` | 添加模型 |
| `:model remove <名称>` | 删除模型 |
| `:toggle stream` | 切换流式输出 |
| `:workspace <路径>` | 切换工作目录 |
| `:report` | 生成运行报告 |
| `:reset` | 清空会话记忆 |
| `:exit` | 退出程序 |

---

## 常见问题

**Q: 演示模式下能做什么？**
A: 可以体验完整的终端 UI、配置向导、模型管理、命令系统。但不能实际调用大模型进行对话。

**Q: 我只注册了一个模型平台的账号，能用吗？**
A: 可以。HeteroFuse 支持 1-N 个模型，单模型也能运行（只是博弈效果会减弱）。

**Q: EXE 启动后闪退怎么办？**
A: 确保 exe 同目录下有 `.env` 文件。如果没有，程序会进入配置向导——请在有控制台窗口的环境下运行（不要在资源管理器直接双击后看不到窗口就关闭）。

**Q: 支持其他模型（如 GLM、Qwen）吗？**
A: 支持任何兼容 OpenAI Chat Completions API 格式的模型。使用 `:model add` 命令或编辑 `models.json` 添加。
