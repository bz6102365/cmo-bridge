# CMO Adjutant — 内存级 MCP 桥接插件

让 LLM 作为副官直接接入 **Command: Modern Operations (CMO)**：读取战场态势、下达单位指令、控制仿真暂停/继续。
**不使用截图，不使用图像识别，不依赖 UI 自动化**——通过注入原生 DLL，在游戏进程内直接调用游戏的 Lua 运行时与仿真对象。

```
LLM / MCP client
      │  stdio JSON-RPC (MCP)
      ▼
cmo_mcp.py  ──named pipe──▶  cmo_bridge.dll (inside Command.exe)
                                   │  WndProc hook + Lua 5.4 state
                                   ▼
                            ScenEdit_* / VP_*  ──▶  live simulation objects
```

## 为什么这样做

| 方案 | 状态读取 | 下达指令 | 暂停/继续 | 后台运行 | 结论 |
|---|---|---|---|---|---|
| 截图 + CUA | 图像识别，误差大 | 点 UI，脆弱 | 点 UI | 抢前台 | 不采用 |
| Lua 控制台 | 可以 | 可以 | 可以 | 需要编辑器模式 + 30 秒节流 | 不可用 |
| **注入 DLL（本插件）** | **直接读仿真对象** | **ScenEdit API** | **Space 热键消息** | **可以** | **采用** |

实测数据：
- 状态/指令调用往返 **≈0.1 ms**，连续 100 次调用 0 失败。
- 暂停/继续用后台消息投递 `Space`，实测：运行 +3s → 暂停 0s → 恢复 +3s。

## 组成

| 文件 | 作用 |
|---|---|
| `native/src/bridge.c` | 注入到 `Command.exe` 的原生 DLL：命名管道服务、主窗口 WndProc 子类化、Lua 5.4 状态定位、脚本执行 |
| `build/cmo_bridge.dll` | 编译产物 |
| `python/cmo_inject.py` | 注入器（`CreateRemoteThread + LoadLibraryW`）+ 管道客户端 |
| `python/cmo_mcp.py` | MCP stdio 服务器，暴露 `cmo_*` 工具 |
| `setup.ps1` | 一键定位 MSVC、编译、注入、自检 |

## 安装

要求：Windows x64、CMO v1.10 / build 1900.x、Visual Studio（含 C++ 工具链）、Python 3.11+。

```powershell
# 1) 游戏先启动（任意模式：主菜单、剧本、编辑器都行）
# 2) 编译并注入
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

默认会在常见 Steam 安装路径下查找游戏目录；找不到时请传 `-GameDir`。

重新注入（游戏重启后）：`python python\cmo_inject.py inject`。
MCP 服务器首次调用时会自动检测并重新注入，通常无需手动处理。

## 视角模式（防止模型偷看敌方）

默认是 `god`（裁判视角，能看到所有方）。加 `--mode fog` 切到**玩家视角**，服务端会按游戏自己的迷雾规则过滤：

```powershell
python python\cmo_mcp.py --mode fog
```

| 数据 | fog 模式下的行为 |
|---|---|
| 玩家方 | 由 `ScenEdit_PlayerSide()` 决定（编辑器模式回退到 `ScenEdit_GetSideIsPlayer`） |
| `cmo_units` | 只返回本方单位；敌方单位**不出现** |
| `cmo_unit` | 本方单位返回详情；只有**已探测到的接触**才以 contact 形式返回，未探测的查不到 |
| `cmo_contacts` | 只返回本方的 contact 列表（位置、类型、识别度都是游戏给玩家看的那份） |
| `cmo_order` | 只允许指挥本方单位；攻击目标必须在**本方 contact 列表**里 |
| `cmo_sides` / `cmo_status` | 敌方阵营的数量、得分**不返回** |
| `cmo_lua` | 默认**禁用**（它是逃生舱，会绕过过滤）；确需时加 `--allow-lua` |

实测（Blue 玩家，场上 Blue×1 / Red×2）：

```
god  : ["BLUE DD/Blue", "RED DD/Red", "RED CV/Red"]
fog  : ["BLUE DD/Blue"]                    # 敌方单位不出现
fog  : cmo_unit("RED DD") -> {"found": false}
fog  : cmo_order("RED DD") -> unit not visible/allowed for the player side
fog  : cmo_lua -> disabled in fog mode
探测后: cmo_contacts -> [{"name":"RED DD","type":"Surface","lat":24.02,"lon":120.02}]
```

**诚实说明**：这是**策略层**过滤，不是密码学边界。DLL 在游戏进程里，本机任何人只要另起一个 `--mode god` 的客户端就能看到全图。它防的是「模型无意中拿到不该给它的数据」，防不了「有人故意作弊」。

## DSH 插件（MCP bundle）

已打包为 `@local/cmo-adjutant`（配置型 bundle，无 Host/Client 代码）：

```
cmo-bridge/dsh-bundle/
  package.json        # @local/cmo-adjutant，dsh.bundle.patch
  cordis.patch.yml    # 插入 @deepseek-ai/dsh-mcp-client（stdio）
  locale/{en,zh}.json # 插件设置页标题/描述
  docs/DETAIL.md      # 详情页
  icon.svg / docs/preview.svg
