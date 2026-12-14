<div align="center">

# ⚡ Volt-Toy 电击群友 ⚡

用指令电群友的群聊玩具：电压、电量、度数记账，带连击、暴击与供电局文案。

<p>
    <img src="https://img.shields.io/badge/python-3.12+-blue?style=flat-square&logo=python&logoColor=white" alt="python">
    <img src="https://img.shields.io/badge/nonebot-2.5+-red?style=flat-square" alt="nonebot">
    <img src="https://img.shields.io/badge/AstrBot-4.5%2B-6f42c1?style=flat-square" alt="astrbot">
    <img src="https://img.shields.io/badge/license-MIT-green?style=flat-square" alt="license">
</p>

</div>

## 📖 介绍

群里发一句 `/电 @某人`，对方就被电一下：一次同时掷出电压（V）与电量（Ah），按 **度（kWh）** 累计，顺手折算电费。被电的人有次数、失败数、单次峰值与总用电量，群里有四张榜单。

- **一次电击三个数**：电压、电量、用电度数；统计只认度数
- **反噬**：主动电别人默认有 1% 概率电到自己，触发时使用自己的头像，有独立统计
- **供电局日报**：查今日实时、昨日头条、荣誉榜和六时段用电分布，按群订阅，默认不推送
- **场景文案**：共 390 条，其中 61 条专门写反噬。同日再次普通反噬、雷击暴击同时反噬都有独立对白；同群同类尽量避开最近 5 条
- **档位**：静电 → 家用 → 工业 → 高压 → 雷击，连击与暴击会升档
- **特效头像**：成功电击后可附带原头像电击滤镜；雷击档可发动态 GIF，特效可在配置中关闭
- **风控**：单目标每日上限、施电过载跳闸、免电名单、群内启停
- **失败也记账**：超出每日上限不拒绝，只记一次「失败」，电量不再增加
- **两套框架**：NoneBot2 与 AstrBot 共用同一份数据格式与文案

## 💿 安装

<details>
<summary>NoneBot2</summary>

