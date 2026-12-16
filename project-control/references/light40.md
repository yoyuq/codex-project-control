# 当前会话优先

用 flow.py light plan.json 做本地分流，零模型调用。只传用户目标、边界和最小验收，不写聊天原文、令牌或密钥。当前会话自主查看相关代码、选择方案、执行工具、核验和修复。不得以节省用量为由跳过测试。自主性受宿主权限、用户范围和工程规则约束。

示例输入

    {"goal":"修复价格格式","risk":"普通","tasks":{"price":{"module":"orders","writes":["amount.mjs"],"tests":["node --test amount.test.mjs"]}}}

- current 只用于未纳入受控工程的单模块、无迁移、无破坏性变更、无派单需求的普通任务。先展示计划，确认后增加 confirmed=true，调用 native-open plan.json。独立模块不重复开总控。工作完成后调用 native-close end.json，例如 {"id":"开工回执中的编号","result":"tested","evidence":["checks/test.log"],"note":"金额与边界通过"}。若遇边界变化，先以 blocked 或 cancelled 收口再调整计划。native-recent 按需返回最近五条事件。记录存入 .workflow/native40.sqlite，勿提交。仅保留声明文件指纹，工具结果和确认由当前会话声明，不能充当签名、完整差异审计、正式用量或发布证据。
- managed 沿用 current.md 的签名、审批、角色隔离和验收。受控工程采用 resume 后按需 focus，低风险单卡只派必要执行者，不重建规划会话。明确用户目的、不可改动项、接口、验收，不替模型规定实现步骤。视觉任务用 role=visual，模型使用 auto 时按现有调度选择。检查桌面和移动截图、首要信息层级及关键交互。遇到用户未提出的业务变化回到计划审阅。
- 不确定风险或缺少边界时先澄清。light 不会启用管理、改变签名状态或自动授权。正式对照使用原只读通道，另行统计，不把当前会话成本记零。