```

安装：`plugin_manager action=install_bundle target=<bundle 绝对路径>`。装好后工具以 `mcp__cmo__*` 出现在模型工具列表里。

改连接参数（例如从 fog 换 god、换 Python 路径）：在 profile 的 `cordis.patch.yml` 里覆盖（见下）或改模板后重新 `install_bundle`。

**模板占位符不会自动替换。** `dsh-bundle/cordis.patch.yml` 里的 `<CMO_BRIDGE_ROOT>` 和 `command: 'python'` 只是安装模板；`@local/cmo-adjutant` 是 link 到仓库的，DSH 直接读这份模板。若安装后出现 `mcp-client(cmo): initial connection or tool synchronization failed`（`plugin_manager list_plugins` 中该行 `fiberPhase: failed`），通常就是占位符没换——`cwd`/`args` 指向了不存在的 `<CMO_BRIDGE_ROOT>/python`。

修复时**不要把机器绝对路径写回 tracked 模板**（会再次污染仓库）。在 **profile 的 `cordis.patch.yml`** 末尾追加一条同 id 的覆盖层；该层 `config` 是整块替换，所以 `serverName`、`transport`、`command`、`args`、`cwd` 都要写全：

```yaml
- id: cmo-adjutant
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: cmo
    transport: stdio
    command: '<python.exe 的绝对路径>'
    args: ['<repo>/python/cmo_mcp.py', '--mode', 'fog']
    cwd: '<repo>/python'
    toolCallTimeoutMs: 120000
    failOnStartupError: true
