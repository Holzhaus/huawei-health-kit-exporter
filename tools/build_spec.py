#!/usr/bin/env python3
# Copyright (c) 2026 Jan Holthuis <jan.holthuis@rub.de>
#
# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0. If a copy of
# the MPL was not distributed with this file, You can obtain one at http://mozilla.org/MPL/2.0/.
#
# SPDX-License-Identifier: MPL-2.0

"""Generate openapi.yaml from the parsed Huawei Health Kit REST docs.

Inputs:
  docs/catalog.txt      catalog tree (fetch_docs.py tree ... > docs/catalog.txt)
  docs/parsed/*.json    parsed pages (parse_docs.py)
  tools/overrides.yaml  hand-written fixes, deep-merged over the generated spec

Usage: build_spec.py [--out openapi.yaml]
Prints warnings for anything it could not map (unknown types, unparsable examples, extra tables).
Exits with an error, without writing, when an override no longer matches the generated spec (see
deep_merge), an operationId/extraParameters entry points at a page or operation that no longer
exists, or a $ref does not resolve.
"""

import argparse
import copy
import json
import pathlib
import re
import sys

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
DOC_URL = "https://developer.huawei.com/consumer/en/doc/HMSCore-References/"
API_BASE = "https://health-api.cloud.huawei.com/healthkit/v2"
SPECIAL_PAGES = {
    "api_server-0000001050116803",
    "rest-overview-0000001254420693",
    "public-parameter-0000001050202130",
    "data-model-0000001054556973",
    "error-code-0000001054236973",
}
STD_HEADERS = {
    "content-type": None,
    "authorization": None,
    "x-client-id": "XClientId",
    "x-version": "XVersion",
    "x-caller-trace-id": "XCallerTraceId",
}
# Data model headings -> component names used in Type columns
MODEL_ALIASES = {
    "DataType.Field": "DataTypeField",
    "SamplePoint.Value": "SamplePointValue",
    "SamplePoint.Value.Map": "SamplePointMap",
    "SamplePoint.Value.Map.Value": "SamplePointMapVal",
}
# Type names used in tables that mean another component, with the reason
TYPE_ALIASES = {
    "HealthRecords": (
        "HealthRecord",
        "CONTRADICTION: the table types this as `List<HealthRecords>`, but `HealthRecords` is the "
        "wrapper model (healthRecords/timeZone/cursor), and the text says 'see the HealthRecord data "
        "model'. The examples match HealthRecord, so the items are HealthRecord.",
    ),
}

warnings = []


def warn(msg):
    warnings.append(msg)


# ---------------------------------------------------------------- notes -> YAML comments
#
# A note is stored on the *parent* dict under NOTES_KEY as {child key: [text, ...]}, so it travels
# with the data through merges and copies. Right before writing, the notes are collected with their
# paths and written as `#` comments above the line of that key.

NOTES_KEY = "__notes__"


def note(parent, key, text):
    parent.setdefault(NOTES_KEY, {}).setdefault(key, []).append(text)


def pop_notes(node, path=(), out=None):
    """Remove all notes from the tree -> {path tuple: [text, ...]}."""
    out = {} if out is None else out
    if isinstance(node, dict):
        if isinstance(node.get("$comment"), str) and path:
            out.setdefault(path, []).append(node.pop("$comment").strip())
        for key, texts in node.pop(NOTES_KEY, {}).items():
            out.setdefault(path + (str(key),), []).extend(texts)
        for k, v in node.items():
            pop_notes(v, path + (str(k),), out)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            pop_notes(v, path + (str(i),), out)
    return out


def _split_key(s):
    """'key: value' -> (key, value) for a YAML block mapping line, else None."""
    if s[:1] in ("'", '"'):
        q, i = s[0], 1
        while i < len(s):
            if s[i] == q:
                if q == "'" and s[i + 1 : i + 2] == "'":
                    i += 2
                    continue
                break
            i += 2 if q == '"' and s[i] == "\\" else 1
        raw, rest = s[: i + 1], s[i + 1 :]
        if not re.match(r":(?: |$)", rest):
            return None
        key = raw[1:-1].replace("''", "'") if q == "'" else json.loads(raw)
        return key, rest[1:].strip()
    m = re.match(r"([^#\s][^\n]*?):(?: (.*)|$)", s)
    return (m[1], (m[2] or "").strip()) if m else None


