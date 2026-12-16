# RC41 日常接入

通过 python -B project-control/scripts/flow.py --root 工程目录 light 计划.json 只读分流。跨项目或独立视觉工程、深任务、写入超过两项、最近一次输入超过 24000 或无法读取用量时选择 fresh。阈值是初始策略，含缓存。current 限同项目短窗口小改动。已受控、多任务、破坏性变更、迁移、正式验收、依赖与权限风险进入 managed。禁止把 managed 任务改成普通任务绕过签名。

示例计划如下。confirmed 只能在获得本轮确认后设为 true。

    {"goal":"修正账单合计","risk":"普通","newProject":true,"confirmed":false,"requirements":{"F":"不得改接口"},"hard":["F"],"tasks":{"ui":{"module":"orders","writes":["app.mjs"],"refs":["F"],"tests":["翻页保持匹配总额"]}}}

确认后用 packet 计划.json 生成仅包含目标、模块、读写路径、所选约束和验收的任务卡。缺硬约束或超过 4800 字节时停止，原约束不得截断。不要把整段对话放入任何字段。native-open 计划.json 记入开工指纹。核对卡片摘要和路由一致后执行。fresh 调用宿主原生独立会话，fork_turns="none"，只给 body。不要跨项目续接。一次改向重新分流，先核对上个版本，传递必要增量即可。工具选择和设计留给执行者，尽量合并相关读取，避免重复输出。环境继承宿主权限，目录边界靠审计，不提供系统级隔离。不得传递密钥。

独立检查写入范围、运行测试，按 [轻量记录](light40.md) 使用 native-close 和 native-recent。receipt 核对父会话和任务卡，累计计数按会话去重，续接只加差额。分开列出总控、执行和缓存。未知不能记零。普通路径记录不替代签名或人工体验。受控工程仅使用宿主原生通道与本地测试，旧版 CLI 执行及咨询入口已关闭，旧文档中的 CLI 步骤不适用于此版。