```

应用后重新加载：`plugin_manager action=set_bundle target=@local/cmo-adjutant enabled:false`，再 `enabled:true`（或重启 DSH）。验证：`list_plugins` 中 cmo-adjutant 的 `fiberPhase: active`，并且 `cmo_status` 工具能返回——未开游戏时返回 `ERROR: Command.exe is not running` 也说明 MCP 已连上。

改连接参数（例如从 fog 换 god、换 Python 路径）：编辑这条 profile 覆盖层后重新加载即可。

## 通用 MCP 配置

```json
{
  "mcpServers": {
    "cmo-adjutant": {
      "command": "python",
      "args": ["python/cmo_mcp.py", "--mode", "fog"]
    }
  }
}
```

## 工具

| 工具 | 说明 |
|---|---|
| `cmo_status` | 剧本名、各方单位/接触数、当前仿真时间、pid |
| `cmo_scenario` | 剧本档案：标题、日期时间、时长、DB/构建、复杂度难度、目标清单、额外要求、ROE、威胁、兵力编成、全文简报 |
| `cmo_sides` | 各方单位数、接触数、得分、是否为玩家方 |
| `cmo_units` | 单位列表（经纬度/航向/速度/油料/武器/任务），可按方/半径过滤 |
| `cmo_unit` | 单个单位详情（guid 或精确名称） |
| `cmo_contacts` | 接触列表——**必须带 `types`**，并按需加 `limit`/`near`；不要全量拉取 |
| `cmo_targets` | 目标分类（敌/中立/未知）+ 打击优先级排序（计算全在 MCP 侧） |
| `cmo_missions` | 各方任务 |
| `cmo_order` | 下指令：移动（经纬度/航向/速度/高度）、RTB、EMCON、任务指派、攻击接触 |
| `cmo_alerts` | **增量告警**：新增/消失接触、本方损失、得分变化、近距离威胁（与上次调用对比，首次为基线） |
| `cmo_time` | **玩家级时间控制**：`status` / `set` 压缩档 / `fast_forward` 快进 N 仿真分钟 / `resume` / `pause` |
| `cmo_pause` / `cmo_resume` | 暂停 / 继续仿真（后台 Space 消息，不抢焦点） |
| `cmo_time_compression` | `VP_SetTimeCompression` 原始接口 |
| `cmo_lua` | 逃生舱：直接执行 Lua 并返回字符串（fog 模式默认禁用） |

### 示例

```json
{"name":"cmo_units","arguments":{"side":"Blue","limit":50}}
```

```json
{"name":"cmo_order","arguments":{
  "unit":"BLUE DD",
  "latitude":23.5,"longitude":119.2,
  "heading":45,"speed":15
}}
```

返回里带 `after` 字段（指令后的实际经纬度/速度/航向），可直接确认指令是否生效。

## 实现要点（便于维护）

1. **Lua 状态定位**：`global_State` 的 `frealloc` 指针必然指向 `lua54.dll` 代码段。全内存扫描“指向 lua54 的指针 + `mainthread` 回指 + `tt==8`”即可唯一命中；再用 `lua_getglobal("ScenEdit_GetUnit")` 校验。偏移量取自 Lua 5.4.4 头文件（`top=16, l_G=24, ci=32, stack_last=40, stack=48; mainthread=264`）。
2. **执行线程**：向主窗口 `PostMessage(WM_APP+0x51)`，在主窗口 WndProc（UI 线程）里执行脚本，避免与仿真线程争抢 Lua 状态；暂停时 UI 消息循环照常运行。
3. **字符串传递**：脚本经命名管道以长度前缀 UTF-8 传输；Lua 返回值经 `lua_tolstring` 拷回。JSON 由注入的 Lua 小工具 `__cmo.enc` 生成。
4. **指令寻址**：`ScenEdit_SetUnit` 必须用 `guid` 才能可靠生效（`unitname+side` 在部分版本会静默失败），工具层已自动解析并回读校验。

## 剧本档案（cmo_scenario）

不用让模型去翻磁盘。工具链是：

1. 游戏内 Lua 全局 `_scenariofolder_` 给出当前剧本目录；
2. 按剧本标题匹配 `.scen` 文件；
3. 解析 `.scen` 顶层的 `ScenTitle/ScenDate/DBVersion/BuildNumber/Complexity/Difficulty`；
4. 展开 `ScenDescription` 里的 `[LOADDOC]Assets\\xxx.html[/LOADDOC]`，读取 `Assets\\<剧本名> Briefing.html`；
5. 去标签后抽取 `[TARGET]` 目标、`Timeline`、`ROE`、`Threat`、`Assets` 段落。

返回字段示例（Taiwan Blitz）：

```json
{"title":"Taiwan Blitz","player_side":"China",
 "date_time":"07-08-2018 / 04:00:00 Zulu","duration":"24 Hours",
 "db_version":"DB3K_514.db3","complexity":"5","difficulty":"5",
 "objectives":[...8 条...],"requirements":["All FPS-117 Radars", "..."],
 "roe":"...","threat":"...","assets":"PLAAF ...",
 "description":"...","briefing":"..."}
```

这属于**玩家可见信息**（简报本来就发给玩家），所以 fog 模式下照常可用。

## 指令语义：只做玩家能做的事

桥接是"手"，不是"上帝"。所有命令都映射成玩家在 UI 里能做的动作：

| 动作 | 实现 | 说明 |
|---|---|---|
| 起飞 | `SetUnit({launch=true})` | 等同 Air Ops 放飞；**只改高度不会起飞**（实测） |
| 移动 | `SetUnit({course={...}})` | 画航线；**不用 lat/lon 瞬移** |
| 速度/高度/油门 | `SetUnit` 对应字段 | 玩家可下 |
| RTB / EMCON / 任务 | `SetUnit` / `SetEMCON` | 玩家可下 |
| 攻击 | `AttackContact` | 目标必须在本方 contact 列表里 |
| 暂停/继续 | `Space` 热键消息 | 等同玩家按键 |
| 时间压缩 | `VP_SetTimeCompression` + UI 热键 | 0=1s 1=2s 2=5s 3=15s 4=coarse1s 5=coarse5s |

fog 模式下还强制：只能指挥本方单位、只能打已探测目标、敌方数据不可见。

## 接触与告警怎么送到模型

MCP 是请求/响应，没有服务端推送。所以用**增量模式**：模型（或定时任务）周期性调用 `cmo_alerts`，它返回"自上次以来"的变化。

```json
{"new_contact_count": 4, "new_contacts": [...], "lost_contact_count": 0,
 "own_lost_units": [], "score_delta": {}, "threat_warnings": [{"contact":"...","range_nm":42.1}]}
