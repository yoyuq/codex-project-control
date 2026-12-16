# 智能项目总控 RC26 基础操作指南

本版优先遵循 [外部验收补充](external.md)。

仅在受信任的独立本地副本运行。Python 3.12、cryptography、Node，真实调用另需 Codex 订阅登录。脚本兼容旧测试入口 init，实际工程用 launch。旧版库不可直接打开。仓库中的测试、原生编译和浏览器测试需要单独核验可信性。试点项目与总控自身代码应分开。不要把所有者私钥和控制凭据交给执行者。

## 离线体验（完整包）

在发行目录运行以下操作。演示使用临时项目、程序化样本和临时签名，运行真实 Node 单测，不启动模型或接触业务项目。仅为演练。

~~~powershell
$py="$env:USERPROFILE/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe"
& $py -B -X utf8 rehearse.py
& $py -B -X utf8 -m unittest discover
~~~

打开 demo/index.html 查看演练。示例文件 example-mission.json、example-plan.json、example-exam-key.json、example-answers.json 仅示范格式。真实题库由独立验收者事先确定，答案不得交给被测总控。假设测试机和签署者可信，单用户本地程序不能保证题库保密。题库使用规范化 JSON 的 SHA-256，键排序、UTF-8、无空格，不转义中文字。

## 初次启动

可信所有者在独立终端使用 python -I owner.py create 项目外私钥路径 创建密钥，保管口令，向总控提供公钥。控制器使用单独随机凭据，脱离本进程需同一凭据或签署接管。以发行目录为工作目录，以下只展示命令顺序，示例答卷不得用于正式验收。

~~~powershell
$py=(Get-Command python -CommandType Application).Source # 或指定带 cryptography 的 Python 3.12 路径
$env:FLOW_TOKEN = & $py -c "import secrets;print(secrets.token_hex(32))"
$root=(Resolve-Path ./试点项目).Path
$sid=Read-Host '新总控的真实会话 UUID'
$model=Read-Host '实际模型'
$pub=Read-Host '所有者公钥'
./control.ps1 --root $root launch 订单 $sid $model $pub ./example-mission.json
./control.ps1 --root $root meter-full 1
./control.ps1 --root $root objective
./control.ps1 --root $root next
~~~

总纲由需求负责人先固定目标、不可违反的规则、最终验收和独立题库指纹。专用新会话用 meter-full 计入从首条项目请求开始的全部用量，连同打开窗口前的首次需求处理。meter-open 只用于日常增量观察，正式验证不接受非零起点。无法核对则不做成本结论。计量窗口仅支持同一总控会话一个连续区间。独立验收者执行 exam 题库文件 答卷文件，重复在任期变动、版本更替后执行。关键、普通、未知、失效均须有题。题库要与项目版本相符，需更新长期目标或题库时先暂停，执行 redirect-request 新总纲，再持独立签名执行 redirect 新总纲 签名。旧审批不会扩权。

## 规划与交付

执行命令均带 ./control.ps1 --root $root 前缀。

- 用 brief 和 delta 游标查询增量，next 只建议下一步。impact 相对路径列表 查登记和推断的下游，inspect 列出跳过与未登记项。静态导入分析不能覆盖动态绑定、运行时调用与外部服务。
- critique 计划文件 先审任务，再用 check 计划文件，plan 计划文件。保留 missionId、direction、rules 中每个硬约束、targets 目标到需求的映射及 decision。任务写 role，生产者先于消费者。impactReview 按路径说明遗漏的下游为何安全，manualScope 补充静态扫描盲点。新需求先比较原目标，不以“完成过”证明当前仍然通过。
- 界面工程须 human 为真。design 要含 reference、hierarchy、details、states。视觉任务 role 为 visual，separate 为真。纯逻辑改动注明 unchangedUI。禁止视觉与逻辑合批。保留独立验收责任。实际审阅原图，设计描述不能代替参考图。
- 普通局部改动可设 outputMode 为 patch，excerpts 键为文件路径，值包含完整文件 sha256 和 lines 数组，例如 [[5,11],[17,21]]。按 1 起算、含两端，禁止重叠，原文须唯一，只允许编辑所示部分。需完整上下文时禁用。改动的整个文件仍参加测试。
- request approve 生成待签内容。所有者独立执行 python -I owner.py sign 私钥路径 请求文件。核对计划后，approve 计划摘要 签名，再 wave 计划摘要 任期，查看结果后 gate 计划摘要 任期。检查签名域为 project-control/2.0-rc26。只按获批范围执行。临时凭据不是用户批准。
- 界面集成后将 390.png、1440.png 和复核 JSON 放同一独立目录。candidate 是 request experience 中 candidate 对象的规范摘要。复核记录格式如下。

~~~json
{"candidate":"候选指纹","visual":"pending","controls":"pending","ref":"原始反馈引用","notes":"参考版本与本次差异"}
~~~

使用 review 复核文件。两项分别可为 pending、accepted、rejected。否决立即暂停。两项通过后重新生成 request experience，所有者对照原图、反馈及候选签署，experience 摘要 签名 任期。脚本核对文件头、宽度和哈希，无法自动评价审美或确认截图来自实际运行，签署者需人工核实。按授权使用 integrate 摘要 任期 签名。批准已明确包含工作区合入时末参数用 plan。合入前再次核对目标、证据和下游。
- 失败时记录反例和新 approach。连续两次同方案失败后拦截复用。缺陷修复以 repairOf 指向旧轮和任务，如 1/T1，并附 defectEvidence。新需求不能混入。cost-links 查看归属，合并、未知、模拟或不完整成本不参与单任务学习。
- observe 键 模块 短文本 来源，两个独立来源支持后用 learn 查看，useSignals 随计划送审。pref 键 空 revoke 撤销。跨项目仅使用明确批准的 profile，不读取其他项目聊天。
- 交接、复验、回退详见 operations.md 的通用说明。总控先 meter-close 任期，再切换身份，重新 meter-full 和 exam。结算后 receipts 逐笔比对原生记录。末次回答未结束时无法获得其最终用量，必须由独立终端操作。未完成的区间不得估计为零。
- snapshot 源项目 读取已静止的 RC2 或 RC3 版本。新建独立工程副本，核对源文件后 launch，再 inherit 源项目 指纹。继承当前文件版本、事件摘要与轮次索引。原库、授权、活跃代理、凭据和撤回操作不导入。原始证据留在旧项目。历史契约和模块边界需复核再建。
- incident 文件 只接受 version、module、code、trace、source 五个短标识。运行日志保留原环境，索引按版本、模块查变更，不推断根因。view 生成本地视图。结束时以 release-check 矩阵文件 预检，退出码 3 表示阻塞，2 表示输入或执行异常。检查不会执行发布。

