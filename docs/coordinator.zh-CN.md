# 宿主自主推进入口（实验）

适用范围为已启用 CPC 的受信宿主。用户给出自然语言需求，宿主负责解释意图、查找项目证据、准备可执行的验收条件和实施。引擎负责检查当前范围、状态和回执。以下示例给宿主开发者，最终用户无需复制命令。源码版用 `python -B cpc.py` 代替 `cpc`。

## 1. 接单与预检

```text
cpc start --brief "修复金额舍入问题并补回归测试"
cpc start --kind read --brief "先说明现有算法，不修改代码"
cpc task preflight --repo <干净副本> --brief "修复金额舍入问题" --write amount.py
```

只有自然语言时返回待解释的需求草案，不猜测写入意图，也不派单。纯只读由宿主完成。宿主应尊重“先不改代码”等限制。首版将需求原文、交付项、约束和假设保存到已启动任务的 request_spec。仅准备阶段不创建永久状态。

预检复用正式路由，在内存中读取固定 Git 证据和已声明的本地检查文件。不会创建任务目录、发卡、执行候选或实际运行隔离探针。mode 反映当前输入在原引擎中的路由；issues 和 next_action 说明能否继续。没有预封检查时旧版可能选 complex，新入口会先要求宿主准备验收。若确需完整独立验收流程可显式选择 --force-complex。高风险、接口变更和缺少能力的限制仍生效。

## 2. 绑定工程任务

```text
cpc start --kind change --brief "修复金额舍入问题并补回归测试" --request-id order-1 --repo <干净副本> --state <仓库外状态目录> --write amount.py --regression-test tests/test_amount.py --deliverable "修复边界值" --deliverable "提交回归测试" --constraint "保留公开签名" --oracle <独立检查脚本> --oracle-kind python --check rounding --accept-local-supervisor
cpc status --state <状态目录>
cpc task card --state <状态目录>
```

--accept-local-supervisor 仅供有权承担本地总控职责的操作者使用。request-id 是关联标识，去重范围是同一状态目录的完整不可变请求。重复启动相同请求返回原任务，修改已绑定的原文、约束或交付项会被拒绝。没有跨目录全局去重。

配套测试需显式使用 --regression-test，不再重复列为 --write。首版支持一个现有生产 Python 文件和跟踪目录 tests/ 里的同名 test_<模块>.py。测试文件可新建或在保留原始字节的前提下追加；新增内容限目标模块导入和带 assert 的无参数 test_ 函数，仍受依赖和风险检查。新增文件在任务卡中的 blob、content_b64 为 null。必须同时提交源码和测试，需独立复核。新建目录、任意文件创建、删除、重命名以及完整工程流程里的配套测试尚未支持。

## 3. 推进到下一项宿主动作

```text
cpc task result --card <卡片JSON> --file amount.py=<候选源码> --file tests/test_amount.py=<候选测试>
cpc resume --state <状态目录> --receipt <回执JSON> --observed-worker current-host --accept-local-supervisor
cpc resume --state <状态目录> --accept-local-supervisor
```

宿主用 UTF-8 保存卡片和回执，文件放在受控交换目录之外。普通局部任务实际独立复核后使用原 task review 登记，再 resume。完整任务使用原角色回执协议。每次 resume 最多接收一份宿主结果，并有限推进已具备条件的确定性动作。遇到需要新的实现、复核、审批、缺失证据或独立角色时立即返回。没有后台进程、外部模型调用或自动派发。

| next_action | 宿主处理 |
|---|---|
| interpret_request / identify_repository / identify_scope | 查证需求、工作区和边界。没有写入授权时只读 |
| prepare_acceptance | 根据已有契约准备独立检查。证据不足时才询问影响结果的业务规则 |
| implement | 领取当前卡，按当前 epoch 给出完整候选。返工时读取 previous 中的失败检查名 |
| review_candidate | 等待真实独立复核，不以实现者标签代替 |
| verify_candidate / verify_receipt | 经授权执行 resume |
| wait_for_host_approval / reconcile_attempt | 核实原会话或尝试，禁止用新派单规避等待 |
| clarify_requirement | 向用户转述规划者的实际问题，保留原封存记录。当前尚不能自动修订已封存任务 |
| inspect_delivery / inspect_patch | 检查已验证候选或导出记录；不得宣称已应用或已发布 |

退出码 0 表示命令完成。只有 phase 和证据能说明任务进度。新入口的局部任务通过 resume 执行验证时，仅退出码为 0、检查 ID 完整且明确报告失败的业务检查可触发同级换卡。每个失败集合至多一次、总计最多两次。新卡仍以原基线为准，绑定相同范围、原检查和复核要求。超时、检查脚本报错、输出无效和环境缺失均不触发该返工。旧 task verify 路径保留原升级行为。未修复的验证失败返回 1，守卫缺失返回 69，非法输入或状态拒绝返回 2。

## 4. 导出已验证的局部候选

```text
cpc deliver --state <状态目录> --accept-local-supervisor
```

在状态目录中生成 candidate-<tree>.patch，返回基线、候选版本、路径、摘要和重放结果。导出前重核候选、复核及业务检查，并通过临时 Git 索引从基线重放，目标树必须一致。相同补丁可重复导出；遇到同名不同内容不会覆盖。status 显示上次导出记录，使用前核对文件摘要或再次运行 deliver。原仓库的工作区、分支、常规索引不变。

当前 evidence.checks 汇总预声明的业务检查，不证明每个自然语言交付项已完成。配套测试是否实际执行取决于独立检查脚本。宿主仍需核实测试执行和用户要求的最终落点。完整候选和项目合成仍使用原验收与图档流程。