```

- 第一次调用是基线（`{"baseline": true}`），之后只报变化。
- **模型自己订阅**：`events` 选择要收的事件类，`configure` 持久化，未订阅的字段**根本不出现在返回里**。
- `threat_nm` 控制"近距离威胁"阈值（默认 60nm），`types` 过滤接触类型，`max_items` 限流。

| 事件类 | 含义 | 建议级别 |
|---|---|---|
| `own_loss` | 本方单位消失（被击毁/沉没） | 最高 |
| `threat` | 新接触进入 `threat_nm` 范围 | 高 |
| `new_contact` | 新接触出现 | 中 |
| `lost_contact` | 接触消失（失去跟踪或已摧毁） | 中 |
| `score` | 得分变化 | 低 |
| `own_new` | 本方新增单位 | 低 |

示例——只要"己方损失 + 近距威胁"：

```json
{"name":"cmo_alerts","arguments":{"events":["own_loss","threat"],"threat_nm":80}}
```

游戏的消息日志（导弹发射、毁伤提示）**没有 Lua 接口**，窗口也是自绘的读不出来；目前用数据增量近似。

## 三种汇报模式

`watch_config.json` 里的 `report_mode` 切换：

| 模式 | 触发方式 | 实现 | 适用 |
|---|---|---|---|
| `push` | 有新事件**立即** | MCP `notifications/message`（客户端需支持）+ 事件队列兜底 | 值班副官、突发告警 |
| `interval` | **定时**摘要 | 守护进程 60s 巡检 + 定时任务取增量 | 常规巡航（默认） |
| `ondemand` | **LLM 主动查** | `cmo_events`，可指定时间窗/事件类 | 复盘、查"过去 N 分钟接触日志" |

```json
{"report_mode":"interval","interval_s":60,"digest_minutes":10}
```

### 按需查询（含时间窗）

```json
// 最近 30 分钟的接触日志
{"name":"cmo_events","arguments":{"since_minutes":30,"kinds":["new_contact","threat"]}}
// 未读事件（取走即推进游标）
{"name":"cmo_events","arguments":{"drain":true}}
```

返回 `{events, count, window_minutes, kinds, patrol}`，`patrol` 带守护进程状态（ticks/sim/contacts）。

## 自动巡检（服务器侧，默认 60 秒，可调）

巡检跑在**独立守护进程**里，不占用模型的对话轮次：

```powershell
python cmo_patrol.py            # 守护进程：每 interval_s 秒扫描一次，事件写队列
python cmo_patrol.py --status   # 状态：ticks / sim / contacts / last update
python cmo_patrol.py --drain    # 取走自上次以来的事件（JSON 数组）
```

- 事件队列：`python/patrol_events.jsonl`；游标：`python/patrol_cursor.json`。
- 订阅与阈值在 `python/watch_config.json`：

```json
{"events":["own_loss","threat","new_contact"],"threat_nm":60,
 "types":"Air,Surface,Sub","max_items":8,"interval_s":60}
