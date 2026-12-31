# Codex Project Control：v2.0.0

[自主交付整改交接与验收清单](docs/autonomy/README.md) · [统一需求入口与验收范围](docs/autonomy/SUPERVISOR.md) · [M1–M3 复验](docs/autonomy/REVALIDATION.md)

这套工作流不需要 Dot 账户。核心处理 Git 固定基线、需求证据、独立计划复核、任务交接、候选登记和受守卫的投影验证。Codex 和 Claude Code 用项目说明接入同一套规则，也可以用人工或本地进程传递同一种 JSON 文件。

[持续项目交付与独立验收](docs/managed-project.zh-CN.md)

[平台无关工作范式与通用交接](docs/workflow-paradigm.zh-CN.md)

## 安装

- 免安装：解开源码发行包，在任意目录用 `python /path/to/cpc.py capabilities`（Python 3.12+ 和 Git）。
- 命令行安装：在自己准备好的虚拟环境中运行 `python -m pip install --no-index --no-deps /path/to/codex_project_control-2.0.0-py3-none-any.whl`，然后运行 `cpc capabilities`。宿主项目入口脚本和说明在源码包中；wheel 只安装引擎。
- [Codex / Claude Code 项目入口及操作方法](integrations/portable/INSTALL.zh-CN.md) · [需求入口](docs/requirement-intake.md) · [已有精确交接规约](docs/implementation-handoff.md)

## 权限与验收

工作者拿到公开给它的任务单和必要投影，在自己的目录写候选源码；使用 `exchange-result` 把单文件打包成标准回执。本地总控对照派工来源，才用 `exchange-receive` 登记。候选回执不能承载命令、审批或额外路径；登记只在**可丢弃的受信 Git 副本**写候选对象，不改工作树、分支、HEAD 或常规索引。审批独立于工作者回执，仍使用原有复核及策略命令；旧宿主中继可选，不是运行前提。

`--accept-local-supervisor` 是本地操作者显式承担信任的确认，不是账号身份认证。总控、只读以外的核心入口、策略、数据库和 Git 副本属于操作者。给不可信工作者使用独立账户/受限宿主，**只**提供任务单及自己的输出目录，不提供总控状态目录、真实仓库或凭据。同一账户内，本工具不能隔离恶意程序，也不把身份标签当作加密签名。

只读证据与候选交换不依赖 Bubblewrap；Linux 上运行能力探针通过后，仍需独立策略才能把候选写入**临时隔离投影**，失败没有无保护回退。只验证投影内容和 Python AST，不执行候选代码，不替代业务测试，也不自动合并项目。Windows 原生受保护候选写入不支持（没有 Linux Bubblewrap 等价边界），macOS 未验证。本机 Windows Codex 原生代理与 WSL Linux 受保护引擎已通过可信操作者转交任务卡、回执实际协作。Codex、Claude Code 或 Dot 会话自动派工、账户级强隔离不在本版本中；Claude Code 原生模型执行未验证。

## Windows 原生兼容候选

[Windows 原生使用与能力边界](docs/windows-native.zh-CN.md)：原生控制器、静态证据、候选准备，以及受 AppContainer / Job Object 实际探针约束的 Python 与 Node scoped oracle；缺少可验证守卫则明确阻断。

## 统一需求入口

已获授权的宿主可以直接提交 `cpc run --brief "修复容量边界，fits(5, 5) == True，补回归测试" --accept-local-supervisor`。多项业务修复使用预先配置的 `--team` 或明确授权的 [Codex 工作者](docs/autonomy/CODEX-WORKERS.md)，总控选择单需求或项目执行，保存状态，核查交付。默认导出补丁。见 [接入、恢复与限制](docs/autonomy/SUPERVISOR.md)。

## 单需求自主交付

[单需求命令、支持范围、复验和恢复](docs/single-delivery.zh-CN.md)。在具有可验证契约的 Python 项目中使用 `cpc auto --brief "需求" --accept-local-supervisor`。默认导出补丁，仅在明确获准修改当前项目时增加 `--apply`。

## 宿主自主推进入口（实验）

[接单、预检、有限返工和补丁交付](docs/coordinator.zh-CN.md)。宿主使用 `cpc start`、`status`、`resume` 和 `deliver`。预检用 `cpc task preflight`。当前支持已验证局部候选的补丁导出，不自动应用或发布。

## 按需任务候选入口

[统一 `cpc task` 自适应工程入口](docs/adaptive-task.zh-CN.md)：简单只读任务不启动完整控制器，小局部任务只发一张候选卡并执行预封业务检查，普通局部跨文件补独立复核，复杂/高风险启用原有工作流。能力不足明确阻塞，无弱回退。

## 两仓盲跑实验入口

先准备一个与真实工作树分开的、可丢弃的 Git 副本。用可信宿主一次性预热四条拉取通道：`planner` 规划、`reviewer` 独立复核、`implementer` 实现（slot0/1）、`examiner` 独立业务验收。它们只处理 `<状态>/exchange/<角色>/in/` 机器生成、轮到自己的作业，在各自 `out/` 写 JSON 回执。操作者不逐卡选任务或代写回执。宿主需提供真实工作者及其权限；未连接工作者会等待，不会用模拟者当真人或自动调用商业模型。

```text
python cpc.py autonomy-start --repo <实验仓副本> --brief "<原始需求>" --state <仓库外的新状态目录>
python cpc.py autonomy-run --state <同一状态目录>
python cpc.py autonomy-interrupt --state <同一状态目录> --expected-job <当前待处理作业ID> --reason "<观察到的中断>"
python cpc.py autonomy-run --state <同一状态目录>
```

`autonomy-tick` 只推进一轮，适合检查；持续运行无需逐卡手工转交。`autonomy-interrupt` 只退休当前未完成作业，保留已被接受的候选和回执；`autonomy-run` 超时/中断后用同一个状态目录继续。独立验收通过才发布同一 Git 树的图、档案、清单；它们只覆盖实际扫描与复核的作用域，不是读透整仓证明。实验产出不可变的 Git 候选，不改生产工作树、不自动合并。共享目录的角色与 slot 只是受信宿主的约定，不是操作系统隔离或外部模型身份认证；不要把总控状态、真实项目凭据或验收私有断言暴露给不可信工作者。

- [一个项目，多条需求](docs/project-ledger.zh-CN.md)
- [可信总控的宿主交接账本](docs/host-coordination.zh-CN.md)：绑定当前工单与宿主会话、恢复时识别等待审批/缺少回执/失败；仍活跃的旧宿主绑定禁止被中断重派，等待审批的卡暂不消费回执，不替代宿主权限或验收。

## 恢复与验收

- [项目级待定工单中断和重派](docs/project-interruption.md)：真实宿主失败、退休旧票、迟到回执拒收；不物理杀死模型进程，不重开封存失败。
- [封存失败的严格独立 oracle 复验](docs/project-reexamination.md)：只在独立证实测试 oracle 错误后，绑定原脚本、日志、通过项命令、纠正 diff，再由全新独立验收者执行同候选；原失败保留。
- [验收结果与能力边界](docs/v2-native-acceptance.md)

## License

[MIT](LICENSE).
