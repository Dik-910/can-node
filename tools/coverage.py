#!/usr/bin/python3
"""覆盖率汇总：把多个测试二进制的 gcov 数据按「源码行」求并集。

为什么要并集：同一份 `src/bms/bms_soc.c` 会被好几个测试分别带上编译，
每个二进制各有一份 .gcda。直接相加会重复计数，取平均值会低估。
按「行」求并集才是「这行被任何一条用例走到过」。

用法（先带 --coverage 重新编译并跑完用例）：

    make coverage

输出：整体行覆盖率、每个源文件的行覆盖率（升序，最差的在前）、
从未被执行过的函数清单。
"""
import os
import re
import subprocess
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FUNC_RE = re.compile(r"^Function '(.+)'$")
LINES_RE = re.compile(r"^Lines executed:([0-9.]+)% of (\d+)$")
GCOV_LINE_RE = re.compile(r"^\s*([^:]+):\s*(\d+):(.*)$")


def find_gcno():
    found = []
    for base in ("test", "tests"):
        folder = os.path.join(ROOT, base)
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if name.endswith(".gcno"):
                found.append(os.path.join(folder, name))
    return found


def is_product(source):
    """只统计产品代码：第三方库与测试自身不计入覆盖率。"""
    norm = source.replace("\\", "/")
    if "/thirdparty/" in norm or norm.startswith("thirdparty/"):
        return False
    if norm.startswith("test/") or norm.startswith("tests/"):
        return False
    if "/test/" in norm or "/tests/" in norm:
        return False
    return True


def source_map():
    """源文件基名 -> 路径。源码不多，扫一遍足够。"""
    table = {}
    for dirpath, dirnames, files in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in (".git",)]
        for name in files:
            if name.endswith(".c"):
                table.setdefault(name[:-2], os.path.join(dirpath, name))
    return table


def run_gcov(gcno):
    proc = subprocess.run(["gcov", "-f", "-b", gcno], cwd=ROOT,
                          capture_output=True, text=True)
    return proc.stdout + proc.stderr


def parse_functions(text, stem, funcs):
    """从 gcov -f 的输出里取函数执行比例，按函数名取最大值。

    同一个函数可能出现在多个二进制里，只要有一次被执行过就算覆盖。
    """
    current = None
    for line in text.splitlines():
        match = FUNC_RE.match(line.strip())
        if match:
            current = match.group(1)
            continue

        if current is None:
            continue

        match = LINES_RE.match(line.strip())
        if match:
            percent = float(match.group(1))
            count = int(match.group(2))
            key = (stem, current)
            old = funcs.get(key)
            if old is None or percent > old[0]:
                funcs[key] = (percent, count)
            current = None


def parse_lines(path, lines):
    """把一个 .gcov 文件里的行号与是否执行过并进全局表。"""
    try:
        handle = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return

    with handle:
        source = None
        for raw in handle:
            if raw.startswith("        -:    0:Source:"):
                source = raw.split("Source:", 1)[1].strip()
                continue
            match = GCOV_LINE_RE.match(raw)
            if not match or source is None:
                continue
            count, lineno, _code = match.groups()
            lineno = int(lineno)
            if lineno == 0:
                continue
            executed = count.strip() not in ("#####", "=====")
            key = (source, lineno)
            lines[key] = lines.get(key, False) or executed


def _guess_source(stem, sources):
    """把 .gcno 名字里的源码基名还原成路径；找不到就原样返回，交给过滤判断。"""
    return sources.get(stem, stem + ".c")


def main():
    gcno = find_gcno()
    if not gcno:
        print("没有 .gcno。/ 先跑：make coverage", file=sys.stderr)
        return 1

    sources = source_map()
    funcs = {}
    for path in gcno:
        text = run_gcov(path)
        stem = os.path.basename(path)[:-5].split("-")[-1]
        parse_functions(text, stem, funcs)

    created = [f for f in os.listdir(ROOT) if f.endswith(".gcov")]
    lines = {}
    for name in created:
        parse_lines(os.path.join(ROOT, name), lines)

    if not lines:
        print("gcov 没有产出可统计的行", file=sys.stderr)
        return 1

    per_file = defaultdict(lambda: [0, 0])
    for (source, _lineno), executed in lines.items():
        if not is_product(source):
            continue
        entry = per_file[source]
        entry[1] += 1
        if executed:
            entry[0] += 1

    total_exec = sum(e[0] for e in per_file.values())
    total = sum(e[1] for e in per_file.values())

    print(f"行覆盖率 {total_exec}/{total} = {100.0 * total_exec / total:.1f}%")
    product_funcs_all = {k: v for k, v in funcs.items()
                         if is_product(_guess_source(k[0], sources))}
    print(f"源文件 {len(per_file)} 个，函数 {len(product_funcs_all)} 个"
          f"（第三方与测试未计入）")

    product_funcs = {k: v for k, v in funcs.items()
                     if is_product(_guess_source(k[0], sources))}
    hit = sum(1 for percent, _n in product_funcs.values() if percent > 0)
    print(f"函数覆盖 {hit}/{len(product_funcs)} = "
          f"{100.0 * hit / max(1, len(product_funcs)):.1f}%")

    print("\n最差的 8 个文件：")
    rows = sorted(per_file.items(), key=lambda kv: kv[1][0] / max(1, kv[1][1]))
    for source, (executed, count) in rows[:8]:
        print(f"  {100.0 * executed / max(1, count):5.1f}%  {executed:4d}/{count:<4d}  {source}")

    zero = sorted(name for (stem, name), (percent, _n) in product_funcs.items()
                  if percent == 0.0)
    print(f"\n从未执行的函数 {len(zero)} 个：")
    for name in zero[:20]:
        print(f"  {name}")
    if len(zero) > 20:
        print(f"  ……共 {len(zero)} 个")

    for name in created:
        try:
            os.remove(os.path.join(ROOT, name))
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
