---
name: project-control
description: 启用总控后按项目隔离上下文，管理计划、进度与验收。
---

本地协调用 [RC54](references/flow54.md)。多轮用 [RC48](references/long48.md)。单轮按[引擎](references/engine42.md)接入。其余先用 [分流](references/hybrid41.md) light。确认目标、禁令、测试和预算，整轮同意后再执行。current 由当前会话做小改动。fresh 用 packet 生成卡片，fork_turns="none" 原样交给独立原生会话。两者用 native-open、native-close 存证。自主实现、自测，外部独立复验。不得启动沙盒或嵌套 Codex CLI。

managed 按[接入](references/current.md)走签名审批，resume 后按需 focus。禁止接触私钥。只用原生 issue、receive 或本地脚本，不可降级到普通路径。高风险先复核。权限、计量、版本异常停派，真人体验不可代签。
