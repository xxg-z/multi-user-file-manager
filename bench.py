# -*- coding: utf-8 -*-
# 性能对比：遍历目录树查找 vs 哈希索引查找   python3 bench.py
import time
import random
import app as m


def build_tree(n_dirs=50, n_files=2000):
    m.users = {}
    m.recycle = []
    m.init_fs()
    u = m.Node("user1", True, "user1", "r")
    m.root.children.append(u)
    dirs = []
    for i in range(n_dirs):
        d = m.Node("dir%d" % i, True, "user1", "r")
        u.children.append(d)
        dirs.append(d)
    for i in range(n_files):
        d = dirs[i % n_dirs]
        d.children.append(m.Node("file%04d.txt" % i, False, "user1", "---", "x"))


def walk_search(key):
    res = []

    def walk(node, p):
        for c in node.children:
            np = m.join_path(p, c.name)
            if c.is_dir:
                walk(c, np)
            elif key in c.name:
                res.append(np)

    walk(m.root, "/")
    return res


def index_search(key):
    res = []
    for name, paths in m.file_index.items():
        if key in name:
            res.extend(paths)
    return res


if __name__ == "__main__":
    build_tree(50, 2000)
    t0 = time.time()
    m.build_index()
    t_build = time.time() - t0
    print("文件数: %d，建索引耗时: %.2f ms" % (sum(len(d.children) for d in m.root.children[1].children), t_build * 1000))

    keys = ["file%04d" % i for i in range(200)]
    t0 = time.time()
    r1 = 0
    for k in keys:
        r1 += len(walk_search(k))
    t_walk = time.time() - t0

    t0 = time.time()
    r2 = 0
    for k in keys:
        r2 += len(index_search(k))
    t_index = time.time() - t0

    print("200 次查找结果: 遍历 %d 条, 索引 %d 条" % (r1, r2))
    print("遍历目录树 200 次: %.2f ms" % (t_walk * 1000))
    print("哈希索引   200 次: %.2f ms" % (t_index * 1000))
    print("索引比遍历快 %.1f 倍" % (t_walk / t_index if t_index > 0 else 0))
