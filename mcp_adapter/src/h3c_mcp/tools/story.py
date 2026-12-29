"""Story writer, AI settings, templates, Cast/Bible, chunk/bridge AI drafts, prompt field view & AI assist."""
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

from pydantic import Field, StrictInt

from ..context import Target
from ..transport import StudioError, encoded, parse
from ..visual_boxes import CHUNK_MEDIA_MODES, validate_visual_boxes
from .registry import ToolGroup, studio_tool


class StoryTools(ToolGroup):
    category = 'story'

    @studio_tool(
        'h3_story_templates',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/story/templates',),
    )
    def h3_story_templates(self) -> dict[str, Any]:
        """List installed Story Writer templates on the Studio host."""
        return self.client.json('/h3c/story/templates')

    @studio_tool(
        'h3_story_settings_get',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/story/settings',),
    )
    def h3_story_settings_get(self, target: Target | None = None) -> dict[str, Any]:
        """Read unified AI backend settings, saved key hosts, active backend, and detected text_generator."""
        params: dict[str, str] = {}
        if target is not None and target.kind == 'native':
            params = {'project_id': target.project_id, 'timeline_id': target.timeline_node}
        suffix = ('?' + urlencode(params)) if params else ''
        return self.client.json('/h3c/story/settings' + suffix)

    @studio_tool(
        'h3_story_settings_update',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/story/settings',),
    )
    def h3_story_settings_update(
        self,
        base_url: str | None = None,
        model: str | None = None,
        pictures: bool | None = None,
        thinking: Literal['off', 'on', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'] | bool | None = None,
        preferred_backend: Literal['auto', 'comfy_node', 'http'] | None = None,
        chunk_media_mode: Literal['auto', 'video_audio', 'video', 'keyframes'] | None = None,
        target: Target | None = None,
    ) -> dict[str, Any]:
        """Update unified AI writer backend settings (base_url, model, pictures, thinking effort, preferred_backend, chunk_media_mode)."""
        payload: dict[str, Any] = {}
        if base_url is not None:
            payload['base_url'] = base_url
        if model is not None:
            payload['model'] = model
        if pictures is not None:
            payload['pictures'] = pictures
        if thinking is not None:
            payload['thinking'] = thinking
        if preferred_backend is not None:
            payload['preferred_backend'] = preferred_backend
        if chunk_media_mode is not None:
            payload['chunk_media_mode'] = chunk_media_mode
        if not payload:
            raise StudioError('Provide at least one AI setting field to update.', code='invalid_arguments')
        if target is not None and target.kind == 'native':
            payload['project_id'] = target.project_id
            payload['timeline_id'] = target.timeline_node
        return self.post('/h3c/story/settings', payload)

    @studio_tool(
        'h3_story_run',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=True,
        routes=(
            'POST /h3c/story/outline',
            'POST /h3c/story/expand',
            'POST /h3c/story/ripple',
            'POST /h3c/story/write',
            'POST /h3c/story/cast',
            'POST /h3c/story/check',
            'POST /h3c/still-prompts/prepare',
        ),
    )
    def h3_story_run(
        self,
        action: Literal['outline', 'expand', 'ripple', 'write', 'cast', 'check', 'still_prompts'],
        target: Target,
        expected_revision: dict[str, StrictInt],
        request_key: str,
        total_seconds: int | float | None = None,
        context_frames: int | None = None,
        pacing: Literal['auto', 'fast', 'balanced', 'slow'] | None = None,
        clip_count: int | None = None,
        scope: Literal['full', 'empty_prompts', 'unrendered'] | None = None,
        replace_existing: Annotated[
            bool | None,
            Field(
                description=(
                    'Tri-state clip-structure mode for outline/write: omitted/None (auto) adapts unrendered clip '
                    'structure to total_seconds/clip_count while preserving rendered clips; True replaces all '
                    'unrendered clips while preserving rendered clips; False keeps existing clip count and durations.'
                ),
            ),
        ] = None,
        box_id: str | None = None,
        force: bool = False,
        instruction: str | None = None,
        update_premise: bool | None = None,
        update_cast: bool | None = None,
        advanced: bool | None = None,
        mode: Literal['sync', 'generate', 'extract'] | None = None,
        bind_clips: bool | None = None,
        from_box_id: str | None = None,
        all_unexpanded: bool | None = None,
        include_protected: bool = False,
        all_later: bool = False,
        rendered_ids: list[str] | None = None,
        boxes: list[str] | None = None,
        instructions: str | None = None,
        source: dict[str, Any] | None = None,
        visual_boxes: list[dict[str, Any]] | None = None,
        chunk_media_mode: Literal['auto', 'video_audio', 'video', 'keyframes'] | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Start an async native Story/Cast/continuity job (`outline`, `expand`, `ripple`, `write`, `cast`, `check`, `still_prompts`). For `write`/`expand`/`ripple`, passing `advanced=True` emits structured `prompt_spec` v1 JSON with camera/framing/lens/focus/bokeh isolated inside `composition` + `camera_chain`. For `expand`, optional `visual_boxes` (1..8 normalized Stage feedback boxes with `intent` `"change"` or `"keep"`) attaches rendered clip media annotated with `#N` boxes to the Vision AI using `chunk_media_mode` (`auto`, `video_audio`, `video`, `keyframes`). For `outline`/`write`, `replace_existing` is tri-state: omitted/`None` (`auto`) adapts unrendered clip structure to `total_seconds`/`clip_count` while preserving rendered clips, `True` replaces unrendered clips, and `False` keeps existing clip structure. Poll via `h3_job_status`; save proposals explicitly."""
        if total_seconds is not None and (isinstance(total_seconds, bool) or total_seconds < 0):
            raise StudioError('total_seconds must be a non-negative number.', code='invalid_arguments')
        if clip_count is not None and (isinstance(clip_count, bool) or clip_count < 0):
            raise StudioError('clip_count must be a non-negative integer.', code='invalid_arguments')
        args: dict[str, Any] = dict(options or {})
        if action == 'outline':
            optional = dict(
                total_seconds=total_seconds,
                context_frames=context_frames,
                pacing=pacing,
                clip_count=clip_count,
                replace_existing=replace_existing,
                update_cast=update_cast,
            )
            args.update({k: v for k, v in optional.items() if v is not None})
        elif action == 'expand':
            if not box_id:
                raise StudioError('expand requires box_id.', code='invalid_arguments')
            validated_boxes = None
            if visual_boxes is not None:
                validated_boxes = validate_visual_boxes(visual_boxes, min_frame=0, label='visual_boxes')
            if chunk_media_mode is not None and chunk_media_mode not in CHUNK_MEDIA_MODES:
                raise StudioError(
                    f'chunk_media_mode must be one of {", ".join(CHUNK_MEDIA_MODES)}.',
                    code='invalid_arguments',
                )
            args['box_id'] = box_id
            if force:
                args['force'] = True
            optional = dict(
                instruction=instruction,
                update_premise=update_premise,
                update_cast=update_cast,
                advanced=advanced,
                visual_boxes=validated_boxes,
                chunk_media_mode=chunk_media_mode,
            )
            args.update({k: v for k, v in optional.items() if v is not None})
        elif action == 'ripple':
            if not from_box_id and not all_unexpanded:
                raise StudioError('ripple requires from_box_id unless all_unexpanded=True.', code='invalid_arguments')
            if from_box_id:
                args['from_box_id'] = from_box_id
            if include_protected:
                args['include_protected'] = True
            if all_later:
                args['all_later'] = True
            if rendered_ids is not None:
                args['rendered_ids'] = rendered_ids
            optional = dict(
                advanced=advanced,
                update_cast=update_cast,
                all_unexpanded=all_unexpanded,
            )
            args.update({k: v for k, v in optional.items() if v is not None})
        elif action == 'write':
            optional = dict(
                total_seconds=total_seconds,
                context_frames=context_frames,
                pacing=pacing,
                clip_count=clip_count,
                scope=scope,
                replace_existing=replace_existing,
                advanced=advanced,
                update_cast=update_cast,
            )
            args.update({k: v for k, v in optional.items() if v is not None})
        elif action == 'cast':
            optional = dict(
                instruction=instruction,
                mode=mode,
                bind_clips=bind_clips,
            )
            args.update({k: v for k, v in optional.items() if v is not None})
        elif action == 'check':
            if boxes is not None:
                args['boxes'] = boxes
        elif action == 'still_prompts':
            if instructions is not None:
                args['instructions'] = instructions
            if source is not None:
                args['source'] = source
        return self.native_jobs.start_story(target, expected_revision, action, args, request_key)

    @studio_tool(
        'h3_story_draft',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=True,
        routes=('POST /h3c/story/chunk-edit', 'POST /h3c/story/bridge-draft'),
    )
    def h3_story_draft(
        self,
        kind: Literal['chunk_edit', 'bridge'],
        target: Target,
        expected_revision: dict[str, StrictInt],
        instruction: str = '',
        box_id: str | None = None,
        patch_id: str | None = None,
        patch_kind: str | None = None,
        history: list[dict[str, Any]] | None = None,
        in_frame: int | None = None,
        out_frame: int | None = None,
        exit_mode: str | None = None,
        audio_mode: str | None = None,
        loosen_ref: bool | None = None,
        current_prompt: str | None = None,
        context_frames: int | None = None,
        chunk_media_mode: str | None = None,
        visual_boxes: list[dict[str, Any]] | None = None,
        before_box_id: str | None = None,
        after_box_id: str | None = None,
        bridge_frames: int | None = None,
        bridge_mode: Literal['insert', 'flf2va', 'edit'] | None = None,
        left_frames: StrictInt | None = None,
        right_frames: StrictInt | None = None,
        camera: dict[str, Any] | None = None,
        seam_mode: Literal['auto', 'motion_blur', 'rack_focus', 'foreground_pass'] | None = None,
    ) -> dict[str, Any]:
        """Draft a synchronous AI chunk-edit patch prompt (/h3c/story/chunk-edit, with optional Stage `visual_boxes` feedback) or Join Bridge prompt (/h3c/story/bridge-draft for insert, flf2va, or edit bridges)."""
        if target.kind != 'native':
            raise StudioError('Story drafting requires a native project target.', code='unsupported_target_operation')
        validated_boxes = None
        if kind == 'chunk_edit':
            if not box_id:
                raise StudioError('chunk_edit requires box_id.', code='invalid_arguments')
            if visual_boxes is not None:
                min_f = in_frame if type(in_frame) is int and in_frame >= 0 else 0
                max_f = out_frame if type(out_frame) is int and out_frame > min_f else None
                validated_boxes = validate_visual_boxes(
                    visual_boxes,
                    min_frame=min_f,
                    max_frame=max_f,
                    label='visual_boxes',
                )
        else:
            if not before_box_id or not after_box_id:
                raise StudioError('bridge draft requires before_box_id and after_box_id.', code='invalid_arguments')
        try:
            ctx = self.ctx.context(target, expected_revision, 'domain')
        except StudioError as error:
            if error.code != 'execution_snapshot_required':
                raise
            ctx = self.ctx.context(target, expected_revision, 'saved')
        body: dict[str, Any] = {
            'project_id': target.project_id,
            'timeline_id': target.timeline_node,
            'sequence': ctx['name'],
            'timeline': ctx['timeline'],
            'instruction': instruction,
        }
        if ctx.get('prompt'):
            body['snapshot'] = ctx['prompt']
        if kind == 'chunk_edit':
            optional = dict(
                box_id=box_id, patch_id=patch_id, patch_kind=patch_kind, history=history,
                in_frame=in_frame, out_frame=out_frame, exit_mode=exit_mode, audio_mode=audio_mode,
                loosen_ref=loosen_ref, current_prompt=current_prompt, context_frames=context_frames,
                chunk_media_mode=chunk_media_mode, visual_boxes=validated_boxes,
            )
            body.update({k: v for k, v in optional.items() if v is not None})
            return self.post('/h3c/story/chunk-edit', body, timeout=self.client.long_timeout)
        if bridge_frames is not None and (isinstance(bridge_frames, bool) or bridge_frames <= 0):
            raise StudioError('bridge_frames must be a positive integer.', code='invalid_arguments')
        if left_frames is not None and left_frames < 1:
            raise StudioError('left_frames must be >= 1.', code='invalid_arguments')
        if right_frames is not None and right_frames < 1:
            raise StudioError('right_frames must be >= 1.', code='invalid_arguments')
        if audio_mode is not None and audio_mode not in ('keep_original', 'regenerate'):
            raise StudioError('bridge audio_mode must be keep_original or regenerate.', code='invalid_arguments')
        body['before_box_id'] = before_box_id
        body['after_box_id'] = after_box_id
        optional_bridge = dict(
            bridge_frames=bridge_frames,
            bridge_mode=bridge_mode,
            left_frames=left_frames,
            right_frames=right_frames,
            camera=camera,
            seam_mode=seam_mode,
            audio_mode=audio_mode,
        )
        body.update({k: v for k, v in optional_bridge.items() if v is not None})
        return self.post('/h3c/story/bridge-draft', body, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_story_bible_status',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/bible',),
    )
    def h3_story_bible_status(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
    ) -> dict[str, Any]:
        """Inspect the Cast Entity Registry (bible) status for a saved native timeline."""
        _, body = self.ctx.domain(target, expected_revision, {'action': 'status'})
        body['timeline'] = parse(body['timeline'])
        return self.post('/h3c/timeline/bible', body)

    @studio_tool(
        'h3_story_bible_update',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/timeline/bible',),
    )
    def h3_story_bible_update(
        self,
        action: Literal['apply', 'assign'],
        target: Target,
        expected_revision: dict[str, StrictInt],
        bible: dict[str, Any] | None = None,
        links: dict[str, dict[str, str | None]] | None = None,
        box: str | None = None,
        entity: str | None = None,
    ) -> dict[str, Any]:
        """Validate/apply Cast registry updates (`apply` returns delta `{ok, bible, casts}` with optional `links`: `{box_id: {label: entity_id | None | "new"}}`) or insert one Cast `<Subject N>` into a clip (`assign` returns delta `{ok, prompts, prompt_specs, casts, schedules, subject, changed}`). Neither persists automatically; splice deltas via `h3_save_project`, or use `h3_timeline_edit` (`upsert_cast_entity`, `remove_cast_entity`, `set_bible_style`, `set_box_cast`, `set_box_schedule`) for direct persisted Cast edits."""
        args: dict[str, Any] = {'action': action}
        if action == 'apply':
            if not isinstance(bible, dict):
                raise StudioError('bible apply requires a bible object.', code='invalid_arguments')
            args['bible'] = bible
            if links is not None:
                args['links'] = links
        else:
            if not box or not entity:
                raise StudioError('bible assign requires box and entity.', code='invalid_arguments')
            args['box'] = box
            args['entity'] = entity
        _, body = self.ctx.domain(target, expected_revision, args)
        body['timeline'] = parse(body['timeline'])
        return self.post('/h3c/timeline/bible', body)

    @studio_tool(
        'h3_prompt_fields',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/prompts/fields',),
    )
    def h3_prompt_fields(
        self,
        prompt: str | None = None,
        prompt_spec: dict[str, Any] | None = None,
        target: Target | None = None,
        expected_revision: dict[str, StrictInt] | None = None,
        box: str | None = None,
        layer: str | None = None,
        tags: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Inspect and lint a raw H3 prompt, structured `prompt_spec` v1 JSON, or saved `target` + `box` (returns `{mode, prompt_spec, compiled_prompt, warnings, sections, summary}`, linting `non_camera_field_camera_leak`, `summary_camera_leak`, `camera_height_clash`, `camera_axis_clash`, `dof_focus_clash`, `static_camera_motion_clash`, `unbound_subject_ref`, and `unsolicited_screen_fx`)."""
        provided = sum(x is not None for x in (prompt, prompt_spec, box))
        if provided != 1:
            raise StudioError(
                'Supply exactly one of raw `prompt`, structured `prompt_spec`, or saved `box` (with target and expected_revision).',
                code='invalid_arguments',
            )
        if prompt is not None:
            payload: dict[str, Any] = {'prompt': prompt}
            if tags is not None:
                payload['tags'] = tags
            return self.post('/h3c/prompts/fields', payload)
        if prompt_spec is not None:
            if not isinstance(prompt_spec, dict):
                raise StudioError('prompt_spec must be a JSON object.', code='invalid_arguments')
            payload = {'prompt_spec': prompt_spec}
            if tags is not None:
                payload['tags'] = tags
            return self.post('/h3c/prompts/fields', payload)
        if target is None or expected_revision is None:
            raise StudioError('Reading prompt fields for a saved box requires target and expected_revision.',
                              code='invalid_arguments')
        args: dict[str, Any] = {'box': box}
        if layer is not None:
            args['layer'] = layer
        if tags is not None:
            args['tags'] = tags
        _, body = self.ctx.domain(target, expected_revision, args)
        payload = {'timeline': body['timeline'], **args}
        return self.post('/h3c/prompts/fields', payload)

    @studio_tool(
        'h3_prompt_convert',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=True,
        routes=('POST /h3c/prompts/convert',),
    )
    def h3_prompt_convert(
        self,
        mode: Literal['deterministic', 'ai'] = 'deterministic',
        prompt: str | None = None,
        target: Target | None = None,
        expected_revision: dict[str, StrictInt] | None = None,
        box_id: str | None = None,
        layer_id: str | None = None,
        advanced: bool | None = None,
        tags: list[dict[str, Any]] | None = None,
        carry_ms: StrictInt | None = None,
    ) -> dict[str, Any]:
        """Convert a raw H3 prompt or saved clip/layer into structured `prompt_spec` v1 JSON via `/h3c/prompts/convert` (`deterministic` instant parser or `ai` prose decomposition; read-only preview — save via `h3_timeline_edit` `set_prompt_spec`)."""
        if (prompt is not None) == (box_id is not None):
            raise StudioError(
                'Supply either a raw `prompt` or a saved `box_id` (with target and expected_revision).',
                code='invalid_arguments',
            )
        if carry_ms is not None and carry_ms < 0:
            raise StudioError('carry_ms must be >= 0.', code='invalid_arguments')
        payload: dict[str, Any] = {'mode': mode}
        if advanced is not None:
            payload['advanced'] = advanced
        if tags is not None:
            payload['tags'] = tags
        if carry_ms is not None:
            payload['carry_ms'] = carry_ms
        if prompt is not None:
            payload['prompt'] = prompt
            if target is not None and target.kind == 'native':
                payload['project_id'] = target.project_id
                payload['timeline_id'] = target.timeline_node
                if expected_revision is not None:
                    try:
                        ctx = self.ctx.context(target, expected_revision, 'domain')
                    except StudioError as error:
                        if error.code != 'execution_snapshot_required':
                            raise
                        ctx = self.ctx.context(target, expected_revision, 'saved')
                    payload.setdefault('sequence', ctx['name'])
                    if ctx.get('prompt'):
                        payload.setdefault('snapshot', ctx['prompt'])
            return self.post('/h3c/prompts/convert', payload, timeout=self.client.long_timeout)
        if target is None or expected_revision is None:
            raise StudioError('Converting a saved box/layer requires target and expected_revision.', code='invalid_arguments')
        if target.kind != 'native':
            raise StudioError('Converting a saved box/layer by target requires a native target.', code='unsupported_target_operation')
        try:
            ctx = self.ctx.context(target, expected_revision, 'domain')
        except StudioError as error:
            if error.code != 'execution_snapshot_required':
                raise
            ctx = self.ctx.context(target, expected_revision, 'saved')
        payload['project_id'] = target.project_id
        payload['timeline_id'] = target.timeline_node
        payload['sequence'] = ctx['name']
        payload['timeline'] = encoded(ctx['timeline']).decode()
        payload['box'] = box_id
        if layer_id is not None:
            payload['layer'] = layer_id
        if ctx.get('prompt'):
            payload['snapshot'] = ctx['prompt']
        return self.post('/h3c/prompts/convert', payload, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_prompt_assist',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=True,
        routes=('POST /h3c/prompt/field-assist', 'POST /h3c/prompt/block-assist'),
    )
    def h3_prompt_assist(
        self,
        kind: Literal['field', 'block'],
        mode: Literal['generate', 'enhance'],
        style: Literal['short', 'detailed', 'elaborate'] = 'short',
        field_key: str | None = None,
        field_path: str | None = None,
        current_value: str = '',
        block_key: str | None = None,
        scope: Literal['shot', 'tab'] | None = None,
        shot_number: int | None = None,
        current_fields: dict[str, str] | None = None,
        prompt_spec: dict[str, Any] | None = None,
        feedback: str = '',
        context: dict[str, Any] | None = None,
        target: Target | None = None,
        expected_revision: dict[str, StrictInt] | None = None,
        box_id: str | None = None,
    ) -> dict[str, Any]:
        """AI-generate or enhance one prompt field (/h3c/prompt/field-assist) or whole block (/h3c/prompt/block-assist), forwarding optional `prompt_spec` and `field_path` (auto-hydrated from target `box_id` when omitted)."""
        body: dict[str, Any] = {'mode': mode, 'style': style, 'feedback': feedback}
        if context is not None:
            body['context'] = context
        ctx: dict[str, Any] | None = None
        if target is not None and target.kind == 'native':
            body['project_id'] = target.project_id
            body['timeline_id'] = target.timeline_node
            if expected_revision is not None:
                try:
                    ctx = self.ctx.context(target, expected_revision, 'domain')
                except StudioError as error:
                    if error.code != 'execution_snapshot_required':
                        raise
                    ctx = self.ctx.context(target, expected_revision, 'saved')
                body.setdefault('sequence', ctx['name'])
                body.setdefault('timeline', ctx['timeline'])
                if ctx.get('prompt'):
                    body.setdefault('snapshot', ctx['prompt'])
        if box_id is not None:
            body['box_id'] = box_id
        resolved_spec = prompt_spec
        if resolved_spec is None and box_id and isinstance(ctx, dict) and isinstance(ctx.get('timeline'), dict):
            box_match = next(
                (b for b in (ctx['timeline'].get('boxes') or ()) if isinstance(b, dict) and b.get('id') == box_id),
                None,
            )
            if isinstance(box_match, dict) and isinstance(box_match.get('prompt_spec'), dict):
                resolved_spec = box_match['prompt_spec']
        if resolved_spec is not None:
            body['prompt_spec'] = resolved_spec
        if field_path is not None:
            body['field_path'] = field_path
        if kind == 'field':
            if not field_key and not field_path:
                raise StudioError('field assist requires field_key (or field_path).', code='invalid_arguments')
            if field_key is not None:
                body['field_key'] = field_key
            body['current_value'] = current_value
            return self.post('/h3c/prompt/field-assist', body, timeout=self.client.long_timeout)
        if not block_key or scope is None:
            raise StudioError('block assist requires block_key and scope (shot|tab).', code='invalid_arguments')
        body['block_key'] = block_key
        body['scope'] = scope
        if shot_number is not None:
            body['shot_number'] = shot_number
        if current_fields is not None:
            body['current_fields'] = current_fields
        return self.post('/h3c/prompt/block-assist', body, timeout=self.client.long_timeout)
