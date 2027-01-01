"""Shared control value validation for action previews and plugin configuration."""

import re
from typing import Any


def _matches_json_type(value: Any, expected: str) -> bool:
    if expected == "null":
        return value is None
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    return True


def _validate_against_schema(value: Any, schema: dict[str, Any], *, title: str) -> None:
    if not schema:
        return
    if "anyOf" in schema and isinstance(schema["anyOf"], list):
        errors: list[str] = []
        for branch in schema["anyOf"]:
            try:
                _validate_against_schema(value, branch, title=title)
                return
            except ValueError as err:
                errors.append(str(err))
        raise ValueError(errors[0] if errors else f"「{title}」参数格式无效")

    expected_type = schema.get("type")
    if isinstance(expected_type, list):
        if not any(_matches_json_type(value, t) for t in expected_type):
            raise ValueError(f"「{title}」类型不匹配，期望 {expected_type}")
    elif isinstance(expected_type, str):
        if not _matches_json_type(value, expected_type):
            raise ValueError(f"「{title}」类型不匹配，期望 {expected_type}")

    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"「{title}」取值无效，可选：{schema['enum']}")

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise ValueError(f"「{title}」不能小于 {schema['minimum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            raise ValueError(f"「{title}」必须大于 {schema['exclusiveMinimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            raise ValueError(f"「{title}」不能大于 {schema['maximum']}")
        if "exclusiveMaximum" in schema and value >= schema["exclusiveMaximum"]:
            raise ValueError(f"「{title}」必须小于 {schema['exclusiveMaximum']}")

    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            raise ValueError(f"「{title}」长度不能少于 {schema['minLength']} 个字符")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise ValueError(f"「{title}」长度不能超过 {schema['maxLength']} 个字符")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            raise ValueError(f"「{title}」格式不符合要求")

    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise ValueError(f"「{title}」至少需要 {schema['minItems']} 项")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise ValueError(f"「{title}」最多允许 {schema['maxItems']} 项")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for item in value:
                _validate_against_schema(item, item_schema, title=title)

    if isinstance(value, dict):
        props = schema.get("properties")
        required = schema.get("required") or []
        for req_key in required:
            if req_key not in value:
                raise ValueError(f"「{title}」缺少必填字段 {req_key}")
        if isinstance(props, dict):
            if schema.get("additionalProperties") is False:
                unknown = set(value) - set(props)
                if unknown:
                    raise ValueError(f"「{title}」包含未定义字段：{sorted(unknown)}")
            for key, subval in value.items():
                if key in props and isinstance(props[key], dict):
                    _validate_against_schema(subval, props[key], title=f"{title}.{key}")
