#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""core_check.py —— 核心文件台账校验器（本地 / 云电脑 / 仓库通用，只用标准库）

用法：
    python3 core_check.py                       # 只校验当前目录与台账是否一致
    python3 core_check.py --repo ../pf          # 再和 Git 工作副本比对，看谁旧了
    python3 core_check.py --update              # 用磁盘现值刷新台账
    python3 core_check.py --json                # 机器可读输出

退出码：0 全部一致；1 有漂移或缺失。
"""
import argparse, hashlib, json, os, sys

MANIFEST = "core_manifest.json"


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def dir_stat(path):
    n = total = 0
    for root, _dirs, files in os.walk(path):
        for name in files:
            n += 1
            total += os.path.getsize(os.path.join(root, name))
    return n, total


def inspect(path, kind):
    """返回 (存在?, 字节数, sha256 或 None, 文件数 或 None)"""
    if not os.path.exists(path):
        return False, None, None, None
    if kind == "dir":
        n, total = dir_stat(path)
        return True, total, None, n
    return True, os.path.getsize(path), sha256(path), None


def expected_size(item):
    return item.get("bytes")


def matches(item, kind, size, digest, nfiles):
    """有哈希就比哈希，没有就比字节数；目录比文件数。"""
    if kind == "dir":
        return item.get("files") == nfiles
    if item.get("sha256"):
        return item["sha256"] == digest
    return item.get("bytes") == size


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", help="Git 工作副本目录（可选）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--manifest", default=MANIFEST)
    ap.add_argument("--update", action="store_true", help="用磁盘现值刷新台账哈希")
    args = ap.parse_args()

    if not os.path.exists(args.manifest):
        print("找不到 %s，请在台账所在目录运行。" % args.manifest)
        return 2
    m = json.load(open(args.manifest, encoding="utf-8"))

    if args.update:
        for item in m["items"]:
            ok, size, digest, nfiles = inspect(item["path"], item["kind"])
            if not ok:
                continue
            item["bytes"] = size
            if item["kind"] == "file" and digest:
                item["sha256"] = digest
            if item["kind"] == "dir":
                item["files"] = nfiles
        json.dump(m, open(args.manifest, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        print("台账已刷新：%s\n" % args.manifest)

    rows, bad = [], 0
    for item in m["items"]:
        p, kind = item["path"], item["kind"]
        ok, size, digest, nfiles = inspect(p, kind)
        repo_required = item.get("in_git") is not False

        state, note = "OK", ""
        if not ok:
            if item.get("maybe_partial"):
                state, note = "未检出", "稀疏副本未落盘，非缺失"
            elif repo_required:
                state, note = "缺失", "台账有、盘上没有"
            else:
                state, note = "未持有", "按规矩无副本"
        elif not matches(item, kind, size, digest, nfiles):
            state, note = "改过", "与台账记录不符"

        repo_state = "-"
        if args.repo and not repo_required:
            repo_state = "不入库"
        elif args.repo and not ok and item.get("maybe_partial"):
            repo_state = "未检出"
        elif args.repo:
            rp = os.path.join(args.repo, p)
            rok, rsize, rdigest, rn = inspect(rp, kind)
            if not ok and not rok:
                repo_state = "两边都无"
            elif not rok:
                repo_state = "仓库无"
            elif not ok:
                repo_state = "仅仓库有"
            elif matches(item, kind, rsize, rdigest, rn) and digest == rdigest:
                repo_state = "一致"
            else:
                repo_state = "不一致"
                note = (note + "；" if note else "") + "本机与仓库不同步"

        if state not in ("OK", "未持有", "未检出") or repo_state in ("不一致", "仅仓库有", "仓库无", "两边都无"):
            bad += 1
        rows.append({"path": p, "state": state, "repo": repo_state,
                     "bytes": size, "desc": item.get("desc", ""), "note": note})

    if args.json:
        print(json.dumps({"rows": rows, "bad": bad}, ensure_ascii=False, indent=1))
        return 0 if bad == 0 else 1

    w = max(len(r["path"]) for r in rows) + 2
    print("%-*s %-8s %-8s %14s  %s" % (w, "文件", "本机", "仓库", "字节", "说明"))
    print("-" * (w + 50))
    for r in rows:
        size = "-" if r["bytes"] is None else "{:,}".format(r["bytes"])
        print("%-*s %-8s %-8s %14s  %s" % (w, r["path"], r["state"], r["repo"], size, r["desc"]))
        if r["note"]:
            print("%-*s   ↳ %s" % (w, "", r["note"]))
    print("-" * (w + 50))
    print("%d 项，%d 项需要处理" % (len(rows), bad))
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
