# Hyper-Agent 快速开始指南

## 环境要求

- Python 3.10+
- pip / uv

## 1. 安装 SDK（开源部分）

```bash
pip install hyper-agent-sdk
```

## 2. 安装内核（闭源部分）

联系项目持有者获取二进制分发包。

## 3. 配置 API 密钥

```bash
# Linux/Mac
export DEEPSEEK_API_KEY="your-deepseek-key"
export GLM_API_KEY="your-glm-key"

# Windows
set DEEPSEEK_API_KEY=your-deepseek-key
set GLM_API_KEY=your-glm-key
```

## 4. 最小可用示例

### 4.1 启动内核

```python
import asyncio
from hyper_agent_core.kernel import Kernel

async def main():
    # 初始化
    kernel = Kernel()
    kernel.initialize()
    
    # 启动
    await kernel.start()
    print(f"会话ID: {kernel.session_id}")
    
    # 处理消息
    result = await kernel.process_message("你好，请介绍一下Hyper-Agent框架")
    print(f"结果: {result['result']['success']}")
    
    # 查看状态
    status = kernel.get_status()
    print(f"运行时间: {status['uptime_seconds']:.1f}s")
    print(f"记忆统计: {status['memory']['layer1_immediate']}")
    
    # 关闭
    await kernel.shutdown()

asyncio.run(main())
```

### 4.2 开发第一个插件

```python
# my_first_plugin.py
from hyper_agent_sdk import HyperAgentPlugin, PluginManifest, TaskRequest, TaskResponse

class TranslatorPlugin(HyperAgentPlugin):
    def __init__(self):
        manifest = PluginManifest(
            plugin_id="translator",
            name="Translator",
            version="0.1.0",
            description="简单的翻译插件",
            capabilities=["tool"],
        )
        super().__init__(manifest)
    
    async def on_initialize(self):
        print("翻译插件已就绪")
    
    async def on_shutdown(self):
        print("翻译插件已关闭")
    
    async def on_task_request(self, task: TaskRequest) -> TaskResponse:
        content = task.payload.get("content", "")
        target_lang = task.payload.get("target_lang", "中文")
        
        # 通过内核调用模型进行翻译
        result = await self.invoke_model(
            model_name="deepseek-v3",
            prompt=f"请将以下内容翻译为{target_lang}：\n{content}",
        )
        
        return TaskResponse(
            task_id=task.task_id,
            success=True,
            result=result.get("content", ""),
            model_used="deepseek-v3",
        )

def create_plugin():
    return TranslatorPlugin()
```

### 4.3 注册并使用插件

```python
async def use_plugin():
    kernel = Kernel()
    kernel.initialize()
    await kernel.start()
    
    # 注册插件
    result = kernel.register_plugin({
        "plugin_id": "translator",
        "name": "Translator",
        "version": "0.1.0",
        "capabilities": ["tool"],
        "entry_point": "my_first_plugin:create_plugin",
    })
    print(f"插件注册: {result['plugin_id']}")
    
    # 查看已注册插件
    print(f"已注册插件: {kernel.plugin_registry.list_plugins()}")
    
    await kernel.shutdown()

asyncio.run(use_plugin())
```

## 5. 使用模型适配器

```python
from hyper_agent_sdk.adapters import DeepSeekAdapter
from hyper_agent_sdk.types import ModelConfig

async def use_adapter():
    config = ModelConfig(
        name="deepseek-chat",
        provider="deepseek",
        api_key_env="DEEPSEEK_API_KEY",
        temperature=0.7,
    )
    adapter = DeepSeekAdapter(config)
    
    response = await adapter.chat([
        {"role": "user", "content": "什么是多智能体系统？"}
    ])
    
    print(f"回复: {response.content}")
    print(f"用量: {response.total_tokens} tokens")

asyncio.run(use_adapter())
```

## 6. 自定义配置

```yaml
# my_config.yaml
model_pool:
  primary: deepseek-v3
  backup: glm-flash
  max_concurrency: 10

agent_num: 4
memory_retention_days: 7

context_settings:
  max_window_tokens: 4000
  trigger_compress_tokens: 3000
```

```python
kernel = Kernel(config_path="./my_config.yaml")
```

## 7. 运行测试

```bash
cd hyper-agent-core
pip install pytest pytest-asyncio
pytest tests/ -v
```

## 8. 生产部署建议

1. **环境变量管理**: 使用 `.env` 文件或 Secrets Manager
2. **日志配置**: 重定向到文件并配置轮转
3. **向量数据库**: 使用 ChromaDB Server 模式（非内存模式）
4. **并发控制**: 根据 GPU/API 配额调整 `max_concurrency`
5. **定期维护**: 设置定时任务执行 `kernel.memory.maintenance()`
