# 持续项目交付

准备一个独立、仅总控可写的状态目录。先按[单需求说明](single-delivery.zh-CN.md)确认 Python 能力和隔离环境。下例的脚本路径由操作者提供，需要位于目标项目和状态目录外。它们以总控账户运行，必须可信。安装和配置属于一次性操作。

```sh
cpc project init --repo ./app --state ../ledger --host /trusted/worker.py --reviewer /trusted/review.py --examiner /trusted/exam.py --integrator /trusted/integration.py --accept-local-supervisor
cpc project add --state ../ledger --id orders --brief "修复订单导出漏掉最后一天的数据" --mode full --accept-local-supervisor
cpc project run --state ../ledger --accept-local-supervisor
cpc project status --state ../ledger
```

宿主可以自动发起 add 和 run。默认 local 走局部通道，full 另外强制复核计划和文件归属。两者均要求独立验收和项目综合验收。现阶段每个执行单元修改一个已有 Python 模块和它的配套测试，测试父目录需已存在。高风险、缺少确定示例、无法复现或超出保护能力时停止。项目交付物为相对固定基线的补丁，未写用户工作区。最终检查覆盖列出的模块和测试，其他业务测试由目标项目的 CI 负责。

## 接口与恢复

* 除 status 外均需 --accept-local-supervisor。status 只读上次账本快照。run 会核对当前版本和已封存证据，退出 0 表示集成成功，1 表示仍有未完成项，2 表示当前操作被拒绝或集成受阻。修复外部条件后重复 run 即可续接。final.patch 指向交付物，final.sha256 为内容摘要。
* add 可重复指定 --depends-on ID。change 需 --id、--generation 和 --brief。替换需求会退休当前代和传递下游，撤下旧集成结果。与原宿主对账前禁止退休未决任务。基线前移时用 refresh 保留旧账并从新基线重做全部需求。旧版 autonomy-project 保留原有跨基线 change 和 resolve-hold 协议。
* pause、resume、cancel 均按 --id 和 --generation 定位，项目写锁忙时重试。已取消的需求仍阻止完整交付，需要明确 change 替换。若受保护验证在进程崩溃后状态不明，核实进程已终止，用 recover 加 --id、--generation、--attempt-id 和 --note 记录观察，再 run。不可绕过项目入口推进子账本。
* 同路径在派单前排他占用。已验成果写入相同路径时需要调整范围，合成器拒绝覆盖。测试跟随源码模块归档。新增仅允许已批准的 tests/test_模块名.py 普通文件。

## 可信进程协议

总控以 Python -I -B 启动各角色脚本，stdin 传 UTF-8 JSON，stdout 返回一个 JSON 对象，逐次回显 action_id。输入含 schema 为 cpc.host-action.v1、action、payload 和任务 binding。脚本文件内容摘要必须不同，运营方需保证实际角色独立。脚本摘要和消息编号只提供一致性检查。probe 可主动查询各脚本的 capabilities。执行示例见 tests/test_managed_project.py。

| 角色 | action | 回传字段 |
| --- | --- | --- |
| 实现 | plan、implement | 从 options 选择 path、function，或提供 question。实现返回完整 source |
| 复核 | review_plan、review | decision 为 accept 或 block，提供 reason |
| 独立验收 | examine | decision、reason、额外的 cases 数组，每项含 args 数组和 expected |
| 综合验收 | integrate | decision、reason、按需求 ID 分组的 cases，必须覆盖每条需求 |

每次派发前写意图。返回 status 为 approval_wait、running 或 failed 时保留操作编号。重启只发送 observe，要求回显 original_action_id 和原 response 或当前 status。原 response 内也必须有原 action_id。取消用 cancel 回显 original_action_id 和 cancelled 为 true。未知状态不自动重派。受保护进程实际执行冻结的示例、回归和独立增补用例，全部通过后核验合成树、档案及补丁重放结果。

## 一句话运行和按需并行

完成 init 后，宿主可直接把用户原文交给总控。例如

```sh
cpc project run --state ../ledger --brief "修复订单和退款的边界，并同步修正汇总" --jobs 2 --accept-local-supervisor
```

省略 --id 时以原文摘要生成需求标识。相同原文复用本次需求，可用不同 ID 区分独立请求。split 加 --id 和 --brief 可只生成经复核的任务图。实现宿主收到 decompose，返回 parts 数组，每项有唯一 id、子需求 brief 和前置任务 id 数组 deps。复核宿主在 review_graph 中检查原文和任务覆盖。按 父ID_任务ID 定位子任务，变更后复核更新的图，再按代次退休下游。每次最多拆 16 项，一个项目最多 32 项。变更子任务后原始拆分留作历史，当前指令以 lanes 中的版本为准。

默认串行。--jobs 取 1 到 4。规划和路径预留由总控串行写账，互斥路径不得同时派工。已占用路径在后续 run 中重新判断，同一路径不能安全合并时需要调整计划。多个前置结果从原始基线合成独立工作树。实现宿主收到 input_commit 和 providers，后者包含只读上游源码。验证器同时投影这些文件。下游只可提交自己的变更。单个局部任务连同上游最多 8 个文件、200000 字节，超限停止。最终合成会重新核对完整依赖闭包。

项目内 knowledge 缓存仅保存按分析器版本和 Git 内容绑定的证据。每次重新读取树清单，按文件和传递依赖核对示例，再按当前原文排序。动态导入保留为未知，每轮重新分析。缓存不授予能力，也不会将候选发布为已交付知识。--no-cache 关闭新规划的缓存读写。既有任务恢复仍沿用已复核计划。可从 lanes 查看输入树、上下文大小、扫描量、命中量、执行耗时、操作数、返工次数、阻塞原因和宿主可选的 usage。耗时为本次执行阶段，未包含排队和最终集成。
