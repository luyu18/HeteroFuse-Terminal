# Hyper-Agent SDK 同步更新 — 终端手动操作流程

> 仓库地址: https://github.com/luyu18/hyper-agent-python-sdk.git
> 本地路径: D:/code/hyper-agent-sdk（根据实际替换）
> 上游分支: main

---

## 步骤 1 — 仓库校验

确认路径存在且为合法 Git 仓库。

```bash
# 日志：列出目标目录
ls D:/code/hyper-agent-sdk

# 日志：查看 .git 是否存在 + 当前分支 + 远程源
cd D:/code/hyper-agent-sdk
git status
git remote -v
```

| 报错 | 原因 | 解决 |
|------|------|------|
| `No such file or directory` | 路径不存在 | 确认实际路径，或先 `git clone` |
| `fatal: not a git repository` | 不是 Git 仓库 | 路径内缺少 `.git`，检查是否进错目录 |
| `fatal: No configured push destination` | 未配置 origin | 见下方「绑定 origin」 |

**绑定 origin**（如果缺失）:
```bash
git remote add origin https://github.com/luyu18/hyper-agent-python-sdk.git
git remote -v   # 确认显示 origin
```

---

## 步骤 2 — 代码备份

在执行合并前，完整备份当前仓库到同级目录，防止自定义代码丢失。

```bash
# 切换到仓库父级
cd D:/code

# 创建时间戳备份目录
set BACKUP=hyper-agent-sdk_backup_%date:~0,4%%date:~5,2%%date:~8,2%_%time:~0,2%%time:~3,2%%time:~6,2%
set BACKUP=%BACKUP: =0%
mkdir %BACKUP%

# 完整复制（排除 .git 减体积，Git 历史可通过 origin 恢复）
xcopy D:/code/hyper-agent-sdk\* D:/code/%BACKUP%\ /E /I /Q /EXCLUDE:.git

# 日志：确认备份大小
dir D:/code/%BACKUP% /S
```

> 备选（Windows 图形界面）：直接在资源管理器 Ctrl+C → Ctrl+V 整个文件夹，重命名为 `_backup_日期`。

---

## 步骤 3 — 绑定上游仓库

确保本地仓库已连接官方上游 remote，便于拉取最新源码。

```bash
cd D:/code/hyper-agent-sdk

# 日志：查看当前所有远程源
git remote -v
```

**情况 A：上游已存在**
```bash
# 输出中有 upstream 行即表示已绑定，跳过
```

**情况 B：上游不存在** → 执行绑定
```bash
git remote add upstream https://github.com/luyu18/hyper-agent-python-sdk.git

# 日志：验证绑定成功
git remote -v
# 预期输出:
# origin    https://github.com/<你的用户名>/hyper-agent-python-sdk.git (fetch)
# origin    https://github.com/<你的用户名>/hyper-agent-python-sdk.git (push)
# upstream  https://github.com/luyu18/hyper-agent-python-sdk.git (fetch)
# upstream  https://github.com/luyu18/hyper-agent-python-sdk.git (push)
```

| 报错 | 原因 | 解决 |
|------|------|------|
| `remote upstream already exists` | 已绑定过 | 正常，继续下一步 |
| `Could not resolve host` | 网络不通 | 确认能访问 github.com，检查代理/防火墙 |

---

## 步骤 4 — 保存本地修改

将本地未提交的自研代码（Skill 插件等）全部 commit，防止合并时丢失。

```bash
cd D:/code/hyper-agent-sdk

# 日志：查看本地变更
git status
```

**情况 A：`nothing to commit, working tree clean`**
→ 无需操作，直接下一步。

**情况 B：有未提交修改** → 提交保存
```bash
# 再次确认变更文件（逐一检查）
git diff --stat

# 将全部变更加入暂存区
git add -A

# 提交（建议写清提交内容）
git commit -m "save: local custom skills & changes before upstream sync"
```

| 报错 | 原因 | 解决 |
|------|------|------|
| `Please tell me who you are` | 未配置 Git 用户 | `git config user.email "你的邮箱"` `git config user.name "你的名字"` |
| `nothing to commit` | 无变更 | 正常，直接下一步 |

---

## 步骤 5 — 拉取合并官方源码

从上游仓库拉取最新 main 分支，合并到本地。

```bash
cd D:/code/hyper-agent-sdk

# 5-1：拉取上游所有分支的最新提交
git fetch upstream

# 日志：查看上游领先了多少提交
git rev-list --count HEAD..upstream/main
```

**情况 A：输出 0** → 本地已是最新，无需合并，跳到步骤 7。

**情况 B：输出 > 0** → 执行合并
```bash
# 5-2：合并上游 main 到当前分支
git merge upstream/main -m "sync: merge upstream/main"
```

| 报错 | 原因 | 解决 |
|------|------|------|
| `fatal: refusing to merge unrelated histories` | 两仓库无共同祖先 | `git merge upstream/main --allow-unrelated-histories` |
| `CONFLICT` | 有冲突 | **→ 看步骤 6** |
| `fatal: You have not concluded your merge` | 上次合并未完成 | `git merge --abort` 撤销，检查原因后重试 |

---

## 步骤 6 — 冲突处理规范

到达此步骤说明 `git merge` 报 `CONFLICT`。按以下规范逐文件处理。

### 6-1 查看冲突文件列表

```bash
git diff --name-only --diff-filter=U
```

### 6-2 逐类处理

