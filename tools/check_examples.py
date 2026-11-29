#!/usr/bin/env python3
# Copyright (c) 2026 Jan Holthuis <jan.holthuis@rub.de>
#
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of
# the MPL was not distributed with this file, You can obtain one at http://mozilla.org/MPL/2.0/.
#
# SPDX-License-Identifier: MPL-2.0

"""Validate every JSON example in an OpenAPI spec against its schema.

Strict mode (default) treats objects as closed (additionalProperties: false unless the
schema says otherwise), which surfaces fields that appear in examples but not in the
documented tables.

Usage: check_examples.py [huawei-health-kit/openapi.yaml] [--loose]
"""

import copy
import sys

import yaml
from jsonschema import Draft202012Validator

METHODS = {"get", "put", "post", "patch", "delete"}


def close_objects(node):
    if isinstance(node, dict):
        if "properties" in node and "additionalProperties" not in node:
            node["additionalProperties"] = False
        for v in node.values():
            close_objects(v)
    elif isinstance(node, list):
        for v in node:
            close_objects(v)


def examples_of(media):
    if "example" in media:
        yield "example", media["example"]
    for name, ex in (media.get("examples") or {}).items():
        if "value" in ex:
            yield name, ex["value"]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    strict = "--loose" not in sys.argv
    spec = yaml.safe_load(open(args[0] if args else "huawei-health-kit/openapi.yaml"))
    components = copy.deepcopy(spec.get("components", {}))
    if strict:
        close_objects(components)

    def check(where, schema, value):
        schema = copy.deepcopy(schema)
        if strict:
            close_objects(schema)
        root = {**schema, "components": components}
        try:
            errors = sorted(
                Draft202012Validator(root).iter_errors(value),
                key=lambda e: list(e.path),
            )
        except Exception as e:  # e.g. unresolved $ref
            print(f"{where}: cannot validate: {str(e).splitlines()[0][:200]}")
            return 1
        for e in errors[:8]:
            loc = "/".join(str(p) for p in e.absolute_path) or "(root)"
            print(f"{where}: {loc}: {e.message[:200]}")
        if len(errors) > 8:
            print(f"{where}: ... {len(errors) - 8} more")
        return len(errors)

    total = checked = 0
    for group in ("paths", "webhooks"):
        for path, item in (spec.get(group) or {}).items():
            for method, op in item.items():
                if method not in METHODS:
                    continue
                name = op.get("operationId", f"{method} {path}")
                media = (
                    (op.get("requestBody") or {})
                    .get("content", {})
                    .get("application/json")
                )
                if media:
                    for ex_name, ex in examples_of(media):
                        checked += 1
                        total += check(
                            f"{name} request[{ex_name}]", media["schema"], ex
                        )
                for code, resp in op.get("responses", {}).items():
                    media = (resp.get("content") or {}).get("application/json")
                    if media:
                        for ex_name, ex in examples_of(media):
                            checked += 1
                            total += check(
                                f"{name} {code}[{ex_name}]", media["schema"], ex
                            )
    print(f"{checked} examples checked, {total} errors", file=sys.stderr)
    sys.exit(1 if total else 0)


if __name__ == "__main__":
    main()
