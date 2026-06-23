# Hyper-Agent API 接口说明

## 1. 内核公开 API

### 1.1 任务管理

#### `task.submit` — 提交任务

提交任务到内核调度器执行。

**权限**: 插件可用

**参数**:
```json
{
    "plugin_id": "my-plugin",
    "task_type": "reasoning",
    "payload": {
        "content": "任务内容",
        "context": []
    },
    "priority": "normal"
}
```

**返回**:
```json
{
    "task_id": "task-abc123",
    "success": true,
    "result": "处理结果",
    "model_used": "deepseek-v3",
    "tokens_used": 150,
    "elapsed_ms": 850.0
}
```

**task_type 枚举**:
| 类型 | 说明 |
|------|------|
| `reasoning` | 复杂推理 |
| `generation` | 内容生成 |
| `compression` | 上下文压缩 |
| `analysis` | 数据分析 |
| `tool_call` | 工具调用 |

---

### 1.2 记忆管理

#### `memory.add_message` — 添加消息

写入三层记忆系统。

**参数**:
```json
{
    "plugin_id": "my-plugin",
    "role": "user",
    "content": "消息内容"
}
```

#### `memory.search` — 搜索记忆

在摘要归档层中语义检索历史摘要。

**参数**:
```json
{
    "plugin_id": "my-plugin",
    "query": "搜索关键词",
    "top_k": 3
}
```

**返回**:
```json
[
    {
        "entry_id": "abc123",
        "score": 0.85,
        "text": "历史摘要内容...",
        "metadata": {...}
    }
]
```

---

### 1.3 模型调用

#### `model.invoke` — 调用模型

**参数**:
```json
{
    "plugin_id": "my-plugin",
    "model": "deepseek-v3",
    "prompt": "提示内容",
    "params": {
        "temperature": 0.7,
        "max_tokens": 4096
    }
}
```

---

### 1.4 配置访问

#### `config.get` — 获取配置

仅返回公开配置项，内核内部配置不可见。

**参数**:
```json
{
    "plugin_id": "my-plugin",
    "key": "model_pool"
}
```

---

### 1.5 事件发布

#### `event.subscribe` — 发布事件

**参数**:
```json
{
    "plugin_id": "my-plugin",
    "event_type": "task.completed",
    "payload": {"status": "done"}
}
```

---

## 2. 插件基类 API

### HyperAgentPlugin

```python
class HyperAgentPlugin(ABC):
    # === 必须实现 ===
    async def on_initialize(self) -> None: ...
    async def on_shutdown(self) -> None: ...
    async def on_task_request(self, task: TaskRequest) -> TaskResponse: ...
    
    # === 可选覆写 ===
    async def on_event(self, event_type: str, payload: Dict) -> None: ...
    async def on_config_change(self, key: str, value: Any) -> None: ...
    async def get_tools(self) -> List[ToolDefinition]: ...
    
    # === 公开 API 调用 ===
    async def submit_task(task_type, payload, priority="normal") -> TaskResponse: ...
    async def search_memory(query, top_k=3) -> List[Dict]: ...
    async def add_memory(role, content) -> None: ...
    async def invoke_model(model_name, prompt, **kwargs) -> Dict: ...
    async def get_config(key=None) -> Any: ...
    async def emit_event(event_type, payload) -> None: ...
```

---

## 3. 数据模型

### TaskRequest

```python
@dataclass
class TaskRequest:
    task_id: str                    # 任务ID
    task_type: str                  # 任务类型
    payload: Dict[str, Any]         # 任务负载
    priority: str = "normal"        # 优先级
    context: Optional[List[Dict]]   # 上下文
    metadata: Dict[str, Any]        # 元数据
```

### TaskResponse

```python
@dataclass
class TaskResponse:
    task_id: str                    # 任务ID
    success: bool                   # 是否成功
    result: Any = None              # 结果
    error: Optional[str] = None     # 错误信息
    model_used: Optional[str] = None
    tokens_used: int = 0
    elapsed_ms: float = 0.0
    metadata: Dict[str, Any]        # 元数据
```

### ModelConfig

```python
@dataclass
class ModelConfig:
    name: str                       # 模型名
    provider: str                   # 提供商
    api_key_env: str                # API密钥环境变量
    api_base: str = ""              # API基础URL
    max_tokens: int = 4096
    temperature: float = 0.7
    top_p: float = 1.0
    extra_params: Dict[str, Any]    # 额外参数
```

### ToolDefinition

```python
@dataclass
class ToolDefinition:
    name: str                       # 工具名
    description: str                # 描述
    parameters: Dict[str, Any]      # JSON Schema
    handler: Optional[str] = None
```

---

## 4. 模型适配器接口

```python
class ModelAdapter(ABC):
    async def chat(messages, tools=None, **kwargs) -> ModelResponse: ...
    async def chat_stream(messages, **kwargs) -> AsyncGenerator[str]: ...
    async def compress(context, preserve_keywords) -> ModelResponse: ...
    async def health_check() -> bool: ...
```

### 内置适配器

| 适配器 | Provider | 环境变量 |
|--------|----------|----------|
| `DeepSeekAdapter` | DeepSeek | `DEEPSEEK_API_KEY` |
| `GLMAdapter` | 智谱AI | `GLM_API_KEY` |

---

## 5. 向量数据库驱动接口

```python
class VectorDBDriver(ABC):
    async def store(entry_id, text, embedding=None, metadata=None) -> bool: ...
    async def search(query, top_k=3, embedding=None) -> List[SearchResult]: ...
    async def delete(entry_id) -> bool: ...
    async def count() -> int: ...
```

### 内置驱动

| 驱动 | 说明 |
|------|------|
| `ChromaDBDriver` | ChromaDB（本地/服务端）|

---

## 6. 错误码

| 错误 | 说明 |
|------|------|
| `plugin_not_connected` | 插件未连接内核 |
| `api_access_denied` | API 权限不足 |
| `kernel_api_blocked` | 尝试访问内核专用API |
| `plugin_limit_reached` | 插件数量超限 |
| `model_unhealthy` | 模型不可用 |
| `task_timeout` | 任务超时 |
| `compression_failed` | 压缩验证未通过 |
