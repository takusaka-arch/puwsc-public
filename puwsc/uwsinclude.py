"""Link explicitly named local scripts; never execute or open arbitrary paths."""
from pathlib import Path, PureWindowsPath

MAX_TOTAL = 1_000_000


def load_tree(path, read, convert):
    path = path.resolve()
    base = path.parent
    total = 0

    def fail(step, where, message):
        return {"op": "unsupported", "source_line": step["source_line"],
                "reason": f"{where}: {message}"}

    def load(p, chain):
        nonlocal total
        source = read(p)
        total += len(source)
        if total > MAX_TOTAL:
            raise ValueError("関連する .uws ファイルは合計1 MBまでです。")
        plan = convert(source, p.stem)
        def visit(steps):
            for s in steps:
                if s["op"] == "uws.include":
                    target = PureWindowsPath(s["file"])
                    where = p.relative_to(base)
                    try:
                        if (target.anchor or any(x in {"..", "."} or ":" in x for x in target.parts)
                                or not target.name):
                            raise ValueError("CALLは同じフォルダーまたは配下の相対パスだけ指定できます。")
                        if not target.suffix:
                            target = target.with_suffix(".uws")
                        if target.suffix.casefold() != ".uws":
                            raise ValueError("CALLで読み込めるのは .uws だけです。")
                        child = p.parent.joinpath(*target.parts).resolve()
                        if not child.is_relative_to(base) or child.is_symlink():
                            raise ValueError("CALLの参照範囲を超えています。")
                        if child in chain or len(chain) >= 8:
                            raise ValueError("CALLが循環しているか、ネストが深すぎます。")
                        s = {"op": "uws.call", "source_line": s["source_line"], "args": s["args"],
                             "file": child.relative_to(p.parent).as_posix(), "body": load(child, (*chain, child))["steps"],
                             **({"within_launch": True} if s.get("within_launch") else {})}
                    except (OSError, ValueError) as exc:
                        why = str(exc) if isinstance(exc, ValueError) else "指定の .uws ファイルを開けません。"
                        s = fail(s, where, why)
                else:
                    for key in ("then", "else", "body", "cases"):
                        if key in s:
                            s[key] = list(visit(s[key]))
                yield s
        plan["steps"] = list(visit(plan["steps"]))
        return plan
    return load(path, (path,))
