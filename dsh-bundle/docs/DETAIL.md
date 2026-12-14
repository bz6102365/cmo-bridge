# CMO 副官

把 `cmo-bridge`（Command: Modern Operations 的内存级桥接）接进 DSH，作为 MCP 工具使用。

## 连接方式

stdio，服务端是本地的 `cmo_mcp.py`：

```
python cmo_mcp.py --mode fog
```

- `--mode fog`：玩家视角，只能看到本方单位与已探测接触（推荐）。
- `--mode god`：裁判视角，可见全部阵营（复盘/导调用）。

## 前置条件

1. `Command.exe` 正在运行且已载入剧本。
2. 桥接 DLL 已注入：`python cmo_inject.py inject`（MCP 首次调用会自动注入）。
3. 安装前把 `cordis.patch.yml` 里的 `<CMO_BRIDGE_ROOT>` 换成本机仓库绝对路径；换机器后同样要改。

## 提供的工具

`cmo_scenario`、`cmo_status`、`cmo_situation`、`cmo_units`、`cmo_unit`、`cmo_contacts`、
`cmo_missions`、`cmo_order`、`cmo_time`、`cmo_events`、`cmo_alerts`、`cmo_pause`、`cmo_resume`、`cmo_lua`。

## 注意

- 游戏未运行时插件仍可加载，但工具调用会报「Command.exe is not running」。
- 指令遵循玩家语义：画航线、`launch=true` 起飞、只能指挥本方、只能打已探测目标。
