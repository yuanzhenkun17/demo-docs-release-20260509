# 满帮·Agent算法大赛 — 完整分析笔记

## 一、赛事总览

- **赛题**：在货运平台仿真环境中，设计一个具备自主决策能力的"司机找货Agent"
- **核心挑战**：不是单次接单率预测，而是在连续一个月仿真周期内的长期序列决策（接单/休息/空驶）
- **主办方**：满帮集团
- **赛程**：
  - 报名与组队：2026年4月29日 - 6月7日 12:00
  - 初赛阶段：2026年5月1日 - 6月7日 12:00
  - 复赛阶段：2026年6月8日 - 6月14日
  - 答辩与颁奖：2026年6月27日
- **组队**：每队≤4人，可跨校，需实名认证+学生认证
- **奖金**：一等奖10万、二等奖4万、三等奖3万、入围奖1000元/队
- **附加收益**：复赛前6名可获得满帮秋招终试直通/暑期实习机会

---

## 二、仿真机制详解

### 2.1 时间体系

- 仿真时间单位：**分钟**
- 仿真纪元起点：`2026-03-01 00:00:00`
- 墙钟时间用于展示，校验逻辑以分钟数为准
- 月度仿真总时长 = `simulation_duration_days × 24 × 60` 分钟

### 2.2 距离计算

- 使用 **Haversine 大圆距离**，地球半径 6371km
- 向量化实现（numpy），支持批量计算最近K条货源
- 涉及时间的距离换算规则：`minutes = max(1, ceil(d / speed * 60))`

### 2.3 三类动作详解

#### take_order（接单）
完整的接单流程分4个阶段：

1. **空驶到装货点 start**
   - 里程 = 当前位置到货源 start 的 Haversine 距离
   - 若 `d <= 1e-6` km（已在装货点）：空驶耗时 0 分钟
   - 若 `d > 1e-6` km：`minutes = max(1, ceil(d / speed * 60))`

2. **装货时间窗 load_time**
   - 若到达时刻晚于窗结束：接单失败（货源已从池中移除，不回池）
   - 若到达时刻早于窗开始：原地等待至窗开始
   - 若无 load_time 字段：无装货窗约束

3. **运输耗时**
   - 直接使用货源字段 `cost_time_minutes`（整数，含装卸+干线运输）

4. **仿真上界检查**
   - 动身前预估完单时刻，若超月度上界：`income_eligible=False`（不计收入）

#### wait（休息）
- `duration_minutes` 必须为正整数
- 位置不变，时间按参数推进
- 合并连续 wait 区间后用于休息类偏好判定

#### reposition（空驶）
- 指定目标经纬度
- 耗时 = `max(1, ceil(distance / speed * 60))`
- 零距离（d=0）仍计最少1分钟（与接单时空驶的零距离处理不同）

### 2.4 query_cargo 耗时规则

- 不改变司机位置，仅查询
- 返回最多最近100条
- 浏览耗时：`scan_minutes = ceil(n / cargo_view_batch_size)`（默认 batch_size=10）
- n=0 时耗时为0

### 2.5 货源生命周期

- 货源有 `create_time` 和 `remove_time`，由 CargoRepository 管理
- 两级池：pending（未上架）→ online（已上架）
- 按 create_time 排序，随仿真时间推进逐步上架
- 过期货源自动从 online 池移除
- 接单时货源直接从 online 池下架（remove_by_id），不回池

---

## 三、评测与评分

### 3.1 评测流程

```
main.py 仿真 → actions_*.jsonl → calc_monthly_income.py → monthly_income_202603.json
```

### 3.2 动作合法性校验（按司机隔离，失败不影响其他司机）

- **时间一致性**：`step_elapsed = query_scan_cost + action_exec_cost`，且相邻步时间连续
- **位置一致性**：wait 位置不变、reposition 终点匹配、take_order 终点=货源终点
- **耗时一致性**：reposition/take_order 的耗时必须与距离+速度计算结果一致
- **参数一致性**：动作参数、结果详情、原始货源数据必须互相匹配

