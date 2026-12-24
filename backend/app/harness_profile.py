"""Hybrid agent harness profile resolver (Standard vs Compact).

Standard profile: modern cloud & large models — static full accounting catalog,
parallel read tool calls, immutable prompt/tool prefix for KV caching, and
direct single-call vision when supported.

Compact profile: small local/Ollama models — lean tool catalog with optional
discovery, clean non-duplicated JSON-schema transport fallback, 2-stage cached
receipt OCR, and small-model draft completion guards.
"""
from dataclasses import dataclass
import re

VALID_PROFILES = ('auto', 'standard', 'compact')
SMALL_MODEL_PATTERN = re.compile(
    r'(?:^|[:/\-_])(?:[1-9]|1[0-4])(?:\.\d+)?b\b|\be[1-4]b\b|(?:^|[:/\-_])(?:tiny|nano|mini|small)\b',
    re.I,
)
LARGE_MODEL_PATTERN = re.compile(
    r'(?:^|[:/\-_])(?:[2-9]\d|\d{3,})(?:\.\d+)?b\b',
    re.I,
)


@dataclass(frozen=True)
class ProfileCapabilities:
    name: str  # 'standard' | 'compact'
    static_full_catalog: bool
    parallel_tools: bool
    direct_vision: bool
    json_schema_fallback: bool
    decoupled_ocr: bool
    draft_completion_helper: bool
    unsourced_amount_guard: bool


STANDARD = ProfileCapabilities(
    name='standard',
    static_full_catalog=True,
    parallel_tools=True,
    direct_vision=True,
    json_schema_fallback=False,
    decoupled_ocr=False,
    draft_completion_helper=False,
    unsourced_amount_guard=False,
)

COMPACT = ProfileCapabilities(
    name='compact',
    static_full_catalog=False,
    parallel_tools=False,
    direct_vision=False,
    json_schema_fallback=True,
    decoupled_ocr=True,
    draft_completion_helper=True,
    unsourced_amount_guard=True,
)


def resolve_profile(provider) -> str:
    """Resolve effective harness profile ('standard' or 'compact') for a Provider."""
    configured = getattr(provider, 'harness_profile', 'auto') or 'auto'
    if configured in ('standard', 'compact'):
        return configured
    kind = (getattr(provider, 'kind', '') or '').lower()
    model = (getattr(provider, 'model', '') or '').strip()
    if kind == 'ollama':
        # Large Ollama models (e.g. 27B/32B/70B+) can still opt into auto-compact
        # unless explicitly overridden; keep default ollama auto -> compact for
        # predictable local reliability unless explicitly set to 'standard'.
        return 'compact'
    if kind == 'compatible' and SMALL_MODEL_PATTERN.search(model) and not LARGE_MODEL_PATTERN.search(model):
        return 'compact'
    return 'standard'


def capabilities(provider) -> ProfileCapabilities:
    return COMPACT if resolve_profile(provider) == 'compact' else STANDARD