推荐用 nb-cli 安装，插件已上架 [NoneBot 商店](https://nonebot.dev/store/plugins)：

```bash
nb plugin install nonebot-plugin-volt-toy
```

或者直接用包管理器：

```bash
pip install nonebot-plugin-volt-toy
```

然后在 `pyproject.toml` 中确认插件已启用：

```toml
[tool.nonebot]
plugins = ["nonebot_plugin_volt_toy"]
```

依赖 `nonebot-plugin-alconna`、`nonebot-plugin-uninfo`、`nonebot-plugin-localstore` 与 `Pillow`，会随插件自动安装。

</details>

<details>
<summary>AstrBot</summary>

仓库根目录同时是 AstrBot 插件，二选一：

- 在 AstrBot WebUI 的插件市场搜索「Volt-Toy」安装
- 或把仓库克隆到 `data/plugins/`：

```bash
cd AstrBot/data/plugins
git clone https://github.com/Funny1Potato/Volt-Toy
```

无需手动安装依赖；插件依赖在 `requirements.txt` 中声明，由 AstrBot 安装流程处理。

</details>

## 🎉 使用

| 指令 | 别名 | 说明 |
| --- | --- | --- |
| `zap [@目标]` | `电` `电击` `雷` | 电目标；引用回复时电被回复的人；都没有则电自己（0.8 倍） |
| `zapkwh` | `度数榜` `电费榜` | 累计度数 TOP5，附折算电费 |
| `zaptop` | `被电榜` | 被电次数 TOP5，括号里是失败数 |
| `zapmax` | `峰值榜` | 单次最高度数 TOP5 |
| `zapking` | `电王榜` | 施电次数 + 首电加权 |
| `zapinfo [@目标]` | `电档` | 个人用电档案，含累计、今日反噬次数 |
| `zapdaily` | `用电日报` `电击日报` `供电日报` | 昨日完整日报（群聊） |
| `zaptoday` | `今日用电` | 本群今日实时日报 |
| `zapdaily 状态` | `用电日报 状态` | 查看本群推送开关和时间 |
| `zapdaily 开启` / `zapdaily 关闭` | `用电日报 开启` / `用电日报 关闭` | 管理员设置本群推送，优先于全局默认 |
| `zapclear [@目标]` | — | 清除记录（管理员） |
| `zapnodo [@目标]` | `绝缘` | 免电名单开关（管理员） |
| `zapon` / `zapoff` | — | 群内启停（管理员） |

NoneBot 默认只响应 `/` 开头的消息；AstrBot 的前缀以它自己的配置为准。

> 电击是群里的虚拟玩法，数值与电费都是文案效果，不涉及任何真实惩罚。

## ⚙️ 配置

NoneBot 在 `.env` 或 `.env.prod` 中配置（均可选，默认值即可开箱使用）；AstrBot 在 WebUI 的插件配置页调整，字段一一对应。

```env
VOLT_RECEIVE_CAP=25        # 单目标每日受电上限，0 = 不限；超出只记失败不加电量
VOLT_OVERLOAD_WINDOW=60    # 过载统计窗口（秒）
VOLT_OVERLOAD_THRESHOLD=10 # 窗口内最多施电次数，达到即跳闸
VOLT_OVERLOAD_BAN=300      # 跳闸时长（秒）

VOLT_DAILY_QUOTA=0         # 每日施电额度，0 = 不限
VOLT_COOLDOWN=0            # 同一目标冷却秒数，0 = 关闭

VOLT_BACKFIRE_PROB=0.01    # 电别人时反噬概率：0 关闭，1 必定反噬
VOLT_DAILY_REPORT=false    # 群聊默认是否主动推送；不影响手动查报
VOLT_DAILY_REPORT_TIME=08:00 # 服务器本地时间，24 小时制 HH:MM
VOLT_REPORT_RETENTION=30   # 保留最近 30 个完整自然日，范围 1–36500

VOLT_CRIT_PROB=0.15        # 暴击概率
VOLT_SELF_EFFICIENCY=0.8   # 电自己的效率倍率
VOLT_PRICE_PER_KWH=0.55    # 电价（元/度），只影响展示

VOLT_IS_LOG=false          # 是否写逐条审计日志
VOLT_GROUP_DEFAULT=true    # 新群默认启用
VOLT_WHITELIST=[]          # 免电名单初始值
VOLT_SHOW_AVATAR=true      # 成功施电后附被电者头像（仅 QQ 系平台）
VOLT_AVATAR_CACHE=true     # 缓存头像原图，减少下载并容忍临时网络失败
VOLT_AVATAR_EFFECT=true    # 给头像添加电击特效
VOLT_AVATAR_EFFECT_GIF=true # 雷击档使用动态 GIF；关闭后雷击档仍发静态特效图
```

### 反噬与场景文案

`/电 @群友` 或回复其他群友时，通过原有规则检查后独立判定一次反噬。概率用 **0–1 的小数**：默认 `0.01` 是 1%，不是 `1`。电机器人、主动自电、已被拦截或原目标已达上限时不抽。原目标超限仍沿用原来的失败记账规则。

- 反噬时原目标不记次数、不加连击、不进入冷却。发起者按自己的连击、完整电量结算一次，可能暴击或雷击；头像、受电次数、峰值和度数都归发起者，不加施电战绩、不占首电。
- 若发起者本人免电、冷却中或受电达上限，线路跳闸，双方均不受电，不增加反噬计数。两种情况都消耗本次对外额度并参与过载判定。
- 同一自然日内，收到电击后 60 秒内首次反电、双方互电合计达到 4 次、凌晨 00:00–05:59 出现高压或雷击，都有专属文案。全部本地生成，不需要 API 密钥。

### 用电日报

群里先用 `/今日用电` 看效果，第二天用 `/用电日报` 看昨日封版。按实际受电统计成功次数、度数、虚拟电费、反噬和每 4 小时的分布；供电劳模仅统计成功电到别人的次数，其余奖项按受电者统计，没有达成的奖项不展示。头条优先选雷击或暴击反噬，也会报道互电、反复跳闸、快速回电、深夜高档和单次峰值。

[查看群聊抄表单样张（模拟数据）](https://github.com/Funny1Potato/Volt-Toy/blob/main/assets/previews/daily.png)

- **默认不打扰群聊**。管理员发送 `/用电日报 开启` 后按群记住设置，`/用电日报 关闭` 只关推送。NoneBot 沿用群主、管理员和超级用户权限，AstrBot 以 `event.is_admin()` 为准。主动消息需要平台支持；AstrBot 的 QQ 官方适配器仅提供手动查报。
- 服务器按本地自然日统计，每天默认 08:00 起检查昨日公报。昨日无成功记录的群不推送。`/zapoff` 暂停推送但保留订阅，`/用电日报 状态` 会显示暂停原因；`/zapon` 恢复。当日错过时间会补检，不补更早的日报。
- 定时推送只在确认未发出时重试（例如发送前机器人离线，5 分钟后再试）。若平台可能已收到消息但回执超时或连接中断，不再补发文字，重启后也不会重推同一期。此时可用 `/用电日报` 手动查询。
- 日报是一张群聊抄表单。机械表窗显示本群当天的虚拟用电量，浅色滚轮为小数位；分时曲线显示每 4 小时的成功次数，铜色圆点标出高峰。今日实时单盖「已抄表」章，昨日单盖「已结算」章。
- 图片由 Pillow 在本地绘制，优先使用系统中文黑体。Linux 容器建议安装 `fonts-noto-cjk`；也可在**进程环境变量** `VOLT_REPORT_FONT` 指定中文字体文件（`.ttf` / `.ttc` / `.otf`）。头像复用原图缓存，关闭 `VOLT_SHOW_AVATAR` 后不下载头像，改用闪电占位。图片渲染失败自动发文字。

### 档位与数值

| 档位 | 度数 | 电压 | 大致相当于 |
| --- | --- | --- | --- |
| 静电 | 0.01–0.05 | 120–180V | 手机充电 1% |
| 家用 | 0.05–0.15 | 180–240V | 电饭煲保温一小时 |
| 工业 | 0.15–0.35 | 240–380V | 洗衣机洗一桶 |
| 高压 | 0.35–0.80 | 380–800V | 空调开一小时 |
| 雷击 | 0.80–2.60 | 800–1000V | 电动车充满一次 |

同一目标 10 分钟内连续受电会累积连击并升档；暴击再升一档，最高到雷击。

### 电击特效

成功施电后，被电者的头像会被套上一层电击滤镜：电弧带白芯、多层光晕，档位越高电弧越粗越密，高压与雷击档还有 RGB 色散。雷击档默认发三帧动态 GIF，其余档位为静态图。

<details>
<summary>点开看五个档位的实际效果</summary>

<table>
  <tr>
    <td align="center" width="16%"><img src="assets/previews/静电.png" width="140" alt="静电"><br><sub>静电</sub></td>
    <td align="center" width="16%"><img src="assets/previews/家用.png" width="140" alt="家用"><br><sub>家用</sub></td>
    <td align="center" width="16%"><img src="assets/previews/工业.png" width="140" alt="工业"><br><sub>工业</sub></td>
    <td align="center" width="16%"><img src="assets/previews/高压.png" width="140" alt="高压"><br><sub>高压</sub></td>
    <td align="center" width="16%"><img src="assets/previews/雷击.png" width="140" alt="雷击"><br><sub>雷击（静态帧）</sub></td>
    <td align="center" width="20%"><img src="assets/previews/雷击.gif" width="140" alt="雷击 GIF"><br><sub>雷击（动态 GIF）</sub></td>
  </tr>
</table>

</details>

渲染在本地完成，不依赖外部服务；取头像失败且无可用缓存时回退纯文本，特效渲染失败时回退原头像，不会吞掉结算结果。想关掉特效：`VOLT_AVATAR_EFFECT=false`；只关 GIF 保留静态图：`VOLT_AVATAR_EFFECT_GIF=false`。

双端默认缓存头像**原图**：1 小时内直接复用，之后按需刷新；刷新失败时允许沿用下载时间距今不超过 24 小时的旧图，30 秒内不重复请求失败的头像。同一头像的并发下载会合并，缓存最多 128 项、原图总计 32 MiB、单图 5 MiB，按 LRU 淘汰；只接受可校验的图片。缓存同时保留在内存与平台规定的目录中，重启后可继续复用；不缓存电击特效成品，磁盘读写在线程中完成，写入采用临时文件原子替换，过期文件在访问/写入缓存时惰性清理。缓存目录不可读写时退回内存缓存，不影响结算。首次下载失败仍可能只有文字；正常刷新成功时，换头像最多延迟 1 小时更新。设置 `VOLT_AVATAR_CACHE=false` 可禁用缓存（AstrBot 在插件配置中关闭 `volt_avatar_cache`）。

## 🗃 数据

| 文件 | 内容 |
| --- | --- |
| `zap.json` | 永久总账、当日摘要、封版日报和推送设置（同一文件原子写） |
| `zap_log.jsonl` | 逐条审计日志（`VOLT_IS_LOG=true` 时） |
| `zap_whitelist.json` | 免电名单 |

NoneBot 账本存于 localstore 插件数据目录，头像缓存使用 `get_plugin_cache_dir() / "avatars"`（遵循 localstore 的路径配置，不硬编码根目录）；AstrBot 账本存于 `data/plugin_data/astrbot_plugin_volt_toy/`，头像缓存存于其下的 `cache/avatars/`。两边账本格式一致，但会话键及投递路由不同，不要让两个实例同时写一份账本。缓存可直接删除，随后自动重新下载。

**从 0.3.0 升级至 0.3.1**：无需迁移账本或重新订阅。已有日报按原统计数据生成新版抄表单，保留原有的推送去重标记。

**从 0.2.x 升级**：保留原群账本和榜单，新增的反噬计数和日报从升级后开始，不回读历史日志。NoneBot 旧群键不变，私聊改为按机器人隔离；为避免把同号群记录当作私聊，旧的混合键不会自动迁入新私聊。日报只保存计数、参与者标识与昵称、互动摘要、候选事件和订阅所需地址，不保存群消息原文。跨日封版后用成报替换当日摘要。清档作用于个人总账，不追溯改写群日报；日报到期后自动清理，不影响总榜。

## 💡 说明

- 电自己按 0.8 倍结算，且不占每日额度。
- 榜单只统计成功施电；失败记录保留在账本与日志里，不进电王榜。

## 开发与回归测试

```bash
python -m pip install -e ".[dev]"
python -m pytest
```

测试不联网，账本和持久缓存均使用临时目录，不会修改实际群数据。覆盖反噬概率边界与保护、并发记账、跨日封版、重启去重、日报权限和图片回退、五档头像与缓存。NoneBot 使用独立子进程运行真实 OneBot 指令事件链；AstrBot 使用 SDK 边界桩验证适配逻辑，不替代真实 AstrBot 环境的上线验证。CI 构建前自动运行这些测试。

## 📄 许可

MIT © [Funny1Potato](https://github.com/Funny1Potato)