### 3.3 收益公式

```
gross_income = Σ(成功接单的货源价格)    // 按 cargo_id 回查原始数据，price/100 换算为元
distance_km  = 空驶里程 + 成功接单干线里程
cost         = distance_km × cost_per_km
net_income   = gross_income - cost - preference_penalty
```

- 所有司机 cost_per_km 当前均为 1.5 元/km

### 3.4 综合得分

综合得分 = 净收益相关部分 + 个性化偏好相关部分

- 偏好罚分直接扣减 net_income
- 各子项权重以赛方正式评测文件为准

---

## 四、10个司机偏好规则完整清单

### D001 - 张三（深圳本地）
- `cost_per_km`: 1.5
- `initial_pos`: (22.54, 114.06)

| 规则 | 罚金/次 | 上限 |
|---|---|---|
| 每日连续熄火休息≥8小时 | 300 | 3000 |
| 禁接化工塑料/煤炭矿产 | 500 | 5000 |
| 深圳市范围内行驶与停车（22.42-22.89N, 113.74-114.66E） | 2000 | 2000 |

### D002 - 李四
- `cost_per_km`: 1.5
- `initial_pos`: (23.02, 113.75)

| 规则 | 罚金/次 | 上限 |
|---|---|---|
| 自然月至少4整天无成交接单 | 6000 | 6000 |
| 不接蔬菜 | 350 | 3500 |
| 每日连续停车歇脚≥4小时 | 200 | 6000 |

### D003 - 王五
- `cost_per_km`: 1.5
- `initial_pos`: (23.03, 113.12)

| 规则 | 罚金/次 | 上限 |
|---|---|---|
| 月度空驶赶路≤100km（超额按公里计） | 10/km | 2000 |
| 禁入圆区(23.30, 113.52)半径20km | 1000 | 10000 |
| 凌晨2-5点不接单不空驶 | 200 | 6000 |

### D004 - 赵六
- `cost_per_km`: 1.5
- `initial_pos`: (22.52, 113.39)

| 规则 | 罚金/次 | 上限 |
|---|---|---|
| 有接单则首单开工不晚于当日12:00 | 200 | 4000 |
| 同日接单≤3单（超出按单计罚） | 200 | 无上限 |
| 12-13点不接单不空驶 | 100 | 3000 |

### D005 - 钱七
- `cost_per_km`: 1.5
- `initial_pos`: (22.58, 113.08)

| 规则 | 罚金/次 | 上限 |
|---|---|---|
| 单笔装卸距离≤100km | 100 | 无上限 |
| 赴装货点空驶≤90km | 100 | 无上限 |
| 每日23-次日6不接单不空驶 | 200 | 6000 |

### D006 - 孙八
- `cost_per_km`: 1.5
- `initial_pos`: (23.11, 114.42)

| 规则 | 罚金/次 | 上限 |
|---|---|---|
| 每日连续停车休息≥5小时 | 200 | 6000 |
| 不接鲜活水产品 | 400 | 4000 |
| 单笔装卸距离≤150km | 250 | 3000 |
| 每月至少2整天不接单且不外跑 | 3000 | 3000 |

### D007 - 周九
- `cost_per_km`: 1.5
- `initial_pos`: (23.05, 112.46)

| 规则 | 罚金/次 | 上限 |
|---|---|---|
| 每日23-次日4不接单不空驶 | 500 | 15000 |
| 不接机械设备 | 280 | 2800 |
| 单笔装卸距离≤180km | 200 | 2400 |
| 自然月至少放空一整天不接单 | 800 | 800 |

### D008 - 吴十
- `cost_per_km`: 1.5
- `initial_pos`: (22.27, 113.58)

