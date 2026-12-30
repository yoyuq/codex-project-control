# 推送前验收记录

基于 `48cecf1` 的本轮实现，在同一源码快照上完成 Windows 全仓回归、Linux 补测和三轮本地业务演练。按测试模块和方法名核对，**229 个不同用例均有通过记录**。

| 环境 | 执行范围 | 通过 | 跳过 | 失败 |
|---|---|---:|---:|---:|
| Windows，Python 3.12.10，AppContainer | 37 个模块，全仓 229 项 | 216 | 13 | 0 |
| Alpine Linux，Python 3.12.16，Bubblewrap 0.12.0 | 上一行跳过的全部用例 | 13 | 0 | 0 |

[验收数据](release-verification.json) 包含源码清单、逐模块日志摘要、Linux 用例全名、三轮交付树和检查编号。[Linux 控制台记录](linux-validation.txt) 保留环境、探针和结果。该覆盖范围不代表所有用例在两个平台分别全量通过。

## 验证过程

- Windows 首轮在项目修订后的 test_delivery 报告受保护 Python 验证器不可用。该任务阻断交付，首轮停止。上层日志未保留系统错误细节，具体原因未确定。同盘同源码单项复测通过，耗时 312.232 秒。随后从空目录以两个并发进程重跑全仓，项目模块 6 项全部通过，冻结清单在整轮前后一致。未放宽隔离、移除断言或调整超时。仍需留意高负载时验证器的可用性。
- Linux 使用无外部网络的 QEMU 虚拟机，普通用户 UID 1000。初次探针在 initramfs 上无法切换根目录，改用独立 tmpfs 根后原始 Bubblewrap 探针成功。9 项隔离交付、1 项真实 POSIX 中断恢复和 3 项符号链接测试通过。Git 提示缺少默认模板目录，未导致测试失败。符号链接测试是在 Linux 完成的，Windows 本机权限保持不变。
- 冻结范围与 [run_checkpoint.py](../../tests/run_checkpoint.py) 一致，包含 cpc.py、pyproject.toml 及 roadmap、tests、integrations 内的 Python 源码。文件哈希计算将 CRLF 归一化为 LF。Windows 原始测试记录与 Linux 运行输入均已核对。文档和运行输出不参与源码哈希计算。

## 分箱业务演练

本次 Codex 会话通过文件交换接口回答拆解、规划和实施请求，独立脚本分别执行审查、任务验收和集成验收。需求包含修复分箱不足、示例 cartons(5, 4) == 2、补回归测试及替换文档指定行。输入域为非负整数数量和正整数容量。

| 轮次 | 变化 | 调度结果 | 集成检查 | HTTP 用例修复前 → 修复后 |
|---|---|---|---:|---|
| 1 | 初始订单 | 提交整数向上取整实现 | 12 通过 | 4 失败 → 8 全过 |
| 2 | 新增无关笔记并刷新基线 | 重审计划，复用实现并重新验证 | 12 通过 | 4 失败 → 8 全过 |
| 3 | 源码新增整除示例并刷新基线 | 原实现复用失效，重新派单 | 14 通过 | 4 失败 → 8 全过 |

共 10 次项目运行调用，产生 2 次实施与 3 次集成调用。最后重复运行保持交付树不变。三次补丁均在独立仓库重放，用 git write-tree 比对集成树。原目标仓库保持干净。

额外的 pytest 8.4.2 夹具通过本地回环地址访问 Flask 3.1.3 服务。分箱接口查询另一个进程提供的 SQLite 箱容量服务。参数覆盖空订单、不满箱、整箱、余量、不同箱型、超过浮点精确整数范围的数量，以及上游不可用时的 HTTP 503。HTTP 验证在合成补丁交付后独立运行，未向受保护的代码验证器授予网络权限。这些演练独立于 229 项回归计数。

## 边界与复测

本次验收覆盖会话内多轮操作和本地服务。线上长期模型可用性、真实供应商服务、连续运行成本和人工介入率需要另行观察。演练没有验证任意框架自动发现或无人值守的长期生产部署。项目模式交付补丁，实际推送仅涉及工作流仓库。

Windows 全仓复测需要 [Rich 固定提交和环境准备](REVALIDATION.md)。在仓库根目录运行以下命令。

```sh
python -B tests/run_checkpoint.py ../new-checkpoint --jobs 2
```

Linux 补测使用同一源码。在具备 Git、Python 3.12、Bubblewrap 和可用非特权用户命名空间的 Linux 中，从仓库根目录执行以下命令。应检查结果为 13 项通过且无跳过。

```sh
PYTHONPATH=.:tests:integrations/portable/tests python3 -B - <<'PY'
import json, unittest
from pathlib import Path
ids = json.loads(Path('docs/autonomy/release-verification.json').read_bytes())['linux']['passed']
result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromNames(ids))
raise SystemExit(0 if result.wasSuccessful() and result.testsRun == len(ids) == 13 and not result.skipped else 1)
PY
```
