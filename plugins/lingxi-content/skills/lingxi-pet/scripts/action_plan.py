"""Explicit timeline contract for extension source videos."""
import math
import re


def validate_plan(plan, duration):
    if not isinstance(plan, dict) or not isinstance(plan.get("segments"), list) or not plan["segments"]:
        raise ValueError("扩展动作计划须包含非空 segments")
    if not isinstance(plan.get("motion"), str) or not plan["motion"].strip():
        raise ValueError("扩展动作计划须包含英文 motion 描述")
    segments = []
    ids = set()
    previous = 0
    for segment in plan["segments"]:
        if not isinstance(segment, dict): raise ValueError("segment 须为对象")
        action = segment.get("id", "")
        if not isinstance(action, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", action) or action in ids:
            raise ValueError("扩展动作 id 无效或重复")
        start, end = segment.get("start"), segment.get("end")
        if any(type(value) not in (float, int) or not math.isfinite(value) for value in (start, end)) or start != previous or end <= start or end > duration:
            raise ValueError("segments 必须连续、按时间排序且位于视频时长内")
        if type(segment.get("loop")) is not bool or segment.get("kind", "atomic") not in {"atomic", "transition"}:
            raise ValueError("每段须声明 loop 布尔值和合法 kind")
        if segment.get("kind") == "transition" and segment["loop"]:
            raise ValueError("transition 不能循环")
        segments.append({**segment, "kind": segment.get("kind", "atomic")})
        ids.add(action); previous = end
    if previous != duration:
        raise ValueError("segments 必须覆盖完整视频时长")
    return {**plan, "segments": segments, "action_ids": [s["id"] for s in segments],
            "check_loop": [s["id"] for s in segments if s["loop"]]}
