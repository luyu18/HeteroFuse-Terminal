# Hyper-Agent

**多智能体 AI 框架 — 面向长期自主运行、长上下文治理、多模型闭环迭代**

[![Python](https://img.shields.io/badge/Python-3.10%2B-blue)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green)](LICENSE)
[![Tests](https://img.shields.io/badge/tests-36%20passed-brightgreen)](tests/)

## 概述

Hyper-Agent 是一个面向企业与高校 AI 实验室的多智能体 AI 框架，专注于解决以下核心挑战：

| 方向 | 能力 |
|------|------|
| **长期自主运行** | 8 智能体并行池，任务调度、故障切换、自动恢复 |
| **长上下文治理** | 三层记忆架构（即时/摘要/原始），8000 token 窗口，智能压缩至 6000 |
| **多模型闭环迭代** | 交叉校验、数据集自动沉淀、LoRA 微调路径（预留接口）|

### 架构概览

```
┌──────────────────────────────────────────────────────────┐
│                    Hyper-Agent 框架                       │
├──────────────────────┬───────────────────────────────────┤
│   闭源内核 (私有)     │   开源SDK + 插件层 (GitHub公开)     │
│                      │                                   │
│  ┌────────────────┐  │  ┌─────────────────────────────┐  │
│  │ 多模型调度器     │  │  │ 模型适配器 (DeepSeek/GLM/...) │  │
│  │ 任务分发系统     │  │  │ 向量数据库驱动 (ChromaDB)     │  │
│  │ 事件总线        │◄─┼──│ 工具调用组件                   │  │
│  │ 三层记忆系统     │  │  │ 工作流模板                     │  │
│  │ 上下文压缩器     │  │  │ 插件开发示例                   │  │
│  │ 权限管控系统     │  │  └─────────────────────────────┘  │
│  │ 插件注册中心     │  │                                   │
│  └────────────────┘  │                                   │
├──────────────────────┴───────────────────────────────────┤
│  全局迭代预留：交叉校验 │ 数据集沉淀 │ LoRA微调路径           │
└──────────────────────────────────────────────────────────┘
```

## 核心特性

### 三层记忆系统

```
Layer 1: 即时上下文 ──────── 8000 token 窗口，6000 触发压缩
    │ (触发压缩)
    ▼
Layer 2: 摘要归档层 ──────── 向量化存储，按需语义检索 (Top-K=3)
    │ (同时写入)
    ▼
Layer 3: 原始日志层 ──────── 持久保存，仅核验回溯，不输入模型
```

### 上下文压缩

- 专用轻量模型（8K 7B）执行压缩
- 仅提炼结构化关键信息：目标、约束、数值、截止时间、规则
- 压缩后自动核验关键信息完整性
- **禁止自由创作**，严格提取模式

### 权限管控

| API 类别 | 内核 | 插件 |
|----------|------|------|
| `task.submit` | ✓ | ✓ |
| `memory.search` | ✓ | ✓ |
| `model.invoke` | ✓ | ✓ |
| `scheduler.modify_pool` | ✓ | ✗ 禁止 |
| `config.modify_kernel` | ✓ | ✗ 禁止 |
| `auth.grant_kernel` | ✓ | ✗ 禁止 |

## 快速开始

### 安装

```bash
# 开源SDK（GitHub公开）
pip install hyper-agent-sdk

# 闭源内核（仅交付授权持有者）
# 联系获取二进制分发包
```

### 基本使用

```python
from hyper_agent_core.kernel import Kernel

# 1. 初始化内核
kernel = Kernel()
kernel.initialize()

# 2. 启动
await kernel.start()

# 3. 处理消息
result = await kernel.process_message("分析这个数据集的结构")
print(result)

# 4. 关闭
await kernel.shutdown()
```

### 开发插件

```python
from hyper_agent_sdk import HyperAgentPlugin, PluginManifest, TaskRequest, TaskResponse

class MyPlugin(HyperAgentPlugin):
    def __init__(self):
        manifest = PluginManifest(
            plugin_id="my-plugin",
            name="My Analysis Plugin",
            version="0.1.0",
            capabilities=["analysis"],
        )
        super().__init__(manifest)
    
    async def on_initialize(self):
        print("插件已启动")
    
    async def on_shutdown(self):
        print("插件已关闭")
    
    async def on_task_request(self, task: TaskRequest) -> TaskResponse:
        content = task.payload.get("content", "")
        return TaskResponse(
            task_id=task.task_id,
            success=True,
            result=f"分析结果: {content[:50]}..."
        )
```

## 配置说明

```yaml
model_pool:
  primary: deepseek-v3        # 主模型
  backup: glm-flash           # 备用模型
  compress_llm: mistral-7b-8k # 压缩模型
  max_concurrency: 20         # 最大并发

agent_num: 8                  # 智能体数量
memory_retention_days: 30     # 记忆保留天数

context_settings:
  max_window_tokens: 8000
  trigger_compress_tokens: 6000
  preserve_key_words: ["目标", "约束", "数值", "截止时间", "规则"]
```

## 项目结构

```
hyper-agent/
├── hyper-agent-core/           # 闭源内核（私有）
│   ├── src/hyper_agent_core/
│   │   ├── kernel.py          # 内核入口
│   │   ├── event_bus.py       # 事件总线
│   │   ├── scheduler.py       # 多模型调度器
│   │   ├── dispatcher.py      # 任务分发系统
│   │   ├── memory/            # 三层记忆系统
│   │   ├── compressor.py      # 上下文压缩器
│   │   ├── auth.py            # 权限管控
│   │   ├── registry.py        # 插件注册中心
│   │   └── interfaces/        # 全局迭代预留接口
│   ├── config/default.yaml    # 默认配置
│   └── tests/                 # 测试套件
├── hyper-agent-sdk/            # 开源SDK（GitHub公开）
│   ├── src/hyper_agent_sdk/
│   │   ├── plugin_base.py     # 插件基类
│   │   ├── adapters/          # 模型适配器
│   │   ├── drivers/           # 向量数据库驱动
│   │   ├── tools/             # 工具组件
│   │   └── workflows/         # 工作流模板
│   └── examples/              # 示例插件
└── docs/                      # 文档
```

## 文档

- [架构设计文档](docs/architecture.md)
- [插件开发规范](docs/plugin-dev-guide.md)
- [API 接口说明](docs/api-reference.md)
- [快速开始指南](docs/quick-start.md)

## 目标受众

- **企业技术部门**: 构建自主运行的 AI 工作流，管理长上下文任务
- **高校 AI 实验室**: 研究多智能体协作、上下文治理、模型迭代

## License

- **开源部分** (hyper-agent-sdk): MIT License
- **闭源内核** (hyper-agent-core): Proprietary — All Rights Reserved
