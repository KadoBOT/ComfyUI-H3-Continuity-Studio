"""Stills, Cast reference assets, still-prompt instructions, image descriptions, and scene maps."""
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, StrictInt, ValidationError

from ..context import Target, parse_uint64_seed
from ..transport import StudioError
from .registry import ToolGroup, studio_tool


def _build_still_payload(
    box: str,
    recipe: dict[str, Any],
    *,
    frame_target: dict[str, Any] | None = None,
    seed: int | str | None = None,
    size: dict[str, Any] | None = None,
    source: dict[str, Any] | None = None,
    continuity: str | None = None,
    vl_summary: str | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = dict(options or {})
    payload.pop('prompt', None)
    payload['box'] = box
    payload['recipe'] = recipe
    if frame_target is not None:
        payload['target'] = frame_target
    if seed is not None:
        payload['seed'] = parse_uint64_seed(seed)
    if size is not None:
        payload['size'] = size
    if source is not None:
        payload['source'] = source
    if continuity is not None:
        payload['continuity'] = continuity
    if vl_summary is not None:
        payload['vl_summary'] = vl_summary
    return payload


def _build_reference_payload(
    asset_key: str,
    input_fingerprint: str,
    prompt: str,
    recipe: dict[str, Any],
    *,
    seed: int | str | None = None,
    size: dict[str, Any] | None = None,
    options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = dict(options or {})
    payload['asset_key'] = asset_key
    payload['input_fingerprint'] = input_fingerprint
    payload['prompt'] = prompt
    payload['recipe'] = recipe
    if seed is not None:
        payload['seed'] = parse_uint64_seed(seed)
    if size is not None:
        payload['size'] = size
    return payload


class ReferenceApprovalItem(BaseModel):
    model_config = ConfigDict(extra='forbid')
    asset_key: str
    candidate_id: str
    approval_revision: StrictInt


class StillBatchItem(BaseModel):
    model_config = ConfigDict(extra='forbid')
    box: str
    frame_target: dict[str, Any] | None = None
    seed: int | str | None = None
    continuity: Literal['auto', 'off'] | None = None


class StillsTools(ToolGroup):
    category = 'stills'

    @studio_tool(
        'h3_stills_sources',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/stills/sources',),
    )
    def h3_stills_sources(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        box: str,
        frame_target: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """List eligible saved frame sources for generating a still guide on a native box."""
        args: dict[str, Any] = {'box': box}
        if frame_target is not None:
            args['target'] = frame_target
        _, body = self.ctx.domain(target, expected_revision, args)
        return self.post('/h3c/stills/sources', body)

    @studio_tool(
        'h3_stills_pin',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/stills/pin',),
    )
    def h3_stills_pin(self, file: dict[str, Any]) -> dict[str, Any]:
        """Pin a host image file descriptor and return its verified content hash."""
        if not isinstance(file, dict) or not file:
            raise StudioError('Provide a host image file descriptor object.', code='invalid_arguments')
        return self.post('/h3c/stills/pin', {'file': file})

    @studio_tool(
        'h3_stills_prepare',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/stills/prepare',),
    )
    def h3_stills_prepare(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        box: str,
        recipe: dict[str, Any],
        frame_target: dict[str, Any] | None = None,
        seed: int | str | None = None,
        size: dict[str, Any] | None = None,
        source: dict[str, Any] | None = None,
        continuity: str | None = None,
        vl_summary: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Prepare a native still generation graph without queueing (uses the selected clip's saved prompt)."""
        args = _build_still_payload(
            box, recipe, frame_target=frame_target, seed=seed, size=size,
            source=source, continuity=continuity, vl_summary=vl_summary, options=options,
        )
        _, body = self.ctx.domain(target, expected_revision, args, execution=True)
        return self.post('/h3c/stills/prepare', body, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_stills_generate',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/stills/prepare', 'POST /prompt'),
    )
    def h3_stills_generate(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        request_key: str,
        box: str,
        recipe: dict[str, Any],
        frame_target: dict[str, Any] | None = None,
        seed: int | str | None = None,
        size: dict[str, Any] | None = None,
        source: dict[str, Any] | None = None,
        continuity: str | None = None,
        vl_summary: str | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Prepare and submit one owned still candidate job under a durable request_key. Poll via h3_job_status; save explicitly."""
        args = _build_still_payload(
            box, recipe, frame_target=frame_target, seed=seed, size=size,
            source=source, continuity=continuity, vl_summary=vl_summary, options=options,
        )
        return self.native_jobs.start_still(target, expected_revision, args, request_key, reference=False)

    @studio_tool(
        'h3_stills_generate_batch',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/stills/prepare-batch', 'POST /h3c/stills/prepare', 'POST /prompt'),
    )
    def h3_stills_generate_batch(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        request_key: str,
        recipe: dict[str, Any],
        scope: Literal['missing', 'unaccepted', 'all', 'selected'] = 'missing',
        targets: list[StillBatchItem] | None = None,
        box_ids: list[str] | None = None,
        kinds: list[Literal['first', 'last', 'shot']] | None = None,
        size: dict[str, Any] | None = None,
        continuity: Literal['auto', 'off'] | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Plan (dry_run=true) or batch-submit owned still candidate jobs chronologically under deterministic child request keys, skipping disabled continuous and loop-to-start Last frames."""
        wire_targets = None
        if targets is not None:
            wire_targets = []
            for item in targets:
                if isinstance(item, StillBatchItem):
                    wire_targets.append(item.model_dump(exclude_none=True))
                elif isinstance(item, dict):
                    try:
                        wire_targets.append(StillBatchItem.model_validate(item).model_dump(exclude_none=True))
                    except ValidationError as error:
                        raise StudioError(f'Invalid still batch target item: {error}', code='invalid_arguments') from error
                else:
                    raise StudioError(
                        'Each still batch target must be an object with box and optional frame_target/seed/continuity.',
                        code='invalid_arguments',
                    )
        return self.native_jobs.start_still_batch(
            target,
            expected_revision,
            recipe,
            request_key,
            scope=scope,
            targets=wire_targets,
            box_ids=box_ids,
            kinds=kinds,
            size=size,
            continuity=continuity,
            dry_run=dry_run,
        )

    @studio_tool(
        'h3_references_catalog',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/reference-assets/catalog',),
    )
    def h3_references_catalog(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
    ) -> dict[str, Any]:
        """Enumerate Cast and appearance reference preparation requirements for a native timeline."""
        _, body = self.ctx.domain(target, expected_revision, {}, execution=True)
        return self.post('/h3c/reference-assets/catalog', body)

    @studio_tool(
        'h3_references_prepare',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/reference-assets/prepare',),
    )
    def h3_references_prepare(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        asset_key: str,
        input_fingerprint: str,
        prompt: str,
        recipe: dict[str, Any],
        seed: int | str | None = None,
        size: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Prepare a Cast/appearance reference generation graph without queueing."""
        args = _build_reference_payload(
            asset_key, input_fingerprint, prompt, recipe, seed=seed, size=size, options=options,
        )
        _, body = self.ctx.domain(target, expected_revision, args, execution=True)
        return self.post('/h3c/reference-assets/prepare', body, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_references_generate',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/reference-assets/prepare', 'POST /prompt'),
    )
    def h3_references_generate(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        request_key: str,
        asset_key: str,
        input_fingerprint: str,
        prompt: str,
        recipe: dict[str, Any],
        seed: int | str | None = None,
        size: dict[str, Any] | None = None,
        options: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Prepare and submit one Cast/appearance reference candidate job under a durable request_key."""
        args = _build_reference_payload(
            asset_key, input_fingerprint, prompt, recipe, seed=seed, size=size, options=options,
        )
        return self.native_jobs.start_still(target, expected_revision, args, request_key, reference=True)

    @studio_tool(
        'h3_references_approve',
        read_only=False,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/reference-assets/approve',),
    )
    def h3_references_approve(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        asset_key: str | None = None,
        candidate_id: str | None = None,
        approval_revision: StrictInt | None = None,
        approvals: list[ReferenceApprovalItem] | None = None,
    ) -> dict[str, Any]:
        """Approve one or a batch of generated Cast/reference candidates; returns proposed timeline for explicit save."""
        if approvals is not None:
            if any(value is not None for value in (asset_key, candidate_id, approval_revision)):
                raise StudioError(
                    'Pass either approvals (batch) or asset_key/candidate_id/approval_revision (single), not both.',
                    code='invalid_arguments',
                )
            if not approvals:
                raise StudioError('Provide at least one reference approval item.', code='invalid_arguments')
            items = []
            for raw in approvals:
                try:
                    item = raw if isinstance(raw, ReferenceApprovalItem) else ReferenceApprovalItem.model_validate(raw)
                except ValidationError as error:
                    raise StudioError(str(error), code='invalid_arguments') from error
                items.append({
                    'asset_key': item.asset_key,
                    'candidate_id': item.candidate_id,
                    'expected_revision': item.approval_revision,
                })
            payload: dict[str, Any] = {'approvals': items}
        else:
            if asset_key is None or candidate_id is None or approval_revision is None:
                raise StudioError(
                    'Provide asset_key, candidate_id, and approval_revision, or a non-empty approvals list.',
                    code='invalid_arguments',
                )
            payload = {
                'asset_key': asset_key,
                'candidate_id': candidate_id,
                'expected_revision': approval_revision,
            }
        _, body = self.ctx.domain(
            target,
            expected_revision,
            payload,
            execution=True,
        )
        return self.post('/h3c/reference-assets/approve', body)

    @studio_tool(
        'h3_still_prompt_instructions',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/still-prompts/instructions',),
    )
    def h3_still_prompt_instructions(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
    ) -> dict[str, Any]:
        """Read installed still-generator prompt conversion instructions for a native project."""
        _, body = self.ctx.domain(target, expected_revision, {})
        return self.post('/h3c/still-prompts/instructions', body)

    @studio_tool(
        'h3_image_description_read',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/images/description',),
    )
    def h3_image_description_read(
        self,
        action: Literal['read', 'resolve'] = 'read',
        file: dict[str, Any] | None = None,
        source: dict[str, Any] | None = None,
        slot: str | None = None,
        provider: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Read or resolve cached image descriptions without mutating cache or running regeneration."""
        payload: dict[str, Any] = {'action': action}
        if file is not None:
            payload['file'] = file
        if source is not None:
            payload['source'] = source
        if slot is not None:
            payload['slot'] = slot
        if provider is not None:
            payload['provider'] = provider
        return self.post('/h3c/images/description', payload)

    @studio_tool(
        'h3_image_description_update',
        read_only=False,
        destructive=False,
        idempotent=False,
        open_world=True,
        routes=('POST /h3c/images/description',),
    )
    def h3_image_description_update(
        self,
        action: Literal['generate', 'regenerate', 'edit', 'clear', 'clear_all'],
        file: dict[str, Any] | None = None,
        source: dict[str, Any] | None = None,
        slot: str | None = None,
        description: str | None = None,
        provider: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Generate, regenerate, edit, clear, or clear_all cached image descriptions."""
        payload: dict[str, Any] = {'action': action}
        if file is not None:
            payload['file'] = file
        if source is not None:
            payload['source'] = source
        if slot is not None:
            payload['slot'] = slot
        if description is not None:
            payload['description'] = description
        if provider is not None:
            payload['provider'] = provider
        return self.post('/h3c/images/description', payload, timeout=self.client.long_timeout)

    @studio_tool(
        'h3_scene_map_images',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('GET /h3c/scene-map/images',),
    )
    def h3_scene_map_images(self) -> dict[str, Any]:
        """List available ComfyUI input images usable as Scene Map backdrops/sprites."""
        return self.client.json('/h3c/scene-map/images')

    @studio_tool(
        'h3_scene_map_preview',
        read_only=True,
        destructive=False,
        idempotent=True,
        open_world=False,
        routes=('POST /h3c/scene-map/preview',),
    )
    def h3_scene_map_preview(
        self,
        target: Target,
        expected_revision: dict[str, StrictInt],
        box: str,
    ) -> dict[str, Any]:
        """Preview resolved video and still Scene Map layout parts and prompt cues for one native box."""
        _, body = self.ctx.domain(target, expected_revision, {'box': box})
        return self.post('/h3c/scene-map/preview', {'timeline': body['timeline'], 'box': box})
