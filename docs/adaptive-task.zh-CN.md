# CPC 按需任务入口（候选）

同一套工程规则，按实际任务启用所需能力，而不是每一次启动整个项目控制器。路由等级不授予权限、不是模型或用户账户的身份认证，也不自动启动付费模型。

```text
原始需求 + 明确的读写范围/验收 → task start
               │
       统一任务与冻结证据
         ├─ 纯只读：现有宿主直接处理
         ├─ 局部小任务：1 张卡 + 实际预封业务检查
         ├─ 普通局部跨文件：同一张卡 + 独立复核 + 实际业务检查
         └─ 复杂/高风险/范围未明：原完整规划、复核、实现、验收
```

## 从同一个入口开始

- 单纯解释、查询，不涉及工程修改：`cpc task start --kind read --brief "…"`。只返回只读路由，不创建 Git/项目数据库/子代理；真正回答仍由当前宿主完成，不能将返回路由当作任务交付。
- 工程任务：在**干净、可丢弃的 Git 副本**中，可信总控先确认用户原始意图、确切可写文件、必要只读上下文及可以执行的业务验收。已有其他权限或平台审批仍照常处理。用 `--write` / `--read` 重复列出明确的文件，不用通配符。

例如下面是一处 Python 局部改动，`check.py` 是由可信操作者预先提供的独立业务检查（不是实现者后补自签检查），其 SHA256 与预期检查名在首次创建状态时冻结：

```text
cpc task start --kind change --repo <实验Git副本> --state <仓库外新状态> --brief "修复某一明确局部行为" --write src/example.py --read src/dependency.py --oracle <check.py> --oracle-kind python --check business-case --accept-local-supervisor
cpc task card --state <同一状态> > card.json
```

任务卡的内容只含已确认可交给工作者的精确 Git 文件和验收 ID；没有选中的能力不会运行。总控不把 oracle 私有文件、总控状态目录或其他仓库材料给不可信工作者。工作者在自己的目录产生候选文件，再按同一卡的格式生成回执（不要把总控目录交给工作者）：

```text
cpc task result --card card.json --file src/example.py=<候选文件> > receipt.json
cpc task submit --state <状态> --receipt receipt.json --observed-worker current-host --accept-local-supervisor
```

`--worker` 可在首次 `start` 指定既有工作会话标签，否则为 `current-host`。总控必须真正观察原工作者及结果；标签和本地确认不是平台签名。`submit` 只生成精确不可变 Git **候选对象**，不修改原 HEAD、工作树、索引、分支，不自动合并。对于普通局部跨文件任务，状态会显示 `awaiting_review`，在实际独立复核后登记（候选 commit/tree 从 `status` 复制）：

```text
cpc task review --state <状态> --reviewer <不同于实现者的复核角色> --commit <候选提交> --tree <候选树> --decision accept --reason "实际审核说明" --accept-local-supervisor
cpc task verify --state <状态> --accept-local-supervisor
cpc task status --state <状态>
```

只有实际的预封 oracle 由被验证的隔离执行器运行、报告精确命名检查且 exit=0，才显示 `verified_candidate`。小任务无需独立规划/复核会话，普通局部跨文件需要独立复核，均不创建完整项目 SQLite 或全仓图档。不是把测试删除或让模型自签独立验收。Oracle stdout 是一个严格 JSON：`{"checks":[{"id":"business-case","passed":true}]}`，检查 ID 必须按首次声明顺序完全匹配。Python oracle 可从 Linux 的 `/work` 或 Windows 的 `CPC_WORK` 环境变量指定的投影加载模块；跨平台写法 `os.environ.get('CPC_WORK', '/work')`。JavaScript CommonJS 同样使用 `process.env.CPC_WORK || '/work'`。需要更多文件时明确列入读范围。普通项目依赖或包初始化不完整时不得造假通过。

## 自动升级不是换模板

- 缺明确写路径、缺预封业务检查、跨写目录/更广范围、疑似敏感声明、身份/权限/安全/数据库/生产等风险信号、已知未声明依赖等，直接路由到原完整控制器或明确阻塞。即使一行高风险改动，也不走小任务捷径。
- 局部候选如果实际修改导入/函数参数/导出、模块声明、可观测风险行为等静态边界，或者实际业务检查失败，需要升级。工作者可按原卡绑定返回 `decision=needs_scope` 与欲新增路径清单，但不能自行扩大权限。
- 总控 `cpc task upgrade --state <状态> --write <新增经过确认的路径> --reason "实际观察和范围理由" --accept-local-supervisor`。原 task_id、初始 brief、Git pin/tree、预封 oracle 和历史证据保留，epoch 上升；原回执不会变成新授权。新增文件才读取尚未缓存的 Git blob。同一个任务不会自动降级；已经验收的任务另开新任务。
- 复杂入口 `task card/submit/run/status` 驱动原四角色协议。旧 `paradigm receipt` 可生成原 actor 回执。`task run` 推进一轮原控制器，并在实际接受后生成原完整图档。复杂 actor 回执在 `submit` 仅暂存，原内核实际消费时即使通过旧 CLI 也重核原冻结 clean checkout。若指定了预封 oracle，在 examiner 卡出现时先用 `task verify` 执行一次原 oracle；原控制器锁定精确 candidate/job/检查名，未通过或未执行不能被 examiner 自称通过覆盖。独立 examiner 仍不可省略。`task status` 的 `full_state` 是可信总控使用原 `autonomy-host` 的本地路径，审批等待由原守卫处理，不能重派绕过。
- 原 `autonomy-project` 多需求、全仓接管、变更/合同/合成仍按旧入口，默认完整工程证据保留。复杂路由会对安全允许的 Git 生产 Python 源码做有预算的静态扫描；仅在明确授权该范围后使用，不得把它宣称成只读局部文件或整仓完全理解。

