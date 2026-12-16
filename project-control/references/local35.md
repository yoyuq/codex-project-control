# RC35 本机推理与精简只读执行

当前工作区已在发行目录旁放置 RC35-local。Qwen2.5 0.5B Instruct Q4_K_M 使用 llama.cpp b13358 的 CPU 版本。直接调用本地进程，未安装系统服务，无需 Ollama，无常驻端口。官方文件来源为 [Qwen 权重](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/main) 与 [llama.cpp Windows CPU 包](https://github.com/ggml-org/llama.cpp/releases/tag/b13358)。权重和运行库的固定 SHA-256 见 scripts/local35.json，载入前检查。文件不可用时回退到关键词检索。

## 使用

按[当前项目协议](current.md)在独立工程建档，保留既有每轮确认。RC34 旧项目要在独立目录执行 snapshot 与 inherit 的核对流程。禁止覆盖旧库、复用旧签名。以下在 RC35 目录运行，工程路径替换为已建档的新试点。用户平时只需要对总控提出查询。

```powershell
.\control.ps1 --root D:\demo digest "*" --query "翻页金额"
.\control.ps1 --root D:\demo digest orders --query "翻页金额" --model gguf
.\control.ps1 --root D:\demo digest "*" --query "翻页金额" --model off
```

默认先筛选当前项目、模块和已合入的工作简记。无查询、无相关项、候选只有一条、最高匹配度唯一或相同游标未变化时，不启动模型。并列时只给本地进程发送查询与至多八条脱敏简记，通过语法限制只生成一个选项字母。显式 gguf 用来诊断至少两条候选的情况。文件标识、精确文本和词项覆盖优先，模型不生成事实，不裁定风险、验收或偏好。off 禁用本机推理。输出中 engine 为 gguf 代表本机执行，tf-idf 为脚本，tf-idf-fallback 表示推理失败后已回退。localUsage 中 protected 为真表示精确匹配纠正了模型建议。模型在 CPU 上冷启动需要数秒，不适合轮询。

## 独立只读派单

对要求纯文本候选的计划可选 transport 为 readonly，compactWorker 为 true。prepare 后审查该字段，整轮签署后才使用。此选项缩短新 CLI 子会话的任务说明，禁用不需要的工具并保留只读沙箱、核账和外部验收。RC37 只在此路径临时收窄本机 CLI 自带的模型工具列表，禁用不需要的执行和搜索工具。宿主配置不被写入，仍需核实沙箱与实际回执。普通主会话与原生代理不变。只对隔离、无工具、短任务使用。写入任务卡含“仅规划”等明确冲突时先修订再签署。已授权单次实验不会转为生产自动批准。

两个 ZIP 都不带二进制模型。迁移时将 RC35-local 与解压的发行目录并排保留。另一种方式是从上述官方来源取得 qwen2.5-0.5b-instruct-q4_k_m.gguf 放入 RC35-local 并命名为 qwen.gguf，将 llama-b13358-bin-win-cpu-x64.zip 解压至 RC35-local/bin。压缩包 SHA-256 为 ac4bc027dd63c53e43baf0f9eedaeeedafc0e4abe71e482c0443bbc22fc500c6。无需更改个人 Codex 配置。