```

- `interval_s` 改完下一轮生效，不用重启。
- 模型侧只保留一个**低频摘要任务**（默认 10 分钟）调用 `--drain`；没事件就一行「无变化」。
- 换剧本后若出现大量"新接触"误报：删 `patrol_events.jsonl` + 重启守护进程即可重建基线。

## 时间控制

```json
{"name":"cmo_time","arguments":{"action":"fast_forward","minutes":30,"compression":3,"max_real_seconds":120}}
```

返回 `{start,end,target,advanced_sim_seconds,real_seconds,reached_target,overshoot_seconds,compression,bulk_compression,paused_confirmed}`，快进结束后自动暂停。倍速随剧本规模变化很大（同一台机器小剧本可快数百倍），不要写死常数。
`fast_forward` 现为**自适应**：压缩档上限 4，距目标还剩 ≤180 仿真秒时降到 3；每 50 ms 读时钟，到点立即发 Space 并检查时钟是否稳定，不再在运行中调用 2.2 s 的 `_is_running()` 探针（旧版的主要超调来源）。`probe` 也改为测量后立即暂停，返回 `paused_confirmed` 和 `end_time`；`t_pause` 先做 0.25 s 短探测，避免高倍速下等 2.2 s 才按键。

**思考与规划时先暂停**：分析、选目标、写下指令都要在暂停状态下做——画面不会在推理中途移动，也不会白白烧油；下完、验证完再按主人口令恢复。

## 时间控制与倍速

| 压缩档 | 历史参考倍速（随负载/剧本规模变化很大） |
|---|---|
| 3（15s 脉冲） | ~5× |
| 4（coarse 1s） | ~18× |
| **5（coarse 5s）** | **~60–75×** |

- `cmo_time action=probe {seconds}` 测当前档位实际倍速，测完自动暂停；
- `fast_forward` 的 `compression` 仅指定期望档位，内部上限 4、接近目标自动降到 3，避免跨小时快进时超调；
- 档位选择会写入 `.cmo_compression`，MCP 重启后仍记得。

## 上下文预算（默认精简）

模型的上下文比游戏线程更稀缺。默认值故意小，要细节才展开：

| 工具 | 默认输出 | 展开方式 |
|---|---|---|
| `cmo_units` | 40 行，名称/型号/位置/速度 | `detail: true` 加燃油/武器/任务 |
| `cmo_contacts` | 30 行，名称/类型/位置/判断 | `detail: true` 加运动要素；`limit` 提高上限 |
| `cmo_targets` | 10 个目标 | `max` 调大 |
| `cmo_unit` | 单个单位全字段 | — |
| `cmo_situation` | 内部读全量，默认只回**增量**（new/changed/gone）+ 最近威胁 | `full: true` 要全量；`reset: true` 重建基线 |

先看数量，再决定要不要 `limit`；能用 `cmo_situation` 就不用列表。

## 读取挂载

- `cmo_unit` 返回 `loadoutdbid` + `loadout`（如 `"KD-20 [CJ-10A], KG-600 DECM Pod"`）
- `cmo_units(detail: true)` 每行带挂载
- `cmo_arsenal` 按"机型 + 挂载"汇总全机队，规划打击前先看这个

成本约 0.2ms/架（284 架一次 0.06s）。`3`=备用、`4`=维护中，都不带弹。

## 接触查询：按规模决定要不要过滤

成本来自**昂贵字段**而不是条目数：`class`/`classification` 每个约 50ms（游戏 UI 线程内），`name/type/lat/lon/speed/heading` 约 0.01ms。1700 个接触只读廉价字段约 0.3 秒；1700 次 `class` 会冻住几分钟。

| 接触数 | 建议 |
|---|---|
| ≤ ~300 | 直接全量列廉价字段，没问题 |
| > ~300 | 用 `types`/`near` 过滤，或改用 `since_minutes` 时间窗 |
| 任意 | **绝不**在循环里读 `class`/`classification`；单个目标用 `cmo_unit`，批量分类交给 `cmo_targets` |

小剧本不需要任何过滤，先 `cmo_status`/`cmo_situation` 看一眼数量再决定。

| 想看什么 | 查什么 |
|---|---|
| 空中态势 | `cmo_contacts(types="Air")` |
| 海上态势 | `cmo_contacts(types="Surface,Sub")` |
| 最近变化 | `cmo_events(since_minutes=5..30, kinds=[...])` |
| 某区域 | `cmo_units(near={lat,lon,radius_nm})` |
| 全局概览 | `cmo_situation`（只给聚合+最近目标） |
| 打击排序 | `cmo_targets` |

规则：**先定视图再查**，永远带 `types`；优先用时间窗而不是"全部"；昂贵字段只对单个目标读。

## 性能陷阱（已修）

CMO 的单位 wrapper 里，`d.class` 每次访问要 **51 ms**（会去数据库解析型号名），而 `d.name`/`d.latitude`/`d.longitude`/`d.speed` 都是 0.0x ms。

- 批量列表**绝不要**读 `class`：2156 个单位会让 UI 线程阻塞约 110 秒（表现为整局卡死）。
- 现在 `cmo_units` 的批量路径不带 class，全量 2156 单位约 **0.3 秒**（Lua 侧 45 ms）。
- 单单位详情 `cmo_unit` 才读 class（51 ms，一次无所谓）。
- 返回值是 `{units, count, total_matching, truncated, elapsed_ms}`；带 `near` 时先全量取再算距离，结果准确。

## 限制与注意

- **仅单人/本地**。不要在多人联机时使用注入。
- `VP_PauseSimulation`、Lua socket、`io` 等是 **PRO 版功能**，零售版不可用；本插件用 `Space` 热键消息解决暂停，用注入绕开 Lua 沙箱，所以不需要 PRO。
- 游戏版本升级后 `Command.exe` / `lua54.dll` 若变化，Lua 结构偏移可能需要重新核对（`native/src/layout.c` 可重新生成偏移）。
- 检测：DLL 日志在 `%TEMP%\cmo_bridge.log`。
- 卸载：关闭游戏即可；DLL 随进程退出。也可用 `python -c "..."` 调 `FreeLibrary`，一般不必。

## 开发工具（可选）

- `native/src/layout.c` — 打印 Lua 5.4.4 结构偏移。
- `native/src/scan_test.c`、`scan2.c` — 独立内存扫描调试器（`scan2.exe <pid>`）。
