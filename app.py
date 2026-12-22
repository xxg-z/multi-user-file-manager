# 操作系统期末大作业  多用户文件管理系统
# 周紫君 Y124304091
import gi
gi.require_version("Gtk", "3.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Gtk, Gdk, GdkPixbuf
import json
import os
import datetime
import hashlib
import copy
import base64
import zipfile
from io import BytesIO

DATA_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data.json")


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# 密码不能存明文，算个 sha256 存起来
def pwd_hash(user, pwd):
    s = user + ":" + pwd
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


IMG_EXT = (".png", ".jpg", ".jpeg", ".gif", ".bmp")


def is_img(name):
    return name.lower().endswith(IMG_EXT)


# 图片是按 base64 存的，大小要解码之后再算
def file_size(name, content):
    if is_img(name):
        try:
            return len(base64.b64decode(content))
        except Exception:
            return len(content)
    return len(content.encode("utf-8"))


class Node:
    # 文件控制块

    def __init__(self, name, is_dir, owner, perm, content=""):
        self.name = name
        self.is_dir = is_dir
        self.owner = owner
        self.perm = perm          # 其他用户能干嘛 r读 w写
        self.content = content
        self.ctime = now()
        self.mtime = self.ctime
        self.children = [] if is_dir else None
        self.history = []         # 历史版本

    def size_str(self):
        if self.is_dir:
            return "-"
        return "%d B" % file_size(self.name, self.content)

    def to_dict(self):
        d = {"name": self.name, "is_dir": self.is_dir, "owner": self.owner,
             "perm": self.perm, "content": self.content,
             "ctime": self.ctime, "mtime": self.mtime,
             "history": self.history}
        if self.is_dir:
            d["children"] = [c.to_dict() for c in self.children]
        return d

    @staticmethod
    def from_dict(d):
        n = Node(d["name"], d["is_dir"], d["owner"], d["perm"], d.get("content", ""))
        n.ctime = d.get("ctime", "")
        n.mtime = d.get("mtime", "")
        n.history = d.get("history", [])
        if d["is_dir"]:
            n.children = [Node.from_dict(c) for c in d.get("children", [])]
        return n


users = {}        # 用户名 -> 密码哈希、主目录
root = None       # 根目录
open_files = {}   # 当前打开的文件
recycle = []      # 回收站
file_index = {}   # 文件名 -> 路径列表
logs = []         # 操作日志（最多 300 条）
undo_stack = []
redo_stack = []
MAX_UNDO = 30
prev_state = None


def cur_state():
    return json.dumps({"users": users, "root": root.to_dict(), "recycle": recycle},
                      ensure_ascii=False)


def dump_to_disk():
    data = {"users": users, "root": root.to_dict(), "recycle": recycle, "logs": logs}
    f = open(DATA_FILE, "w", encoding="utf-8")
    json.dump(data, f, ensure_ascii=False, indent=2)
    f.close()
    build_index()


def add_log(user, text):
    logs.append("%s  %s  %s" % (now(), user if user else "-", text))
    if len(logs) > 300:
        logs.pop(0)


# 把所有文件名建成一个索引，查找的时候直接查这个
def build_index():
    file_index.clear()

    def walk(node, p):
        for c in node.children:
            np = join_path(p, c.name)
            if c.is_dir:
                walk(c, np)
            else:
                file_index.setdefault(c.name, []).append(np)

    walk(root, "/")


def init_fs():
    global root
    root = Node("root", True, "admin", "r")
    root.children.append(Node("public", True, "admin", "rw"))


# 系统里默认有个管理员账号
def ensure_admin():
    if "admin" not in users:
        users["admin"] = {"password": pwd_hash("admin", "admin123"),
                          "home": "/admin", "admin": True}
        if join_child(root, "admin") is None:
            root.children.append(Node("admin", True, "admin", "r"))


def save_data():
    global prev_state
    s = cur_state()
    if prev_state is not None and prev_state != s:
        undo_stack.append(prev_state)
        if len(undo_stack) > MAX_UNDO:
            undo_stack.pop(0)
        redo_stack.clear()
    prev_state = s
    dump_to_disk()


def load_data():
    global users, root, recycle, prev_state
    if not os.path.exists(DATA_FILE):
        init_fs()
        ensure_admin()
        build_index()
        prev_state = cur_state()
        return
    f = open(DATA_FILE, encoding="utf-8")
    data = json.load(f)
    f.close()
    users = data.get("users", {})
    root = Node.from_dict(data["root"])
    recycle = data.get("recycle", [])
    logs.extend(data.get("logs", []))
    ensure_admin()
    build_index()
    prev_state = cur_state()


def find_node(path):
    if path == "/" or path == "":
        return root
    cur = root
    for part in path.strip("/").split("/"):
        if not cur.is_dir:
            return None
        nxt = None
        for c in cur.children:
            if c.name == part:
                nxt = c
                break
        if nxt is None:
            return None
        cur = nxt
    return cur


def parent_path(path):
    if path == "/" or path.count("/") <= 1:
        return "/"
    return path.rsplit("/", 1)[0]


def join_path(parent, name):
    if parent == "/":
        return "/" + name
    return parent + "/" + name


def can_read(node, user):
    return node.owner == user or "r" in node.perm


def can_write(node, user):
    return node.owner == user or "w" in node.perm


def join_child(parent, name):
    for c in parent.children:
        if c.name == name:
            return c
    return None


class App:
    def __init__(self):
        load_data()
        self.user = None
        self.cwd = "/"
        self.cur_file = None
        self.sort_by = "按名称"
        self.login_win = None
        self.main_win = None
        self.setup_style()
        self.show_login()

    def setup_style(self):
        css = Gtk.CssProvider()
        css.load_from_data("""
        * { font-family: "Noto Sans CJK SC", "WenQuanYi Micro Hei"; font-size: 10pt; }
        window { background: #f4f5f7; }
        button { padding: 4px 8px; }
        .title { font-size: 18pt; font-weight: bold; color: #1f3b57; }
        .info { font-size: 11pt; color: #2b6ca3; }
        """.encode("utf-8"))
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    def msg(self, text, parent=None):
        d = Gtk.MessageDialog(transient_for=parent, modal=True,
                              message_type=Gtk.MessageType.INFO,
                              buttons=Gtk.ButtonsType.OK, text=text)
        d.set_title("提示")
        d.run()
        d.destroy()
        if self.main_win is not None:
            self.status(text)

    def ask(self, title, prompt, default=""):
        dlg = Gtk.Dialog(title=title, transient_for=self.main_win, modal=True)
        dlg.set_default_size(340, 120)
        dlg.add_button("确定", Gtk.ResponseType.OK)
        dlg.add_button("取消", Gtk.ResponseType.CANCEL)
        area = dlg.get_content_area()
        area.set_border_width(12)
        area.add(Gtk.Label(label=prompt))
        entry = Gtk.Entry()
        entry.set_text(default)
        entry.set_activates_default(True)
        area.add(entry)
        dlg.set_default_response(Gtk.ResponseType.OK)
        dlg.show_all()
        entry.grab_focus()
        r = dlg.run()
        text = entry.get_text()
        dlg.destroy()
        if r == Gtk.ResponseType.OK:
            return text.strip()
        return None

    def show_login(self):
        if self.main_win is not None:
            self.main_win.destroy()
            self.main_win = None
        self.login_win = Gtk.Window(title="登录 - 多用户文件管理系统")
        self.login_win.set_default_size(420, 330)
        self.login_win.move(0, 30)
        self.login_win.connect("delete-event", lambda w, e: Gtk.main_quit())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(26)
        title = Gtk.Label(label="多用户文件管理系统")
        title.get_style_context().add_class("title")
        box.add(title)
        info = Gtk.Label(label="设计者：周紫君    学号：Y124304091")
        info.get_style_context().add_class("info")
        box.add(info)

        grid = Gtk.Grid(row_spacing=8, column_spacing=10)
        grid.add(Gtk.Label(label="用户名："))
        self.en_user = Gtk.Entry()
        self.en_user.set_width_chars(18)
        grid.add(self.en_user)
        grid.add(Gtk.Label(label="密码："))
        self.en_pwd = Gtk.Entry()
        self.en_pwd.set_visibility(False)
        self.en_pwd.set_width_chars(18)
        self.en_pwd.set_activates_default(True)
        grid.add(self.en_pwd)
        box.add(grid)

        hb = Gtk.Box(spacing=16)
        btn_login = Gtk.Button(label="登录")
        btn_login.connect("clicked", self.login)
        btn_reg = Gtk.Button(label="注册")
        btn_reg.connect("clicked", self.reg)
        hb.add(btn_login)
        hb.add(btn_reg)
        box.add(hb)

        self.login_msg = Gtk.Label(label="")
        box.add(self.login_msg)
        self.login_win.add(box)
        self.login_win.show_all()
        self.en_user.grab_focus()

    def login_show_msg(self, text):
        self.login_msg.set_text(text)

    def reg(self, w=None):
        u = self.en_user.get_text().strip()
        p = self.en_pwd.get_text().strip()
        if not u or not p:
            self.msg("用户名和密码不能为空", self.login_win)
            return
        if u in users:
            self.msg("用户名已存在", self.login_win)
            self.login_show_msg("注册失败：用户名已存在")
            return
        users[u] = {"password": pwd_hash(u, p), "home": "/" + u}
        home = Node(u, True, u, "r")
        root.children.append(home)
        save_data()
        add_log(u, "注册新用户")
        self.login_show_msg("注册成功，请登录")
        self.msg("注册成功", self.login_win)

    def login(self, w=None):
        u = self.en_user.get_text().strip()
        p = self.en_pwd.get_text().strip()
        if u not in users:
            self.msg("用户不存在", self.login_win)
            self.login_show_msg("登录失败：用户不存在")
            return
        stored = users[u]["password"]
        if stored == p:                       # 兼容旧数据里存的明文
            users[u]["password"] = pwd_hash(u, p)
            save_data()
        elif stored != pwd_hash(u, p):
            self.msg("密码错误，登录失败", self.login_win)
            self.login_show_msg("登录失败：密码错误")
            return
        self.user = u
        self.cwd = users[u]["home"]
        add_log(u, "登录")
        self.login_win.destroy()
        self.login_win = None
        self.show_main()

    def show_main(self):
        self.main_win = Gtk.Window(title="多用户文件管理系统 - 周紫君 Y124304091")
        self.main_win.set_default_size(1150, 700)
        self.main_win.move(0, 30)
        self.main_win.connect("delete-event", lambda w, e: Gtk.main_quit())
        self.main_win.connect("key-press-event", self.on_key)

        fixed = Gtk.Fixed()
        self.main_win.add(fixed)

        head = Gtk.Label(label="多用户文件管理系统   周紫君  Y124304091")
        head.get_style_context().add_class("title")
        fixed.put(head, 12, 6)

        fixed.put(Gtk.Label(label="当前用户："), 520, 14)
        self.lb_user = Gtk.Label(label=self.user)
        fixed.put(self.lb_user, 600, 14)

        b_chpass = Gtk.Button(label="改密码")
        b_chpass.set_size_request(90, 30)
        b_chpass.connect("clicked", self.change_pwd)
        fixed.put(b_chpass, 668, 8)

        b_logout = Gtk.Button(label="退出登录")
        b_logout.set_size_request(90, 30)
        b_logout.connect("clicked", self.logout)
        fixed.put(b_logout, 762, 8)

        b_deluser = Gtk.Button(label="删除账户")
        b_deluser.set_size_request(90, 30)
        b_deluser.connect("clicked", self.remove_user)
        fixed.put(b_deluser, 856, 8)

        b_hist = Gtk.Button(label="历史版本")
        b_hist.set_size_request(90, 30)
        b_hist.connect("clicked", self.show_history)
        fixed.put(b_hist, 950, 8)

        mb = Gtk.MenuButton(label="更多")
        mb.set_size_request(90, 30)
        menu = Gtk.Menu()
        for lab, fn in [("撤销  Ctrl+Z", self.do_undo), ("重做  Ctrl+Y", self.do_redo),
                        ("操作日志", self.show_log), ("用户管理", self.show_admin),
                        ("批量重命名", self.batch_rename),
                        ("备份系统", self.backup), ("从备份恢复", self.restore_backup)]:
            mi = Gtk.MenuItem(label=lab)
            mi.connect("activate", lambda w2, f=fn: f())
            menu.append(mi)
        menu.show_all()
        mb.set_popup(menu)
        fixed.put(mb, 1044, 8)

        fixed.put(Gtk.Label(label="当前路径："), 12, 50)
        self.en_path = Gtk.Entry()
        self.en_path.set_size_request(520, 30)
        self.en_path.connect("activate", self.enter_dir)
        fixed.put(self.en_path, 96, 44)
        b_go = Gtk.Button(label="进入")
        b_go.set_size_request(70, 30)
        b_go.connect("clicked", self.enter_dir)
        fixed.put(b_go, 624, 44)

        fixed.put(Gtk.Label(label="筛选:"), 706, 50)
        self.en_filter = Gtk.Entry()
        self.en_filter.set_size_request(170, 30)
        self.en_filter.connect("changed", self.on_filter_changed)
        fixed.put(self.en_filter, 752, 44)

        # 左侧目录树
        self.tree_store = Gtk.TreeStore(str)
        self.tree_view = Gtk.TreeView(model=self.tree_store)
        col = Gtk.TreeViewColumn("目录", Gtk.CellRendererText(), text=0)
        self.tree_view.append_column(col)
        self.tree_view.connect("row-activated", self.on_tree_click)
        self.tree_view.enable_model_drag_dest(
            [Gtk.TargetEntry.new("text/plain", 0, 0)], Gdk.DragAction.MOVE)
        self.tree_view.connect("drag-data-received", self.on_drag_drop)
        sw = Gtk.ScrolledWindow()
        sw.set_size_request(220, 430)
        sw.add(self.tree_view)
        fixed.put(sw, 12, 90)

        # 右上文件列表
        self.list_store = Gtk.ListStore(str, str, str, str, str, str)
        self.file_view = Gtk.TreeView(model=self.list_store)
        for i, t in enumerate(["名称", "类型", "所有者", "权限", "大小", "修改时间"]):
            r = Gtk.CellRendererText()
            self.file_view.append_column(Gtk.TreeViewColumn(t, r, text=i))
        self.file_view.connect("row-activated", self.on_file_activated)
        self.file_view.connect("button-press-event", self.on_file_button)
        self.file_view.get_selection().set_mode(Gtk.SelectionMode.MULTIPLE)
        self.file_view.enable_model_drag_source(
            Gdk.ModifierType.BUTTON1_MASK,
            [Gtk.TargetEntry.new("text/plain", 0, 0)], Gdk.DragAction.MOVE)
        self.file_view.connect("drag-data-get", self.on_drag_get)
        sw2 = Gtk.ScrolledWindow()
        sw2.set_size_request(900, 180)
        sw2.add(self.file_view)
        fixed.put(sw2, 240, 90)

        # 按钮
        buttons1 = [
            ("新建文件", self.add_file), ("新建目录", self.add_dir),
            ("打开", self.open_click), ("读取", self.read_click),
            ("保存", self.save_file), ("关闭", self.close_file),
            ("删除", self.del_file), ("重命名", self.rename_file),
            ("改权限", self.chmod_file),
        ]
        x = 240
        for lab, fn in buttons1:
            b = Gtk.Button(label=lab)
            b.set_size_request(96, 30)
            b.connect("clicked", fn)
            fixed.put(b, x, 280)
            x += 100

        buttons2 = [("查找", self.search_file), ("导入文件", self.import_file),
                    ("回收站", self.show_recycle), ("统计", self.show_stats),
                    ("复制", self.copy_file), ("移动", self.move_file),
                    ("属性", self.show_attr), ("导出", self.export_file)]
        x = 240
        for lab, fn in buttons2:
            b = Gtk.Button(label=lab)
            b.set_size_request(86, 30)
            b.connect("clicked", fn)
            fixed.put(b, x, 318)
            x += 90

        fixed.put(Gtk.Label(label="排序"), 960, 322)
        self.cb_sort = Gtk.ComboBoxText()
        self.cb_sort.append_text("按名称")
        self.cb_sort.append_text("按大小")
        self.cb_sort.append_text("按时间")
        self.cb_sort.set_active(0)
        self.cb_sort.set_size_request(120, 30)
        self.cb_sort.connect("changed", self.on_sort_changed)
        fixed.put(self.cb_sort, 1000, 318)

        self.lb_content = Gtk.Label(label="文件内容：")
        fixed.put(self.lb_content, 12, 360)
        self.text_view = Gtk.TextView()
        self.text_view.set_wrap_mode(Gtk.WrapMode.WORD)
        self.sw_text = Gtk.ScrolledWindow()
        self.sw_text.set_size_request(1120, 250)
        self.sw_text.add(self.text_view)
        fixed.put(self.sw_text, 12, 386)

        self.img_view = Gtk.Image()
        self.sw_img = Gtk.ScrolledWindow()
        self.sw_img.set_size_request(1120, 250)
        self.img_view.set_halign(Gtk.Align.CENTER)
        self.img_view.set_valign(Gtk.Align.CENTER)
        self.sw_img.add(self.img_view)
        fixed.put(self.sw_img, 12, 386)

        self.lb_status = Gtk.Label(label="就绪")
        self.lb_status.set_xalign(0)
        fixed.put(self.lb_status, 12, 655)

        self.main_win.show_all()
        self.sw_img.set_no_show_all(True)
        self.sw_img.hide()
        self.update_tree()
        self.cd(self.cwd)

    def status(self, text):
        if self.lb_status is not None:
            self.lb_status.set_text(text)
        if text:
            for k in ("创建成功", "创建目录成功", "写入成功", "删除成功", "已删除 ",
                      "目录已删除", "重命名成功", "权限已修改", "已批量修改", "导入成功",
                      "复制成功", "已复制 ", "移动成功", "已移动 ", "拖拽移动成功",
                      "已恢复", "已彻底删除", "导出成功", "读取成功", "密码修改成功",
                      "批量重命名", "备份成功", "从备份恢复"):
                if text.startswith(k):
                    add_log(self.user, text)
                    break

    def logout(self, w=None):
        add_log(self.user, "退出登录")
        dump_to_disk()
        self.user = None
        self.show_login()

    def remove_user(self, w=None):
        r = self.ask("删除账户", "确定删除当前账户 " + self.user + " 及其全部文件吗？\n输入 DELETE 确认")
        if r != "DELETE":
            if r is not None:
                self.msg("输入不正确，取消删除")
            return
        home = users[self.user]["home"]
        for i, c in enumerate(root.children):
            if c.name == self.user:
                root.children.pop(i)
                break
        del users[self.user]
        for k in list(open_files.keys()):
            if k.startswith(home):
                del open_files[k]
        save_data()
        self.msg("账户已删除")
        self.user = None
        self.show_login()

    def update_tree(self):
        self.tree_store.clear()

        def add(parent_iter, node, path):
            it = self.tree_store.append(parent_iter, [node.name])
            if node.is_dir:
                for c in node.children:
                    if c.is_dir:
                        add(it, c, join_path(path, c.name))

        for c in root.children:
            if c.is_dir:
                add(None, c, "/" + c.name)
        self.tree_view.expand_all()

    def on_tree_click(self, view, path, col):
        it = self.tree_store.get_iter(path)
        name = self.tree_store.get_value(it, 0)
        # 从根开始按名字找路径
        for c in root.children:
            if c.name == name:
                self.cd("/" + name)
                return
        # 其他层级: 在根下递归查找第一个同名目录
        found = []

        def walk(node, p):
            for c in node.children:
                if c.is_dir:
                    np = p + "/" + c.name
                    if c.name == name and not found:
                        found.append(np)
                    walk(c, np)

        for c in root.children:
            if c.is_dir:
                walk(c, "/" + c.name)
        if found:
            self.cd(found[0])

    def enter_dir(self, w=None):
        self.cd(self.en_path.get_text().strip())

    def cd(self, path):
        if path == "":
            path = "/"
        if path.startswith(".."):
            path = parent_path(self.cwd)
        node = find_node(path)
        if node is None or not node.is_dir:
            self.msg("路径错误：目录不存在")
            self.en_path.set_text(self.cwd)
            return
        if not can_read(node, self.user):
            self.msg("拒绝访问：没有该目录的权限")
            self.en_path.set_text(self.cwd)
            return
        self.cwd = path
        self.en_path.set_text(path)
        self.en_filter.set_text("")
        self.update_list()
        self.status("当前目录：" + path)

    def update_list(self):
        self.list_store.clear()
        node = find_node(self.cwd)
        if node is None or not node.is_dir:
            return
        q = self.en_filter.get_text().strip()
        kids = [c for c in node.children if q in c.name]
        if self.sort_by == "按大小":
            kids.sort(key=lambda c: (0 if c.is_dir else 1,
                                     -file_size(c.name, c.content)))
        elif self.sort_by == "按时间":
            kids.sort(key=lambda c: c.mtime, reverse=True)
        else:
            kids.sort(key=lambda c: c.name)
        for c in kids:
            self.list_store.append([c.name, "目录" if c.is_dir else "文件",
                                    c.owner, c.perm, c.size_str(), c.mtime])

    def sel_one(self):
        # 取当前选中的第一项
        sel = self.file_view.get_selection()
        model, paths = sel.get_selected_rows()
        if not paths:
            return None
        return self.list_store[paths[0][0]][0]

    def sel_all(self):
        sel = self.file_view.get_selection()
        model, paths = sel.get_selected_rows()
        return [self.list_store[p[0]][0] for p in paths]

    def on_file_activated(self, view, path, col):
        it = self.list_store.get_iter(path)
        name = self.list_store.get_value(it, 0)
        node = join_child(find_node(self.cwd), name)
        if node is None:
            return
        if node.is_dir:
            self.cd(join_path(self.cwd, name))
        else:
            self.open_file(name)

    def add_file(self, w=None):
        name = self.ask("新建文件", "请输入文件名：")
        if name is None:
            return
        if name == "" or "/" in name:
            self.msg("文件名不合法")
            return
        d = find_node(self.cwd)
        if not can_write(d, self.user):
            self.msg("拒绝访问：当前目录没有写权限")
            return
        if join_child(d, name) is not None:
            self.msg("同名文件已存在，创建失败")
            return
        d.children.append(Node(name, False, self.user, "---"))
        save_data()
        self.update_list()
        self.status("创建成功：" + name)

    def add_dir(self, w=None):
        name = self.ask("新建目录", "请输入目录名：")
        if name is None:
            return
        if name == "" or "/" in name:
            self.msg("目录名不合法")
            return
        d = find_node(self.cwd)
        if not can_write(d, self.user):
            self.msg("拒绝访问：当前目录没有写权限")
            return
        if join_child(d, name) is not None:
            self.msg("同名目录已存在，创建失败")
            return
        d.children.append(Node(name, True, self.user, "r"))
        save_data()
        self.update_tree()
        self.update_list()
        self.status("创建目录成功：" + name)

    def show_node(self, node):
        if is_img(node.name):
            try:
                raw = base64.b64decode(node.content)
                loader = GdkPixbuf.PixbufLoader()
                loader.write(raw)
                loader.close()
                pix = loader.get_pixbuf()
            except Exception:
                self.msg("图片解析失败")
                return
            self.img_view.set_from_pixbuf(pix)
            self.lb_content.set_text("图片预览：")
            self.sw_text.hide()
            self.sw_img.show()
        else:
            self.sw_img.hide()
            self.sw_text.show()
            self.lb_content.set_text("文件内容：")
            self.text_view.get_buffer().set_text(node.content)

    def clear_node(self):
        self.sw_img.hide()
        self.sw_text.show()
        self.lb_content.set_text("文件内容：")
        self.text_view.get_buffer().set_text("")

    def open_file(self, name):
        node = join_child(find_node(self.cwd), name)
        if node is None or node.is_dir:
            self.msg("文件不存在")
            return
        if not can_read(node, self.user):
            self.msg("拒绝访问：没有权限读取该文件")
            return
        full = join_path(self.cwd, name)
        open_files[full] = {"user": self.user, "time": now()}
        self.cur_file = full
        self.show_node(node)
        self.status("已打开：" + full)

    def open_click(self, w=None):
        name = self.sel_one()
        if name is None:
            name = self.ask("打开文件", "请输入文件名：")
            if name is None:
                return
        self.open_file(name)

    def read_click(self, w=None):
        name = self.ask("读取文件", "请输入要读取的文件名：")
        if name is None:
            return
        node = join_child(find_node(self.cwd), name)
        if node is None or node.is_dir:
            self.msg("文件不存在")
            return
        if not can_read(node, self.user):
            self.msg("拒绝访问：没有权限读取该文件")
            return
        self.cur_file = join_path(self.cwd, name)
        self.show_node(node)
        self.status("读取成功：" + name)

    def save_file(self, w=None):
        if self.cur_file is None:
            self.msg("请先打开文件")
            return
        node = find_node(self.cur_file)
        if node is None:
            self.msg("文件不存在")
            return
        if self.cur_file not in open_files:
            self.msg("文件未打开，请先打开文件")
            return
        if not can_write(node, self.user):
            self.msg("拒绝访问：没有写权限")
            return
        if is_img(node.name):
            self.msg("图片文件不能在编辑区修改，可以重新导入")
            return
        buf = self.text_view.get_buffer()
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        if text != node.content:                 # 内容变了才存旧版本
            node.history.append({"time": node.mtime, "content": node.content})
            if len(node.history) > 10:
                node.history.pop(0)
        node.content = text
        node.mtime = now()
        save_data()
        self.update_list()
        self.status("写入成功：" + node.name + "  大小 " + node.size_str())

    def close_file(self, w=None):
        if self.cur_file is None:
            self.msg("当前没有打开的文件")
            return
        if self.cur_file in open_files:
            del open_files[self.cur_file]
        self.status("已关闭：" + self.cur_file)
        self.cur_file = None
        self.clear_node()

    def del_file(self, w=None):
        names = self.sel_all()
        if not names:
            self.msg("请先在列表中选择要删除的文件或目录")
            return
        d = find_node(self.cwd)
        blocked = None
        done = 0
        single_dir = (len(names) == 1 and join_child(d, names[0]) is not None
                      and join_child(d, names[0]).is_dir)
        for name in names:
            node = join_child(d, name)
            if node is None:
                continue
            if node.owner != self.user and not can_write(node, self.user):
                self.msg("拒绝访问：没有删除权限")
                return
            if node.is_dir:
                if node.children:
                    blocked = name
                    continue
                d.children.remove(node)
                done += 1
            else:
                path = join_path(self.cwd, name)
                recycle.append({"name": node.name, "path": path, "owner": node.owner,
                                "perm": node.perm, "content": node.content,
                                "size": node.size_str(), "time": now()})
                d.children.remove(node)
                open_files.pop(path, None)
                if self.cur_file == path:
                    self.cur_file = None
                    self.clear_node()
                done += 1
        save_data()
        self.update_tree()
        self.update_list()
        if blocked:
            self.msg("目录非空，不能删除：" + blocked)
        elif done == 0:
            self.status("没有可删除的项目")
        elif single_dir:
            self.status("目录已删除：" + names[0])
        elif done == 1:
            self.status("删除成功：" + names[0] + " 已移入回收站")
        else:
            self.status("已删除 " + str(done) + " 项")

    def rename_file(self, w=None):
        name = self.sel_one()
        if name is None:
            self.msg("请先选择文件")
            return
        d = find_node(self.cwd)
        node = join_child(d, name)
        if node is None:
            return
        if node.owner != self.user:
            self.msg("拒绝访问：只有所有者可以重命名")
            return
        new = self.ask("重命名", "请输入新名称：", name)
        if new is None:
            return
        if new == "" or "/" in new or join_child(d, new) is not None:
            self.msg("名称不合法或已存在")
            return
        node.name = new
        save_data()
        self.update_tree()
        self.update_list()
        self.status("重命名成功：" + new)

    def chmod_file(self, w=None):
        names = self.sel_all()
        if not names:
            self.msg("请先选择文件")
            return
        d = find_node(self.cwd)
        for name in names:
            node = join_child(d, name)
            if node is not None and node.owner != self.user:
                self.msg("拒绝访问：只有所有者可以修改权限")
                return
        cur = join_child(d, names[0]).perm
        new = self.ask("修改访问权限", "请输入其他用户的权限（rw / r / ---）：", cur)
        if new is None:
            return
        if new not in ("rw", "r", "---"):
            self.msg("权限格式不正确")
            return
        for name in names:
            node = join_child(d, name)
            if node is not None:
                node.perm = new
                node.mtime = now()
        save_data()
        self.update_list()
        if len(names) == 1:
            self.status("权限已修改：" + names[0] + " -> " + new)
        else:
            self.status("已批量修改 %d 项的权限 -> %s" % (len(names), new))

    def search_file(self, w=None):
        key = self.ask("查找文件", "请输入要查找的文件名（可输入部分名称）：")
        if key is None or key == "":
            return
        build_index()
        found = []
        for name in sorted(file_index.keys()):
            if key in name:
                found.extend(file_index[name])
        if not found:
            self.msg("没有找到匹配的文件")
            return
        self.msg("在索引中查到 %d 个文件：\n%s" % (len(found), "\n".join(found)))

    def import_file(self, w=None):
        dlg = Gtk.FileChooserDialog(title="选择要导入的文件",
                                    transient_for=self.main_win,
                                    action=Gtk.FileChooserAction.OPEN)
        dlg.add_button("取消", Gtk.ResponseType.CANCEL)
        dlg.add_button("打开", Gtk.ResponseType.OK)
        flt = Gtk.FileFilter()
        flt.set_name("文本 / CSV / JSON / 图片")
        for pat in ("*.txt", "*.csv", "*.json", "*.md", "*.py", "*.png", "*.jpg", "*.jpeg", "*.gif", "*.bmp"):
            flt.add_pattern(pat)
        dlg.add_filter(flt)
        flt2 = Gtk.FileFilter()
        flt2.set_name("所有文件")
        flt2.add_pattern("*")
        dlg.add_filter(flt2)
        r = dlg.run()
        path = dlg.get_filename() if r == Gtk.ResponseType.OK else None
        dlg.destroy()
        if not path:
            return
        try:
            if is_img(path):
                fb = open(path, "rb")
                raw = fb.read()
                fb.close()
                content = base64.b64encode(raw).decode("ascii")
            else:
                f = open(path, encoding="utf-8", errors="ignore")
                content = f.read()
                f.close()
        except Exception:
            self.msg("文件读取失败")
            return
        name = os.path.basename(path)
        d = find_node(self.cwd)
        if join_child(d, name) is not None:
            self.msg("同名文件已存在")
            return
        node = Node(name, False, self.user, "---", content)
        d.children.append(node)
        save_data()
        self.update_list()
        self.status("导入成功：" + name + "  " + node.size_str())

    def show_stats(self, w=None):
        home = find_node(users[self.user]["home"])
        cnt = {"f": 0, "d": 0, "size": 0, "ext": {}}

        def walk(n):
            for c in n.children:
                if c.is_dir:
                    cnt["d"] += 1
                    walk(c)
                else:
                    cnt["f"] += 1
                    cnt["size"] += file_size(c.name, c.content)
                    if is_img(c.name):
                        e = "图片"
                    else:
                        e = c.name.rsplit(".", 1)[-1].lower() if "." in c.name else "其他"
                        if e not in ("txt", "csv", "json", "py", "md"):
                            e = "其他"
                    cnt["ext"][e] = cnt["ext"].get(e, 0) + 1

        walk(home)
        parts = []
        for e in ("txt", "csv", "json", "py", "md", "图片", "其他"):
            parts.append("%s %d" % (e, cnt["ext"].get(e, 0)))
        build_index()
        opened = [k for k in open_files.keys() if k.startswith("/" + self.user + "/")]
        self.msg("用户 " + self.user + " 的存储空间：\n文件 %d 个，目录 %d 个，占用 %d B\n"
                 "按类型：%s\n索引中的文件：%d 个\n打开文件表：%s"
                 % (cnt["f"], cnt["d"], cnt["size"], "，".join(parts),
                    len(file_index), "、".join(opened) if opened else "无"))

    def copy_file(self, w=None):
        names = self.sel_all()
        if not names:
            self.msg("请先选择文件或目录")
            return
        d = find_node(self.cwd)
        items = []
        for name in names:
            src = join_child(d, name)
            if src is None:
                continue
            if not can_read(src, self.user):
                self.msg("拒绝访问：没有读权限")
                return
            items.append((name, src))
        dst = self.ask("复制", "请输入目标目录路径：", self.cwd)
        if dst is None:
            return
        dnode = find_node(dst)
        if dnode is None or not dnode.is_dir:
            self.msg("路径错误：目标目录不存在")
            return
        if not can_write(dnode, self.user):
            self.msg("拒绝访问：目标目录没有写权限")
            return
        done = 0
        for name, src in items:
            srcpath = join_path(self.cwd, name)
            if dst.rstrip("/") == srcpath:
                continue
            if join_child(dnode, name) is not None:
                self.msg("目标目录已有同名文件：" + name)
                continue
            dnode.children.append(copy.deepcopy(src))
            done += 1
        save_data()
        self.update_tree()
        self.update_list()
        if done == 1 and len(items) == 1:
            self.status("复制成功：" + items[0][0] + " -> " + dst)
        else:
            self.status("已复制 %d 项 -> %s" % (done, dst))

    def move_file(self, w=None):
        names = self.sel_all()
        if not names:
            self.msg("请先选择文件或目录")
            return
        d = find_node(self.cwd)
        items = []
        for name in names:
            src = join_child(d, name)
            if src is None:
                continue
            if src.owner != self.user and not can_write(src, self.user):
                self.msg("拒绝访问：没有权限")
                return
            items.append((name, src))
        dst = self.ask("移动", "请输入目标目录路径：", self.cwd)
        if dst is None or dst.strip() == self.cwd:
            return
        dnode = find_node(dst)
        if dnode is None or not dnode.is_dir:
            self.msg("路径错误：目标目录不存在")
            return
        if not can_write(dnode, self.user):
            self.msg("拒绝访问：目标目录没有写权限 [" + target + "]")
            return
        done = 0
        for name, src in items:
            if join_child(dnode, name) is not None:
                self.msg("目标目录已有同名文件：" + name)
                continue
            d.children.remove(src)
            dnode.children.append(src)
            done += 1
        save_data()
        self.update_tree()
        self.update_list()
        if done == 1 and len(items) == 1:
            self.status("移动成功：" + items[0][0] + " -> " + dst)
        else:
            self.status("已移动 %d 项 -> %s" % (done, dst))

    def change_pwd(self, w=None):
        old = self.ask("修改密码", "请输入原密码：")
        if old is None:
            return
        stored = users[self.user]["password"]
        if stored != old and stored != pwd_hash(self.user, old):
            self.msg("原密码错误，修改失败")
            return
        new = self.ask("修改密码", "请输入新密码：")
        if new is None or new == "":
            return
        users[self.user]["password"] = pwd_hash(self.user, new)
        save_data()
        self.msg("密码修改成功")

    def on_drag_get(self, widget, ctx, sel_data, info, t):
        name = self.sel_one()
        if name:
            sel_data.set_text(name, -1)

    def on_drag_drop(self, widget, ctx, x, y, sel_data, info, t):
        name = sel_data.get_text()
        if not name:
            return
        pos = widget.get_path_at_pos(int(x), int(y))
        if pos is None:
            return
        it = self.tree_store.get_iter(pos[0])
        parts = []
        while it is not None:
            parts.insert(0, self.tree_store.get_value(it, 0))
            it = self.tree_store.iter_parent(it)
        target = "/" + "/".join(parts)
        if target == self.cwd:
            return
        d = find_node(self.cwd)
        src = join_child(d, name)
        dnode = find_node(target)
        if src is None or dnode is None or not dnode.is_dir:
            return
        if src.owner != self.user and not can_write(src, self.user):
            self.msg("拒绝访问：没有权限")
            return
        if not can_write(dnode, self.user):
            self.msg("拒绝访问：目标目录没有写权限")
            return
        if join_child(dnode, name) is not None:
            self.msg("目标目录已有同名文件")
            return
        d.children.remove(src)
        dnode.children.append(src)
        save_data()
        self.update_tree()
        self.update_list()
        self.status("拖拽移动成功：" + name + " -> " + target)

    def on_filter_changed(self, w=None):
        self.update_list()

    def show_attr(self, w=None):
        name = self.sel_one()
        if name is None:
            self.msg("请先选择文件或目录")
            return
        node = join_child(find_node(self.cwd), name)
        if node is None:
            return
        path = join_path(self.cwd, name)
        if node.is_dir:
            sub = len([c for c in node.children if c.is_dir])
            files = len(node.children) - sub
            size = "-"
            extra = "子目录 %d 个，文件 %d 个" % (sub, files)
        else:
            size = node.size_str()
            extra = "历史版本 %d 个" % len(node.history)
        self.msg("名称：%s\n类型：%s\n路径：%s\n所有者：%s\n权限：%s\n大小：%s\n创建时间：%s\n修改时间：%s\n%s"
                 % (node.name, "目录" if node.is_dir else "文件", path, node.owner,
                    node.perm, size, node.ctime, node.mtime, extra))

    def show_history(self, w=None):
        name = self.sel_one()
        if name is None:
            self.msg("请先选择文件")
            return
        node = join_child(find_node(self.cwd), name)
        if node is None or node.is_dir:
            self.msg("请选择一个文件")
            return
        if not can_read(node, self.user):
            self.msg("拒绝访问：没有读权限")
            return
        if not node.history:
            self.msg("这个文件还没有历史版本")
            return
        win = Gtk.Window(title="历史版本 - " + name)
        win.set_default_size(520, 340)
        win.move(300, 180)
        win.set_transient_for(self.main_win)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(10)
        store = Gtk.ListStore(str, str, str)
        view = Gtk.TreeView(model=store)
        for i, t in enumerate(["版本", "保存时间", "大小"]):
            view.append_column(Gtk.TreeViewColumn(t, Gtk.CellRendererText(), text=i))
        sw = Gtk.ScrolledWindow()
        sw.set_size_request(480, 190)
        sw.add(view)
        box.add(sw)

        def fill():
            store.clear()
            for i, h in enumerate(node.history):
                store.append(["v%d" % (i + 1), h["time"],
                              "%d B" % file_size(node.name, h["content"])])

        fill()

        def restore(w2=None):
            model, it = view.get_selection().get_selected()
            if it is None:
                return
            idx = model.get_path(it)[0]
            if not can_write(node, self.user):
                self.msg("拒绝访问：没有写权限", win)
                return
            old = node.history[idx]
            node.history.append({"time": node.mtime, "content": node.content})
            node.history.pop(idx)   # 删掉被恢复的那条
            node.content = old["content"]
            node.mtime = now()
            save_data()
            self.update_list()
            if self.cur_file == join_path(self.cwd, name):
                self.show_node(node)
            fill()
            self.status("已恢复到历史版本 v" + str(idx + 1))

        hb = Gtk.Box(spacing=10)
        b1 = Gtk.Button(label="恢复此版本")
        b1.connect("clicked", restore)
        b2 = Gtk.Button(label="关闭")
        b2.connect("clicked", lambda x: win.destroy())
        hb.add(b1)
        hb.add(b2)
        box.add(hb)
        win.add(box)
        win.show_all()

    def export_file(self, w=None):
        name = self.sel_one()
        if name is None:
            self.msg("请先选择要导出的文件")
            return
        node = join_child(find_node(self.cwd), name)
        if node is None or node.is_dir:
            self.msg("请选择一个文件")
            return
        if not can_read(node, self.user):
            self.msg("拒绝访问：没有读权限")
            return
        dlg = Gtk.FileChooserDialog(title="导出到本地",
                                    transient_for=self.main_win,
                                    action=Gtk.FileChooserAction.SAVE)
        dlg.add_button("取消", Gtk.ResponseType.CANCEL)
        dlg.add_button("保存", Gtk.ResponseType.OK)
        dlg.set_current_name(name)
        r = dlg.run()
        path = dlg.get_filename() if r == Gtk.ResponseType.OK else None
        dlg.destroy()
        if not path:
            return
        try:
            f = open(path, "w", encoding="utf-8")
            f.write(node.content)
            f.close()
        except Exception:
            self.msg("导出失败")
            return
        self.status("导出成功：" + name + " -> " + path)

    def on_file_button(self, widget, event):
        if event.type == Gdk.EventType.BUTTON_PRESS and event.button == 3:
            info = widget.get_path_at_pos(int(event.x), int(event.y))
            if info is None:
                return False
            path = info[0]
            sel = widget.get_selection()
            if not sel.path_is_selected(path):
                sel.unselect_all()
                sel.select_path(path)
            menu = Gtk.Menu()
            items = [("打开", self.open_click), ("属性", self.show_attr),
                     ("重命名", self.rename_file), ("历史版本", self.show_history),
                     ("导出到本地", self.export_file), ("复制", self.copy_file),
                     ("移动", self.move_file), ("删除", self.del_file)]
            for lab, fn in items:
                mi = Gtk.MenuItem(label=lab)
                mi.connect("activate", lambda w2, f=fn: f())
                menu.append(mi)
            menu.show_all()
            menu.popup_at_pointer(event)
            return True
        return False

    def on_sort_changed(self, w=None):
        self.sort_by = self.cb_sort.get_active_text()
        self.update_list()

    def on_key(self, widget, event):
        if event.state & Gdk.ModifierType.CONTROL_MASK:
            if event.keyval == Gdk.KEY_s:
                self.save_file()
                return True
            if event.keyval == Gdk.KEY_f:
                self.search_file()
                return True
            if event.keyval == Gdk.KEY_n:
                self.add_file()
                return True
            if event.keyval == Gdk.KEY_z:
                self.do_undo()
                return True
            if event.keyval == Gdk.KEY_y:
                self.do_redo()
                return True
        if event.keyval == Gdk.KEY_Delete:
            if self.main_win.get_focus() is self.file_view:
                self.del_file()
                return True
        return False

    def apply_state(self, s):
        global users, root, recycle, prev_state
        data = json.loads(s)
        users = data["users"]
        root = Node.from_dict(data["root"])
        recycle = data.get("recycle", [])
        prev_state = s
        dump_to_disk()
        self.cur_file = None
        self.clear_node()
        if find_node(self.cwd) is None or not find_node(self.cwd).is_dir:
            self.cwd = users.get(self.user, {}).get("home", "/")
            if find_node(self.cwd) is None:
                self.cwd = "/"
        self.update_tree()
        self.update_list()

    def do_undo(self, w=None):
        if not undo_stack:
            self.msg("没有可以撤销的操作")
            return
        redo_stack.append(cur_state())
        s = undo_stack.pop()
        self.apply_state(s)
        self.status("已撤销上一步操作")

    def do_redo(self, w=None):
        if not redo_stack:
            self.msg("没有可以重做的操作")
            return
        undo_stack.append(cur_state())
        s = redo_stack.pop()
        self.apply_state(s)
        self.status("已重做")

    def show_log(self, w=None):
        win = Gtk.Window(title="操作日志")
        win.set_default_size(780, 420)
        win.move(200, 130)
        win.set_transient_for(self.main_win)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(10)
        tv = Gtk.TextView()
        tv.set_editable(False)
        buf = tv.get_buffer()
        buf.set_text("\n".join(logs) if logs else "（暂无日志）")
        sw = Gtk.ScrolledWindow()
        sw.set_size_request(740, 300)
        sw.add(tv)
        box.add(sw)

        def clear_log(w2=None):
            logs.clear()
            buf.set_text("（暂无日志）")
            dump_to_disk()
            self.status("日志已清空")

        hb = Gtk.Box(spacing=10)
        b1 = Gtk.Button(label="清空日志")
        b1.connect("clicked", clear_log)
        b2 = Gtk.Button(label="关闭")
        b2.connect("clicked", lambda x: win.destroy())
        hb.add(b1)
        hb.add(b2)
        box.add(hb)
        win.add(box)
        win.show_all()

    def show_admin(self, w=None):
        if not users.get(self.user, {}).get("admin"):
            self.msg("只有管理员可以使用用户管理")
            return
        win = Gtk.Window(title="用户管理")
        win.set_default_size(540, 360)
        win.move(290, 170)
        win.set_transient_for(self.main_win)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(10)
        store = Gtk.ListStore(str, str, str)
        view = Gtk.TreeView(model=store)
        for i, t in enumerate(["用户名", "角色", "主目录"]):
            view.append_column(Gtk.TreeViewColumn(t, Gtk.CellRendererText(), text=i))
        sw = Gtk.ScrolledWindow()
        sw.set_size_request(480, 200)
        sw.add(view)
        box.add(sw)

        def fill():
            store.clear()
            for u in sorted(users.keys()):
                info = users[u]
                store.append([u, "管理员" if info.get("admin") else "普通用户",
                              info.get("home", "")])

        fill()

        def sel_user():
            model, it = view.get_selection().get_selected()
            if it is None:
                return None
            return store.get_value(it, 0)

        def del_user(w2=None):
            u = sel_user()
            if u is None:
                return
            if u == self.user:
                self.msg("不能删除当前登录的管理员", win)
                return
            for i, c in enumerate(root.children):
                if c.name == u:
                    root.children.pop(i)
                    break
            del users[u]
            save_data()
            add_log(self.user, "删除用户 " + u)
            fill()
            self.update_tree()
            self.update_list()

        def reset_pwd(w2=None):
            u = sel_user()
            if u is None:
                return
            p = self.ask("重置密码", "给用户 %s 输入新密码：" % u)
            if not p:
                return
            users[u]["password"] = pwd_hash(u, p)
            save_data()
            add_log(self.user, "重置用户密码 " + u)
            self.msg("已重置 " + u + " 的密码", win)

        hb = Gtk.Box(spacing=10)
        b1 = Gtk.Button(label="删除用户")
        b1.connect("clicked", del_user)
        b2 = Gtk.Button(label="重置密码")
        b2.connect("clicked", reset_pwd)
        b3 = Gtk.Button(label="关闭")
        b3.connect("clicked", lambda x: win.destroy())
        hb.add(b1)
        hb.add(b2)
        hb.add(b3)
        box.add(hb)
        win.add(box)
        win.show_all()

    def batch_rename(self, w=None):
        names = self.sel_all()
        if not names:
            self.msg("请先选择要重命名的文件或目录")
            return
        d = find_node(self.cwd)
        for name in names:
            node = join_child(d, name)
            if node is not None and node.owner != self.user:
                self.msg("拒绝访问：只有所有者可以重命名")
                return
        pre = self.ask("批量重命名", "输入新名称前缀，会变成 前缀_1、前缀_2 这样：")
        if not pre:
            return
        done = 0
        n = 1
        for name in names:
            node = join_child(d, name)
            if node is None:
                continue
            if node.is_dir or "." not in node.name:
                newn = "%s_%d" % (pre, n)
            else:
                ext = "." + node.name.rsplit(".", 1)[1]
                newn = "%s_%d%s" % (pre, n, ext)
            n += 1
            if newn != node.name and join_child(d, newn) is not None:
                continue
            node.name = newn
            node.mtime = now()
            done += 1
        save_data()
        self.update_tree()
        self.update_list()
        self.status("批量重命名完成，共 %d 个" % done)

    def backup(self, w=None):
        dlg = Gtk.FileChooserDialog(title="备份到...", transient_for=self.main_win,
                                    action=Gtk.FileChooserAction.SAVE)
        dlg.add_button("取消", Gtk.ResponseType.CANCEL)
        dlg.add_button("保存", Gtk.ResponseType.OK)
        dlg.set_current_name("backup_" + datetime.datetime.now().strftime("%Y%m%d_%H%M") + ".zip")
        r = dlg.run()
        path = dlg.get_filename() if r == Gtk.ResponseType.OK else None
        dlg.destroy()
        if not path:
            return
        try:
            buf = BytesIO()
            z = zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED)
            z.writestr("data.json", cur_state())
            z.writestr("info.txt", "多用户文件管理系统备份\n操作用户：%s\n备份时间：%s\n"
                       % (self.user, now()))
            z.close()
            f = open(path, "wb")
            f.write(buf.getvalue())
            f.close()
        except Exception:
            self.msg("备份失败")
            return
        add_log(self.user, "备份到 " + path)
        self.status("备份成功：" + path + "（%d B）" % len(buf.getvalue()))

    def restore_backup(self, w=None):
        dlg = Gtk.FileChooserDialog(title="选择备份文件", transient_for=self.main_win,
                                    action=Gtk.FileChooserAction.OPEN)
        dlg.add_button("取消", Gtk.ResponseType.CANCEL)
        dlg.add_button("打开", Gtk.ResponseType.OK)
        flt = Gtk.FileFilter()
        flt.set_name("备份文件 *.zip")
        flt.add_pattern("*.zip")
        dlg.add_filter(flt)
        r = dlg.run()
        path = dlg.get_filename() if r == Gtk.ResponseType.OK else None
        dlg.destroy()
        if not path:
            return
        try:
            z = zipfile.ZipFile(path)
            s = z.read("data.json").decode("utf-8")
            z.close()
        except Exception:
            self.msg("备份文件损坏或格式不对")
            return
        ok = self.ask("从备份恢复", "会用备份覆盖当前全部数据，输入 YES 确认")
        if ok != "YES":
            return
        redo_stack.append(cur_state())
        self.apply_state(s)
        add_log(self.user, "从备份恢复 " + path)
        self.status("已从备份恢复：" + path)

    def show_recycle(self, w=None):
        win = Gtk.Window(title="回收站")
        win.set_default_size(640, 380)
        win.move(260, 160)
        win.set_transient_for(self.main_win)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(10)
        store = Gtk.ListStore(str, str, str, str)
        view = Gtk.TreeView(model=store)
        for i, t in enumerate(["文件名", "原路径", "大小", "删除时间"]):
            view.append_column(Gtk.TreeViewColumn(t, Gtk.CellRendererText(), text=i))
        sw = Gtk.ScrolledWindow()
        sw.set_size_request(600, 220)
        sw.add(view)
        box.add(sw)

        def fill():
            store.clear()
            for it in recycle:
                store.append([it["name"], it["path"], it["size"], it["time"]])

        fill()

        def restore(w2=None):
            sel = view.get_selection()
            model, it = sel.get_selected()
            if it is None:
                return
            path = store.get_value(it, 1)
            idx = 0
            for it2 in store:
                if it2[1] == path:
                    break
                idx += 1
            item = recycle[idx]
            pnode = find_node(parent_path(item["path"]))
            if pnode is None:
                self.msg("原目录不存在，无法恢复", win)
                return
            if join_child(pnode, item["name"]) is not None:
                self.msg("原目录已有同名文件，无法恢复", win)
                return
            n = Node(item["name"], False, item["owner"], item["perm"], item["content"])
            pnode.children.append(n)
            recycle.pop(idx)
            save_data()
            fill()
            self.update_list()
            self.status("已恢复：" + item["path"])

        def purge(w2=None):
            sel = view.get_selection()
            model, it = sel.get_selected()
            if it is None:
                return
            path = store.get_value(it, 1)
            idx = 0
            for it2 in store:
                if it2[1] == path:
                    break
                idx += 1
            item = recycle.pop(idx)
            save_data()
            fill()
            self.status("已彻底删除：" + item["name"])

        hb = Gtk.Box(spacing=10)
        b1 = Gtk.Button(label="恢复")
        b1.connect("clicked", restore)
        b2 = Gtk.Button(label="彻底删除")
        b2.connect("clicked", purge)
        b3 = Gtk.Button(label="关闭")
        b3.connect("clicked", lambda x: win.destroy())
        hb.add(b1)
        hb.add(b2)
        hb.add(b3)
        box.add(hb)
        win.add(box)
        win.show_all()


if __name__ == "__main__":
    app = App()
    Gtk.main()