| 冲突文件路径 | 保留谁 | 操作 |
|------------|--------|------|
| `core/...` | **上游（官方）** | `git checkout --theirs -- <文件路径>` |
| `src/...` | **上游（官方）** | `git checkout --theirs -- <文件路径>` |
| `pyproject.toml` | **上游（官方）** | `git checkout --theirs -- pyproject.toml` |
| `.gitignore` | **上游（官方）** | `git checkout --theirs -- .gitignore` |
| `setup.py / setup.cfg` | **上游（官方）** | `git checkout --theirs -- <文件路径>` |
| `LICENSE` | **上游（官方）** | `git checkout --theirs -- LICENSE` |
| `hyper_agent/skills/...` | **本地（你的）** | `git checkout --ours -- <文件路径>` |
| `examples/...` | **本地（你的）** | `git checkout --ours -- <文件路径>` |
| 其他 | 手动判定 | 用 VS Code 打开逐行对比 |

### 6-3 快速批量操作（在仓库根目录）

```bash
# 保留官方版本（框架核心文件）
git checkout --theirs -- core/ src/ pyproject.toml .gitignore setup.py setup.cfg

# 保留本地版本（自研 Skill 和示例）
git checkout --ours -- hyper_agent/skills/ examples/

# 如果 skills 和 examples 目录不存在，忽略即可（不会报错）
```

### 6-4 标记已解决 & 完成合并

```bash
# 添加所有已解决文件
git add -A

# 日志：确认无残留冲突
git status
# 应显示 "All conflicts fixed" 或 "nothing to commit"

# 完成合并提交
git commit -m "sync: resolve conflicts — keep local skills, use upstream core"
```

### 6-5 出错回滚

```bash
# 放弃本次合并，恢复到合并前状态
git merge --abort

# 确认恢复成功
git status
# 应显示 "nothing to commit, working tree clean"
```

---

## 步骤 7 — 更新依赖

```bash
cd D:/code/hyper-agent-sdk

# 7-1：确认 uv 已安装
uv --version

# 7-2：同步依赖
uv sync
```

| 报错 | 原因 | 解决 |
|------|------|------|
| `'uv' is not recognized` | uv 未安装 | `pip install uv` |
| `Could not find pyproject.toml` | 不在仓库根目录 | 确认 `cd` 到正确路径 |
| `No solution found` | 依赖版本冲突 | 查看 uv 输出中的冲突包，手动 `uv lock --upgrade-package <包名>` |

---

## 步骤 8 — 打版本标签

```bash
cd D:/code/hyper-agent-sdk

# 8-1：列出已有标签，避免重复
git tag -l

# 8-2：创建带注释的标签
git tag -a v0.3.0 -m "Release v0.3.0"

# 8-3：验证标签创建成功
git show v0.3.0 --stat
```

| 报错 | 原因 | 解决 |
|------|------|------|
| `fatal: tag 'v0.3.0' already exists` | 标签已存在 | `git tag -d v0.3.0` 删除后重新创建，或者换个版本号 |
| `fatal: not a valid object name` | 没写标签名 | 确认格式: `git tag -a vX.Y.Z -m "描述"` |

---

## 步骤 9 — 推送到 GitHub

```bash
cd D:/code/hyper-agent-sdk

# 9-1：推送 main 分支
git push origin main

# 9-2：推送标签（若步骤 8 创建了标签）
git push origin v0.3.0
# 或一次推送所有本地标签
git push origin --tags
```

| 报错 | 原因 | 解决 |
|------|------|------|
| `Permission denied (publickey)` | SSH Key 未配置 | `ssh -T git@github.com` 诊断；或用 HTTPS: `git remote set-url origin https://...` |
| `Updates were rejected (non-fast-forward)` | 本地落后于远程 | `git pull origin main --rebase` 后重新推送 |
| `Everything up-to-date` | 已同步 | 正常，无需操作 |

---

## 完整脚本（一键复制）

以下是剥离日志命令后的精简版，适合直接粘贴到终端逐块执行：

```bash
# ===== 1. 仓库校验 =====
cd D:/code/hyper-agent-sdk && git status && git remote -v

# ===== 2. 备份 =====
cd D:/code
set DIR=hyper-agent-sdk
set BACKUP=%DIR%_backup_%date:~0,4%%date:~5,2%%date:~8,2%
mkdir %BACKUP% && xcopy %DIR%\* %BACKUP%\ /E /I /Q

# ===== 3. 绑定上游 =====
cd D:/code/%DIR%
git remote add upstream https://github.com/luyu18/hyper-agent-python-sdk.git 2>nul
git remote -v

# ===== 4. 保存本地修改 =====
git add -A && git commit -m "save: local changes before sync" 2>nul
git status

# ===== 5. 拉取合并 =====
git fetch upstream
git merge upstream/main -m "sync: merge upstream/main"
:: 若报 CONFLICT → 看步骤 6

# ===== 6. 冲突处理（仅冲突时执行） =====
:: git checkout --theirs -- core/ src/ pyproject.toml .gitignore
:: git checkout --ours -- hyper_agent/skills/ examples/
:: git add -A && git commit -m "sync: resolve conflicts"

# ===== 7. 更新依赖 =====
uv sync

# ===== 8. 打标签（按需） =====
:: git tag -a v0.3.0 -m "Release v0.3.0"
:: git show v0.3.0 --stat

# ===== 9. 推送 =====
git push origin main
:: git push origin --tags
```

> 以 `::` 开头的行是注释，不会在 CMD 中执行。
