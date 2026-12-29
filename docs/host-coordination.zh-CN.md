# 宿主交接账本：中断后找回正确的会话

同一项目可能有多个 Codex、Claude Code 或其他宿主会话。此前引擎能持久保留工单，却不知道哪个会话已接到工单、是否仍在执行或等待宿主审批。新入口只帮助可信总控记录与恢复这种关系；它**不启动模型、不发送消息、不代点审批、不导入候选**。

## 使用顺序

1. 先按原流程创建项目、添加需求并 `autonomy-project run --once`，单需求则 `autonomy-start`。总控检查当前工单（输出中的绝对路径、会话标签和观察属于私有账本信息，不公开转发）：

   ```text
   cpc autonomy-host status --state <项目外状态目录>
   ```

   `lanes` 中每条需求给出 `phase`、`job`（精确 ID、角色、基线、epoch，以及适用时的工作槽）、当前可读的工单路径和预期回执路径。只读命令不会创建工单或修改账本，不回传工单 payload。新绑定前还会核对原始冻结 checkout 的 HEAD 与树（合法修复候选、选择性路由仍以原冻结基线为准）。直接传项目子状态目录会拒绝；总控必须使用项目根状态。

2. 只有 `dispatch_unbound` 才可建立首次关联。总控先在已获准的宿主取得一个真实且明确的会话 ID，再在向该会话发送任务前登记（例：`planner`、`lane-a`）；所有尖括号参数从当前 `status` 原样读取。

   ```text
   cpc autonomy-host bind --state <状态目录> --lane lane-a --job <job_id> --role planner --revision <revision> --epoch <epoch> --host codex --session <会话ID> --accept-local-supervisor
   ```

   单需求独立账本省略 `--lane`。`host` 是操作者约定的宿主命名空间，`session` 是稳定的会话标识；不得填写 API Key、密码、带认证参数的链接或其他隐私数据。不同角色不要共用同一个 `host/session`。一次只向同一会话分配一张未完成工单。相同关联重试幂等；另一关联、旧 epoch、并发重复分派拒绝。绑定 ID 是本地记录的内容标识，不是平台身份凭证。

3. 总控在原宿主正常发送工单，并按实际观察登记 `running`、`approval_wait`、`finished` 或 `failed`。登记必须绑定上述准确工单、`bind` 返回的 `binding_id`、以及当前 `seq`（首次为 0）：

   ```text
   cpc autonomy-host observe --state <状态目录> --lane lane-a --job <job_id> --role planner --revision <revision> --epoch <epoch> --binding-id <binding_id> --expected-seq 0 --observed-state running --accept-local-supervisor
   ```

   `--note` 最多 256 UTF-8 字节，其他状态可省略；记录终止或离开 `approval_wait` 时必须填写原宿主已真实观察到的简要事实。只记必要的事实、不记审批令牌或其它秘密。`seq` 防止迟到的观察覆盖新状态；精确重复观察幂等。完成/失败是宿主生命周期的终点，不代表任务业务验收。角色提交回执的办法保持原样，任务是否采纳仍由 `autonomy-project run` 或 `autonomy-tick` 的原有校验决定。

4. 总控重启时只读 `status`，而非遍历所有历史 `in/` 文件。按 `action` 定位下一步：

| action | 总控应做什么 |
|---|---|
| `dispatch_unbound` | 当前发布卡还未登记会话，正常取会话并登记 |
| `reconcile_host_before_send` | 已登记但未观察到发送结果，先读原会话历史核对是否已收到工单；绝不自动重发 |
| `continue_existing_host` | 检查原会话，仍在跑则等待；确实要续接时仍在原会话原卡处理 |
| `wait_for_host_approval` | 原宿主审批通道处理或等待；可以推进其它需求。即使文件已出现（`receipt_present=true`），控制器也暂不消费；先核实原宿主不再等待，记录真实观察 |
| `recover_missing_receipt` | 宿主报告完成但未见回执，取回原任务结果或查明原因 |
| `inspect_failure_before_interrupt` | 宿主失败且回执未见；核对原因，符合原规则后用 `autonomy-project interrupt`，单需求用 `autonomy-interrupt` 发新卡 |
| `verify_receipt` | 预期回执路径已出现（不保证是有效文件），交原引擎消费／隔离，不再派发 |
| `controller_publish_card` | 权威工单已签发但文件还未发布，由原控制器恢复发布 |
| `inspect_controller_card` | 发布文件与数据库不同或不安全，检查状态，不使用它派发 |
| `controller_reconcile` | 项目排队、单独子账本缺失或项目/子账本有过渡差异，运行原控制器后再读取；其它完整需求可继续 |
| `inspect_checkout_drift` | 原冻结 checkout 的 HEAD/树不符；拒绝新绑定，先恢复可信基线 |
| `no_active_actor` | 终止、验收、隔离或影响暂停状态，无普通待派发工单 |

   这些只是观察时刻的调度提示，不能替代宿主审批、当前工单/契约与权限检查。状态在查看后可能改变；登记命令会在 SQLite 事务内重新验证当前身份。原中断、合同变更退旧和 held-lane 重派命令也受保护：若旧待处理工单已有绑定且尚未记录为 `finished`/`failed`，不会退休旧卡。务必在原宿主处理或确认实际终止且无未决审批、不会继续执行；单纯超时、暂不可达、仍待批准均不能写成 `failed`。不能凭一条自称“已批准”的观察替代平台批准。影响多条需求的合同变更事务若会退休其中仍活跃的绑定，将整体拒绝，普通独立需求仍可推进。正常消费有效回执后，或旧工单经过合法退休后，新卡默认没有会话关联，历史关联只供追溯。已消费旧卡若后来因合同变化进入 hold，受审的 fresh planning 可以使用新会话；旧未终结会话仍不可重新绑定。未在旧卡消费前观察到终止的旧会话不能直接重新分派；已观察终止的会话只允许在同一角色且旧卡不再当前时重新登记，平台如不保证其实际空闲，仍用新会话。

5. 用 `cpc autonomy-host history --state <状态目录> --job <job_id>` 读单卡的历史关联与有序观察，即使卡已完成、退休或项目换代也保留。

## 能力边界

- 适用于 `autonomy-start` 的独立运行与 `autonomy-project` 的普通 actor lanes；不包含单独的 `exchange-*` 受保护候选交接或 `compose/finalize` 综合验收卡。旧数据库无需迁移，首次可信 `bind` 才建立两张附加表。
- 总控和账本是受信任的。命令不认证宿主、会话、角色、实际人员，也不主动检查平台；报告 `finished` 或 `failed` 不证明真实终止，严禁伪造观察。不得向不可信工作者分享账本或启用操作者的状态写权限。观察记录只能描述实际看到的状态；没有平台可核对依据时保留等待，不虚报运行或终止。不同机器复制的状态不是分布式锁。
- 发消息和数据库是两个系统，不能提供原生消息恰好一次投递；绑定先于发送，将不确定窗口显式收敛到 `reconcile_host_before_send`，由可信宿主查询已有会话再决定。没有平台自动查询/发送，也不会自动绕过审批；原来的角色结果外壳及验收/候选边界完全不变。
