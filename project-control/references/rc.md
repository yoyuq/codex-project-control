# RC2 能力与边界

## 接入与认知

- doctor 校验 15 个指南入口，报告本地工具可用性，不调用 Codex。inspect 为只读扫描，默认最多 1500 个源码文件，每个 256 KiB。重点查看 drift、review、skipped、truncated、unowned。Python 按 AST 提取部分导入，JS、TS、HTML 和 C++ 使用路径线索。未知引用需查证，不会自动成为硬契约。impact 仍以登记的依赖为主。
- 计划可加入 "lifecycle":{"orders":"stable"} 和 decision，支持 active、stable、deprecated、archived。生效点为合入，回退后恢复。归档保留历史与文件归属，活跃下游、有效契约或被读写时拒绝。尚不自动移交文件与注销契约。
- check 计划文件 会列出工作量、风险、历史复测建议。高风险或多模块的复核是总控职责，程序只验证结构。对未知根因先定位。brief/delta 维持短回执，有疑问再读模块档案、trace 和 inspect。

## 工程能力

- guide 名称 只打开所需指南。包括 grill-me、requirements-alignment、write-a-prd、prd-to-issues、plan-depth、design-taste-frontend、impeccable、backend-development、tdd、frontend-interface-review、debugging、browser-validation、code-review、independent-review、checkpoints。原始来源为 [dev-workflow v2.17.3](https://github.com/yoyuq/dev-workflow/tree/v2.17.3)，提交 d192b2bfb8186526ddd1c110dac4f33eb63652df。见 [许可和归属](dev-workflow-2.17.3/NOTICE.md)。保留模块 Markdown，未打包上游运行器、全部附件或可执行脚本。部分引用需要前往上游查看。指南供参考，旧版所述流程与命令不能替代当前授权。
- 任务可指定 "guides":[{"name":"tdd","first":6,"last":9}]，按行号从 1 开始，两端都包含。最多 2 段，总计序列化后 1000 字符，整张卡仍限 2400 字符，内联源文件限 24576 字符。先检查实际内容，再把必要段落写入待批计划。
- Node 仍使用 .test.mjs、.test.js、.test.cjs。Python 适配 unittest 的 test_*.py；Java 支持根目录无包的 XxxTest.java 主类；C++ 支持 .test.cpp 单元及 g++ -std=c++17。Java/C++ 要求独立 PASS 行与零退出。非 Node 测试须签署 trustedNativeTests=true，且禁用自动 cycle。原生代码在本机运行，不提供系统隔离。只对已核查工程在可信隔离环境使用。Java 的计数单位是测试入口。Unity、复杂构建系统、任意命令不在范围内。
- git=true 将分支与 HEAD 固定在计划里。git-patch 仅对待合入候选生成 Git 补丁，输出项目 .control 下的路径，在临时仓库构建，不修改实际索引。应用前独立核查 git apply --check。控制器正常版本继承仍通过 integrate。未自动建分支、提交、发 PR、推送或部署。

## 调度

- 参考 auto.json。按任务 model=auto 及计划 allowedModels 在签署前选择，依据推理难度、依赖、风险、文件量、测试覆盖代理指标和失败历史。标准任务优先 Sol，高风险优先 Astra。显式指定的模型保持原样。相同模块、同难度、模型各至少三次已合入且用量可核对的样本后，普通任务优先考虑返工较少的模型，其次是实际总量中位数。历史比较存在选择偏差，不代表模型优劣。禁止静默改动已签署计划。
- merge-draft 计划文件 T1,T2 可在签署前合并边界完全相同的短任务。合并后检查需求与验收，重新出具计划。默认独立短会话，没有自动恢复长聊天。reserve 预留当前及在途调用，budget 限单轮，projectBudget 可选，限项目已登记用量总和，包含已登记的管理和复核。未登记的外层研发对话需另外对账。预算约束新启动，在途可能超出。

## 偏好与经验

- observe style ui 简洁 R1-user-1 记录用户反馈摘要与证据号。learn 查看候选和按模块、模型统计的经验。相同键与模块需要两个不同来源，冲突时拒绝提升。同义内容需总控归一，脚本不读取完整聊天。用计划 useSignals 填候选 ID 数组，随整轮审批生效，合入后供下轮使用。pref style 空 revoke 失效旧线索，已签计划如需改变须暂停重提。
- 单次计划可显式导入个人偏好，例如 "profile":{"style":{"module":"ui","text":"优先紧凑表格","source":"user-2"}}。项目明确偏好优先，局部范围只发给对应模块。无跨项目自动采集，不自动修改核心代码、权限或评分规则。
- replay 文件 核对逐会话原生用量数组，含 sid、input、output、cached、total、category。重复、缺口和缓存大于输入均拒绝。compare 文件 用于三组核算，格式见 test_stages.py 中 RC.matrix。样例矩阵为合成数据，不能用于实测结论。

## RC2 同会话总控与短回执

使用真实项目总控的原生会话 UUID 初始化，正式测量在需求处理前运行 meter-open 任期，专用的同一会话中完成规划、审批和验收。已登记用量取会话累计计数的增量。每次领取前更新，结束后在独立终端运行 meter-close 任期，再核对原始会话最终统计。后续同一会话另一个测量区间尚不支持，故不要每个小任务关窗。旧总控交接前先结算。长时间会话、模型变化、记录缺失或计数重置需人工核对，不自行补零。程序读取本地近日期 Codex 会话，不能捕获尚未完成的本轮输出。总控外的实验研发对话仍应单列。

oneCall=true 表示双方明确同意共享输入和目标，将恰好两个独立任务放到一次只读调用。首次使用 wave，两个任务仍分别保留派单号、目录、回执、复验和文件归属。两项 auto 取较高的共同能力，显式模型不同、依赖、风险、需隔离或局部偏好和依据等均禁止。只给第一张派单计入本次用量，第二张引用 costTicket。组合用量不参加单任务模型历史学习。合批只减少启动次数，不能保证节省实际 Token。计划改变须重新审批。

已有文件的局部修改可在相应任务加 outputMode=patch。回执给出原文片段和替换文字，不上传整份修改后文件。原文件仍作为输入。仅接受原文唯一匹配、不重叠、位于授权文件内的编辑，失败不自动改用其他模式。新文件及完整重写用 full。

economics 对照矩阵文件 计算原目标的上限。release-check 对照矩阵文件 只做证据预检，失败退出码为 3。三组应有各项目 evidence 引用、游戏 humanRef 和逐会话 matched=true。RC2 各项目还需要 build=2.0.0-rc.2、windowClosed=true、frozenPlan=false 及总控与执行用量。冻结计划的定向验证无法通过正式发布。人工仍需检查证据引用、实际范围和原生计量，程序不自动更改发布状态。
