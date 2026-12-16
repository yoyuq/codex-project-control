# 智能项目总控 RC26

## 安装与边界

将项目级 project-control 放入独立试点的 .agents/skills 下，完整包内试点已同步。按 [运行指南](rc3.md) 用 here 初始化新库，使用本版 owner.py 独立签署。签名域为 project-control/2.0-rc26，旧签名不能直接使用。原系统不自动升级。用 snapshot 和 inherit 在副本中核对稳定版本。保留原始项目作回退。

## 新增操作

- scope 相对路径1,相对路径2 返回相关事实编号、直接上下游与最近五条合入。结果有边界，不能以静态扫描证明没有隐性调用。
- check 计划文件 在批准前展示分工、角色、会话策略及预计源码字符量。模块身份按项目和模块派生。已合入、未回退、版本匹配且不超过四轮的重叠工作使用摘要交接，实际处理仍启动受隔离的新执行会话。宿主原生续接没有只读隔离和增量双重证明，未启用。
- 补丁任务可声明 anchors，键为授权文件，值为唯一原文短语数组。自动选择上下各三行，合并相邻范围，签署文件指纹。视觉、关键和依赖任务禁用。修改仍按完整文件复验。
- 确定性的单文件变更可填 model 为 local，outputMode 为 patch，localEdits 形如 {"app.mjs":[{"old":"需要替换的唯一原文","new":"替换值"}]}。仅限已审批、非视觉、普通、无依赖任务。走原 wave、gate、integrate；不外发补丁、不创建模型会话。没有合适的确定性动作时保留正常模型派单。
- calibrate 设为 true，普通独立、有测试、非视觉且修改片段不超过 14 行的逻辑补丁可纠正过度标高的难度。游戏、算法、关键任务、返工、冲突等保留保护。estimate 输入包含 plan、rows、controllers、limit 的 JSON。历史样本缺失时返回未知；不在批准后换模型。
- 高风险总纲工程必须有不同于所有者的 peerKey。普通计划也可指定。peer-request 文件 生成复核请求。文件含 verdict（accept 或 reject）、reason、coverage（每个需求编号对应布尔值）。独立复核者使用自己的密钥核对原始要求和计划后签署，peer 文件 签名 登记。拒绝暂停，接受仍需所有者按原流程另行批准。公钥独立性由所有者核实。
- rate 文件 接收 version、key、outcome（positive、negative 或 neutral）、source。只能评价真实使用过该偏好的有效合入版本。learn 查看回访，suggest-profile 生成脱敏建议。负反馈立即冻结，撤销后不再使用。跨项目需明确导入 profile 并审批，不能凭建议自动授权。
- 体验、跨模块测试及帧时间按 [外部验证协议](external.md) 和 suite 执行。系统不核实评价者的真实身份，截图与测试归属需签署人核对。

## 复现（完整包）

在发行目录使用带 cryptography 的 Python 3.12 与 Node。运行 python -B -m unittest discover、python -B rehearse.py、python -B offline.py。演练不调用模型，模拟签名不作正式证据。历史计量副本已替换实际会话编号。示例看板位于 demo/index.html。

在完整发行包根目录查阅 建设总纲.md、专项验收原表.md 和 RC26验证.md。

