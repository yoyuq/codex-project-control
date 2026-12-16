# Codex Project Control

**2.0.0-rc.54 · 候选版**

为 Codex 原生工程会话提供本地项目管理。总控对齐目标和范围，执行者按通道领取任务。本地 Python 协调器管理回执、依赖、验收、换任和工程历史。

## 快速检查

需要 Python 3.12、Git 和支持硬链接的本地文件系统。在仓库根目录运行以下命令。

~~~sh
python -B project-control/scripts/flow.py doctor
python -B checks54.py
~~~

## 开始使用

1. 阅读 [RC54 使用指南](RC54使用指南.md)，查看 [Skill 入口](project-control/SKILL.md)。
2. 为独立的 Git 工程副本准备仓库以外的状态目录。根据 [示例](plan54.example.json) 设置工程根目录、版本与任务，并提供已审阅的 accept.py。
3. 审核本轮计划后运行 start、route 和 drive。由宿主创建执行会话。协调器不会自行启动模型。

本地验收以当前用户权限运行。仅在可信工程上执行。可选的本地模型及机器专属配置不随代码分发。项目日志、会话正文和 Django 试验工程不纳入版本库。

## 验证范围

在一组 Django 六轮维护对照中，项目总控与执行会话合计用量比原生多代理组低 56.19%。总控占比 23.84%，未达到 20% 目标。这是一次固定任务试验，不能代表通用节省率或订阅额度变化。

[项目维护机制](RC48使用指南.md) · [协调器说明](project-control/references/flow54.md) · [原有 dev-workflow 参考资料的许可](project-control/references/dev-workflow-2.17.3/LICENSE)

历史组合回归需要原开发环境的夹具，当前仓库可独立运行 checks54.py。
