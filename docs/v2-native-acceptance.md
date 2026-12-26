# CPC 2.0 原生宿主与真实工程验收

## 执行环境及验收范围

- Windows 11、PowerShell 7.7、Git 2.53、Python 3.14.2；原生 Codex Desktop 独立验收会话实际启动多个独立子代理，复杂工程测试使用 Python 3.12.10；WSL Ubuntu Python 3.12.3，实际 Linux Bubblewrap 探针通过。
- CPC 总控由 WSL 受保护引擎执行，宿主代理由可信操作者转交实际任务卡和回执。它们不是模拟模型，也不是 CPC 自动开会话。独立集成验收的两个原生代理真实并行。没有执行 Claude Code 原生模型、Gemini、Antigravity 或第三方付费 API。
- 两个此前未用于调优的公开 Python 项目均由需求开始，未预填模块、路径和负责人；独立规划和复核，两个真正独立实施者分别变更生产模块，实际交接前序候选与契约版本，后续独立业务与集成验收完整。
- Git 基线、候选和项目级 compose 绑定实际 commit/tree；验收后旧工作树与原 HEAD 未变，CPC 未替用户合并/发布。

## 真实公开工程

| 公开项目 | 上游原始提交 | 生产模块/规划关系 | 新功能 | 最终独立集成测试 | CPC 最终状态 |
|---|---|---|---|---|---|
| [ItsDangerous 2.2.0](https://github.com/pallets/itsdangerous/tree/096c8d42545d3b68ea21a4f890fb2b2d8979c0bd) | 096c8d42545d3b68ea21a4f890fb2b2d8979c0bd | 8 已复核模块、21 接口；两个实际实施模块 | verified validator callback，保持认证、过期、签名回退、原 API 行为 | 新业务 22/22、上游 297/297、集成检查 7/7 | integration_accepted |
| [TOMLKit 0.13.3](https://github.com/python-poetry/tomlkit/tree/8c963db32784623f8fc076ad4ef9b6b01ab0d542) | 8c963db32784623f8fc076ad4ef9b6b01ab0d542 | 13 生产 Python 文件归为 8 模块、14 接口；两个实际实施模块 | 可选单个 BOM 解析、文件 BOM 保留及行尾/失败状态兼容 | 新业务 5/5、上游 869/869、集成检查 11/11 | integration_accepted |

基线（只加两份 CPC 入口文件）分别为 62/413 个 tracked paths。模型分组是已复核范围，不等同于独立运行的 8 个代理：两个执行代理承担修改，其他仅复核只读。静态独立扫描还保留 5/24 项未知，不把未知关系当作已验证运行时语义。详见 [实际项目架构图](v2-native-project-graphs.md)。

| 最终项目 | 构成提交 | 构成树 | 集成受理摘要 |
|---|---|---|---|
| ItsDangerous | c367a6e028c0811f60b50c4abd9e34dc66a17a12 | 666e97d91ed919044a3f00525a619e04ef011d99 | 9382065263e1ea4c978610cb0dfd47764c18d1ec420be11e3764a0aeea74260a |
| TOMLKit | c9b315ac41dbea9054870f52e221bcabaad7e76a | 36db3fb51acfdcc4a0d710a1022268133bd4c0cd | 6eaad325b6b032127e207f77c96739032ddc5f5a1190a73a308e81e502aec132 |

上游基线独立通过 297/297 与 869/869；最终先前冻结的外部验收分别 6/6 和 7/7。独立 native lane examiner 另行执行业务候选测试。测试数量应理解为不同阶段同一套上游测试的实际重跑，不叠加为独立测试总量。

## 真实故障、修复与回执边界

1. 第一公开工程的原 native examiner 上游 297/297，但业务 oracle 错误地要求两把备用钥匙仅回退一次，首次回执被正式封存为 fail。独立原始与候选源码实际复现：四类 serializer 均回退两次，候选 validator 仍恰好调用一次。V4 修复要求冻结所有原通过测试源码与 argv、对原失败测试只修已审 oracle 的差异，独立 reviewer 审核，随后不同 native examiner 重新执行，原 fail 不覆盖。真实新四项检查全通过，297/297；修正字段名后的实际 evidence SHA `61ceadfc3a1ed61a949a16a859f9cf163f1bf10fbae964cbefbed79217fc5c89`。最终 CPC 同树 accepted，再经新独立集成审核。
2. 第二工程首轮 native examiner 业务 18/18；pytest 862 pass + 7 setup error，实际因宿主临时目录不可写。仅在进程内重新指定临时目录后真实重跑 869/869，仍保留旧 fail。旧回执尚未进入可信 outbox，新项目级 pending interrupt 正式退休旧工单并签发 epoch2；原始回执迟到后由真实 CPC 精确拒收一次，旧 result=NULL、候选不变。新独立 examiner 业务8/8、上游869/869；正式 accepted，再经新独立集成审核。
3. 合成工程先遇需求不清的 planner/reviewer 偏差，主管保留原未接收计划，澄清旧 API 兼容性后重建；另一个真实 in-flight worker 被退休，旧回执迟到一次被拒，新的 epoch2 重新交付。最终独立业务24/24、外部隐藏3/3，模块交接和同候选图档案一致。
4. Windows 原 RC65 发现 Git 根路径与 UTF-8 协议问题；另一次 Windows installer 初测 8 failed/1 skip（GBK 解码 Git UTF-8 root），修复显式 UTF-8、准确同根判断及中文/emoji路径。最终同源 Windows installer 10 pass/1 symlink 不可用 skip，Linux 11/11；不改变用户全局 Git/Python 配置。

## 引擎机械回归与证据绑定

- 最终整合 V4 + R2 + installer 源码在本机 WSL 实跑 116 项核心测试：114 pass、2 skip（未取得可选 Rich 控制样本、Windows 专属 path alias）；portable installer 11/11 全过。无失败。全套实际日志 SHA256 `5be993a250c59b5840f065834406971f525f44a253d24332124a33ece9574a9b`；installer 日志 SHA256 `a0b0dd1e6830ccff0c52d3d43f9b103db5efceb171c89df125bece535f6da2fb`。
- Windows 原生 V4 重验 19/19，R2 项目中断 11/11，installer 10/11（一个不支持 symlink 的跳过），另有原生 Unicode 路径、根目录和 UTF-8 机械测试。无声称全部 Windows core 测试已跑；受保护写入仅 Linux。
- 集成验收的原生证据文件精确 SHA256：ItsDangerous `8d6b0dac566a3574859f71c81365f03abddb46bc57eb3da1960191e01ab2e859`、TOMLKit `c36457a2138d05d71c3faa3811bf3e2f81aff4a81890dd1673c10ddb07da6a58`。私有实际原始脚本、日志、任务卡和回执保留；此公开清单只披露统计、公共源码引用、候选树和证据摘要，不披露设备路径/私人会话/受信状态数据库。
- 哈希是绑定而不是身份或真实性证明。CPC 的 `project_release_ready:false` 是刻意说明不会自动发布用户代码；`integration_accepted` 是独立编排和业务验收结果。

## 已知限制

这是宿主可替换的工程工作范式和本地受信总控；不是全自动模型调度器，不证明 Claude Code 真模型、macOS 或 Windows 原生受保护写入，不强制物理终止外部模型进程，不承担账户级敌对代理隔离，不自动执行候选应用或发布。两个公开 Python 项目和合成工程提供实测证据，但并不证明任意规模、语言、长期复杂工程或整个项目所有运行时关系都已正确理解。模型配额/总 token 数未由宿主可靠公开，未伪造统计。
