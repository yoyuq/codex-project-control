# 在 Codex、Claude Code 或其他环境里使用 CPC

**同一个 CPC 引擎、同一套项目规约，多个仓库入口。** 入口只让宿主知道应该遵循哪些步骤；计划、任务、证据与验收由 CPC 引擎和受信任的操作者处理。安装入口不会登录、发起模型调用、安装扩展、自动派工或改变权限。

## 1. 给项目加入口

先从 CPC 发行包解出可信的引擎，保留项目外的引擎和状态目录。用 Git 管理目标项目，在下方命令中将路径替换为你自己的绝对路径：

~~~text
python "<CPC目录>/integrations/portable/install.py" "<项目Git根目录>"
python "<CPC目录>/integrations/portable/install.py" "<项目Git根目录>" --apply
~~~

第一条只预览；第二条只创建尚不存在的 `CPC-WORKFLOW.md`、`AGENTS.md`、`CLAUDE.md`。只想配置其中一个可在两条命令末尾都加上 `--host codex` 或 `--host claude`。通用入口加 `--host manual`，只创建 `CPC-WORKFLOW.md`。其他编辑器、会话或人工直接读它即可。Linux 上若解释器命令是 `python3`，用 `python3` 替换 `python`。脚本要求 Git 和 Python 3；无需添加包或账号。审阅新文件后，用你自己的 Git 流程纳入新基线；不要继续使用安装文件之前的旧基线。

**已有指令不要覆盖：** 若脚本报告冲突，请先审阅并保留原指令，把 `templates/project-policy.md` 的内容存为根目录 `CPC-WORKFLOW.md`（若同名文件已有内容，人工审阅合并），再将所需入口模板的 CPC 小节合并到实际生效的项目指令中。脚本不会覆盖、追加或跟随目标符号链接，也不会改全局配置，不能用它替代对仓库、本机目录和托管策略的检查。不要在其他操作同时修改这些目标时安装。

## 2. 在你选的工具里开始

先在准备使用的环境核对引擎的能力：

~~~text
python "<CPC目录>/cpc.py" capabilities
~~~

在该 Git 项目根打开新的 **Codex** 或 **Claude Code** 会话。选哪个就用哪个，不必同时启动。把下面的启动词交给它：

~~~text
用 CPC 接管当前 Git 项目。请先读仓库根的 CPC-WORKFLOW.md。
引擎路径：<CPC目录>。状态目录：<项目外路径>。本次任务：<目标>。
先报告当前基线、已确认模块、未知事项和需要我批准的步骤。
没有已批准任务或受保护的执行能力时，只做允许的只读核对，不修改代码。
~~~

如果宿主没自动读到入口，可明确要求它读 `CPC-WORKFLOW.md`。Codex 在同一目录有 `AGENTS.override.md` 时优先读取覆盖文件；Claude Code 可读取 `CLAUDE.md`，不是每个版本或配置都启用 `AGENTS.md` 回退。仓库指导本身不会打开文件权限。Windows 用户可以直接运行原生控制器与 [Windows 兼容候选](../../docs/windows-native.zh-CN.md)；受保护写入、业务 oracle 的可用性需以运行引擎真实守卫探针为准。

**Windows Git 换行策略：** CPC 的证据 Git 入口刻意不读取全局 Git 配置，避免加载非项目配置。因此若 Windows 的可丢弃副本使用全局 `core.autocrlf` 策略，请先用 `git config --get core.autocrlf` 核对实际策略，再仅在这个可丢弃副本中用 `git config --local core.autocrlf true`（或实际为 `false`／`input` 时指定相应值）固定它。正常 Git 显示干净不等于隔离 Git 必然显示干净；CPC 仍拒绝真实未提交或未跟踪内容。不改全局配置，也不要为了绕过检查重写用户项目。

## 3. 怎么分工、怎么交接

候选引擎若提供 `cpc task`，先用[按需任务入口](../../docs/adaptive-task.zh-CN.md)，不要每个简单需求都初始化完整项目。已明确局部 scope/验收才轻量；复杂、未知、高风险继续原流程。

