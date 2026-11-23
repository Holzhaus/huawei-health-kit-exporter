#!/usr/bin/env python3
# Copyright (c) 2026 Jan Holthuis <jan.holthuis@rub.de>
#
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of
# the MPL was not distributed with this file, You can obtain one at http://mozilla.org/MPL/2.0/.
#
# SPDX-License-Identifier: MPL-2.0

"""Parse downloaded Huawei doc HTML (docs/html/*.html) into ordered blocks.

Output: docs/parsed/<docId>.json, a list of blocks:
  {"t": "h", "level": 4, "text": "..."}
  {"t": "p", "text": "..."}
  {"t": "table", "rows": [["cell", ...], ...], "head": bool}   # head: first row came from <thead>/<th>
  {"t": "pre", "text": "..."}
"""

import json
import pathlib
import re
import sys
from html.parser import HTMLParser

BLOCK_TEXT = {"p", "li", "dt", "dd"}


def clean(s):
    s = s.replace("\xa0", " ")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r" *\n *", "\n", s)
    return re.sub(r"\n{2,}", "\n", s).strip()


class P(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks = []
        self.stack = (
            []
        )  # open table contexts: {"rows": [], "row": None, "cell": None, "head": False}
        self.buf = None  # text buffer for current p/heading outside of tables
        self.kind = None
        self.pre = None
        self.in_thead = False

    # --- helpers
    def _flush(self):
        if self.buf is not None:
            text = clean("".join(self.buf))
            if text:
                if self.kind.startswith("h"):
                    self.blocks.append(
                        {"t": "h", "level": int(self.kind[1]), "text": text}
                    )
                else:
                    self.blocks.append({"t": "p", "text": text})
        self.buf, self.kind = None, None

    @staticmethod
    def _fill_spans(t, to_end=False):
        """Insert cells carried down from a rowspan in an earlier row."""
        while True:
            col = len(t["row"])
            span = t["spans"].get(col)
            if not span:
                if to_end and any(c > col for c in t["spans"]):
                    col = min(c for c in t["spans"] if c > col)
                    while len(t["row"]) < col:
                        t["row"].append("")
                    continue
                return
            t["row"].append(span[1])
            span[0] -= 1
            if span[0] == 0:
                del t["spans"][col]

    def handle_starttag(self, tag, attrs):
        if self.pre is not None:
            if tag == "br":
                self.pre.append("\n")
            return
        if tag == "pre":
            self._flush()
            self.pre = []
            return
        if tag == "table":
            self._flush()
            self.stack.append(
                {
                    "rows": [],
                    "row": None,
                    "cell": None,
                    "head": False,
                    "spans": {},
                    "attrs": None,
                }
            )
            return
        if self.stack:
            t = self.stack[-1]
            if tag == "thead":
                self.in_thead = True
            elif tag == "tr":
                t["row"] = []
            elif tag in ("td", "th"):
                t["cell"] = []
                t["attrs"] = dict(attrs)
                if self.in_thead and not t["rows"]:
                    t["head"] = True
            elif (
                tag in ("p", "br", "li", "div") and t["cell"] is not None and t["cell"]
            ):
                t["cell"].append("\n")
            return
        if re.fullmatch(r"h[1-6]", tag) or tag in BLOCK_TEXT:
            self._flush()
            self.buf, self.kind = [], tag if tag.startswith("h") else "p"
        elif tag == "br" and self.buf is not None:
            self.buf.append("\n")

    def handle_endtag(self, tag):
        if self.pre is not None:
            if tag == "pre":
                text = "".join(self.pre).strip("\n")
                (
                    self.stack[-1]["cell"].append(text)
                    if self.stack and self.stack[-1]["cell"] is not None
                    else self.blocks.append({"t": "pre", "text": text})
                )
                self.pre = None
            return
        if self.stack:
            t = self.stack[-1]
            if tag == "thead":
                self.in_thead = False
            elif tag in ("td", "th") and t["cell"] is not None and t["row"] is not None:
                text = clean("".join(t["cell"]))
                a = t["attrs"] or {}
                for _ in range(int(a.get("colspan") or 1)):
                    self._fill_spans(t)
                    rs = int(a.get("rowspan") or 1)
                    if rs > 1:
                        t["spans"][len(t["row"])] = [rs - 1, text]
                    t["row"].append(text)
                t["cell"] = None
            elif tag == "tr" and t["row"] is not None:
                self._fill_spans(t, to_end=True)
                if any(t["row"]):
                    t["rows"].append(t["row"])
                t["row"] = None
            elif tag == "table":
                self.stack.pop()
                block = {"t": "table", "rows": t["rows"], "head": t["head"]}
                if self.stack and self.stack[-1]["cell"] is not None:
                    # nested table: inline as text
                    self.stack[-1]["cell"].append(
                        "\n" + "\n".join(" | ".join(r) for r in t["rows"])
                    )
                else:
                    self.blocks.append(block)
            return
        if re.fullmatch(r"h[1-6]", tag) or tag in BLOCK_TEXT:
            self._flush()

    def handle_data(self, data):
        if self.pre is not None:
            self.pre.append(data)
        elif self.stack and self.stack[-1]["cell"] is not None:
            self.stack[-1]["cell"].append(data)
        elif self.buf is not None:
            self.buf.append(data)
        elif data.strip():
            # loose text, e.g. directly inside a div
            self.blocks.append({"t": "p", "text": clean(data)})


def parse(path):
    p = P()
    p.feed(path.read_text())
    p._flush()
    return p.blocks


if __name__ == "__main__":
    root = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "docs")
    out = root / "parsed"
    out.mkdir(exist_ok=True)
    for f in sorted((root / "html").glob("*.html")):
        (out / f"{f.stem}.json").write_text(
            json.dumps(parse(f), indent=1, ensure_ascii=False)
        )
    print(f"parsed {len(list(out.glob('*.json')))} pages into {out}")