def insert_comments(text, notes, width=100):
    """Insert notes as comments above the lines whose YAML path they name.

    Works on the block output of the Dumper in main(): indentation-based mappings, sequences whose
    "- " is indented under the parent key, and scalars that may continue on more-indented lines.
    """
    out, stack, skip_above, placed = [], [], None, set()
    for line in text.split("\n"):
        stripped = line.lstrip(" ")
        indent = len(line) - len(stripped)
        if skip_above is not None and (not stripped or indent > skip_above):
            out.append(line)  # continuation of a multi-line scalar
            continue
        skip_above = None
        if not stripped:
            out.append(line)
            continue
        paths = []
        if stripped.startswith("- ") or stripped == "-":
            while stack and (
                stack[-1][0] > indent
                or (stack[-1][0] == indent and stack[-1][2] == "item")
            ):
                stack.pop()
            parent = stack[-1] if stack else None
            idx = 0
            if parent is not None:
                idx = parent[3]
                parent[3] += 1
            stack.append([indent, str(idx), "item", 0])
            paths.append(tuple(e[1] for e in stack))
            rest, kindent = stripped[2:], indent + 2
            kv = _split_key(rest) if rest else None
            if kv:
                stack.append([kindent, str(kv[0]), "key", 0])
                paths.append(tuple(e[1] for e in stack))
                if kv[1]:
                    skip_above = kindent
            elif rest:
                skip_above = indent
        else:
            kv = _split_key(stripped)
            if kv:
                while stack and stack[-1][0] >= indent:
                    stack.pop()
                stack.append([indent, str(kv[0]), "key", 0])
                paths.append(tuple(e[1] for e in stack))
                if kv[1]:
                    skip_above = indent
            else:
                skip_above = indent - 1
        for p in paths:
            for t in notes.get(p, []):
                for para in t.split("\n"):
                    for chunk in _wrap(para, width - indent):
                        out.append(
                            " " * indent + "# " + chunk if chunk else " " * indent + "#"
                        )
            if p in notes:
                placed.add(p)
        out.append(line)
    for p in notes:
        if p not in placed:
            warn(f"note not placed (no line for {'/'.join(p)}): {notes[p][0][:80]}")
    return "\n".join(out)


def _wrap(text, width):
    import textwrap

    return textwrap.wrap(
        text, max(width, 40), break_long_words=False, break_on_hyphens=False
    ) or [""]


# ---------------------------------------------------------------- loading


def load_catalog():
    """docId -> (title, parent section title)."""
    out, stack = {}, []
    for line in (DOCS / "catalog.txt").read_text().splitlines():
        m = re.match(r"( *)(.*?)  \[(.*)\]$", line)
        if not m:
            continue
        depth = len(m[1]) // 2
        stack[depth:] = [m[2]]
        out[m[3]] = (m[2], stack[1] if depth >= 2 else m[2])
    return out


def load_page(doc_id):
    return json.loads((DOCS / "parsed" / f"{doc_id}.json").read_text())


# ---------------------------------------------------------------- types


def schema_for_type(t, known):
    t = t.strip()
    low = t.lower()
    prim = {
        "string": {"type": "string"},
        "long": {"type": "integer", "format": "int64"},
        "integer": {"type": "integer", "format": "int32"},
        "int": {"type": "integer", "format": "int32"},
        "double": {"type": "number", "format": "double"},
        "float": {"type": "number", "format": "float"},
        "boolean": {"type": "boolean"},
        "map": {"type": "object"},
        "object": {"type": "object"},
    }
    if low in prim:
        return dict(prim[low])
    if t.endswith("[]"):
        return {"type": "array", "items": schema_for_type(t[:-2], known)}
    m = re.fullmatch(r"(?i)(?:list|array)\s*<\s*(.+)\s*>", t)
    if m:
        return {"type": "array", "items": schema_for_type(m[1], known)}
    m = re.fullmatch(r"(?i)map\s*<\s*([^,]+?)\s*,\s*(.+)\s*>", t)
    if m:
        s = {"type": "object", "additionalProperties": schema_for_type(m[2], known)}
        if m[1].lower() in ("integer", "int", "long"):
            s["propertyNames"] = {"pattern": "^-?[0-9]+$"}
        return s
    name = TYPE_ALIASES[t][0] if t in TYPE_ALIASES else t
    if name not in known:
        warn(f"unknown type {t!r}")
    return {"$ref": f"#/components/schemas/{name}"}


def table_dicts(table):
    head = [h.strip() for h in table["rows"][0]]
    out = []
    for row in table["rows"][1:]:
        d = dict(zip(head, row))
        out.append(d)
    return head, out


def is_note(name):
    return bool(re.match(r"(?i)^(note|caution|notice)\b", name.strip()))


def describe(d):
    parts = [d.get("Description", "").strip()]
    restr = d.get("Restrictions", "").strip()
    if restr and restr != "-":
        parts.append(restr)
    mand = d.get("Mandatory", "").strip()
    if mand and mand.lower() not in ("yes", "no"):
        parts.append(f"Mandatory: {mand}")
    return "\n\n".join(p for p in parts if p and p != "-")