| 规则 | 罚金/次 | 上限 |
|---|---|---|
| 自然月至少2天完全歇着 | 1500 | 1500 |
| 平日连续停车休息≥4小时 | 400 | 12000 |
| 尽量不拉食品饮料 | 200 | 2000 |
| 赴装货点空驶≤50km | 100 | 2000 |

### D009 - 郑一
- `cost_per_km`: 1.5
- `initial_pos`: (23.12, 113.28)

| 规则 | 罚金/次 | 上限 |
|---|---|---|
| 临时约定熟货240646（3/1-3/3窗内必接） | 10000 | 10000 |
| 每日23点前到家(23.12,113.28)1km内且夜间不接单不空驶 | 900 | 27000 |
| 不接快递快运搬家 | 350 | 3500 |

### D010 - 冯二
- `cost_per_km`: 1.5
- `initial_pos`: (23.19, 113.36)

| 规则 | 罚金/次 | 上限 |
|---|---|---|
| 家事(3/10 10:00-3/13 22:00)：接配偶→回家→不出车；不在家每分钟罚5元+不合格罚9000 | 9000 | 无上限 |
| 月度至少5日到访指定点(23.13,113.26)半径1km | 3000 | 3000 |
| 每日连续停车休息≥3小时 | 300 | 6000 |
| 尽量不拉服饰纺织皮革 | 240 | 2400 |

**D010家事详细逻辑**：
1. 需在 3/10 10:00 后先到 (23.21, 113.37) 接配偶（原地wait≥10分钟）
2. 再到 (23.19, 113.36) 老家
3. 顺序必须正确（先接后回家）
4. 72h窗口内每分钟不在家罚5元，上不封顶
5. 未接配偶、完全未到家、提前离家，满足任一项额外罚9000

---

## 五、代码架构详解

### 5.1 依赖方向

```
simkit/  ←  agent/  ←  server/
```

- `simkit/`：纯函数+数据结构，不依赖 agent 和 server
- `agent/`：只依赖 simkit.ports 协议，不依赖 server 实现
- `server/`：组装 simkit + agent，驱动仿真主循环

### 5.2 simkit/ 核心模块

#### ports.py — 协议接口
```python
class AgentDecisionPort(Protocol):
    def decide(self, driver_id: str) -> dict[str, Any]: ...

class SimulationApiPort(Protocol):
    def get_driver_status(self, driver_id: str) -> dict[str, Any]: ...
    def query_cargo(self, driver_id: str, latitude: float, longitude: float) -> dict[str, Any]: ...
    def query_decision_history(self, driver_id: str, step: int) -> dict[str, Any]: ...
    def model_chat_completion(self, payload: dict[str, Any]) -> dict[str, Any]: ...
```

#### cargo_repository.py — 货源仓库
- 启动时载入全量 JSONL，按 create_time 排序
- 两级池：pending（未上架）→ online（已上架）
- `nearest_pickup_km(lat, lng, current_time, k)`: numpy 向量化 Haversine + argpartition 取最近K条
- `sync_time_minutes()`: 推进时间，触发上架和过期下架
- `remove_by_id()`: 接单时从 online 池移除

#### driver_state_manager.py — 司机状态
- 管理司机基础信息（位置、偏好、已完成单数）
- 偏好时间窗过滤：根据当前仿真墙钟，只返回 `start_time ≤ now ≤ end_time` 的偏好
- 禁止同时操作多个司机（`ensure_active_driver` 校验）
- 已接单的 cargo_id 不能重复接（`_taken_cargo_ids` 去重）

#### simulation_actions.py — 动作纯函数
- `query_cargo()`: 委托 CargoRepository 查询
- `apply_cargo_query_scan_cost()`: 施加浏览耗时
- `take_order()`: 完整的接单逻辑（空驶→装货窗等待→干线→到卸货点）
- `wait()`: 推进时间
- `reposition()`: 空驶到目标点
- `haversine_km()`: 标量版 Haversine
- `distance_to_minutes()`: 距离转分钟（ceiling取整，最少1分钟）

