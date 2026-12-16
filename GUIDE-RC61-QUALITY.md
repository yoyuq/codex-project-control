# RC61 逐用例、逐环境验收

这是 RC61 本地双仓发布适配器的可选增强，不改变 RC54/55 的任务审批、签名、交接或 Git 写入边界。生产尚未发布。

## 验收流程

1. **先冻结清单。** 对每条验收通道写清完整用例 ID、运行环境、套件名及基线完整 Git ID。将清单 SHA-256 存在独立审批记录；不能从候选提交的测试结果反向生成清单。在本示例中，核心通道 2,289 条，Chrome 和 Firefox 各需同一组 42 条；核心只执行一次并为两条浏览器路径共享。浏览器之间禁止用通过结果互相补齐。
2. **录制真实结果。** 可信运行器在干净、完整提交绑定的检查点执行测试，每个通道生成不重复的运行 ID 和逐用例状态。Django 样例从 Python unittest 回调取状态，不解析模型的文字摘要；浏览器名称和版本取自 Selenium 会话。各通道用不同文件，进程退出码、报告数量、实际运行环境、输出流哈希都入账。
3. **核验再切换。** 供应方和消费方的兼容性命令仍须通过。声明了 `test_matrix` 的发布计划还必须逐个核验两份提交每条通道的证据。不接受任何 skip、xfail、测试数量相同但 ID 不同、重复用例或运行、错环境、错提交、进程失败、缺失或哈希漂移。失败发生在写入发布意图之前；旧 active manifest 原样保留。
4. **重跑不抹掉失败。** 如果某通道出现过失败，留存原单据。要使用同提交/同环境的全通道重跑作为接受结果，在操作员审核后把原单据、替换运行 ID 和理由作为 `retry_review` 一起封入计划。核验通过的报告仍显示先前失败。现版只检验已纳入的证据，不是防删日志系统，不能自动发现运行器从未提交的尝试。

## 安装和入口

把本补丁应用于已包含 `roadmap/rc61_multirepo.py` 的 RC61 双仓增量版本。在工作流根目录运行：

```sh
python -m roadmap.test_matrix /path/to/release-plan.json
python -m roadmap.rc61_multirepo --state /isolated/state apply \
  --approve local-example --plan /path/to/release-plan.json
```

第一条只检查，不更新发布状态；第二条使用现有的审批范围和 CAS 切换流程。另可直接运行历史入口 `python roadmap/rc61_multirepo.py ...`。尚未启用的发布范围可以继续使用旧计划。一个范围首次通过矩阵后，后续升级必须继续携带矩阵，显式回滚到旧版本也不会解除这个要求。

准备计划：

```sh
python -m checks.rc61_matrix_plan base-plan.json inventory.json receipts/ \
  --inventory-sha256 APPROVED_HEX_SHA256 > release-plan.json
```

采用已审查的 `--retry-review retry-review.json` 可绑定先前失败记录。收据文件命名为 `baseline-<lane>.json`、`candidate-<lane>.json`。Django 可用对应虚拟环境、浏览器和驱动：

```sh
/path/to/python checks/rc61_django_record.py /path/to/clean-django chrome /evidence/candidate-chrome.json
```

`core` 用 Django 原生 `--exclude-tag=selenium` 明确排除浏览器标签。Chrome 与 Firefox 各跑原生 Selenium 标签集，逐 ID 对齐已冻结清单，不把临时未执行的用例算通过。每份收据路径须在被测仓库之外，禁止覆写。

## 边界

摘要里的哈希用于把计划、收据、提交与发布证明对齐，不等于主机认证或执行隔离。只接受授权操作员和可信采集器，且尽量使用干净 Git checkout/受控测试镜像；没有签名的外部 CI 运行器仍需另做身份认证。Django 浏览器部分为本次固定范围，不代表整个 Django，也不宣称新版浏览器兼容性永久不波动。新门禁默认用于本地受管发布，不等于真实生产发布。
