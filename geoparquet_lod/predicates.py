"""Predicate forms — AST grammar, AST->SQL, and best-effort SQL->AST (format §6.4).

The AST is the portable Tier-2 form (§6.4.2).  SQL (Tier-3, DuckDB dialect, §6.4.3)
is stored verbatim.  When a band is authored in SQL the writer *best-effort* lowers
it to the AST grammar; anything outside the grammar yields ``None`` (§6.5).
"""
from __future__ import annotations

import re

_CMP = {"eq": "=", "ne": "<>", "lt": "<", "le": "<=", "gt": ">", "ge": ">="}
_CMP_INV = {v: k for k, v in _CMP.items()}


# --------------------------------------------------------------------------- AST -> SQL
def _lit(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return repr(v)
    s = str(v).replace("'", "''")
    return f"'{s}'"


def ast_to_sql(node: dict | None) -> str | None:
    """Render an AST node (§6.4.2) to a DuckDB ``WHERE`` body."""
    if node is None:
        return None
    op = node["op"]
    if op == "true":
        return "TRUE"
    if op == "false":
        return "FALSE"
    if op in ("and", "or"):
        parts = [ast_to_sql(a) for a in node["args"]]
        joiner = f" {op.upper()} "
        return "(" + joiner.join(p for p in parts) + ")"
    if op == "not":
        return f"(NOT {ast_to_sql(node['arg'])})"
    if op in ("in", "not_in"):
        vals = ", ".join(_lit(v) for v in node["values"])
        kw = "IN" if op == "in" else "NOT IN"
        return f"({_q(node['column'])} {kw} ({vals}))"
    if op in _CMP:
        return f"({_q(node['column'])} {_CMP[op]} {_lit(node['value'])})"
    if op == "is_null":
        return f"({_q(node['column'])} IS NULL)"
    if op == "not_null":
        return f"({_q(node['column'])} IS NOT NULL)"
    raise ValueError(f"unknown AST op: {op!r}")


def _q(col: str) -> str:
    """Quote an identifier for DuckDB."""
    return '"' + col.replace('"', '""') + '"'


# --------------------------------------------------------------------------- validation
def validate_ast(node: dict, columns: set[str]) -> None:
    """Check referenced columns exist and ops are within grammar (§6.4.2)."""
    op = node.get("op")
    if op in ("true", "false"):
        return
    if op in ("and", "or"):
        for a in node["args"]:
            validate_ast(a, columns)
        return
    if op == "not":
        validate_ast(node["arg"], columns)
        return
    if op in ("in", "not_in", "eq", "ne", "lt", "le", "gt", "ge", "is_null", "not_null"):
        col = node["column"]
        if col not in columns:
            raise ValueError(f"AST references unknown column {col!r}")
        return
    raise ValueError(f"unknown AST op: {op!r}")


# --------------------------------------------------------------- best-effort SQL -> AST
# A deliberately small recursive-descent parser covering exactly the AST grammar
# (§6.4.2).  Anything it cannot parse returns None, per §6.5 (capability reduces
# gracefully; no correctness is lost because Tier-1/Tier-3 still carry the rule).
_TOKEN = re.compile(
    r"""\s*(?:
        (?P<lparen>\()|
        (?P<rparen>\))|
        (?P<comma>,)|
        (?P<op><=|>=|<>|!=|=|<|>)|
        (?P<str>'(?:[^']|'')*')|
        (?P<num>-?\d+\.\d+|-?\d+)|
        (?P<ident>"(?:[^"]|"")*"|[A-Za-z_][A-Za-z0-9_]*)
    )""",
    re.VERBOSE,
)
_KEYWORDS = {"AND", "OR", "NOT", "IN", "IS", "NULL", "TRUE", "FALSE"}


def _tokenize(sql: str):
    toks, pos = [], 0
    while pos < len(sql):
        if sql[pos].isspace():
            pos += 1
            continue
        m = _TOKEN.match(sql, pos)
        if not m or m.end() == pos:
            raise _ParseFail(f"cannot tokenize at {sql[pos:pos+20]!r}")
        pos = m.end()
        kind = m.lastgroup
        val = m.group(kind)
        if kind == "ident":
            up = val.upper()
            if up in _KEYWORDS:
                toks.append(("kw", up))
            else:
                toks.append(("ident", val[1:-1].replace('""', '"') if val.startswith('"') else val))
        elif kind == "str":
            toks.append(("str", val[1:-1].replace("''", "'")))
        elif kind == "num":
            toks.append(("num", float(val) if ("." in val) else int(val)))
        else:
            toks.append((kind, val))
    toks.append(("eof", None))
    return toks


class _ParseFail(Exception):
    pass


class _Parser:
    def __init__(self, toks):
        self.t = toks
        self.i = 0

    def peek(self):
        return self.t[self.i]

    def next(self):
        tok = self.t[self.i]
        self.i += 1
        return tok

    def expr(self):  # OR
        node = self.and_()
        while self.peek() == ("kw", "OR"):
            self.next()
            node = {"op": "or", "args": [node, self.and_()]}
        return node

    def and_(self):
        node = self.not_()
        while self.peek() == ("kw", "AND"):
            self.next()
            node = {"op": "and", "args": [node, self.not_()]}
        return node

    def not_(self):
        if self.peek() == ("kw", "NOT"):
            self.next()
            return {"op": "not", "arg": self.not_()}
        return self.atom()

    def atom(self):
        tok = self.peek()
        if tok == ("lparen", "("):
            self.next()
            node = self.expr()
            if self.next() != ("rparen", ")"):
                raise _ParseFail("expected )")
            return node
        if tok == ("kw", "TRUE"):
            self.next()
            return {"op": "true"}
        if tok == ("kw", "FALSE"):
            self.next()
            return {"op": "false"}
        if tok[0] == "ident":
            return self.comparison(tok[1])
        raise _ParseFail(f"unexpected token {tok!r}")

    def comparison(self, col):
        self.next()  # consume ident
        tok = self.peek()
        if tok[0] == "op":
            self.next()
            val = self.next()
            if val[0] not in ("str", "num"):
                raise _ParseFail("expected literal")
            return {"op": _CMP_INV[tok[1] if tok[1] != "!=" else "<>"], "column": col, "value": val[1]}
        if tok == ("kw", "IS"):
            self.next()
            neg = False
            if self.peek() == ("kw", "NOT"):
                self.next()
                neg = True
            if self.next() != ("kw", "NULL"):
                raise _ParseFail("expected NULL")
            return {"op": "not_null" if neg else "is_null", "column": col}
        if tok == ("kw", "IN") or tok == ("kw", "NOT"):
            neg = False
            if tok == ("kw", "NOT"):
                self.next()
                neg = True
            if self.next() != ("kw", "IN"):
                raise _ParseFail("expected IN")
            if self.next() != ("lparen", "("):
                raise _ParseFail("expected (")
            vals = []
            while True:
                v = self.next()
                if v[0] not in ("str", "num"):
                    raise _ParseFail("expected literal in IN list")
                vals.append(v[1])
                sep = self.next()
                if sep == ("rparen", ")"):
                    break
                if sep != ("comma", ","):
                    raise _ParseFail("expected , or )")
            return {"op": "not_in" if neg else "in", "column": col, "values": vals}
        raise _ParseFail(f"unexpected token after column: {tok!r}")


def sql_to_ast(sql: str, columns: set[str]) -> dict | None:
    """Best-effort lowering of a DuckDB ``WHERE`` body to the AST grammar (§6.5).

    Returns ``None`` when the predicate is outside the grammar (functions,
    subqueries, computed expressions, etc.) — Tier-1 and Tier-3 still carry it.
    """
    try:
        p = _Parser(_tokenize(sql))
        node = p.expr()
        if p.peek() != ("eof", None):
            return None
        validate_ast(node, columns)
        return node
    except (_ParseFail, ValueError, KeyError, IndexError):
        return None
