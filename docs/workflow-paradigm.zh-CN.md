# CPC：可移植的工程工作范式

Codex、Claude Code、其他编辑器和人工执行者使用同一规则；宿主只负责让角色读卡、交回执。可以一人兼任总控和实现者，但不能把自己的实现写成独立验收。CPC 引擎是这套工作方式的参考实现，不是使用范式的前提。

| 阶段 | 交接物 | 不能省略的关口 |
|---|---|---|
| 接管 | 原始需求、固定 Git 提交和树、模块与未知项 | 事实带源码锚；动态依赖未确认就标未知 |
| 计划与复核 | 规划卡、任务范围、读写路径、版本化接口和验收条件 | 独立复核；不为空凑模块，不把规划当写入授权 |
| 实施 | 当前任务卡、候选和测试回执 | 只做批准范围；不可修改真实工作树或自行扩大权限 |
| 变更与恢复 | 新旧契约、受影响工单、出处证据 | 受影响换单；有证据才保留原单；未知暂停；旧回执拒收 |
| 集成与验收 | 最终候选、独立断言、模块档案与总图 | 同一最终 Git 树；单项通过不等于集成，更不等于已发布 |

## 按宿主选入口

- Codex：项目 `AGENTS.md` 引用 `CPC-WORKFLOW.md`。
- Claude Code：项目 `CLAUDE.md` 引用同一 `CPC-WORKFLOW.md`。
- 任意编辑器、终端或人：直接读 `CPC-WORKFLOW.md`；仓库入口安装器 `--host manual` 只写这一份共享规约。也可以不安装，使用下方纸面流程。

入口等同于使用说明，不登录、不启动模型、不扩大权限。若项目已有有效指令，只手工审阅合并，不覆盖。无本地工具的宿主可以贡献设计或候选，但不能自称已执行或独立验证；由可信操作者出示验证结果。Codex / Claude Code 的原生加载和真实账号协作需各自验证，离线测试只覆盖入口文件和同一交换协议。

## 在不同宿主间用同一张卡

总控用 `cpc autonomy-project` 启动并持续推进，具体命令见 [项目账本](project-ledger.zh-CN.md)。只把已同意分享的任务卡及其必要材料交给角色，不交总控状态、真实仓库凭据、同账户写权限或独立验收用例。

普通任务卡的 `schema` 为 `cpc.autonomy-job.v1`。先核对它的 `job_id`、`role`、`revision`、`epoch`；这四个字段必须在回执中原样复制。`kind` 与 `payload` 中的约定决定 `result` 具体字段，不能把旧的计划或业务回执贴到新卡。回执 `schema` 为 `cpc.autonomy-result.v1`。也可用纯命令行（无模型调用）做格式辅助：

~~~sh
cpc paradigm binding --job job.json
cpc paradigm receipt --job job.json --result outcome.json > result.staged.json
~~~

`outcome.json` 只有该角色的结果对象，不含回执外壳。辅助命令不检查当前账本、不确认人员身份、不批准写入、不验证业务。先在交换目录外生成并核对，可信操作者再把完整 UTF-8 JSON 原子提交到当前角色的 `out/<job_id>.json`，由项目引擎消费；不要把输出直接写到被工作池扫描的文件。受保护交接 `exchange-*` 与最终集成 `compose/finalize` 有各自报文，不用本辅助命令代填，不更改旧流程。

### 消费者如何核对前序交接

在 `implement_module` 卡的 `payload.handoffs` 中，每项 `dependency` 是前序任务 ID，`receipt` 是前序已接纳工单 ID（不是回执正文哈希或模型签名），`provider_commit`、`provider_tree` 固定前序候选 Git 对象，`contract_version` 固定整个已审计划的接口集合。消费者应读取 `git show <provider_commit>:<授权路径>`，核对 `git rev-parse <provider_commit>^{tree}` 与 `provider_tree`，不要从尚未合并的工作树读取旧版依赖。

当本卡包含 `plan_id` 和 `links` 时，以下纯 Python 方法能重算每个交接的契约版本：

```python
import hashlib, json
p = job["payload"]
canonical = json.dumps([p["plan_id"], p["links"]],
                       sort_keys=True, ensure_ascii=True,
                       separators=(",", ":"), allow_nan=False).encode("utf-8")
expected_version = hashlib.sha256(canonical).hexdigest()
assert all(h["contract_version"] == expected_version for h in p["handoffs"])
```

版本一致只证明卡内接口文字绑定；Git 对象不携带模型身份、前序回执正文或其审批签名。可信总控必须在受管账本重核前序工单确实被接纳、其候选树与回执一致，再派发当前卡。消费者如果发现不一致或材料不足，应返回阻塞，不能自行批准、重放旧单或将哈希当身份凭证。

## 宿主会话中断与恢复

可信总控可使用 [`autonomy-host`](host-coordination.zh-CN.md) 保存当前角色工单与宿主会话的唯一关联和已观察的状态，先找回原会话再决定是否续接。等待原宿主批准不应阻塞互不依赖的需求；不能把宿主生命周期记录当作审批、候选或业务验收。

## 不用 CPC 程序也能照做

1. 在项目外建一张 `ledger.md`，记录需求、固定 Git 提交/树、参与角色、验收条件和未知项。总控写 `N-001/v1` 任务卡：目标、允许读写、输入输出契约、验收条件；复核者在卡上签明范围与保留项。
2. 实现者交 `N-001/v1` 的候选和测试凭证。若运行不了就写“未运行”和原因，而不是填通过。接口变化时在账本写旧/新接口证据，给已证受影响任务发 `N-001/v2`；不能确认的暂停；保留有证据未受影响的工单。记录并拒收 `N-001/v1` 的迟到结果。
3. 独立验收者从同一最终提交运行约定用例，写明失败、跳过和未覆盖范围。总控把代码、图、档案及验收提交号一起归档。手工编号不是机器签发的任务 ID，不能拿去导入 CPC，也不声称具有机器准入或隔离能力。