def object_from_table(table, known):
    """Build an object schema from a Parameter/Type/Mandatory/Description table."""
    _, rows = table_dicts(table)
    props, required, notes = {}, [], []
    for d in rows:
        name = d.get("Parameter", "").strip()
        if not name or is_note(name) or "Type" not in d:
            if name:
                notes.append(name)
            continue
        name = name.split("\n")[0].strip()
        s = schema_for_type(d["Type"], known)
        desc = describe(d)
        if desc:
            s["description"] = desc  # OpenAPI 3.1 allows siblings next to $ref
        props[name] = s
        for alias, (_, why) in TYPE_ALIASES.items():
            if re.search(rf"\b{alias}\b", d["Type"]):
                note(props, name, why)
        mand = d.get("Mandatory", "").strip()
        if mand.lower() == "yes":
            required.append(name)
        elif mand and mand.lower() != "no":
            note(
                props,
                name,
                f"DECISION: the Mandatory column says '{mand}'. That condition can't be "
                "expressed per field here, so the field is optional and the condition is in "
                "the description.",
            )
    obj = {"type": "object", "properties": props}
    if required:
        obj["required"] = required
    if notes:
        obj["description"] = "\n\n".join(notes)
    return obj


# ---------------------------------------------------------------- data model


def build_models(extra_types):
    blocks = load_page("data-model-0000001054556973")
    models, order, last, current = {}, [], None, None
    for b in blocks:
        if b["t"] == "h" and b["level"] > 1:
            current = b["text"].strip()
        elif b["t"] == "table" and current:
            head = b["rows"][0]
            if current.startswith("[") and last:
                # value-range sub table belonging to the previous model's `name` field
                txt = "\n".join(
                    "| " + " | ".join(r) + " |"
                    for r in [head, ["---"] * len(head), *b["rows"][1:]]
                )
                models[last].setdefault("_name_ranges", []).append(txt)
                continue
            if len(head) < 2 or head[1] != "Type":
                warn(f"data model {current}: unexpected table header {head}")
                continue
            name = MODEL_ALIASES.get(current, current)
            models[name] = {"title": current, "_table": b}
            order.append(name)
            last = name
            current = None
    known = set(models) | set(extra_types)
    for name in order:
        tbl = models[name].pop("_table")
        title = models[name].pop("title")
        ranges = models[name].pop("_name_ranges", [])
        models[name] = object_from_table(tbl, known)
        if ranges and "name" in models[name]["properties"]:
            prop = models[name]["properties"]["name"]
            prop["description"] = "\n\n".join(
                [
                    prop.get("description", ""),
                    "Allowed names and value ranges:",
                    *ranges,
                ]
            ).strip()
            note(
                models[name]["properties"],
                "name",
                "DECISION: on the Data Model page this model is followed by an untitled value-range table "
                "(Parameter/Unit/Min/Max). It is appended to this description as Markdown.",
            )
        if title != name:
            models[name]["description"] = (
                f"Data model `{title}`. " + models[name].get("description", "")
            ).strip()
            note(
                models,
                name,
                f"DECISION: the Data Model page calls this `{title}`; renamed to `{name}`, "
                "the name the Type columns of other tables use.",
            )
        models[name]["externalDocs"] = {"url": DOC_URL + "data-model-0000001054556973"}
    return models


# ---------------------------------------------------------------- endpoints


def split_sections(blocks):
    """-> list of (h4 section, sub label, status, block)."""
    out, sec, sub, status = [], None, None, None
    for b in blocks:
        if b["t"] == "h" and b["level"] > 1:
            sec, sub = b["text"].strip(), None
            continue
        if b["t"] == "p":
            txt = b["text"].strip()
            m = re.match(r"(?i)when the status code is (\d{3})", txt)
            if m:
                status = m[1]
                continue
            if re.fullmatch(r"(?i)(request|response) (header|body)s?", txt):
                sub = txt.lower().rstrip("s")
                continue
        out.append((sec, sub, status, b))
    return out


EXAMPLE_REPAIRS = [
    (r",(\s*[}\]])", r"\1", 0, "trailing commas removed"),
    (r"\s//[^\n\"]*$", "", re.M, "`//` comments removed"),
    (r"([{,]\s*)(-?\d+)\s*:", r'\1"\2":', 0, "unquoted numeric keys quoted"),
    (r'"[ \t]*\n(\s*")', r'",\n\1', 0, "missing commas between lines added"),
]


