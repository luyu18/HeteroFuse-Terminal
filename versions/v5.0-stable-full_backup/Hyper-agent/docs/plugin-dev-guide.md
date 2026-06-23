# Hyper-Agent 插件开发规范

## 1. 概述

本规范定义了 Hyper-Agent 插件的开发标准。所有公开插件必须遵循此规范。

## 2. 插件结构

### 2.1 最小插件

```python
from hyper_agent_sdk import HyperAgentPlugin, PluginManifest, TaskRequest, TaskResponse

class MyPlugin(HyperAgentPlugin):
    def __init__(self):
        manifest = PluginManifest(
            plugin_id="my-plugin",      # 唯一标识
            name="My Plugin",            # 显示名称
            version="0.1.0",             # 语义化版本
            description="描述",
            author="作者",
            capabilities=["tool"],       # 能力标签
        )
        super().__init__(manifest)
    
    async def on_initialize(self):
        """插件初始化"""
        pass
    
    async def on_shutdown(self):
        """插件关闭"""
        pass
    
    async def on_task_request(self, task: TaskRequest) -> TaskResponse:
        """核心处理逻辑"""
        return TaskResponse(
            task_id=task.task_id,
            success=True,
            result="处理完成",
        )


def create_plugin():
    """插件工厂函数（必须）"""
    return MyPlugin()
```

### 2.2 文件结构

```
my-plugin/
├── __init__.py       # 导出 create_plugin
├── plugin.py         # 插件主类
├── tools.py          # 自定义工具（可选）
├── config.yaml       # 插件配置（可选）
└── README.md         # 使用说明
```

## 3. 插件清单规范

```python
PluginManifest:
    plugin_id: str          # 唯一标识符 (kebab-case)
    name: str               # 显示名称
    version: str            # SemVer (如 "0.1.0")
    description: str        # 简短描述
    author: str             # 作者/组织
    license: str            # 许可证 (默认 MIT)
    capabilities: List[str] # 能力标签: tool/adapter/workflow/model/driver
    dependencies: List[str] # Python 依赖包名
    min_sdk_version: str    # 最低SDK版本
```

### 能力标签说明

| 标签 | 说明 |
|------|------|
| `tool` | 提供工具函数 |
| `adapter` | 提供模型适配器 |
| `workflow` | 提供工作流模板 |
| `model` | 接入新模型 |
| `driver` | 提供存储/数据库驱动 |
| `demo` | 示例插件 |
| `tutorial` | 教学用途 |

## 4. API 访问权限

### 4.1 可用的公开 API

| API | 功能 | 说明 |
|-----|------|------|
| `task.submit` | 提交任务 | 提交给内核调度执行 |
| `memory.search` | 搜索记忆 | 在摘要归档层检索 |
| `memory.add_message` | 写入记忆 | 写入三层记忆系统 |
| `model.invoke` | 调用模型 | 调用指定模型 |
| `config.get` | 获取配置 | 仅限公开配置项 |
| `event.subscribe` | 发布事件 | 仅限公开事件类型 |

### 4.2 禁止访问的内核 API

以下 API **绝对禁止**插件调用：

| API | 原因 |
|-----|------|
| `scheduler.modify_pool` | 修改模型池配置 |
| `scheduler.change_priority` | 修改调度优先级 |
| `memory.modify_compressor` | 修改压缩器行为 |
| `event_bus.internal` | 内部事件总线 |
| `config.modify_kernel` | 修改内核配置 |
| `auth.grant_kernel` | 授予内核权限 |

## 5. 插件生命周期

```
创建实例 → connect(kernel_api) → on_initialize()
                                         │
                                   ┌─────┴─────┐
                                   │  正常运行   │
                                   │ on_task_request()
                                   │ on_event()
                                   └─────┬─────┘
                                         │
                                   disconnect() → on_shutdown()
```

## 6. 错误处理

```python
async def on_task_request(self, task: TaskRequest) -> TaskResponse:
    try:
        result = await self._process(task)
        return TaskResponse(
            task_id=task.task_id,
            success=True,
            result=result,
        )
    except ValueError as e:
        return TaskResponse(
            task_id=task.task_id,
            success=False,
            error=f"参数错误: {e}",
        )
    except Exception as e:
        return TaskResponse(
            task_id=task.task_id,
            success=False,
            error=f"内部错误: {e}",
        )
```

## 7. 工具开发

### 7.1 定义工具

```python
from hyper_agent_sdk.tools import Tool, ToolResult
from hyper_agent_sdk.types import ToolDefinition

class MyTool(Tool):
    def get_definition(self) -> ToolDefinition:
        return ToolDefinition(
            name="my_tool",
            description="我的自定义工具",
            parameters={
                "type": "object",
                "properties": {
                    "input": {
                        "type": "string",
                        "description": "输入参数",
                    },
                },
                "required": ["input"],
            },
        )
    
    async def execute(self, **params) -> ToolResult:
        input_text = params.get("input", "")
        # 工具逻辑
        return ToolResult(success=True, output=f"处理完成: {input_text}")
```

### 7.2 在插件中注册工具

```python
class MyPlugin(HyperAgentPlugin):
    async def get_tools(self):
        return [MyTool()]
```

## 8. 工作流开发

```python
from hyper_agent_sdk.workflows import WorkflowTemplate, WorkflowContext
from hyper_agent_sdk.types import WorkflowStep, TaskResponse

class MyWorkflow(WorkflowTemplate):
    def get_steps(self):
        return [
            WorkflowStep(step_id="step1", name="分析"),
            WorkflowStep(step_id="step2", name="处理", depends_on=["step1"]),
            WorkflowStep(step_id="step3", name="输出", depends_on=["step2"]),
        ]
    
    async def execute_step(self, step, context):
        # 实现步骤逻辑
        return TaskResponse(
            task_id=step.step_id,
            success=True,
            result=f"{step.name} 完成",
        )
```

## 9. 版本兼容性

| SDK 版本 | 最低 Python | 说明 |
|----------|-------------|------|
| 0.1.0 | 3.10+ | MVP 版本 |
| 0.2.0+ | 3.10+ | 未来版本 |

## 10. 发布清单

- [ ] 代码通过测试
- [ ] 包含 README.md
- [ ] 声明依赖 (requirements.txt 或 pyproject.toml)
- [ ] 版本号正确
- [ ] 能力标签准确
- [ ] 不包含内核级代码
