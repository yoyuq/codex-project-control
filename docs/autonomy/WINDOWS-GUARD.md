# Windows 隔离验证器故障复盘

基线为 `9ba58af`。原始故障发生在 `Managed.test_delivery` 将 A 修订为第二代 gamma 之后。任务运行约 20 秒，在复现原缺陷的基线检查中返回 `blocked_capability`。当时未启动本轮实施，也没有放行交付。

**已复现并消除高并发下的探针超时路径。** 原始日志只有 “Protected Python execution unavailable.”。系统事件能确认这个时间段有 AppContainer 创建和删除记录，无法把当时某一条 Windows 错误唯一关联到该次验证。下列定位依据来自旧版实测和受控对照，不能追溯证明历史那一次的具体系统错误。

## 证据链

1. 旧版每次验证建立独立配置、复制 Python 运行时、启动受限探针，再启动业务验证。项目内的任务并发上限无法约束其他 CLI 进程。多路运行时复制和冷启动会重叠。复制本身在探针计时前完成，计时从恢复子进程执行开始。
2. 旧版将解释器启动、模块导入、文件访问和网络隔离检查、禁止派生子进程检查放在同一个 10 秒期限内。两个各有四个工作线程的进程交叠执行 52 次原始验证，28 次成功，24 次失败。24 次均录得探针超时、Job 终止码 125，业务验证未启动。此样本刻意制造资源竞争，不能作为线上故障率。
3. 另跑 8 次带阶段标记的旧探针，5 次超时。2 次未收到首个标记，2 次已启动但未完成导入，1 次已进入禁止子进程检查。没有标记仅说明监督方未收到输出。不同阶段先后耗尽同一时限，不能仅靠延长某个网络调用解决。
4. 旧代码在检查返回值时丢弃了超时类别，随后基线检查将所有 guard_unavailable 归并成相同文案。候选复验也丢失具体阶段，独立考试会把验证器故障归入业务失败。新代码将操作、阶段、原因和可用数值传到调用方，探针输出只识别固定标记，不把任意 stderr 或源码拼进诊断。

## 整改

- [windows_guard.py](../../roadmap/windows_guard.py) 用 Windows 会话内的两个具名互斥量限制同时运行的原生验证。获取名额后才建配置和复制解释器，完成清理后释放。排队上限 240 秒，超时阻断。持有者异常退出后可重新获得名额，每次仍建立独立配置和目录。该机制不负责清理被强杀进程遗留的系统配置。
- 只有固定探针可以发送就绪标记。解释器与导入最多 25 秒，随后安全检查最多 10 秒，总计不超过 35 秒的运行预算。监督方核对完整有序标记、退出码、正向对照、访问限制和文件实物。业务验证保持原来的 35 秒上限，业务输出不能重置时限。排队、准备和清理时间另计。
- [task_capabilities.py](../../roadmap/task_capabilities.py) 保留结构化失败证据。[single.py](../../roadmap/single.py) 和 [project_flow.py](../../roadmap/project_flow.py) 区分验证器不可用与业务断言失败。无自动重试放行、无降级执行、无复用已通过的探针。

## 同输入对照

用 gamma(4) 应为 True、旧实现返回 False 的基线，调用实际 single.run_check。下表中的延迟和损坏证据仅由外部实验或测试注入。

| 条件 | 实际观察 |
|---|---|
| 旧版，导入前延迟 11 秒 | 10.234 秒后探针被终止，退出码 125，复现相同上层错误 |
| 新版，同样延迟 11 秒 | 探针耗时 15.468 秒后通过，随后业务检查正确报告 case_1 失败，证明原缺陷存在 |
| 新版，文件检查前卡住 14 秒 | 在 probe.filesystem 阶段超时，退出码 125，未启动业务验证 |
| 新版，篡改最终成功标记 | 即使退出码为 0 也以 invalid_evidence 阻断，未启动业务验证 |

## 多轮压力验证

每个请求使用同名不同内容的 gamma.py 和不同预期值。脚本逐次检查真实 Windows 守卫类型、退出码、唯一检查编号、业务结果和临时目录清理。另按工作进程核对 Windows AppModel-Runtime 事件 39 和 41 的配置标识。

| 进程 × 每进程线程 | 通过 / 请求 | 整轮耗时（秒） | 最慢单次含排队（秒） | 配置创建 / 删除 | 同时存在峰值 |
|---|---:|---:|---:|---:|---:|
| 2 × 4 | 24 / 24 | 198.156 | 77.578 | 24 / 24 | 2 |
| 3 × 4 | 24 / 24 | 240.516 | 135.063 | 24 / 24 | 2 |
| 4 × 2 | 32 / 32 | 282.188 | 88.859 | 32 / 32 | 2 |

本轮 80 次全部通过。限制并发会增加等待时间，外部调用方的总超时应考虑排队与准备开销。若看到 admission/queue_timeout，应先排查并发积压。probe.launch 和 probe.imports 指向启动或导入，probe.filesystem、probe.network、probe.child 指向相应探针进度。不得据此自动批准候选。

## 回归与复现

Windows 冻结回归覆盖 38 个模块、236 项测试，223 项通过、13 项平台跳过、0 项失败。Linux 在同一源码快照上运行这 13 项和 4 项跨平台回归，17 项全部通过。按模块和测试方法去重，共 236 项有通过记录。原故障用例 Managed.test_delivery 在独立复测和全仓回归中各通过一次。

[机器可读验收数据](windows-guard-results.json) 记录源文件清单、对照实验、每次压力请求时长、模块日志哈希和 Linux 用例。额外的压力请求和独立对照实验不重复计入用例总数。上一次交付的 [验证记录](VALIDATION.md) 保留为历史基线。

在 Windows 仓库根目录使用 Python 3.12、Git 和具备 AppContainer 支持的本地环境。每次使用新的外部输出目录。完整回归的 Rich 控制仓库配置见 [复验说明](REVALIDATION.md)。

```powershell
python -B -m unittest discover -s tests -p test_windows_guard_lifecycle.py -v
python -B tests/stress_windows_guard.py ../guard-1 --processes 2 --threads 4 --count 12
python -B tests/stress_windows_guard.py ../guard-2 --processes 3 --threads 4 --count 8
python -B tests/stress_windows_guard.py ../guard-3 --processes 4 --threads 2 --count 8
python -B tests/run_checkpoint.py ../guard-full --jobs 2
```

Linux 复验沿用 [Linux 清单](VALIDATION.md)，并额外执行 test_windows_guard_lifecycle.Lifecycle。
