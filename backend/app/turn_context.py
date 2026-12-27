"""Typed per-turn context for AI job execution and clean provider-attempt resets."""
from copy import deepcopy
from dataclasses import dataclass, field


ATTEMPT_ATTRS = (
    '_direct_evidence',
    '_direct_finance_read',
    '_read_cache',
    '_read_cache_actor',
    '_fetch_cache',
    '_fetch_cache_actor',
    '_last_fetch_cached',
    '_last_fetch_key',
    '_fetch_repeats',
    '_finance_refs',
    '_calc_values',
    '_assistant_toolkits',
    '_suppress_preview',
    '_stream_thoughts',
    '_stream_disabled',
)


@dataclass
class TurnContext:
    """Explicit state container attached to a Job during a single worker turn."""

    attempt: int = 0
    provider_id: str | None = None
    emitted_preview: bool = False
    snapshot_capture_context: dict = field(default_factory=dict)

    def reset_for_retry(self, job, room=None):
        """Clear attempt-scoped transient state before a provider retry or fallback."""
        self.attempt += 1
        self.emitted_preview = False
        for attr in ATTEMPT_ATTRS:
            if hasattr(job, attr):
                try:
                    delattr(job, attr)
                except AttributeError:
                    setattr(job, attr, None)
        if room is not None:
            room.capture_context = deepcopy(self.snapshot_capture_context)


def attach_turn_context(job, room=None) -> TurnContext:
    ctx = getattr(job, '_turn_ctx', None)
    if not isinstance(ctx, TurnContext):
        ctx = TurnContext(snapshot_capture_context=deepcopy((room.capture_context or {}) if room is not None else {}))
        job._turn_ctx = ctx
    elif room is not None and not ctx.snapshot_capture_context and room.capture_context:
        ctx.snapshot_capture_context = deepcopy(room.capture_context)
    return ctx