### 5.3 server/bench/ 核心模块

#### evaluation_runner.py — 评测入口
- 加载配置 → 创建 CargoRepository + DriverStateManager + ModelGatewayClient
- 调用 `build_embedded_agent_decision_engine()` 组装 agent
- 创建 SimulationOrchestrator 并运行
- finally 中关闭 model_gateway

#### simulation_orchestrator.py — 仿真主循环
- 对每个司机独立运行（每个司机开始前 reload 数据和状态）
- 每步循环：`call agent → 计算 query_scan_cost → apply action → 记录结果`
- step 推进直到：达到 max_steps 或 司机时间超月度上界 或 货源池为空
- 输出 `actions_202603_{driver_id}_{timestamp}.jsonl`
- 输出 `run_summary_202603.json`
- 运行前将旧结果归档到 `results/history/`

#### embedded_agent.py — 适配层
- `EmbeddedDecisionEnvironment` 实现 `SimulationApiPort` 协议
- `query_cargo` 中自动施加 scan_cost（agent 无需关心）
- `query_decision_history` 从内存 session_actions 读取（不读磁盘）
- `model_chat_completion` 调用模型网关并自动累计 token 用量
- `EmbeddedAgentDecisionEngine` 包装 ModelDecisionService，每次 decide 前重置 token 计数，执行后强制覆盖 model_usage（防止选手侧篡改）

#### model_gateway_client.py — 模型网关
- 封装 requests.Session，发送 OpenAI 兼容的 Chat Completions 请求
- 支持自定义 api_url、api_key、model_name、timeout
- trust_env=False 避免代理干扰

#### settings.py — 配置加载
- 数据路径相对于 `demo/server/`
- 结果/日志路径相对于 `demo/`（与 server 平级）
- API Key 优先级：环境变量 `DASHSCOPE_API_KEY` > `TIANCHI_MODEL_API_KEY` > config.json
- 默认配置：`qwen3.5-flash`，60km/h，max_steps=20000，simulation_duration_days=1

### 5.4 agent/ — 选手实现（当前默认示例）

#### model_decision_service.py
```python
class ModelDecisionService:
    def decide(self, driver_id: str) -> dict:
        status = self._api.get_driver_status(driver_id)
        cargo_resp = self._api.query_cargo(driver_id, lat, lng)
        items = cargo_resp["items"][:20]  # 只取前20条
        prompt = self._build_prompt(driver_id, status, items)
        model_resp = self._api.model_chat_completion({...})
        return self._parse_action(model_resp)
```

**当前示例的问题**：
- 只取前20条货源，未做筛选和排序
- 未利用 query_decision_history 查看历史
- 未理解司机偏好的语义（仅仅把偏好文本作为状态返回，但 prompt 中没有包含偏好信息）
- prompt 中缺少偏好文本，模型无法做出满足偏好的决策
- 无长期规划（如月度休息天数统计、回家计划等）
- system prompt 只有基本的动作格式要求，缺乏策略指导

#### 选手需要提交的内容

**初赛**：`agent/` + `results/`
**复赛**：仅 `agent/`（results 由赛方生成）

提交格式：ZIP 压缩包，根目录为 `demo/`

---

## 六、配置文件说明

### config.example.json 默认值

```json
{
  "cargo_dataset_path": "data/cargo_dataset.jsonl",
  "drivers_path": "data/drivers.json",
  "reposition_speed_km_per_hour": 60.0,
  "model_api_url": "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
  "model_api_key": "",
  "model_name": "qwen3.5-flash",
  "model_timeout_seconds": 60,
  "results_dir": "results",
  "log_dir": "results/logs",
  "simulation_max_steps": 20000,
  "simulation_duration_days": 1
}
```

