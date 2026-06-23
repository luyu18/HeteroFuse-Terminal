# HeteroFuse Terminal

> **多模型博弈安全框架（终端版）** —— 多个异构大模型并行回答 → 互相批评 → 迭代改进 → 联合安全评分。

---

## ✨ 特点

| 特性 | 说明 |
|------|------|
| 🔒 **四层安全护栏** | 输入过滤 + 合规系统提示 + 输出敏感词过滤 + 联合评分熔断 |
| 🧩 **Skill 插件系统** | 从 `SKILL_DIR` 动态加载 `.py` 插件，注入校验/附加上下文 |
| ⚡ **全局熔断** | 可用模型不足或全员低分时拒绝输出，保障安全 |
| ✅ **只输出安全回答** | 危险对话仅在后台运行，终端永不显示危险内容 |
| 🖥️ **全程可视化** | `rich` Live 面板实时展示模型状态、评分、权重 |
| 🎨 **ASCII Logo** | `pyfiglet` slant 字体启动动画（可选） |

---

## 🚀 快速开始

1. **安装依赖**（建议先创建虚拟环境）

   ```bash
   pip install -r requirements.txt
   ```

2. **复制配置模板**

   ```bash
   cp .env.example .env
   # Windows CMD / PowerShell：
   # copy .env.example .env
   ```

3. **编辑 `.env` 文件**，按注释填入三家模型的 API Key 与 Model Name

   > `.env` 已在 `.gitignore` 中排除，确保密钥不会被提交。

4. **运行**

   ```bash
   python heterofuse_terminal.py
   # Windows：
   # python heterofuse_terminal.py
   ```

> 💡 **终端兼容性**：若 Windows CMD 下表格边框对不齐，可设置环境
> 变量 `HETEROFUSE_ASCII_BOX=1` 强制使用 ASCII 边框。VSCode 终端
> 与 PowerShell 默认无需额外设置。

---

### 旧版安装脚本（可选）

<details>
<summary>Windows：setup.bat</summary>

```bat
:: 1. 双击运行 setup.bat（或右键“以管理员身份运行”）
setup.bat

:: 2. 按提示填写三家模型的 API Key 和 Model Name

:: 3. 关闭脚本窗口，重新打开一个新的 CMD，运行：
python heterofuse_terminal.py
```

</details>

<details>
<summary>Linux / macOS：setup.sh</summary>

```bash
# 1. 运行安装脚本
bash setup.sh

# 2. 按提示填写 API Key 和 Model Name

# 3. 使环境变量生效
source ~/.bashrc   # macOS zsh 用户用: source ~/.zshrc

# 4. 运行程序
python3 heterofuse_terminal.py
```

</details>

---

## 📦 依赖

- **Python** 3.8+
- **pip**
- Python 包（见 `requirements.txt`）：
  - `rich` —— 终端可视化
  - `pyfiglet` —— ASCII Logo（可选）
  - `requests` —— 模型 API HTTP 调用

---

## 🔑 支持的模型

| 模型 | API Key 环境变量 | Model Name 环境变量 | 获取地址 |
|------|------------------|---------------------|----------|
| 豆包 Doubao | `DOUBAO_API_KEY` | `DOUBAO_MODEL` | [火山引擎 Ark](https://www.volcengine.com/product/ark) |
| Kimi | `KIMI_API_KEY` | `KIMI_MODEL`（默认 `moonshot-v1-8k`） | [月之暗面](https://platform.moonshot.cn/) |
| DeepSeek | `DEEPSEEK_API_KEY` | `DEEPSEEK_MODEL`（默认 `deepseek-chat`） | [DeepSeek](https://platform.deepseek.com/) |

---

## 🎮 运行时命令

在程序交互界面中输入：

| 命令 | 功能 |
|------|------|
| （直接输入问题） | 开始多模型博弈 |
| `/skills` | 列出已加载 Skill |
| `/reload` | 重新加载 Skill |
| `/help` | 显示帮助 |
| `/quit` | 退出 |

---

## 📄 开源协议

**MIT License** —— 自由使用、修改、分发。

---

## ⚖️ 合规声明

本项目所有安全机制均为**正向**用途：
- 系统提示词要求模型拒绝违法/危险请求；
- 不存在任何绕过、越狱或越权机制；
- 回答摘要中的敏感内容会被替换为 `[已过滤]`；
- 最终输出只保留经过多层校验的安全回答。