| 环节 | 接收什么 | 交付什么 |
| --- | --- | --- |
| 总控 | 项目目标、固定的 Git 基线、可用能力 | 模块归属、待确认事项、批准后的工作边界 |
| 模块负责人 | 当前任务卡、证据范围、交接接口 | 实际改动或只读证据、测试结果及未完成事项 |
| 独立验收 | 当前任务、模块结果、有效接口版本 | 验收记录，或退回原因；不自签代签 |
| 总控归档 | 按角色核对后的有效结果 | 同一基线的模块档案和总图，标注负责人、交接关系、未知边界 |

Codex 与 Claude Code 可以各自充当其中的角色；开启宿主原生会话、自动分配模型、外部鉴权、未经确认的写权限不是本接入层的能力。如果要做跨宿主协作，由受信任的本地操作者采用引擎规定的任务和回执传递方式。文件回执不是模型身份证明，不自动代表审批完成。

普通项目账本可使用 [平台无关范式与同一任务回执](../../docs/workflow-paradigm.zh-CN.md)。总控通过多条已获准宿主会话转交普通工单时，可用 [宿主交接账本](../../docs/host-coordination.zh-CN.md) 记录绑定、审批等待、缺回执与失败状态，恢复时找回原会话，不能代替原宿主批准。下方是另一套受保护交接入口。

### 手动跨宿主交接（可选）

先按 [引擎交接规约](../../docs/implementation-handoff.md) 在**可丢弃的 Git 副本**中走完计划、独立复核、明确范围等前置步骤。计划者不要把原仓库、凭据或整个状态目录交给模型；不可信工作者须使用不同操作系统账户或有实际权限隔离的宿主，只获得任务单、自己的输出目录和只读工具。需要 Codex 或 Claude Code 写候选内容时，由本地总控在独立目录执行：

~~~text
python "<CPC目录>/cpc.py" exchange-issue --state "<本地状态目录>" --card "<已批准工作卡.json>" --worker "worker-a" --job "<任务单.json>"
~~~

在已授权的宿主会话中使用同一种启动词：

~~~text
这是 CPC 任务单：<已确认可供本会话读取的任务单路径>。你只负责该卡指定的候选。
仅依任务单公开的角色、版本、文件与材料给出候选结果。把结果写到操作者指定的回执路径。
不修改受管仓库、不读取总控状态、不自行导入，不声明审批或独立验收。
~~~

任务单可能含源码投影。只有确认该宿主/model 与该代码的发出权限后，才能把任务单或内容交给它。工作者可只在自己的隔离目录编辑候选文件，然后生成回执，不用手拼 JSON：

~~~text
python "<CPC目录>/cpc.py" exchange-result --job "<任务单.json>" --source "<本次编辑的单个候选源码文件>" --response "<新的候选回执.json>"
~~~

拿到符合格式的回执后，**独立确认回执来源的本地操作者**从目标副本导入：

~~~text
python "<CPC目录>/cpc.py" exchange-receive --repo "<可丢弃副本>" --state "<本地状态目录>" --job "<原任务单.json>" --response "<候选回执.json>" --observed-worker "worker-a" --accept-local-supervisor
~~~

这里只把候选交给引擎，既不执行模型给出的命令，也不自动批准写入。实际的受保护投影、独立复核与收尾仍走上述规约。验证范围须分开报告：结构/AST 检查不是业务测试，受信操作者确认不是平台身份认证，同一操作系统账户也不是敌对写入隔离。

官方依据：[OpenAI：AGENTS.md 项目指导](https://learn.chatgpt.com/docs/agent-configuration/agents-md) · [Anthropic：项目记忆与入口文件](https://code.claude.com/docs/en/memory#when-claude-code-reads-agents-md)。离线安装测试不会打开任何宿主模型会话，不能据此宣称已验证原生读入、原生派工或其他操作系统的受保护执行。
