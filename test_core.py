# -*- coding: utf-8 -*-
# 核心函数单元测试：python3 test_core.py
import unittest
import base64
import app as m


class TestCore(unittest.TestCase):
    def setUp(self):
        m.users = {}
        m.recycle = []
        m.init_fs()

    def test_pwd_hash(self):
        self.assertEqual(len(m.pwd_hash("user1", "123456")), 64)
        self.assertEqual(m.pwd_hash("user1", "123456"), m.pwd_hash("user1", "123456"))
        self.assertNotEqual(m.pwd_hash("user1", "123456"), m.pwd_hash("user1", "1234567"))
        self.assertNotEqual(m.pwd_hash("user1", "123456"), m.pwd_hash("user2", "123456"))

    def test_file_size(self):
        self.assertEqual(m.file_size("a.txt", "abc"), 3)
        self.assertEqual(m.file_size("a.txt", "你好"), 6)
        raw = b"\x89PNG12345678"
        b64 = base64.b64encode(raw).decode()
        self.assertEqual(m.file_size("p.png", b64), len(raw))

    def test_is_img(self):
        self.assertTrue(m.is_img("a.PNG"))
        self.assertTrue(m.is_img("x.jpg"))
        self.assertFalse(m.is_img("a.txt"))

    def test_path(self):
        self.assertEqual(m.join_path("/", "user1"), "/user1")
        self.assertEqual(m.join_path("/user1", "a.txt"), "/user1/a.txt")
        self.assertEqual(m.parent_path("/user1/a.txt"), "/user1")
        self.assertEqual(m.parent_path("/user1"), "/")

    def test_find_node(self):
        u = m.Node("user1", True, "user1", "r")
        u.children.append(m.Node("documents", True, "user1", "r"))
        u.children[0].children.append(m.Node("report.txt", False, "user1", "---", "hi"))
        m.root.children.append(u)
        self.assertEqual(m.find_node("/user1/documents/report.txt").content, "hi")
        self.assertIsNone(m.find_node("/user1/nothing"))
        self.assertEqual(m.find_node("/").name, "root")

    def test_perm(self):
        n = m.Node("f.txt", False, "user1", "r")
        self.assertTrue(m.can_read(n, "user1"))
        self.assertTrue(m.can_write(n, "user1"))
        self.assertTrue(m.can_read(n, "user2"))
        self.assertFalse(m.can_write(n, "user2"))
        n.perm = "---"
        self.assertFalse(m.can_read(n, "user2"))
        n.perm = "rw"
        self.assertTrue(m.can_write(n, "user2"))

    def test_node_dict(self):
        n = m.Node("a.txt", False, "user1", "r", "hello")
        n.history.append({"time": "t1", "content": "old"})
        d = n.to_dict()
        n2 = m.Node.from_dict(d)
        self.assertEqual(n2.name, "a.txt")
        self.assertEqual(n2.content, "hello")
        self.assertEqual(len(n2.history), 1)
        self.assertEqual(n2.history[0]["content"], "old")

    def test_index(self):
        u = m.Node("user1", True, "user1", "r")
        u.children.append(m.Node("a.txt", False, "user1", "---"))
        u.children.append(m.Node("b.txt", False, "user1", "---"))
        m.root.children.append(u)
        m.build_index()
        self.assertIn("/user1/a.txt", m.file_index.get("a.txt", []))
        self.assertIn("/user1/b.txt", m.file_index.get("b.txt", []))


if __name__ == "__main__":
    unittest.main(verbosity=2)