def parse_example(text, kind):
    """Return (json body or None, headers dict, list of repairs applied)."""
    i = min([p for p in (text.find("{"), text.find("[")) if p >= 0], default=-1)
    headers = {}
    head = text[:i] if i >= 0 else text
    for line in head.splitlines():
        m = re.match(r"^([A-Za-z][\w-]*):\s*(.*)$", line.strip())
        if m and not line.strip().lower().startswith("http"):
            headers[m[1]] = m[2]
    if i < 0:
        return None, headers, []
    body, fixes = text[i:], []
    try:
        value = json.loads(body)
    except json.JSONDecodeError:
        for pattern, repl, flags, what in EXAMPLE_REPAIRS:
            fixed = re.sub(pattern, repl, body, flags=flags)
            if fixed != body:
                body = fixed
                fixes.append(what)
        try:
            value = json.loads(body)
        except json.JSONDecodeError as e:
            warn(f"{kind}: could not parse example JSON ({e.msg} at line {e.lineno})")
            return None, headers, []
    cleaned = nullify(value)
    if cleaned != value:
        fixes.append('string "null" values replaced by JSON null')
    return cleaned, headers, fixes


def example_note(parent, key, fixes):
    if fixes:
        note(
            parent,
            key,
            "DECISION: example copied from the docs with these repairs: "
            + "; ".join(fixes)
            + ".",
        )


def markdown_table(tbl):
    rows = tbl["rows"]
    return "\n".join(
        "| " + " | ".join(c.replace("\n", "<br>").replace("|", "\\|") for c in r) + " |"
        for r in [rows[0], ["---"] * len(rows[0]), *rows[1:]]
    )


def props_of(schema):
    return {k: v for k, v in schema.get("properties", {}).items() if k != NOTES_KEY}


def nullify(x):
    """The docs write JSON null as the string "null"."""
    if x == "null":
        return None
    if isinstance(x, dict):
        return {k: nullify(v) for k, v in x.items()}
    if isinstance(x, list):
        return [nullify(v) for v in x]
    return x


def param_schema(type_, known):
    s = schema_for_type(type_, known)
    return s


