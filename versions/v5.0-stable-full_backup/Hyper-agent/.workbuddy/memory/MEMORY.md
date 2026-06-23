# Hyper-Agent 项目记忆

## 项目概述
Hyper-Agent — 多智能体AI框架，闭源内核 + 开源插件SDK双层架构

## 路径
- 根目录: `D:\Hyper-agent\`
- 内核: `D:\Hyper-agent\hyper-agent-core\`
- SDK: `D:\Hyper-agent\hyper-agent-sdk\`
- 文档: `D:\Hyper-agent\docs\`

## 架构要点
- Python 3.10+，内核唯一外部依赖 pyyaml
- 三层记忆: immediate(8000/6000) → summary(vector) → raw_log(persistent)
- 上下文压缩: 8K 7B专用模型，结构化提取+核验
- 权限: 内核API白名单硬隔离，插件不可越权
- 全局迭代: CrossValidator/DatasetAccumulator/LoRAFinetuneHook 预留接口
- 配置: YAML + 环境变量覆盖 (HYPER_AGENT_前缀)

## 发布策略
- 内核: 二进制分发给授权持有者，不公开源码
- SDK: GitHub公开 (MIT License)
- 插件只能基于SDK开发，无法访问内核调度逻辑

## 运行测试
```bash
cd D:\Hyper-agent\hyper-agent-core
$env:PYTHONPATH = "D:\Hyper-agent\hyper-agent-core\src;D:\Hyper-agent\hyper-agent-core\config"
.venv\Scripts\pytest.exe tests\ -v
```