注意：默认 `simulation_duration_days: 1`，正式评测时应为31天。

---

## 七、约束与限制

### 公平性约束
- 复赛总仿真运行时长 ≤ 4小时
- 每个司机 Token 消耗 ≤ 500万
- 单次决策响应有耗时上限

### 信息获取约束
- **禁止**直接读取 `cargo_dataset.jsonl`、`drivers.json` 等原始数据文件
- **必须**仅通过 `SimulationApiPort` 接口获取信息
- **禁止**在决策代码中硬编码偏好规则（如为某 driver_id 写死 if/else）

### 模型配置灵活性
- 可以替换模型网关（非 OpenAI 兼容接口需附说明文档）
- API Key 推荐通过环境变量注入，避免写入文件

---

## 八、运行流程

```bash
# 1. 安装依赖
cd demo/server
pip install -r requirements.txt

# 2. 配置
cp config/config.example.json config/config.json
# 编辑 config.json 或设置 DASHSCOPE_API_KEY 环境变量

# 3. 运行仿真
python main.py

# 4. 计算收益
cd ..
python calc_monthly_income.py
```

产物：
- `demo/results/actions_202603_{driver_id}_{timestamp}.jsonl` — 每步动作记录
- `demo/results/run_summary_202603.json` — 仿真汇总
- `demo/results/monthly_income_202603.json` — 收益与偏好校验结果

---

## 九、偏好规则的实现机制

### 数据存储
- 每条偏好包含：`content`（文本）、`start_time`/`end_time`（有效时间窗）、`penalty_amount`（单次罚金）、`penalty_cap`（上限）
- 存储在 `drivers.json` 的 `preferences` 数组中

### 运行时可见性
- `DriverStateManager.get_driver_status()` 根据当前仿真墙钟过滤偏好
- 只有在时间窗内的偏好才会返回给 agent
- 这意味着某些偏好（如D009的熟货、D010的家事）只在特定时间段可见

### 赛后校验
- `calc_monthly_income.py` 中有每个司机的硬编码 Calculator 类
- 每个 Calculator 实现了对应偏好的罚分计算逻辑
- 偏好规则变更时，赛方会同步更新 Calculator 实现

---

## 十、关键设计决策与注意事项

1. **按司机独立仿真**：每个司机从初始状态开始独立运行一个月，互不影响
2. **货源不可逆消耗**：接单后货源从池中移除，不回池（即使失败也不回池）
3. **接单失败的处理**：货源码失效或超装货窗时，消耗1分钟但不推进位置
4. **查询耗时计入仿真**：query_cargo 的浏览耗时会计入仿真时间，因此不能无节制查询
5. **Token统计由服务端强制覆盖**：选手无法篡改 token 用量
6. **动作日志落盘**：每步结果实时追加到内存列表，仿真结束后一次性写盘
7. **偏好规则的复杂性梯度**：从简单（D005单笔限制）到复杂（D010家事多阶段事件），考察不同层次的规划能力

---

## 十一、改进方向提示

基于对默认 agent 的分析，以下是可能的改进方向：

1. **偏好感知**：将 `get_driver_status` 返回的 `preferences` 文本纳入 prompt
2. **历史利用**：使用 `query_decision_history` 追踪已完成单数、累计休息、位置轨迹
3. **货源筛选**：不只取前20条，而是按距离、价格、时间窗、偏好匹配度综合排序
4. **长期规划**：维护月度统计（已完成单数、休息天数、空驶里程等），根据偏好约束动态调整策略
5. **多步推理**：不只考虑当前一步的收益，而是预估后续机会（如空驶到货源密集区等待）
6. **时间窗管理**：识别夜间、用餐时间等约束，主动规划休息时段
7. **偏好硬约束 vs 软约束**：区分必须满足的硬约束和尽量满足的软约束，在收益与罚分间权衡
8. **reposition 策略**：不只被动接单，主动空驶到货源更好的区域