def build_operation(doc_id, title, section, known):
    blocks = load_page(doc_id)
    parts = split_sections(blocks)
    texts = {}
    proto = None
    tables = {}
    examples = {}
    status = "200"
    last_p, last_key = None, None
    for sec, sub, st, b in parts:
        if st:
            status = st
        if (sec, sub) != last_key:
            last_p, last_key = None, (sec, sub)
        if b["t"] == "table":
            b = {**b, "caption": last_p}
            last_p = None
            if sec == "API Prototype":
                proto = {
                    r[0].strip(): r[1].strip() if len(r) > 1 else "" for r in b["rows"]
                }
                continue
            key = (sec, sub)
            tables.setdefault(key, []).append(b)
        elif b["t"] == "p":
            texts.setdefault(sec, []).append(b["text"])
            last_p = b["text"]
        elif b["t"] == "pre":
            if sec in ("Request Example", "Response Example"):
                examples.setdefault(sec, []).append(b["text"])
            else:
                texts.setdefault(sec, []).append("```\n" + b["text"] + "\n```")

    if not proto:
        return None
    method = (proto.get("Protocol") or proto.get("Method") or "").split()[-1].lower()
    url = proto.get("URL", "").strip()
    is_webhook = not url.startswith(API_BASE)
    path_q = (
        url[len(API_BASE) :] if not is_webhook else re.sub(r"^https?://[^/]+", "", url)
    )
    path, _, query = path_q.partition("?")
    path = re.sub(r"\s+", "", path)
    url_query = {}
    for kv in filter(None, query.split("&")):
        k, _, v = kv.partition("=")
        url_query.setdefault(k.strip(), v.strip())

    op = {
        "operationId": None,
        "tags": [section],
        "summary": title,
        "externalDocs": {"url": DOC_URL + doc_id},
    }
    desc = []
    for sec in ("Function", "Scenario", "Restrictions"):
        t = [x for x in texts.get(sec, []) if x.strip() not in ("None.", "None", "-")]
        if t:
            desc.append(f"**{sec}**\n\n" + "\n\n".join(t))
    for sec, ts in texts.items():
        if sec not in (
            "Function",
            "Scenario",
            "Restrictions",
            "API Prototype",
            "Result Codes",
            "Request Parameters",
            "Response Parameters",
            "Route Parameters",
            "Query Parameters",
            "Request Example",
            "Response Example",
            None,
        ):
            desc.append(f"**{sec}**\n\n" + "\n\n".join(ts))
    for sec in ("Restrictions",):
        for tbl in tables.get((sec, None), []):
            desc.append(markdown_table(tbl))
    if desc:
        op["description"] = "\n\n".join(desc)

    params = []
    seen = set()

    def add_param(d, where):
        name = d.get("Parameter", "").strip()
        if not name or is_note(name) or name in seen:
            return None
        seen.add(name)
        p = {"name": name, "in": where}
        if where == "path" or d.get("Mandatory", "").strip().lower() == "yes":
            p["required"] = True
        dsc = describe(d)
        if dsc:
            p["description"] = dsc
        p["schema"] = param_schema(d.get("Type", "String"), known)
        if p["schema"].get("type") == "array":
            p["style"], p["explode"] = "form", True
            if where == "query":
                note(
                    p,
                    "name",
                    f"DECISION: documented as `{d.get('Type')}`; the docs never say how lists are "
                    "sent. Modeled as a repeated parameter (`?x=a&x=b`), as in the request "
                    "example of 'Querying the Latest Sampling Data'.",
                )
        mand = d.get("Mandatory", "").strip()
        if mand and mand.lower() not in ("yes", "no"):
            note(
                p,
                "name",
                f"DECISION: Mandatory column says '{mand}'; treated as optional.",
            )
        params.append(p)
        return p

    for tbl in tables.get(("Route Parameters", None), []):
        for d in table_dicts(tbl)[1]:
            add_param(d, "path")
    for tbl in tables.get(("Query Parameters", None), []):
        for d in table_dicts(tbl)[1]:
            add_param(d, "query")
    for tbl in tables.get(("Request Parameters", "request header"), []):
        for d in table_dicts(tbl)[1]:
            name = d.get("Parameter", "").strip()
            low = name.lower()
            if is_note(name) or not name:
                continue
            if low in STD_HEADERS:
                ref = STD_HEADERS[low]
                if ref and not is_webhook:
                    params.append({"$ref": f"#/components/parameters/{ref}"})
                continue
            # The athletic performance pages list their query parameters as headers.
            p = add_param(d, "query" if name in url_query else "header")
            if p and p["in"] == "query":
                note(
                    p,
                    "name",
                    "CONTRADICTION: listed in the page's Request Header table, but the API "
                    "prototype URL carries it in the query string. Modeled as a query parameter.",
                )
    for k, v in url_query.items():
        if k not in seen:
            seen.add(k)
            p = {"name": k, "in": "query", "schema": {"type": "string"}}
            if v and v not in ("***", "xxx"):
                p["schema"]["enum"] = [v]
                p["required"] = True
                p["description"] = (
                    f"Fixed value `{v}` (from the URL in the API prototype)."
                )
                note(
                    p,
                    "name",
                    f"DECISION: not in any parameter table, only in the prototype URL as `{k}={v}`. "
                    "Modeled as a required parameter with that single value.",
                )
            else:
                note(
                    p,
                    "name",
                    "DECISION: not in any parameter table, only in the prototype URL; "
                    "type unknown, so string.",
                )
            warn(f"{doc_id}: query param {k!r} only in URL, added as string")
            params.append(p)
    for name in re.findall(r"{(\w+)}", path):
        if name not in seen:
            warn(f"{doc_id}: path param {name!r} has no table")
            p = {
                "name": name,
                "in": "path",
                "required": True,
                "schema": {"type": "string"},
            }
            note(
                p,
                "name",
                "DECISION: path parameter without a Route Parameters table; type assumed string.",
            )
            params.append(p)
    if params:
        op["parameters"] = params

    # request body
    req_tables = tables.get(("Request Parameters", "request body"), [])
    req_ex, req_fixes = None, []
    if examples.get("Request Example"):
        req_ex, _, req_fixes = parse_example(
            examples["Request Example"][0], f"{doc_id} request"
        )
    req_ctype = "application/json"
    for tbl in tables.get(("Request Parameters", "request header"), []):
        for d in table_dicts(tbl)[1]:
            if d.get(
                "Parameter", ""
            ).strip().lower() == "content-type" and "xml" in d.get("Description", ""):
                req_ctype = "application/xml"
    if req_tables and req_ctype != "application/json":
        md = []
        for tbl in req_tables:
            if tbl.get("caption"):
                md.append(tbl["caption"])
            md.append(markdown_table(tbl))
        content = {"schema": {"type": "string", "description": "\n\n".join(md)}}
        raw = examples.get("Request Example", [""])[0]
        if "<" in raw:
            content["example"] = raw[raw.index("<") :]
        op["requestBody"] = {"required": True, "content": {req_ctype: content}}
        note(
            op,
            "requestBody",
            f"DECISION: the request header table gives Content-type {req_ctype} (a GPX "
            "document). The page's field tables describe GPX elements and extensions, not "
            "JSON, so the body is a string and the tables are kept as Markdown in its "
            "description.",
        )
    elif req_tables:
        schema, why = body_schema(req_tables, known, doc_id, "request", req_ex)
        content = {"schema": schema}
        for w in why:
            note(content, "schema", w)
        if req_ex is not None:
            content["example"] = req_ex
            example_note(content, "example", req_fixes)
        op["requestBody"] = {"required": True, "content": {"application/json": content}}

    # response
    resp = {
        "description": (
            "OK"
            if status == "200"
            else ("No Content" if status == "204" else f"HTTP {status}")
        )
    }
    headers = {}
    for tbl in tables.get(("Response Parameters", "response header"), []):
        for d in table_dicts(tbl)[1]:
            name = d.get("Parameter", "").strip()
            if name.lower() == "content-type" or is_note(name) or not name:
                continue
            if name.lower() == "x-health-app-privacy":
                headers[name] = {"$ref": "#/components/headers/XHealthAppPrivacy"}
            else:
                headers[name] = {
                    "description": describe(d),
                    "schema": param_schema(d.get("Type", "String"), known),
                }
    if headers:
        resp["headers"] = headers
    res_tables = tables.get(("Response Parameters", "response body"), [])
    if res_tables and status != "204":
        ex, fixes = None, []
        if examples.get("Response Example"):
            ex, _, fixes = parse_example(
                examples["Response Example"][0], f"{doc_id} response"
            )
        schema, why = body_schema(res_tables, known, doc_id, "response", ex)
        content = {"schema": schema}
        for w in why:
            note(content, "schema", w)
        if ex is not None:
            content["example"] = ex
            example_note(content, "example", fixes)
        resp["content"] = {"application/json": content}
    op["responses"] = {status: resp}
    for code, ref in (
        ("400", "BadRequest"),
        ("401", "Unauthorized"),
        ("403", "Forbidden"),
        ("404", "NotFound"),
        ("500", "InternalServerError"),
        ("503", "ServiceUnavailable"),
    ):
        if not is_webhook:
            op["responses"][code] = {"$ref": f"#/components/responses/{ref}"}

    # leftover tables we did not place
    for (sec, sub), tbls in tables.items():
        if (sec, sub) in {
            ("Route Parameters", None),
            ("Query Parameters", None),
            ("Restrictions", None),
            ("Request Parameters", "request header"),
            ("Request Parameters", "request body"),
            ("Response Parameters", "response header"),
            ("Response Parameters", "response body"),
        }:
            continue
        warn(
            f"{doc_id}: unplaced table(s) in {sec!r}/{sub!r}: {[t['rows'][0][:3] for t in tbls]}"
        )
    return {
        "path": path,
        "method": method,
        "op": op,
        "webhook": is_webhook,
        "doc_id": doc_id,
    }


