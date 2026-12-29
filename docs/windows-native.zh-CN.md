# Windows 原生兼容候选（V2.1 RC2 分支）

CPC 控制器、Git 证据、项目图、任务分级、持久交接/审批观察和候选 Git 对象均可直接在 Windows 运行，不要求 WSL。此候选新增真实受保护的 scoped Python/Node 业务 oracle，与 Linux 后端共享任务、回执、验证和升级协议。旧式受保护的临时投影写入 `implementation-* / runtime_guard.run_private` 仍为 Linux Bubblewrap 路径，不误报为 Windows 原生；复杂生产写范围目前仍为 Python。

## 原生启动

准备 Python 3.12+、Git for Windows（JavaScript 任务另需可信本地 Node），在可丢弃的独立 Git 副本上操作，状态放在项目外的专用目录。路径允许中文和空格。不要向用户生产工作树写入。

~~~powershell
python "<CPC源目录>\cpc.py" capabilities
python "<CPC源目录>\cpc.py" task start --kind read --brief "说明某项内容"
python "<CPC源目录>\cpc.py" task start --kind change --repo "<Git副本>" --state "<专用状态目录>" --brief "调整一项局部行为" --write src/example.py --oracle "<独立检查.py>" --oracle-kind python --check result --accept-local-supervisor
python "<CPC源目录>\cpc.py" task card --state "<专用状态目录>"
python "<CPC源目录>\cpc.py" task status --state "<专用状态目录>"
python "<CPC源目录>\cpc.py" task verify --state "<专用状态目录>" --accept-local-supervisor
~~~

现有 `task` 工作卡及回执格式不变：小任务一张实施卡，普通局部跨文件另需独立复核，复杂任务沿用既有规划、复核、实施、验收角色。原平台审批必须在原平台完成；CPC 只登记观察、绑定与恢复，不代替批准。原始 checkout/index/HEAD 保持不变。候选通过不代表发布或自动合并。

预先由可信独立操作者冻结 oracle。Windows oracle 使用 `CPC_WORK` 环境变量（Linux 旧后端使用 `/work`）；可写跨平台 oracle：

~~~python
import os, sys, json
sys.path.insert(0, os.environ.get("CPC_WORK", "/work"))
import example
print(json.dumps({"checks": [{"id": "result", "passed": example.value() == 5}]}))
~~~

Node CommonJS oracle 类似使用 `process.env.CPC_WORK || '/work'`。候选仅含明确列出的文件，不含整个真实项目、第三方依赖、用户环境、网络权限。复杂/跨模块 JavaScript 仍不具备既有生产 Python 路由。

## Windows 路径和受保护执行

- Git 使用精确 pin 与 clean 检查，受控 Git 环境不读取全局 Git 配置。必要时仅在实验副本固定 `core.autocrlf`。
- Windows 回执读取使用 no-reparse 文件句柄，拒绝 junction/reparse point、非单链接文件；DOS 设备名、末尾点和大小写别名不允许进入范围。可信总控仍独占状态目录；路径检查不是针对恶意同账户操作者的沙箱。
- 整仓静态图的 Windows 路径使用可信 CPC 子进程时限，不执行项目代码。
- Windows scoped oracle 使用随机新建、零能力 AppContainer profile，显式只继承标准输入/输出/错误句柄；将挂起的进程关联只允许一个同时活跃进程、不可 breakaway、kill-on-close 的 Job Object，核验 token SID/能力及实际 Job flags。仅在新建专用临时投影/运行时赋读权限，原项目 ACL 、系统安全设置、管理员权限或防火墙均不改动。
- 守卫每次实际核验已批准投影文件的 hash/读权限和禁止写入、额外临时外部 canary 的读写拒绝、临时回环 listening socket 正对照和隔离负对照（IPv4；系统可用 IPv6 时同时测试 IPv6）、子进程创建拒绝和最终无活动 Job 进程。节点运行器以原生 `node.exe` 在同一隔离边界运行；路径均为真实无重解析投影，Node loader 的 preserve-symlinks 选项不扩大系统权限。
- 真实 Windows AppContainer 启动需要非机密 `LOCALAPPDATA`，系统会将其重映射到该临时 profile；不是继承用户完整环境或机密。每次结束在 finally 删除临时 profile；超时、输出限制、启动/探针/清理错误、业务检查失败均不接受。若总控异常中断，不能自动重派，先确认旧进程实际终止再用现有 recovery。突发断电可能遗留临时 profile，需可信本地操作者核对自己创建的 profile 后清理。
- AppContainer 可以访问 OS 显式授权的公开 ACL 资源及自身临时 profile；不能承诺任意恶意代码、所有本机资源的完全不可见，也不是平台身份认证或 VM。测试仅使用自建 canary 与本地回环，不访问外网。候选和 oracle 处于同语言进程，不是对恶意候选输出的密码学证明；可信独立 oracle 和原有审查仍必要。必须使用专用副本，不在真实项目或用户工作树执行。
- 当前以 Windows 11 AMD64/Python3.12/Node26/Git for Windows 原生验证；其他 Windows 版本需实际探针。未验证 Windows 打包安装器 wheel 原生安装（没有现成离线 setuptools/wheel），源码 CLI 可直接运行，不安装系统组件。原生 Codex/Claude 会话自动派工仍未实现。

参考官方 API：[AppContainer](https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer)、[Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)、[Job limits](https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_limit_information)、[Node CLI](https://nodejs.org/api/cli.html)。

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

Windows Job accounting can include rejected process-association attempts. The
probe still requires failed child creation and no child marker; the Job's
active-process limit remains one, kill-on-close and no breakaway must verify
before resume. After root exit, a bounded two-second polling period reconciles
asynchronous accounting, but acceptance still requires **zero active processes**
and total association attempts in the original allowed range. Otherwise the
guard fails closed. This does not classify a nonzero active count as harmless.
For disposable test repositories, explicitly set repository-local line ending
policy. CPC intentionally excludes global Git configuration; fixture-specific
Git configuration must match that policy. Never change the original repo to
bypass its dirty-checkout gate.

### RC4 portable controller resource lifetime

A SQLite connection's Python context manager commits/rolls back a transaction
but does not close the connection. Controller owners now close explicitly on
normal return, error and timeout, including failures after a constructor has
opened its database. Short-lived connections use a closing scope around their
transaction context. Tests retain owner and connection references and verify
both rejected post-close access and immediate file rename, with commit and
rollback results separate. These changes do not alter approved role, scope,
candidate admissions, or AppContainer/Job and legacy Linux-only protected
write guards.

Cross-platform fixtures declare local Git EOL behavior, construct real Git
index executable and symbolic-link modes, and assert the committed object
modes before testing rejection or protected discovery. A Git tree mode test
does not require an OS symlink privilege. Tests of actual filesystem symlink
semantics still skip only if creation fails for a known capability limitation.
State-directory duplicate creation remains atomic; FileExistsError is mapped
to a stable contract message rather than relying on the host OS language.
