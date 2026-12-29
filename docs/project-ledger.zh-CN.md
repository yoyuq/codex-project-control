# 用一个账本推进多条需求

在 Linux 实验验证环境里，用干净、可丢弃的 Git 副本，项目状态放在仓库外。命令可用源码包的 `python cpc.py`，也可用安装后的 `cpc`；不需要 Dot 账号或启动任何商业模型。其它系统以实际能力检查和验证结果为准。

```text
python cpc.py autonomy-project init --repo <Git副本> --state <项目状态目录>
python cpc.py autonomy-project add --state <项目状态目录> --id request-a --brief "<需求一>"
python cpc.py autonomy-project add --state <项目状态目录> --id request-b --brief "<需求二>"
python cpc.py autonomy-project run --state <项目状态目录> --once
python cpc.py autonomy-project status --state <项目状态目录>
```

不加 `--once` 会持续推进，重启时继续使用同一个状态目录。同一个 ID 和相同原文重复登记只返回原单，换文案会拒绝。预先启动角色工作池后，工具负责生成和推进任务卡。工作者从 `<状态>/lanes/` 下对应需求和代次的 `exchange/<角色>/{in,out}/` 拉取和提交；以状态中的 `exchange` 为准。只读宿主可用原样回执搬运，但不等于验证该宿主能自动启动模型或原生投递。规划者无法继续时，可按卡片的 `planner_outcomes` 交结构化阻塞，不授权写入、不阻塞别的需求。

项目子目录有 `project-owner.json`，只由 `autonomy-project` 推进；对子目录直接调用 `autonomy-tick` 或 `autonomy-run` 会拒绝，避免旧卡被另一个控制器误推进。角色、工作槽和 `--accept-local-supervisor` 都基于可信本地操作者，不是账户或平台原生身份认证，也不隔离同一操作系统账户中的敌对程序。没有真实工作池时，工具会等回执，不会假装已有实现者或独立验收员。

## 宿主会话恢复

如果不是预启动、自动拉取的工作池，而是总控转交给多条已有宿主会话，可以使用 `autonomy-host status`、`bind`、`observe` 保存关联和真实观察状态。详见[宿主交接账本](host-coordination.zh-CN.md)。它不自动发送任务，不代表审批或验收；旧回执门控不变。

## 接口变更、保留和暂停

```text
python cpc.py autonomy-project change --state <项目状态目录> --evidence <独立审查的变更.json> --accept-local-supervisor
python cpc.py autonomy-project resolve-hold --state <项目状态目录> --evidence <已审查的重启记录.json> --accept-local-supervisor
python cpc.py autonomy-project run --state <项目状态目录>
```

变更证据必须绑定前后准确 Git 提交与树、行为契约新旧版本和实际变更的 Git blob／行范围。独立复核还要绑定具体需求、当前工单、计划和已封存复核，给出实际读取范围与哪些依赖已确认。行为契约可以是默认输出、模板占位、序列化字段等，即使函数签名不变；不要把没变的签名当行为未变的证明。操作者负责核实证据来源，不上传模型自称的许可。项目从这些证据判定：直接影响或确认依赖就退旧并发新卡；只有可信闭集、已审读写路径在两树之间都没变化才保留旧 ID；不够确定就进入 `impact_hold`，不消费旧回执。`resolve-hold` 只授权在最新树上重新规划，不复活旧卡，也不把未知改称无关。

## 受保护的候选边界

普通整文件候选仍限 **96,000 字节**，原运行守卫不放宽。若需要试验现存较大源文件，初始化项目时显式加 `--allow-bounded-candidates`，默认关闭。仅经独立复核的单个已存在 Python 文件可使用 `bounded_hunks_v1`，文件最多 128 KiB、最多四个精确锚定片段，旧片段加新片段累计最多 2,048 字节，并受文件相对改动比例额外限制。片段和原 blob 不符、范围不符或超限则拒绝；候选只写实验 Git 对象，不执行候选代码，不修改生产工作树、不自动推送。

## 合成不等于发布

```text
python cpc.py autonomy-project compose --state <项目状态目录>
python cpc.py autonomy-project finalize --state <项目状态目录> --verdict <独立综合验收回执.json> --observed-examiner <观察到的独立验收员> --accept-local-supervisor
```

各条需求的 `accepted` 只表示该条候选通过自己的检验。`compose` 从当前项目账本重核所有必需候选及其已封存回执，不接受遗漏、未决影响或文件写入冲突。旧基线候选只有存在对当前基线有效的保留闭集证据、且受审文件精确相同才参与合成。它生成一份实验综合候选和最终验收卡，不合并到真实项目分支。`finalize` 必须由不同于实现者及单条验收角色的独立验收员，针对这张卡的候选 commit、tree、合成 ID 与图档 ID 提交结果；旧卡、不同树或变过的图档不能充当通过凭证。独立验收通过也不是生产发布许可。

合成输出的架构图和模块档案绑定同一候选树，**只覆盖已审、已合成的作用域**。单独的 `wide-scan` 提供指定 Git 基线下有预算限制的静态文件盘点和关系图，可能有未扫描格式、未分派路径和动态依赖未知。两者都不是全仓语义理解证明；静态扫描也不自动等于真实运行时关系。