def body_schema(tbls, known, doc_id, kind, example=None):
    """-> (schema, [reasons]) for a request/response body table."""
    first = tbls[0]
    if len(tbls) > 1:
        warn(
            f"{doc_id} {kind}: {len(tbls) - 1} extra body table(s) "
            f"{[','.join(r[0] for r in t['rows'][1:])[:60] for t in tbls[1:]]}"
        )
    head, rows = table_dicts(first)
    real = [d for d in rows if d.get("Parameter") and not is_note(d["Parameter"])]
    # A single row whose "name" is itself a type, e.g. Map<Integer, AthleticPerformance>
    if len(real) == 1 and re.search(r"[<>]", real[0]["Parameter"]):
        s = schema_for_type(real[0]["Parameter"], known)
        s["description"] = describe(real[0])
        return s, [
            f"CONTRADICTION: the body table has one row whose Parameter column holds a type "
            f"(`{real[0]['Parameter']}`, with Type `{real[0].get('Type')}`) instead of a field name. "
            "The example shows that the whole body is that type, so it is modeled that way."
        ]
    obj = object_from_table(first, known)
    props = props_of(obj)
    fields = set(props)

    # Unwrap `{x: Model}` / `{x: [..]}` when the example shows the bare object or list.
    if len(fields) == 1 and example is not None:
        ((prop, ps),) = props.items()
        bare = (isinstance(example, list) and ps.get("type") == "array") or (
            isinstance(example, dict) and prop not in example and "$ref" in ps
        )
        if bare:
            warn(
                f"{doc_id} {kind}: unwrapped single field {prop!r} (example shows the bare value)"
            )
            ps = dict(ps)
            ps["description"] = (
                ps.get("description", "")
                + f"\n\nNote: the reference table documents this body as "
                f'`{{"{prop}": ...}}`, but the documented example is the bare value.'
            ).strip()
            shape = (
                "a JSON array"
                if isinstance(example, list)
                else f"an object without the `{prop}` key"
            )
            return ps, [
                f'CONTRADICTION: the {kind} body table documents a wrapper object `{{"{prop}": ...}}`, '
                f"but the documented example is {shape}. The example wins, so the wrapper is removed. "
                "If the real API does wrap it, restore the wrapper here."
            ]

    # The table documents one item, the example is a list of them.
    if isinstance(example, list) and not (
        len(fields) == 1 and next(iter(props.values())).get("type") == "array"
    ):
        warn(
            f"{doc_id} {kind}: table describes one item, example is a list; using an array"
        )
        return {"type": "array", "items": obj}, [
            f"CONTRADICTION: the {kind} body table documents a single object ({', '.join(sorted(fields))}), "
            "but the documented example is a JSON array of such objects. Modeled as an array."
        ]

    # Reuse a data model when the table is (a subset of) it.
    if len(fields) >= 3:
        best = None
        for name, model in MODELS.items():
            mf = set(props_of(model))
            if fields <= mf and (best is None or len(mf) < len(props_of(MODELS[best]))):
                best = name
        if best:
            model = MODELS[best]
            why = (
                f"DECISION: the {kind} body table on this page lists {len(fields)} fields, all of which are "
                f"in the `{best}` data model, so it references that model instead of repeating it."
            )
            more = sorted(set(props_of(model)) - fields)
            if more:
                why += f" The model also has: {', '.join(more)}."
            req_t, req_m = set(obj.get("required", [])), set(model.get("required", []))
            if req_t != req_m:
                why += (
                    f" Required fields differ: this table requires [{', '.join(sorted(req_t))}], the model "
                    f"requires [{', '.join(sorted(req_m))}]. The model's version is used."
                )
            return {"$ref": f"#/components/schemas/{best}"}, [why]
    return obj, []


