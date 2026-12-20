"""Versioned notification templates with typed variable schemas."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

VARIABLE_PATTERN = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
VARIABLE_TYPES = ("string", "integer", "number", "boolean")


class TemplateError(ValueError):
    """A template version or render violated its typed-variable contract."""


@dataclass(frozen=True, slots=True)
class TemplateVersion:
    template_id: str
    version: int
    locale: str
    title: str
    body: str
    variables: dict[str, str]
    channel_class: str  # "transactional" | "critical" | "marketing"
    reward_action_id: str | None = None

    def __post_init__(self) -> None:
        if not self.template_id or len(self.template_id) > 128:
            raise TemplateError("template_id_invalid")
        if self.version < 1:
            raise TemplateError("template_version_invalid")
        if self.channel_class not in {"transactional", "critical", "marketing"}:
            raise TemplateError("template_class_invalid")
        for declared in self.variables.values():
            if declared not in VARIABLE_TYPES:
                raise TemplateError("template_variable_type_invalid")
        for text in (self.title, self.body):
            for name in VARIABLE_PATTERN.findall(text):
                if name not in self.variables:
                    raise TemplateError("template_variable_unregistered")
        if self.reward_action_id is not None and not self.reward_action_id:
            raise TemplateError("template_reward_action_invalid")


@dataclass(frozen=True, slots=True)
class RenderedMessage:
    title: str
    body: str
    reward_action_id: str | None


def render(template: TemplateVersion, variables: dict[str, Any]) -> RenderedMessage:
    for name, declared in template.variables.items():
        if name not in variables:
            raise TemplateError("template_variable_missing")
        value = variables[name]
        checks: dict[str, tuple[type[Any], ...]] = {
            "string": (str,),
            "integer": (int,),
            "number": (int, float),
            "boolean": (bool,),
        }
        if not isinstance(value, checks[declared]) or (
            declared == "integer" and isinstance(value, bool)
        ):
            raise TemplateError("template_variable_type_mismatch")
    extra = set(variables) - set(template.variables)
    if extra:
        raise TemplateError("template_variable_unregistered")

    def substitute(text: str) -> str:
        def replace(match: re.Match[str]) -> str:
            value = variables[match.group(1)]
            text_value = str(value).replace("<", "&lt;").replace(">", "&gt;")
            return text_value

        return VARIABLE_PATTERN.sub(replace, text)

    return RenderedMessage(
        substitute(template.title), substitute(template.body), template.reward_action_id
    )


class TemplateRegistry:
    """Versioned templates per game with immutable published versions."""

    def __init__(self) -> None:
        import threading

        self._lock = threading.RLock()
        self._templates: dict[tuple[str, int, str], TemplateVersion] = {}

    def publish(self, template: TemplateVersion) -> None:
        with self._lock:
            key = (template.template_id, template.version, template.locale)
            existing = self._templates.get(key)
            if existing is not None and existing != template:
                raise TemplateError("template_version_immutable")
            self._templates[key] = template

    def resolve(
        self, template_id: str, version: int, *, locale: str, fallback: tuple[str, ...] = ("en",)
    ) -> TemplateVersion:
        with self._lock:
            for candidate in (locale, *fallback):
                found = self._templates.get((template_id, version, candidate))
                if found is not None:
                    return found
        raise TemplateError("template_version_not_found")
