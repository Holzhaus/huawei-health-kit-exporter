# Copyright (c) 2026 Jan Holthuis <jan.holthuis@rub.de>
#
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of
# the MPL was not distributed with this file, You can obtain one at http://mozilla.org/MPL/2.0/.
#
# SPDX-License-Identifier: MPL-2.0

"""Dump YAML in the layout the `yamlfmt` pre-commit hook writes, so generated files pass it."""

import re

import yaml


class Dumper(yaml.SafeDumper):
    """Emit the layout of the `yamlfmt` pre-commit hook (ruamel mapping=4, sequence=6,
    offset=4): mappings indented by 4, the "- " of a sequence indented by 4 under its parent
    key, and the content of an item 2 columns right of its dash."""

    def ignore_aliases(self, data):
        return True

    def expect_block_sequence(self):
        # in an item ("- - x") the dash follows the parent's dash; elsewhere it is indented
        self.indents.append(self.indent)
        base = self.indent or 0
        self.indent = base + (2 if self.sequence_context else self.best_indent)
        self.state = self.expect_first_block_sequence_item

    def expect_block_mapping(self):
        if self.sequence_context:  # first key right after the "- "
            self.indents.append(self.indent)
            self.indent += 2
            self.state = self.expect_first_block_mapping_key
        else:
            super().expect_block_mapping()


# YAML 1.2 (OpenAPI 3.1, ruamel/yamlfmt) reads these as numbers where PyYAML's YAML 1.1
# resolver sees strings and leaves them unquoted, e.g. `+0800` (yamlfmt turns it into `0800`).
yaml12_number = re.compile(
    r"[-+]?[0-9]+|0o[0-7]+|0x[0-9a-fA-F]+"
    r"|[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?"
    r"|[-+]?\.(inf|Inf|INF)|\.(nan|NaN|NAN)"
)


def str_repr(dumper, data):
    style = "|" if "\n" in data else None
    if style is None and yaml12_number.fullmatch(data):
        style = "'"
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


Dumper.add_representer(str, str_repr)
Dumper.add_representer(  # `key:` rather than `key: null`, as yamlfmt writes it
    type(None), lambda d, _: d.represent_scalar("tag:yaml.org,2002:null", "")
)


def dump(data):
    """Return `data` as YAML text, without the leading `---` document marker."""
    text = yaml.dump(
        data,
        Dumper=Dumper,
        sort_keys=False,
        allow_unicode=True,
        indent=4,
        width=150,
        explicit_start=True,
    )
    return text.removeprefix("---\n")