## 按需能力目录与安全限制

`cpc task capabilities` 列出可信内置能力描述（不主动调用或探测所有工具）：现有 Python AST、JavaScript syntax（`.js/.cjs` CommonJS、`.mjs` ESM）、严格 JSON、UTF-8 文本、Python/Node 实际业务 oracle，以及原 Python 复杂工程能力。任务按所需语言与预封验收选择适配器；显式 `--require` 的能力缺失会阻断，而不是假装运行。不会执行仓库的 metadata entry point、安装插件、加载任意项目脚本、打开网络或自行调用外部模型。当前复杂非 Python、超出局部文件上限、新文件/删除文件、运行时未知外部依赖等不能假装支持；原大文件 opt-in 候选协议仍走既有 `autonomy-start --allow-bounded-candidates`，本轮未把它接入 adaptive 路由。本候选以精确现存文件为界；静态风险信号仅是保守升级依据，不能证明代码不存在隐蔽语义或恶意行为。

真实 oracle 当前使用 Linux Bubblewrap 只读投影与内建 libseccomp socket syscall 禁止策略，固定 Python/Node 执行器，清空环境、不挂载用户家目录、不执行项目任意命令。每次同配置可信探针验证 IPv4/IPv6/Unix socket 与 socketpair 拒绝、投影不可写后才运行。网络命名空间不可用时也不放宽网络限制；若无法验证同等隔离则 `blocked_capability`，没有无守卫回退。该配置不创建独立网络命名空间，`/proc/net` 网络元数据与系统 `/usr` 只读内容仍可能可见；禁止的是实际 socket 及相关网络能力，不承诺所有网络信息隔绝。资源保护仅为超时和输出文件限制，不是通用资源隔离。缺失守卫时可以在同一候选上明确再次 `task verify` 检查实际能力恢复，但不可升级绕过。该设计不是恶意同账户操作者的密码学证明或通用敌对代码安全沙箱；预封 oracle 由可信独立总控提供，候选与测试处于相同语言进程，不能用它证明恶意候选绝不伪装输出。高风险仍应使用真正独立审查和独立业务验证。Windows 原生使用另一个 [AppContainer / Job Object 受保护执行器](windows-native.zh-CN.md)；只有真实探针及实际业务检查通过才接受。旧受保护写入的 Linux Bubblewrap 路径仍独立，不把缺失能力降级为无保护执行。

小任务若原宿主实际等待批准，使用 `task observe --state ... --card-id ... --expected-seq ... --observed-worker ... --observed-state approval_wait --note "实际观察" --accept-local-supervisor`；同卡只有确认原宿主已不再等待才可记录 `running`。旧序列或其他工作者不可解锁，审批不由此命令授予。Oracle 运行中总控异常终止会留下不确定 attempt；确认原进程实际终止后，`task recover --state ... --attempt-id ... --note "实际终止观察" --accept-local-supervisor` 才可对同一候选和原 oracle 恢复验证，禁止静默重复启动。

## 保留的低成本证据

独立/原完整 intake 的 `packet_pages` 只从固定 Git 提交产生一次完整证据集合，并从同一集合分页；v1 packet ID 和字节保持稳定。底层批量读取 Git blob 保持 exact ID、类型、长度和边界检查。任务特异的 brief 仍参与预算排序，不以 Git tree 一键复用不同需求的最终证据集合。局部路由只读取显式路径的 committed blob（缓存以实际 Git blob hash 复核），Git clean 检查仍会遍历工作树元数据，不是零 Git I/O。全仓 graph/inventory 一律不在小/普通局部路径自动生成。

### Portable frozen oracle import contract (RC3)

Both Linux and Windows expose the **read-only, exact candidate projection** through
`CPC_WORK` and set it as the verifier's current directory. A trusted Python
launcher adds exactly that directory behind the standard library on the isolated
interpreter path (`-I -B -S`); no host PYTHONPATH, PYTHONHOME, site packages,
.pth execution, or oracle directory is imported automatically. A pre-sealed
Python script can simply `import alpha` when alpha.py is among its projected
files. To read data or choose paths, use `Path(os.environ["CPC_WORK"])`.
Node CommonJS oracles must use `require(path.join(process.env.CPC_WORK, "entry.js"))`.
Do not hard-code Linux /work in a cross-platform oracle. The verifier does
not create C:\work, mount a drive, rewrite oracle bytes or grant host access.
The actual token, AppContainer guards, Job and read-only/network probes still
run unchanged. This is not a hostile-oracle or full OS-isolation guarantee.