MODELS = {}


# ---------------------------------------------------------------- assemble

errors = []


def deep_merge(base, over, path=()):
    """Merge the overrides `over` into the generated `base`.

    Overrides must still match what was generated, so a rename or removal in the docs fails the build
    instead of leaving a stray entry:
      - a dict override for a key that was not generated is an error unless it says `$add: true`;
      - `$add: true` on a key that *was* generated is an error (the docs now cover it);
      - deleting (`null`) a key that was not generated is an error.
    New scalar/list keys inside a matched dict are allowed (e.g. adding `required` to a schema).
    A `$comment` in an override dict becomes a comment above its key.
    """
    for k, v in over.items():
        where = "/".join(path + (str(k),))
        add = False
        if isinstance(v, dict):
            v = dict(v)
            if "$comment" in v:
                note(base, k, v.pop("$comment").strip())
            add = v.pop("$add", False)
        exists = k in base
        if add and exists:
            errors.append(
                f"override {where}: marked `$add: true`, but the generated spec already has it "
                "(the docs may now cover it); review and merge or drop the override"
            )
        elif not exists and (v is None or (isinstance(v, dict) and not add)):
            errors.append(
                f"override {where}: not in the generated spec (renamed or removed in the docs?). "
                "Fix the override, or mark it `$add: true` if it is meant to add something new"
            )
            continue
        if v is None:
            base.pop(k, None)
        elif (
            isinstance(v, dict)
            and isinstance(base.get(k), dict)
            and not v.get("$replace")
            and not add
        ):
            deep_merge(base[k], v, path + (str(k),))
        else:
            if isinstance(v, dict):
                v = {kk: vv for kk, vv in v.items() if kk != "$replace"}
            base[k] = v
    return base


