# RC55–RC61 验证版

基于公开 RC54 提交 `90444158f44d7564d7170161f18263f9527deb7f` 的只增量原型。原协调器、签名／审批路径、任务票、验收脚本绑定与交接日志保持不变。本包未发布，不是 RC55–RC61 的生产发行版。

| 版本 | 可运行内容 | 验证和边界 |
|:--|:--|:--|
| RC55 | 给已批准执行段提供单命令启动、显式交接与恢复入口 | 两段真实 Git、模拟执行者测试中总控命令 6→2；可直接得到路由，不改变 worker exchange 或验收等待机制；未测 token 或生产耗时 |
| RC56 | 以 Git 索引限定 Python 文件，对工作区内容做 AST 分析；按内容 SHA 复用旧结果，报告新增、删除、变化与未知项 | 真实 Django 2,821 个文件，4 改、1 增、2,816 复用；仅静态 Python，动态导入、运行配置、其他语言和未入索引的新文件不等于已发现 |
| RC57 | 检查公开函数／类方法形状、分开报告直接与传递依赖、核对声明覆盖 | Django 同一增量有 21 个直接模块、2,012 个仅间接模块；后者应作为排查队列，不是逐个有缺陷，也不应作为强制全跑清单。报告不能代替回归或发现所有属性／语义变更 |
| RC58 | 独立 SQLite 项目账本：需求、偏好、决策；按项目／模块精确范围、显式版本及撤销、审批来源 | 非私人长期记忆。调用者负责认证审批身份；没有后台自动记入 |
| RC59 | 可审查的任务分片、DAG、文件范围冲突分批、档位与预算匹配、失败时升档建议 | 使用声明的档位、成本和测试能力数据；不是自主模型选择执行，未对真实异构模型做 A/B |
| RC60 | 在专用 Linux Git 仓库集成同基线的 1–2 个独立改动；隔离验收，持久记录意图，再以 CAS 更新受管 ref | 测试了越权、重叠、验收失败、ref 漂移及 CAS 两侧注入中断；不自动猜解冲突、不动主分支、不推送、真实进程强杀未测；仅 Linux |
| RC61 | 将六个版本的核心路径连成三模块、六轮的加速综合验证 | 真 Git、真 CLI、模拟执行者；中途换主控，首阶段后新增需求，未批准拒绝，新批准创建独立封存计划；原证据不变；安全集成后再注入越权写入并在验收前阻断。未做数周真实运行 |

RC56–59 的 `roadmap.control` 是只出建议的入口。它把架构、影响、项目规则、调度放到同一份审查包，不自动批准、不发派模型，也不把影响清单当作代码质量证明。执行仍走 RC55/RC54，合并是独立显式步骤。RC60 仅用于隔离、可信、明确指定的本地测试仓库，验收 argv 必须是操作者审查过的可信命令。

## 本地复验

环境：Python 3.12，Git，Linux。继承 RC54 的 `cryptography` 依赖。

```sh
git checkout --detach 90444158f44d7564d7170161f18263f9527deb7f
git apply /path/to/rc55-rc61.patch
python -B checks54.py
python -B -m unittest discover -s tests_roadmap -v
```

启动与操作命令示例（均在项目根目录执行）：

```sh
python -m roadmap.rc55 /path/to/state start
python -m roadmap.rc55 /path/to/state handoff 1 newlead
python -m roadmap.rc56 /path/to/tracked-checkout > before.json
python -m roadmap.rc56 /path/to/tracked-checkout --previous before.json > after.json
python -m roadmap.rc57 before.json after.json --covered package.module
python -m roadmap.control /path/to/tracked-checkout request.json --previous before.json
python -m roadmap.rc58 --help
python -m roadmap.rc59 --help
python -m roadmap.rc60 --help
```

测试夹具 `test_control.py` 有审查请求结构，`test_rc61.py` 有跨版本链路示例。首次采用建议先在独立测试仓库接入 RC55，再对已有项目启用 RC56–57 的只读报告；不要一次开启所有可选层。
