#!/usr/bin/env python3
"""Build default pet-video requests from adopted reference, profile and video plan.

No network access, video submission or writes to user/. Metadata stays in qa/.
"""
from __future__ import annotations

import argparse
import json
import hashlib
import re
import math
import os
import uuid
from pathlib import Path

from request_validation import digest, local_path

TEMPLATE_VERSION = 2
ACTIONS = {"idle": "待机循环", "working": "专注工作循环", "running_left": "向左原地跑循环",
           "happy": "开心反应", "fail": "难过反应"}
BEHAVIORS = {"natural_animal", "anthropomorphic", "humanoid", "other"}


def read_object(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"JSON 顶层必须是对象：{path}")
    return data


def text_field(data: dict, key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"角色档案缺少非空文本：{key}")
    if "{" in value or "}" in value or "@图片" in value:
        raise ValueError(f"{key} 包含未展开占位符或图片引用；图片引用由模板生成")
    return value.strip()


def atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{uuid.uuid4().hex}.tmp")
    temporary.write_bytes((json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    os.replace(temporary, path)


def render_request(action: str, profile: dict, accepted: dict, color: dict,
                   reference: Path, card: Path | None, duration: str, size: str, ratio: str) -> dict:
    description = text_field(profile, "description")
    style = text_field(profile, "style_clause")
    pose = text_field(profile, "reference_pose")
    body_framing = profile.get("body_framing")
    if body_framing is not None and body_framing not in ("full_body", "half_body"):
        raise ValueError("body_framing 须为 full_body 或 half_body")
    half_body = body_framing == "half_body"
    behavior = profile.get("behavior_mode")
    if behavior not in BEHAVIORS:
        raise ValueError(f"behavior_mode 须为 {', '.join(sorted(BEHAVIORS))}")
    configs = profile.get("actions", {})
    if not isinstance(configs, dict) or set(configs) - set(ACTIONS):
        raise ValueError("actions 仅支持五条默认 source 动作")
    config = configs.get(action, {})
    if not isinstance(config, dict) or set(config) - {"detail", "blink", "tail_motion", "prop"}:
        raise ValueError(f"{action} 动作配置包含未知字段")
    if "blink" in config and type(config["blink"]) is not bool:
        raise ValueError("blink 必须是布尔值")
    detail = text_field(config, "detail") if "detail" in config else ""
    tail = text_field(config, "tail_motion") if "tail_motion" in config else ""
    if action != "idle" and ("blink" in config or tail):
        raise ValueError("blink / tail_motion 只适用于 idle")
    if action == "idle" and detail:
        raise ValueError("idle 使用固定局部微动规则；定制眨眼或 tail_motion，不使用自由动作段")

    family = color["family"].upper()
    rgb = ",".join(str(x) for x in color["rgb"])
    color_description = f"{family} (RGB {rgb})"
    background = ("Replace only the background of @图片1 with the solid color of @图片2. "
                  "@图片2 specifies the background color only; never render it as an object."
                  if card else f"Replace only the background of @图片1 with flat {color_description}.")
    loop = action in {"idle", "working", "running_left"}
    identity = (f"Create a {'seamless looping' if loop else 'one-shot'} animation of the same character "
                f"depicted in @图片1. Preserve its identity, anatomy, proportions and accessories. "
                f"Appearance: {description}. {style}")
    if accepted["subjectMode"] == "group":
        identity += (f" Keep all {accepted['subjectCount']} members present, preserving their identities "
                     "and relative placement. They act together as one desktop-pet unit.")

    prop = config.get("prop")
    prop_clause = ""
    permitted = "the character"
    if prop is not None:
        if not isinstance(prop, dict) or set(prop) != {"description", "mode", "color_check"}:
            raise ValueError("prop 须包含 description、mode、color_check")
        name = text_field(prop, "description")
        if re.search(r"\b(desk|table|platform|floor|ground)\b", name, re.IGNORECASE):
            raise ValueError("默认道具模式不支持地面或家具，以免与抠图背景约束冲突")
        text_field(prop, "color_check")  # Agent records its color-conflict review.
        if action == "idle":
            raise ValueError("idle 不自动加入道具，请保留已确认参考图的内容")
        if prop["mode"] == "middle":
            if action == "running_left":
                raise ValueError("持续跑步不使用中段进出道具")
            prop_clause = (f" The {name} appears only in the middle portion, absent at the beginning and end. "
                           "It remains stable and fully visible while present.")
        elif prop["mode"] == "persistent":
            if profile.get("reference_contains_prop") is not True:
                raise ValueError("全程道具须已在参考图中，设置 reference_contains_prop=true")
            prop_clause = f" The {name} is already in @图片1 and stays fully visible and stable throughout."
        else:
            raise ValueError("prop.mode 须为 middle 或 persistent")
        permitted += f" and the {name}"
    isolation = (f"The character is isolated against one perfectly flat uniform {color_description} background. "
                 f"Nothing else exists except {permitted}. No visible ground, floor, desk, table, platform "
                 "or scenery. No cast shadow, contact shadow, reflection, gradient or vignette on the background. "
                 "Preserve the character's own stable shading and fur detail.")
    framing = ("Match the exact framing, scale, and camera distance of @图片1 across all frames. "
               "The character must maintain the exact same body size and margins as in @图片1 from start to finish. "
               "Do NOT pull back the camera, zoom out, or shrink the character to accommodate movements; "
               "keep all gestures and actions strictly confined within the reference silhouette. "
               "Fixed camera, no zoom or pan, no horizontal drift or change in body scale.")
    framing += (" Preserve the approved half-body composition, visible body extent and lower boundary throughout. "
                "Animate only visible body parts; do not invent or reveal legs, feet or other body parts outside the reference."
                if half_body else
                " Preserve the approved composition and visible body extent of @图片1 throughout; do not reveal body parts outside the reference.")
    if action == "idle":
        fixed = ("visible head, arms or hands and other visible resting parts" if half_body else
                 "head, paws and ears" if tail else "head, paws, ears and tail")
        motion = (f"The animation maintains the exact baseline resting pose and facing direction of @图片1 throughout the entire clip: {pose}. "
                  "The character identity, body orientation, facing direction, and scale remain completely identical to @图片1. "
                  "Animate only barely perceptible breathing localized to the visible torso. "
                  f"Keep the {fixed} in their reference positions. No whole-body sway, head bobbing, "
                  "stepping, bouncing or posture changes. The silhouette remains nearly unchanged. ")
        if config.get("blink", True):
            motion += "Allow at most one brief natural blink away from the loop boundary. "
        if tail:
            motion += f"Only the visible, unobstructed tail may also move: {tail}. "
        motion += "Complete a gentle resting cycle that settles seamlessly back into the starting pose across the loop boundary."
    elif action == "working":
        work_motion = detail or (text_field(profile, "attention_motion") if "attention_motion" in profile else "") or "Express focused attention through subtle facial, gaze, and gentle limb changes."
        motion = (f"The animation starts directly from the character's baseline pose and facing direction in @图片1: {pose}. "
                  f"During the clip, the character maintains the same body position, {'lower boundary' if half_body else 'footing'}, facing direction, and scale while performing: "
                  f"{work_motion} It then smoothly completes the cycle and settles back into the exact same baseline pose, orientation, and scale as @图片1.")
    elif action == "running_left":
        motion = (("Face screen left and perform a continuous upper-body running-like cycle using only the visible torso and any visible arms or hands. "
                   "Keep the body centered and the half-body lower boundary stable; do not travel across the frame. "
                   "FIRST and LAST frames share the same motion phase, direction and speed. "
                   "Preserve the half-body view without adding a lower body. ") if half_body else
                  ("Face screen left and perform a continuous running-in-place cycle appropriate to the character's anatomy. "
                  "Keep the body centered; do not travel across the frame. Allow natural limb movement and small vertical "
                  "gait motion. FIRST and LAST frames share the same gait phase, direction and speed; "
                  "do not force the gait into the reference resting pose. ")) + detail
    else:
        emotion = ("a clear but restrained happy reaction through expression and a small natural movement" if action == "happy"
                   else "a restrained disappointed reaction through expression and a small head lowering")
        reaction = detail or emotion
        motion = (f"The animation starts directly from the character's baseline pose and facing direction in @图片1: {pose}. "
                  f"In the middle, the character expresses {reaction}. "
                  "Briefly hold the reaction, then smoothly settle back into the exact same baseline pose, facing direction, orientation, and neutral expression as @图片1. "
                  "Preserve anatomy, ear shape, and character proportions throughout. No tears, particles or added effects.")
    continuity = (f" The background stays exactly the same flat {family} color in every single frame, "
                  "with no color shift, no warm tint and no lighting change.")
    prompt = "\n\n".join([background, identity, isolation, framing, motion + prop_clause + continuity,
                          f"{ratio} frame, {duration} seconds."])
    references = [{"type": "path", "path": str(reference)}]
    if card:
        references.append({"type": "path", "path": str(card)})
    return {"brief": ACTIONS[action], "prompt": prompt, "reference_images": references,
            "duration": duration, "size": size, "ratio": ratio,
            "generate_audio": False, "enable_web_search": False}


def build_requests(jobs_path: Path, *, job_ids: list[str] | None = None,
                   profile_path: Path | None = None, capabilities_path: Path | None = None) -> dict:
    from video_jobs import _load_jobs, _selected_jobs
    from video_cli import _validate_fixed_request, _validate_capabilities
    from media_resolver import validate_media_inputs
    from PIL import Image

    _, manifest, workspace = _load_jobs(jobs_path)
    profile_path = local_path(profile_path or "qa/character-profile.json", workspace)
    capabilities_path = local_path(capabilities_path or "qa/video-capabilities.json", workspace, exists=False)
    if not capabilities_path.is_file():
        raise ValueError("缺少视频能力记录；先运行 video_entry.py capabilities --out " + str(capabilities_path))
    attempts_path = local_path("reference/attempts.json", workspace)
    color_path = local_path("qa/screen-color.json", workspace)
    profile, capabilities = read_object(profile_path), read_object(capabilities_path)
    accepted = read_object(attempts_path).get("accepted")
    if not isinstance(accepted, dict) or accepted.get("subjectMode") not in {"single", "group"}:
        raise ValueError("基准图尚未 adopt，或主体契约不完整")
    count = accepted.get("subjectCount")
    if type(count) is not int or count < 1 or (accepted["subjectMode"] == "single" and count != 1):
        raise ValueError("主体数量与模式不一致")
    reference = local_path(accepted["candidate"], workspace)
    from character_profile import validate_profile
    profile_errors = validate_profile(profile, reference=reference, workspace=workspace)
    if profile_errors:
        raise ValueError("角色档案未通过预检：" + "；".join(profile_errors))
    # Keep the adopted candidate immutable.  An undersized/non-PNG image gets
    # a workspace-only transport copy for the video endpoint instead.
    from prepare_reference_upload import prepare_reference_upload
    reference_upload = prepare_reference_upload(reference, workspace)
    video_reference = Path(reference_upload["path"])
    color = read_object(color_path)
    fallback = color.get("fallback") if isinstance(color.get("fallback"), dict) else {}
    distance = color.get("min_distance")
    is_rembg_fallback = fallback.get("mode") == "rembg" or (
        isinstance(distance, (int, float)) and distance < 25
    )

    maximum = capabilities.get("max_reference_images")
    if type(maximum) is not int or maximum < 1:
        raise ValueError("视频能力不支持参考图")

    if is_rembg_fallback:
        fb_bg_name = str(fallback.get("bg_color") or "pure-white")
        fb_rgb = fallback.get("rgb") or [255, 255, 255]
        if not isinstance(fb_rgb, list) or len(fb_rgb) != 3 or any(type(x) is not int or not 0 <= x <= 255 for x in fb_rgb):
            fb_rgb = [255, 255, 255]
        color_for_render = {"family": fb_bg_name, "rgb": fb_rgb}
        card = None
        fallback_reason = str(fallback.get("reason") or (f"min_distance={distance} < 25" if distance is not None else "rembg fallback"))
    else:
        if color.get("family") not in {"green", "cyan", "blue", "magenta"}:
            raise ValueError("幕布色须来自技能色板")
        if (isinstance(distance, bool) or not isinstance(distance, (int, float)) or
                not math.isfinite(distance) or distance < 25):
            raise ValueError("幕布色安全环距不足或缺少记录，请按素材流程走 rembg 回退")
        if (not isinstance(color.get("rgb"), list) or len(color["rgb"]) != 3 or
                any(type(x) is not int or not 0 <= x <= 255 for x in color["rgb"])):
            raise ValueError("幕布 RGB 无效")
        color_for_render = color
        card = local_path("qa/screen-background.png", workspace) if maximum >= 2 else None
        if card:
            report_path = local_path("qa/screen-background.json", workspace)
            report = read_object(report_path)
            if report.get("keyable") is not True or report.get("rgb") != color["rgb"]:
                raise ValueError("幕布卡片报告与计划色号不一致或不可色键")
            with Image.open(card) as image:
                if image.format != "PNG" or image.convert("RGB").getextrema() != tuple((v, v) for v in color["rgb"]):
                    raise ValueError("幕布卡片实际像素不是计划纯色 PNG")
        fallback_reason = None if card else "capability max_reference_images < 2"
    plan = manifest.get("video_plan", {})
    seconds = plan.get("duration_seconds")
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds <= 0 or int(seconds) != seconds:
        raise ValueError("任务计划时长须为正整数秒")
    duration, size, ratio = str(int(seconds)), plan.get("size"), plan.get("ratio", "1:1")
    inputs = [profile_path, capabilities_path, attempts_path, color_path, reference]
    if video_reference != reference:
        inputs.append(video_reference)
    if card:
        inputs += [card, report_path]
    source_records = [{"path": str(p), "sha256": digest(p)} for p in inputs]
    pending = []
    output_paths = set()
    for job in _selected_jobs(manifest, job_ids):
        action = job["id"]
        if job.get("kind") == "planned_action" and action in ACTIONS:
            raise ValueError("扩展计划需使用独立 source id；默认五态通过角色档案定制")
        extended = action not in ACTIONS
        if extended:
            from action_plan import validate_plan
            extension = validate_plan(job, float(duration))
        if job.get("task_id") or job.get("status") != "pending":
            raise ValueError(f"{action} 已提交或未处于 pending；重拍须先走 retry-as-new")
        raw_path = (job.get("paths") or {}).get("request")
        if not raw_path:
            raise ValueError(f"{action} 缺少请求路径")
        path = local_path(raw_path, workspace, exists=False)
        path.relative_to((workspace / "requests").resolve())
        if path in output_paths or path in inputs:
            raise ValueError("请求输出路径重复或与输入文件冲突")
        output_paths.add(path)
        if extended:
            narration = extension["motion"] + " Timeline: " + "; ".join(f"{segment['start']}–{segment['end']} seconds: {segment.get('description') or segment['id']}" for segment in extension["segments"])
            custom_profile = {**profile, "actions": {"happy": {"detail": narration}}}
            request = render_request("happy", custom_profile, accepted, color_for_render, video_reference, card, duration, size, ratio)
            request["brief"] = str(extension.get("name") or action)[:30]
        else:
            request = render_request(action, profile, accepted, color_for_render, video_reference, card, duration, size, ratio)
        _validate_fixed_request(request)
        _validate_capabilities(request, capabilities)
        validate_media_inputs(request, workspace_dir=workspace)
        if any(token in request["prompt"] for token in ("{", "}", "@图片3")):
            raise ValueError("请求存在未展开变量")
        pending.append((action, path, request, {key: job.get(key) for key in ("motion", "segments", "name")} if extended else None))
    # Validate the whole selected batch before replacing even one request.
    for action, path, request, action_plan in pending:
        metadata = workspace / "qa/request-build" / f"{action}.json"
        if path.exists():
            archive = metadata.parent / "archive" / f"{action}-{uuid.uuid4().hex}"
            archive.mkdir(parents=True)
            (archive / "request.json").write_bytes(path.read_bytes())
            if metadata.exists():
                (archive / "build.json").write_bytes(metadata.read_bytes())
        content = json.dumps(request, ensure_ascii=False, indent=2) + "\n"
        record = {"templateVersion": TEMPLATE_VERSION, "requestPath": str(path),
                  "requestSha256": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                  "inputs": source_records, "videoPlan": plan,
                  "referenceMode": "single" if (is_rembg_fallback or not card) else "dual",
                  "referenceUpload": reference_upload,
                  "fallbackReason": f"rembg fallback: {fallback_reason}" if is_rembg_fallback else (None if card else "capability max_reference_images < 2"),
                  "behaviorMode": profile["behavior_mode"],
                  "actionPlan": action_plan}
        # Write the receipt first: an interrupted rebuild fails preflight instead of submitting stale text.
        atomic_json(metadata, record)
        atomic_json(path, request)
    return {"ok": True, "requests": [{"job": action, "path": str(path)} for action, path, _, _ in pending]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--jobs", type=Path, required=True)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--capabilities", type=Path)
    parser.add_argument("--job", action="append")
    args = parser.parse_args()
    try:
        result = build_requests(args.jobs, job_ids=args.job, profile_path=args.profile,
                                capabilities_path=args.capabilities)
    except (OSError, ValueError, KeyError, ImportError, RuntimeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