def merge_ops(a, b):
    """Two doc pages for the same method + path (e.g. sampleSet:polymerize)."""
    name_a, name_b = (
        re.sub(r"\W+", "_", o["summary"]).strip("_").lower() for o in (a, b)
    )
    a["summary"] = f"{a['summary']} / {b['summary']}"
    a["description"] = (
        a.get("description", "") + "\n\n---\n\n" + b.get("description", "")
    ).strip()
    a.setdefault("x-externalDocs-more", []).append(b["externalDocs"]["url"])
    for loc in (
        ("requestBody", "content", "application/json"),
        ("responses", "200", "content", "application/json"),
    ):
        sa, sb = a, b
        for k in loc:
            sa, sb = (sa or {}).get(k), (sb or {}).get(k)
        if not sa or not sb:
            continue
        pa, pb = sa["schema"].get("properties", {}), sb["schema"].get("properties", {})
        for k, v in props_of(sb["schema"]).items():
            pa.setdefault(k, v)
        for k, texts in pb.get(NOTES_KEY, {}).items():
            for t in texts:
                note(pa, k, t)
        ra, rb = set(sa["schema"].get("required", [])), set(
            sb["schema"].get("required", [])
        )
        if ra & rb:
            sa["schema"]["required"] = [k for k in sa["schema"]["required"] if k in rb]
        else:
            sa["schema"].pop("required", None)
        if "example" in sa and "example" in sb:
            sa["examples"] = {
                name_a: {
                    "summary": a["summary"].split(" / ")[0],
                    "value": sa.pop("example"),
                },
                name_b: {"summary": b["summary"], "value": sb["example"]},
            }
    return a


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "openapi.yaml"))
    args = ap.parse_args()

    overrides = yaml.safe_load((ROOT / "tools" / "overrides.yaml").read_text())
    op_ids = overrides.pop("operationIds", {})
    extra_params = overrides.pop("extraParameters", {})
    extra_types = set(overrides.get("components", {}).get("schemas", {}))
    models = build_models(extra_types)
    MODELS.update(models)
    known = set(models) | extra_types
    catalog = load_catalog()
    for doc_id in op_ids:
        if doc_id not in catalog:
            errors.append(
                f"operationIds: page {doc_id!r} is no longer in the catalog (renamed or removed?)"
            )

    spec = copy.deepcopy(overrides.pop("base"))
    spec.setdefault("paths", {})
    spec.setdefault("webhooks", {})
    tags = []
    for doc_id, (title, section) in catalog.items():
        if doc_id in SPECIAL_PAGES:
            continue
        built = build_operation(doc_id, title, section, known)
        if not built:
            if section == title:
                tags.append({"name": title, "externalDocs": {"url": DOC_URL + doc_id}})
            continue
        op = built["op"]
        op["operationId"] = op_ids.get(doc_id) or re.sub(r"\W", "", title.title())
        if doc_id not in op_ids:
            warn(f"{doc_id}: no operationId in overrides, using {op['operationId']}")
        if op["operationId"] in extra_params:
            for p in extra_params.pop(op["operationId"]):
                p = dict(p)
                if "$comment" in p:
                    note(p, "name", p.pop("$comment").strip())
                op.setdefault("parameters", []).append(p)
        if section not in [t["name"] for t in tags]:
            tags.append({"name": section, "externalDocs": {"url": DOC_URL + doc_id}})
        target = spec["webhooks"] if built["webhook"] else spec["paths"]
        key = op["operationId"] if built["webhook"] else built["path"]
        if built["webhook"]:
            op["security"] = []
            note(
                target,
                key,
                "DECISION: the page's prototype URL is your own server (e.g. https://www.example.com"
                "/healthkit/notifications). Huawei calls it, so it is a webhook, not a path. No OAuth "
                "(security: []): requests are signed via the x-notification-signature header. The "
                "common error responses are left out because your server sends the response.",
            )
        item = target.setdefault(key, {})
        if built["method"] in item:
            first = item[built["method"]]
            first_summary, first_url = first["summary"], first["externalDocs"]["url"]
            merge_ops(first, op)
            note(
                item,
                built["method"],
                f"DECISION: two doc pages document {built['method'].upper()} {key}: '{first_summary}' and "
                f"'{title}'. They are merged into one operation: the union of the body properties, required = "
                f"fields required on both pages, and both examples kept. The second page's URL is in "
                f"x-externalDocs-more.",
            )
        else:
            item[built["method"]] = op

    for name in extra_params:
        errors.append(f"extraParameters: no operation {name!r} was generated")
    spec["tags"] = tags
    spec.setdefault("components", {})["schemas"] = models
    deep_merge(spec, overrides)
    if not spec["webhooks"]:
        del spec["webhooks"]

    # sanity: unresolved refs
    def refs(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "$ref":
                    yield v
                else:
                    yield from refs(v)
        elif isinstance(x, list):
            for i in x:
                yield from refs(i)

    for r in sorted(set(refs(spec))):
        node = spec
        for part in r[2:].split("/"):
            node = node.get(part) if isinstance(node, dict) else None
        if node is None:
            errors.append(f"unresolved $ref {r}")

    if errors:
        for w in dict.fromkeys(warnings):
            print("WARN", w, file=sys.stderr)
        for e in errors:
            print("ERROR", e, file=sys.stderr)
        print(f"{len(errors)} error(s); {args.out} not written", file=sys.stderr)
        sys.exit(1)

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
    notes = pop_notes(spec)
    text = yaml.dump(
        spec,
        Dumper=Dumper,
        sort_keys=False,
        allow_unicode=True,
        indent=4,
        width=150,
        explicit_start=True,
    )
    text = insert_comments(text.removeprefix("---\n"), notes)
    header = (ROOT / "tools" / "spec_header.txt").read_text().rstrip("\n")
    header = "\n".join(("# " + l).rstrip() for l in header.split("\n"))
    pathlib.Path(args.out).write_text("---\n" + header + "\n\n" + text)
    for w in dict.fromkeys(warnings):
        print("WARN", w, file=sys.stderr)
    print(
        f"wrote {args.out}: {sum(len(v) for v in spec['paths'].values())} operations, "
        f"{len(spec.get('webhooks', {}))} webhooks, {len(models)} schemas",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
