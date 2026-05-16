"""模型决策服务：依赖 `simkit.ports.SimulationApiPort`，由评测进程注入具体环境。"""

from __future__ import annotations

import json
import logging

from typing import Any

from simkit.ports import SimulationApiPort

_SIM_DAYS_TOTAL = 31
_MINUTES_PER_DAY = 1440
_CARGO_TOP_N = 20


class ModelDecisionService:
    """基于大模型的单步决策：拉取状态与候选货源，请求补全并解析为结构化动作。"""

    def __init__(self, api: SimulationApiPort) -> None:
        self._api = api
        self._logger = logging.getLogger("agent.decision_service")

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------

    def decide(self, driver_id: str) -> dict[str, Any]:
        # 1. 获取司机状态
        status = self._api.get_driver_status(driver_id)
        lat = float(status["current_lat"])
        lng = float(status["current_lng"])
        sim_minutes = int(status.get("simulation_progress_minutes", 0))
        preferences = status.get("preferences") or []

        # 2. 获取历史步骤
        hist_resp = self._api.query_decision_history(driver_id, -1)
        records = hist_resp.get("records") or []

        # 3. 查询候选货源
        cargo_resp = self._api.query_cargo(driver_id=driver_id, latitude=lat, longitude=lng)
        items = cargo_resp.get("items", [])

        self._logger.info(
            "decision input driver_id=%s day=%s time_min=%s loc=(%.5f,%.5f) cargo_items=%s history_steps=%s",
            driver_id,
            sim_minutes // _MINUTES_PER_DAY + 1,
            sim_minutes,
            lat,
            lng,
            len(items),
            len(records),
        )

        # 4. 汇总历史统计
        daily_summary, aggregate, today = self._summarize_daily(records, sim_minutes)

        # 5. 构建 prompt
        system = self._build_system_prompt(preferences)
        user = self._build_user_prompt(
            driver_id=driver_id,
            status=status,
            sim_minutes=sim_minutes,
            items=items,
            daily_summary=daily_summary,
            aggregate=aggregate,
            today=today,
            preferences=preferences,
        )

        # 6. 调用模型
        model_resp = self._api.model_chat_completion(
            {
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "response_format": {"type": "json_object"},
            }
        )

        # 7. 解析动作
        action = self._parse_action(model_resp)
        self._logger.info(
            "decision output driver_id=%s action=%s params=%s",
            driver_id,
            action.get("action"),
            action.get("params"),
        )
        return action

    # ------------------------------------------------------------------
    # 历史汇总：Level 3 按日统计
    # ------------------------------------------------------------------

    def _summarize_daily(
        self, records: list[dict[str, Any]], sim_minutes: int
    ) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
        """从历史步骤记录中按自然日汇总统计。"""
        if not records:
            return [], {"total_orders": 0, "total_deadhead_km": 0.0}, {"orders_today": 0, "rest_minutes_today": 0, "longest_rest_today": 0}

        current_day = sim_minutes // _MINUTES_PER_DAY
        days_map: dict[int, dict[str, Any]] = {}

        for rec in records:
            step_end = int(rec.get("result", {}).get("simulation_progress_minutes", 0))
            step_elapsed = int(rec.get("step_elapsed_minutes", 0))
            step_start = step_end - step_elapsed
            query_cost = int(rec.get("query_scan_cost_minutes", 0))
            action_start = step_start + query_cost
            action_name = str(rec.get("action", {}).get("action", "")).strip().lower()
            result = rec.get("result", {}) or {}

            day = step_end // _MINUTES_PER_DAY

            if day not in days_map:
                days_map[day] = {
                    "day": day + 1,
                    "orders": 0,
                    "rest_minutes": 0,
                    "rest_intervals": [],
                    "deadhead_km": 0.0,
                    "worked": False,
                }

            ds = days_map[day]

            if action_name == "take_order" and bool(result.get("accepted", False)):
                ds["orders"] += 1
                ds["worked"] = True
                ds["deadhead_km"] += float(result.get("pickup_deadhead_km", 0.0) or 0.0)
            elif action_name == "reposition":
                ds["worked"] = True
                ds["deadhead_km"] += float(result.get("distance_km", 0.0) or 0.0)
            elif action_name == "wait":
                duration = int((rec.get("action", {}).get("params", {}) or {}).get("duration_minutes", 0))
                if duration > 0:
                    day_start = day * _MINUTES_PER_DAY
                    day_end = day_start + _MINUTES_PER_DAY
                    seg_start = max(action_start, day_start)
                    seg_end = min(step_end, day_end)
                    if seg_end > seg_start:
                        ds["rest_minutes"] += seg_end - seg_start
                        ds["rest_intervals"].append((seg_start, seg_end))

        # 计算每日最长连续休息（合并相邻区间）
        for day, ds in days_map.items():
            ds["longest_rest"] = self._merge_longest_rest(ds.pop("rest_intervals"))
            ds["deadhead_km"] = round(ds["deadhead_km"], 2)

        daily_list = [days_map[d] for d in sorted(days_map.keys())]

        # 今日统计
        today_ds = days_map.get(current_day, {})
        today = {
            "orders_today": today_ds.get("orders", 0),
            "rest_minutes_today": today_ds.get("rest_minutes", 0),
            "longest_rest_today": today_ds.get("longest_rest", 0),
        }

        # 累计统计
        aggregate = {
            "total_orders": sum(d["orders"] for d in days_map.values()),
            "total_deadhead_km": round(sum(d["deadhead_km"] for d in days_map.values()), 2),
        }

        return daily_list, aggregate, today

    @staticmethod
    def _merge_longest_rest(intervals: list[tuple[int, int]]) -> int:
        if not intervals:
            return 0
        intervals.sort()
        merged: list[tuple[int, int]] = []
        for s, e in intervals:
            if not merged or s > merged[-1][1]:
                merged.append((s, e))
            else:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
        return max(e - s for s, e in merged)

    # ------------------------------------------------------------------
    # System Prompt：Level C 偏好感知策略
    # ------------------------------------------------------------------

    def _build_system_prompt(self, preferences: list[Any]) -> str:
        pref_text = self._format_preferences(preferences)

        parts = [
            "你是一个货运司机智能体，在仿真货运平台中自主决策。你的目标是在一个自然月（31天）内最大化净收益（总收入 - 里程成本 - 偏好罚分）。",
            "",
            "## 可用动作",
            "- take_order：接单。params: {\"cargo_id\": \"<货源ID>\"}",
            "- wait：原地休息。params: {\"duration_minutes\": <正整数, 建议≥60>}",
            "- reposition：空驶到指定坐标。params: {\"latitude\": <数值>, \"longitude\": <数值>}",
            "",
            "## 关键机制",
            "- query_cargo 返回距你当前位置最近的货源列表（按距离排序），不保证全部适合你",
            "- 接单后仿真时间会直接推进到卸货完成，后续决策在卸货地位置进行",
            "- 接单全流程：空驶到装货地 → 等待装货时间窗 → 干线运输 → 到达卸货地",
            "- 如果到达时装货窗已结束，接单失败且货源不再可用",
            "- 预估完单时刻超过当月仿真上界的订单不会产生收入（income_eligible=false）",
            "- 等待（wait）是满足每日休息时长要求的唯一方式",
            "- 空驶（reposition）会产生里程成本但不产生收入，谨慎使用",
        ]

        if pref_text:
            parts.extend([
                "",
                "## 你的偏好规则（必须严格遵守）",
                "以下是平台记录的你的个人偏好与约束。违反将导致罚分，直接扣减净收益：",
                pref_text,
            ])

        parts.extend([
            "",
            "## 决策原则",
            "- 优先满足偏好的硬性约束（每日休息时长、禁入区域、品类禁忌、夜间不工作等）",
            "- 在不违规的前提下追求高收益订单",
            "- 优先接卸货地在货源密集区（广州白云、佛山南海/顺德、深圳宝安/龙岗、东莞）的订单，方便卸货后继续接单",
            "- 如果当前位置连续查询都没有合适货源，考虑空驶到货源密集区",
            "- 利用夜间或低谷时段安排长休息，既满足休息要求又不耽误白天赚钱",
            "- 注意累计空驶里程，不要频繁空驶",
            "",
            "## 输出格式",
            "仅输出一个 JSON 对象，格式：{\"action\":\"take_order|reposition|wait\",\"params\":{...}}",
            "禁止输出 markdown、解释或任何额外文本。",
        ])

        return "\n".join(parts)

    @staticmethod
    def _format_preferences(preferences: list[Any]) -> str:
        if not preferences:
            return ""
        lines: list[str] = []
        for i, p in enumerate(preferences, 1):
            if isinstance(p, str):
                lines.append(f"{i}. {p.strip()}")
            elif isinstance(p, dict):
                content = str(p.get("content", "") or p.get("text", "")).strip()
                if content:
                    lines.append(f"{i}. {content}")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # User Prompt：完整决策上下文
    # ------------------------------------------------------------------

    def _build_user_prompt(
        self,
        driver_id: str,
        status: dict[str, Any],
        sim_minutes: int,
        items: list[dict[str, Any]],
        daily_summary: list[dict[str, Any]],
        aggregate: dict[str, Any],
        today: dict[str, Any],
        preferences: list[Any],
    ) -> str:
        current_day = sim_minutes // _MINUTES_PER_DAY + 1
        hour_of_day = (sim_minutes % _MINUTES_PER_DAY) // 60
        minute_of_hour = sim_minutes % 60
        days_remaining = _SIM_DAYS_TOTAL - current_day

        # 当前状态
        current_state = {
            "driver_id": driver_id,
            "simulation_time": f"第{current_day}天 {hour_of_day:02d}:{minute_of_hour:02d}",
            "day_of_month": current_day,
            "days_remaining": days_remaining,
            "current_position": {
                "lat": float(status.get("current_lat", 0)),
                "lng": float(status.get("current_lng", 0)),
            },
            "truck_length": status.get("truck_length", ""),
            "completed_order_count": int(status.get("completed_order_count", 0)),
        }

        # 近7天摘要
        recent_days = daily_summary[-7:] if len(daily_summary) > 7 else daily_summary

        # 货源候选（增强信息）
        cargo_list = self._build_cargo_list(items)

        # 决策提示
        guidance = self._build_guidance(current_day, today, aggregate, preferences)

        context = {
            "current_state": current_state,
            "daily_summary_recent": recent_days,
            "aggregate": aggregate,
            "today_progress": today,
            "cargo_candidates": cargo_list,
            "decision_guidance": guidance,
        }

        return json.dumps(context, ensure_ascii=False)

    def _build_cargo_list(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        cargo_list: list[dict[str, Any]] = []
        for item in items[:_CARGO_TOP_N]:
            cargo = item.get("cargo", {})
            start = cargo.get("start", {}) or {}
            end = cargo.get("end", {}) or {}
            cargo_list.append({
                "cargo_id": cargo.get("cargo_id"),
                "cargo_name": cargo.get("cargo_name", ""),
                "price_yuan": cargo.get("price"),
                "distance_pickup_km": item.get("distance_km"),
                "cost_time_minutes": cargo.get("cost_time_minutes"),
                "load_window": cargo.get("load_time"),
                "start_city": str(start.get("city", "")),
                "end_city": str(end.get("city", "")),
            })
        return cargo_list

    def _build_guidance(
        self,
        current_day: int,
        today: dict[str, Any],
        aggregate: dict[str, Any],
        preferences: list[Any],
    ) -> str:
        hints: list[str] = []

        # 月度进度
        hints.append(f"本月第{current_day}天，还剩{_SIM_DAYS_TOTAL - current_day}天")

        # 当天进展
        orders_today = today.get("orders_today", 0)
        rest_today = today.get("rest_minutes_today", 0)
        longest_today = today.get("longest_rest_today", 0)

        if orders_today > 0:
            hints.append(f"今天已接{orders_today}单")
        else:
            hints.append("今天尚未接单")

        if rest_today > 0:
            rest_hours = rest_today / 60
            hints.append(f"今天已累计休息{rest_hours:.1f}小时，最长连续{longest_today / 60:.1f}小时")

        # 偏好相关提示（只做通用提醒，不解析具体规则）
        has_rest_rule = any(
            isinstance(p, (str, dict))
            and ("休息" in (p if isinstance(p, str) else str(p.get("content", p.get("text", ""))))
                 or "停车" in (p if isinstance(p, str) else str(p.get("content", p.get("text", ""))))
                 or "歇" in (p if isinstance(p, str) else str(p.get("content", p.get("text", "")))))
            for p in preferences
        )
        if has_rest_rule and longest_today > 0 and longest_today < 3 * 60:
            hints.append("注意：你的偏好可能有每日最低休息时长要求，当前休息可能不足")

        # 空驶提醒
        total_dh = aggregate.get("total_deadhead_km", 0)
        if total_dh > 80:
            hints.append(f"警告：累计空驶已达{total_dh}km，请注意偏好中的空驶里程限制")

        # 月末提醒
        if current_day >= 25:
            hints.append("接近月末，注意检查偏好中的月度目标是否已达成（如月休天数、到访次数等）")

        return "；".join(hints) if hints else "正常决策"

    # ------------------------------------------------------------------
    # 动作解析（保持原有逻辑）
    # ------------------------------------------------------------------

    def _parse_action(self, model_resp: dict[str, Any]) -> dict[str, Any]:
        choices = model_resp.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError("模型返回缺少 choices")
        message = choices[0].get("message", {})
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("模型返回 content 为空")
        action = json.loads(content)
        if not isinstance(action, dict):
            raise ValueError("模型返回动作不是JSON对象")
        action_name = str(action.get("action", "")).strip().lower()
        params = action.get("params")
        if action_name not in {"take_order", "reposition", "wait"}:
            raise ValueError(f"模型返回未知action: {action_name}")
        if not isinstance(params, dict):
            raise ValueError("模型返回 params 必须是对象")
        if action_name == "take_order":
            cargo_id = str(params.get("cargo_id", "")).strip()
            if not cargo_id:
                raise ValueError("take_order 缺少有效 cargo_id")
            return {"action": "take_order", "params": {"cargo_id": cargo_id}}
        if action_name == "reposition":
            latitude = float(params["latitude"])
            longitude = float(params["longitude"])
            return {"action": "reposition", "params": {"latitude": latitude, "longitude": longitude}}
        duration_minutes = int(params["duration_minutes"])
        if duration_minutes <= 0:
            raise ValueError("wait.duration_minutes 必须为正整数")
        return {"action": "wait", "params": {"duration_minutes": duration_minutes}}
