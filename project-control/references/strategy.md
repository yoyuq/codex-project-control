# RC26 总控分级与复核

按 [日常说明](desk.md) 建档、计量和确认。以下命令示例省略 ./control.ps1 --root 项目路径。草案和证据均使用 UTF-8 JSON。只在受信任的独立副本运行。

| 场景 | 命令或处理 | 边界 |
|---|---|---|
| 咨询 L0 | 直接解释，classify 可接收只有 question 的文件 | 不生成派单 |
| 小改 L1 | prepare 计划文件 | 单写入目标、普通风险，仍需整轮同意和签名 |
| 标准 L2 | assess 计划文件，再 prepare | 核对依赖、测试、历史和任务边界 |
| 复杂 L3 | assess 后审查拆分、接口及回滚，再 prepare | 风险字段为高、迁移、破坏兼容时，完整项目需独立复核 |

classify 以任务和风险字段判级。自然语言需求由总控对齐并转为计划。assess 的 waves 表示依赖层次，实际并发上限仍由审批计划控制。prepare 固定模型与证据后返回摘要。L3 工作量可由任务数量触发，对外重点标注破坏兼容和迁移。禁止以工作量标签取代风险审查。

## 精简上下文

recall 计划文件只建议有交集的有效事实、来源与最近三次模块决策。partial 为真时继续 focus，失效项目先核实。facts 明确选择依据，localFacts 只填允许按文件相关性缩小的事实编号。默认保留全局约束。显式 factScope 优先。历史决策供追溯，不能当作现行规则。

模型字段 auto 配合 allowedModels。普通任务沿用同难度、已合入且对账完整的历史记录。近三轮同范围 Sol 连续失败两次或 repairOf 返工时提高能力要求。涉及不同方案时先查失败原因，已批准的模型不自动替换。allowBatch 为 true 时 prepare 可以把符合隔离条件的两张同模块任务卡组成一次请求。不能共享上下文时使用 separate。oneCall 为 false 可明确禁用。仅合并草案，原测试、独立写入范围和总账保留。

## 改向和验收

redirect-impact G1,app.mjs 查询受影响任务。确认改向时 hold-change 原计划哈希 G1,app.mjs 原子核对并暂停整轮新派单。正在运行的请求无法撤回，需核对回执。recheck 是未直接命中的任务，需核验后再采用。按原协议签署 redirect 和修订计划。

qualityTags 可附加 desktop 或 refactor 检查清单。提示项需要独立明确为验收条件。benchmark 集成报告需 passed、includesSetup 和 samples，后者为两组等长至少五次的正数耗时。界面报告保留 width、scrollWidth、errors，并建议另报 viewport 和 fullWidth。全页实际宽度和页面滚动宽度各自核验，不得裁切或缩放替代原始证据。视觉和操作只能由真人分别判断。

## 反馈与回放

profile 项可附 domain，配合 module 与 source 限定范围。project 和 next 的明确要求优先，revoke 和负面反馈阻止继续套用。个人资料由总控显式选择，不能自动跨项目同步。policy-replay 用当前规则重新分类历史记录，按模块、模型列出返工、成本与样本覆盖。未完成对账的任务和共享会话不进入单任务均值。回放仅输出建议，保留旧版本即可退回旧策略，升级使用新副本。
