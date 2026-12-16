# RC3.1 独立集成验收

RC3 的真实演练暴露了四个问题。只读执行者把测试通过理解成自己必须运行测试。服务端任务把跨前后端的浏览器依赖当成单元测试。全部实际调用落在 Astra。游戏实际视口 390 时整页宽度达到 395，首次帧间隔超标，后来复测通过。保留所有结果。

## 启动前

preflight 接受 JSON 文件，字段 rows 为原生对账的调用数组，controllers、workers 为预计请求数，limit 为发布目标。按历史管理和执行中位数估算，未估计新增复核、异常和返工。高风险预警不改用户预算、授权、质量门槛或模型。全任务 deep 时 critique 提示二次核查。候选任务说明已区分创作与外部复验的职责。

## 将服务和界面放在一起验证

各执行任务保留能在隔离环境运行的独立测试。涉及监听、请求、页面文件和服务端组合的测试放入计划 integrationTests，保留全部原测试内容。测试脚本及配置放在项目内只读目录，不允许覆盖写入和单元测试。浏览器由独立可信环境在候选副本上运行，仅打开本机服务。程序不会自动放开执行者的网络权限。

示例网站计划设 human 为 true，并加入以下字段。

~~~json
{"integrationTests":{"browser":{"files":["qa/browser.cjs","qa/accept.test.mjs"],"needs":["server.mjs","index.html","app.mjs","styles.css"],"criterion":"隔离、金额、重试、双屏无溢出，任一失败即退回"}}}
~~~

游戏必须有 frames 和 viewport 两项。needs 应来自本轮写入或已合入文件。计划保留 suiteBaseline 文件摘要。修改测试需要重新审批。

先 gate 形成候选，再执行外部验收。以 request experience 中的 candidate 规范摘要为候选标识，plan 为轮次计划哈希。执行 suite index.json 绑定结果。

~~~json
{"candidate":"候选指纹","plan":"计划指纹","results":{"browser":{"file":"browser.json"}}}
~~~

独立验收者将测试结论、原始记录索引和候选标识一并保留。示例 browser.json 如下。

~~~json
{"name":"browser","plan":"计划指纹","candidate":"候选指纹","suite":{"qa/browser.cjs":"对应摘要","qa/accept.test.mjs":"对应摘要"},"passed":true,"samples":[{"width":390,"scrollWidth":390,"errors":[]},{"width":1440,"scrollWidth":1440,"errors":[]}]}
~~~

viewport 使用同一尺寸字段。frames 的 samples 逐项写入 p95Frame 和 p95Input，单位毫秒，至少三项。不得只保留通过样本。任一超过 50 或 150 即失败。脚本检查文件完整性和已提交样本，无法判断有人隐去记录或伪造来源。验收者需核对原始记录与截图。体验批准同时绑定证据，合入时再验原始测试和已归档的报告哈希。拒绝或发生变化后必须重新核查。

该修订尚未通过新一轮真实验收。旧版的授权、项目库、测试成绩均不转用。脚本能力限本地环境，未实现自动部署或复杂引擎适配。

