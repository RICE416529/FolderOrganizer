#!/usr/bin/env python3
"""
文件夹整理器
=============
可视化文件夹管理工具——用按钮操作，整理任意目录结构。

核心设计：
  - 读取现有文件夹（灰色标记，不可删除/改名）
  - 用按钮新建文件夹（蓝色标记，可改名/删除/移动）
  - 收藏常用路径，一键切换
  - 上移/下移调整顺序
  - 生成时只创建"新建"文件夹，现有的不碰
  - 日志面板带半透明浮动动画背景
  - 支持无限层级嵌套
"""

import os
import sys
import json
import math
import random
import shutil
import ctypes
import ctypes.wintypes
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog, scrolledtext


# ============================================================
#  常量
# ============================================================

APP_TITLE = "文件夹整理器"

if getattr(sys, 'frozen', False):
    APP_DIR = os.path.dirname(sys.executable)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(APP_DIR, 'config.json')
OLD_CONFIG_FILE = os.path.join(APP_DIR, 'odb_config.json')

INVALID_CHARS = set('<>:"|?*')

# 读取时跳过这些目录（系统/隐藏目录）
SKIP_DIRS = {'.obsidian', '.trash', '.git', '__pycache__',
             'node_modules', '.svn', 'Thumbs.db'}


# ============================================================
#  回收站删除（Windows SHFileOperation）
# ============================================================

class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ('hwnd', ctypes.wintypes.HWND),
        ('wFunc', ctypes.wintypes.UINT),
        ('pFrom', ctypes.wintypes.LPCWSTR),
        ('pTo', ctypes.wintypes.LPCWSTR),
        ('fFlags', ctypes.wintypes.WORD),
        ('fAnyOperationsAborted', ctypes.wintypes.BOOL),
        ('hNameMappings', ctypes.c_void_p),
        ('lpszProgressTitle', ctypes.wintypes.LPCWSTR),
    ]


def send_to_trash(path):
    """将文件/文件夹移到回收站，可恢复。

    返回 (success, error_msg)。
    """
    FO_DELETE = 0x0003
    FOF_ALLOWUNDO = 0x0040
    FOF_NOCONFIRMATION = 0x0010
    FOF_SILENT = 0x0004

    abs_path = os.path.abspath(path)
    # SHFileOperation 要求路径以双 \0 结尾
    p_from = abs_path + '\0\0'

    op = SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = p_from
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
    op.fAnyOperationsAborted = False
    op.hNameMappings = None
    op.lpszProgressTitle = None

    result = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if result != 0:
        return False, f'错误代码 {result}'
    return True, ''


# ============================================================
#  配置读写
# ============================================================

def load_config():
    """加载配置，兼容旧版 odb_config.json"""
    for path in (CONFIG_FILE, OLD_CONFIG_FILE):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
        except Exception:
            continue
    return {}


def save_config(cfg):
    with open(CONFIG_FILE, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)


# ============================================================
#  动画日志面板
# ============================================================

class AnimatedLogPanel(tk.Canvas):
    """带半透明浮动动画背景的日志面板。

    背景有缓慢漂浮的粉彩圆形和星形（stipple 半透明效果），
    日志文字绘制在最上层，不受动画干扰。
    """

    BG_COLOR = '#F8F4FF'
    PASTEL_COLORS = [
        '#FFD6E0',  # 粉
        '#BBDEFB',  # 蓝
        '#C8E6C9',  # 绿
        '#FFF9C4',  # 黄
        '#E1BEE7',  # 紫
        '#FFE0B2',  # 橙
        '#B2DFDB',  # 青
    ]
    LOG_FONT = ('Microsoft YaHei UI', 10)
    LINE_HEIGHT = 22

    def __init__(self, parent, **kw):
        kw.setdefault('bg', self.BG_COLOR)
        kw.setdefault('highlightthickness', 0)
        kw.setdefault('bd', 0)
        super().__init__(parent, **kw)

        self._log_y = 10
        self._shapes = []      # [[item_id, vx, vy, size], ...]
        self._initialized = False
        self._running = False

    def _init_shapes(self):
        """根据当前画布大小创建背景形状。"""
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 20 or h < 20:
            return
        for _ in range(12):
            x = random.randint(0, w)
            y = random.randint(0, h)
            size = random.randint(20, 60)
            color = random.choice(self.PASTEL_COLORS)
            shape_type = random.choice(['oval', 'star'])
            if shape_type == 'oval':
                item = self.create_oval(
                    x - size, y - size, x + size, y + size,
                    fill=color, outline='', stipple='gray50',
                    tags='bg_shape')
            else:
                pts = self._star_points(x, y, size, size // 2)
                item = self.create_polygon(
                    pts, fill=color, outline='', stipple='gray50',
                    tags='bg_shape')
            self._shapes.append([
                item,
                random.uniform(-0.3, 0.3),
                random.uniform(-0.3, 0.3),
                size,
            ])
        self.tag_lower('bg_shape')  # 背景形状始终在最底层
        self._initialized = True

    @staticmethod
    def _star_points(cx, cy, outer_r, inner_r, points=5):
        """计算五角星顶点坐标。"""
        pts = []
        for i in range(points * 2):
            angle = math.pi / 2 + i * math.pi / points
            r = outer_r if i % 2 == 0 else inner_r
            pts.append(cx + r * math.cos(angle))
            pts.append(cy - r * math.sin(angle))
        return pts

    def _animate(self):
        """背景动画主循环。"""
        if not self._running:
            return
        w = self.winfo_width()
        h = self.winfo_height()
        if w < 20 or h < 20:
            self.after(50, self._animate)
            return
        if not self._initialized:
            self._init_shapes()
        for item, vx, vy, size in self._shapes:
            coords = self.coords(item)
            if not coords:
                continue
            cx = (coords[0] + coords[2]) / 2
            cy = (coords[1] + coords[3]) / 2
            cx += vx
            cy += vy
            if cx < -size:
                cx = w + size
            elif cx > w + size:
                cx = -size
            if cy < -size:
                cy = h + size
            elif cy > h + size:
                cy = -size
            self.coords(item, cx - size, cy - size, cx + size, cy + size)
        self.after(50, self._animate)

    def start(self):
        """启动动画。"""
        self._running = True
        self._animate()

    def add_log(self, msg):
        """追加一条日志。"""
        self.create_text(
            10, self._log_y, text=msg, anchor='nw',
            font=self.LOG_FONT, fill='#333333', tags='log')
        self._log_y += self.LINE_HEIGHT
        self.configure(scrollregion=(0, 0, self.winfo_width(), self._log_y + 10))
        self.yview_moveto(1.0)
        self.tag_raise('log')  # 文字始终在最上层

    def clear(self):
        """清空日志。"""
        self.delete('log')
        self._log_y = 10
        self.configure(scrollregion=(0, 0, self.winfo_width(), self._log_y + 10))


# ============================================================
#  主应用
# ============================================================

class App:
    """主应用类。"""

    def __init__(self, root):
        self.root = root
        self.root.title(APP_TITLE)
        self.root.geometry('900x700')
        self.root.configure(bg='#FFFFFF')

        # 窗口图标
        try:
            script_dir = os.path.dirname(os.path.abspath(__file__))
            icon_path = os.path.join(script_dir, 'icon.png')
            if os.path.exists(icon_path):
                img = tk.PhotoImage(file=icon_path)
                self.root.iconphoto(True, img)
        except Exception:
            pass

        # 加载配置
        self.config = load_config()

        # 主框架
        main = ttk.Frame(root)
        main.pack(fill='both', expand=True, padx=15, pady=15)

        # ── 路径选择 ──
        path_frame = ttk.Frame(main)
        path_frame.pack(fill='x', pady=(0, 10))

        ttk.Label(path_frame, text='目标路径:').pack(side='left')
        self.path_var = tk.StringVar(value=self.config.get('vault_path', ''))
        ttk.Entry(path_frame, textvariable=self.path_var).pack(
            side='left', fill='x', expand=True, padx=(5, 5))
        ttk.Button(path_frame, text='浏览...',
                   command=self._browse).pack(side='left', padx=(0, 5))
        ttk.Button(path_frame, text='读取',
                   command=self._read_path).pack(side='left', padx=(0, 5))

        # 收藏路径（带备注）
        # saved_paths 格式: [{path: "...", label: "..."}, ...]
        raw_saved = self.config.get('saved_paths', [])
        # 兼容旧格式（纯路径字符串列表）
        self.saved_paths = []
        for item in raw_saved:
            if isinstance(item, dict):
                self.saved_paths.append(item)
            elif isinstance(item, str):
                self.saved_paths.append({'path': item, 'label': item})
        self.saved_labels = [f"{s['label']}  [{s['path']}]" for s in self.saved_paths]
        self.saved_var = tk.StringVar()
        self.saved_combo = ttk.Combobox(
            path_frame, textvariable=self.saved_var,
            values=self.saved_labels, state='readonly', width=30)
        self.saved_combo.pack(side='left', padx=(0, 5))
        self.saved_combo.bind('<<ComboboxSelected>>', self._on_saved_select)
        ttk.Button(path_frame, text='收藏',
                   command=self._save_current).pack(side='left', padx=(0, 5))
        ttk.Button(path_frame, text='删除收藏',
                   command=self._remove_saved).pack(side='left', padx=(0, 5))

        # ── 工具栏 ──
        toolbar = ttk.Frame(main)
        toolbar.pack(fill='x', pady=(0, 10))

        ttk.Button(toolbar, text='新建文件夹',
                   command=self._new_folder).pack(side='left', padx=(0, 5))
        ttk.Button(toolbar, text='新建子文件夹',
                   command=self._new_subfolder).pack(side='left', padx=(0, 5))
        ttk.Button(toolbar, text='上移',
                   command=self._move_up).pack(side='left', padx=(0, 5))
        ttk.Button(toolbar, text='下移',
                   command=self._move_down).pack(side='left', padx=(0, 5))
        ttk.Button(toolbar, text='重命名',
                   command=self._rename).pack(side='left', padx=(0, 5))
        ttk.Button(toolbar, text='删除',
                   command=self._delete).pack(side='left', padx=(0, 5))
        ttk.Button(toolbar, text='批量编辑',
                   command=self._batch_edit).pack(side='left', padx=(0, 5))
        ttk.Button(toolbar, text='执行',
                   command=self._generate).pack(side='left', padx=(0, 5))
        ttk.Button(toolbar, text='打开目录',
                   command=self._open_in_explorer).pack(side='left', padx=(0, 5))

        # ── 树形视图 ──
        tree_frame = ttk.Frame(main)
        tree_frame.pack(fill='both', expand=True, pady=(0, 10))

        columns = ('status', 'original')
        self.tree = ttk.Treeview(
            tree_frame, columns=columns, show='tree headings',
            selectmode='browse')
        self.tree.heading('#0', text='名称')
        self.tree.heading('status', text='状态')
        self.tree.heading('original', text='原始名称')
        self.tree.column('status', width=60, anchor='center')
        self.tree.column('original', width=150, anchor='w')
        self.tree.tag_configure('existing', foreground='#999999')
        self.tree.tag_configure('new', foreground='#0066cc')
        self.tree.pack(side='left', fill='both', expand=True)

        vsb = ttk.Scrollbar(tree_frame, orient='vertical',
                            command=self.tree.yview)
        vsb.pack(side='right', fill='y')
        self.tree.configure(yscrollcommand=vsb.set)

        # 双击重命名
        self.tree.bind('<Double-1>', self._on_double_click)

        # ── 状态栏 ──
        self.status_var = tk.StringVar(value='现有: 0 | 新建: 0')
        ttk.Label(main, textvariable=self.status_var).pack(anchor='w')

        # ── 日志面板 ──
        self.log_panel = AnimatedLogPanel(main, height=120)
        self.log_panel.pack(fill='x', pady=(10, 0))
        self.log_panel.start()

        # 恢复树结构
        tree_data = self.config.get('tree', [])
        if tree_data:
            self._deserialize_tree(tree_data)
        self._update_status()

        # 关闭保存
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)

        self._log('文件夹整理器已启动')

    # ============================================================
    #  路径操作
    # ============================================================

    def _browse(self):
        path = filedialog.askdirectory()
        if path:
            self.path_var.set(path)

    def _read_path(self):
        path = self.path_var.get().strip()
        if not path:
            messagebox.showwarning('提示', '请先选择目标路径。')
            return
        if not os.path.isdir(path):
            messagebox.showwarning('提示', f'路径不存在:\n{path}')
            return
        self.tree.delete(*self.tree.get_children())
        self._read_dir(path)
        # 记录读取时所有现有文件夹的完整路径，用于执行时检测删除
        self._last_read_paths = set()
        self._collect_existing_paths(path)
        self._update_status()
        self._log(f'\u2713 已读取路径: {path}')

    def _collect_existing_paths(self, base_path, item_id=''):
        """递归收集树中所有现有文件夹的完整磁盘路径，存入 _last_read_paths。"""
        self._last_read_paths = set()
        self._collect_existing_into(base_path, item_id, self._last_read_paths)

    def _collect_existing_into(self, base_path, item_id, result):
        """递归收集树中所有现有文件夹的完整磁盘路径到 result 集合。"""
        for child in self.tree.get_children(item_id):
            name = self.tree.item(child, 'text')
            values = self.tree.item(child, 'values')
            is_existing = values and values[0] == '现有'
            # 构建完整路径：从根到当前节点
            parts = [name]
            pid = self.tree.parent(child)
            while pid:
                parts.insert(0, self.tree.item(pid, 'text'))
                pid = self.tree.parent(pid)
            full = os.path.normpath(os.path.join(base_path, *parts))
            if is_existing:
                result.add(full)
            self._collect_existing_into(base_path, child, result)

    def _read_dir(self, path, parent_id=''):
        """递归读取目录结构。"""
        try:
            entries = sorted(os.listdir(path))
        except Exception as e:
            self._log(f'\u2717 读取失败: {path} - {e}')
            return
        for entry in entries:
            if entry in SKIP_DIRS:
                continue
            full = os.path.join(path, entry)
            if os.path.isdir(full):
                item_id = self.tree.insert(
                    parent_id, 'end', text=entry,
                    values=('现有', entry), tags=('existing',), open=False)
                self._read_dir(full, item_id)

    def _save_current(self):
        path = self.path_var.get().strip()
        if not path:
            messagebox.showwarning('提示', '当前路径为空，无法收藏。')
            return
        # 检查是否已存在
        for s in self.saved_paths:
            if s['path'] == path:
                self._log('路径已在收藏列表中')
                return
        # 弹窗输入备注
        label = self._ask_label(path)
        if label is None:
            return  # 用户取消
        if not label.strip():
            label = path  # 空备注则用路径
        else:
            label = label.strip()
        self.saved_paths.append({'path': path, 'label': label})
        self.saved_labels = [f"{s['label']}  [{s['path']}]" for s in self.saved_paths]
        self.saved_combo.configure(values=self.saved_labels)
        self._log(f'\u2713 已收藏: {label} -> {path}')

    def _ask_label(self, path):
        """弹窗让用户输入备注，返回字符串或 None（取消）。"""
        dlg = tk.Toplevel(self.root)
        dlg.title('收藏路径')
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.resizable(False, False)

        ttk.Label(dlg, text=f'路径: {path}').pack(padx=15, pady=(15, 5), anchor='w')
        ttk.Label(dlg, text='备注:').pack(padx=15, pady=(0, 2), anchor='w')
        entry = ttk.Entry(dlg, width=50)
        entry.pack(padx=15, pady=(0, 10))
        entry.focus_set()

        result = {'value': None}

        def on_ok():
            result['value'] = entry.get()
            dlg.destroy()

        def on_cancel():
            dlg.destroy()

        btn_frame = ttk.Frame(dlg)
        btn_frame.pack(pady=(0, 15))
        ttk.Button(btn_frame, text='确定', command=on_ok).pack(side='left', padx=5)
        ttk.Button(btn_frame, text='取消', command=on_cancel).pack(side='left', padx=5)
        dlg.bind('<Return>', lambda e: on_ok())
        dlg.bind('<Escape>', lambda e: on_cancel())

        # 居中
        dlg.update_idletasks()
        x = self.root.winfo_x() + (self.root.winfo_width() - dlg.winfo_width()) // 2
        y = self.root.winfo_y() + (self.root.winfo_height() - dlg.winfo_height()) // 2
        dlg.geometry(f'+{x}+{y}')

        self.root.wait_window(dlg)
        return result['value']

    def _on_saved_select(self, event=None):
        selected = self.saved_var.get()
        if not selected:
            return
        # 从显示文本中找到对应的路径
        for s in self.saved_paths:
            display = f"{s['label']}  [{s['path']}]"
            if display == selected:
                self.path_var.set(s['path'])
                self._read_path()
                return

    def _remove_saved(self):
        """删除当前选中的收藏路径。"""
        selected = self.saved_var.get()
        if not selected:
            messagebox.showwarning('提示', '请先在下拉列表中选择要删除的收藏路径。')
            return
        # 找到对应项
        target = None
        for s in self.saved_paths:
            display = f"{s['label']}  [{s['path']}]"
            if display == selected:
                target = s
                break
        if not target:
            messagebox.showwarning('提示', '未找到对应的收藏路径。')
            return
        if messagebox.askyesno('确认删除', f'确定删除收藏路径吗？\n{target["label"]} -> {target["path"]}'):
            self.saved_paths.remove(target)
            self.saved_labels = [f"{s['label']}  [{s['path']}]" for s in self.saved_paths]
            self.saved_combo.configure(values=self.saved_labels)
            self.saved_var.set('')
            self._log(f'\u2713 已删除收藏: {target["label"]}')

    # ============================================================
    #  树操作
    # ============================================================

    def _new_folder(self):
        name = simpledialog.askstring('新建文件夹', '请输入文件夹名称:')
        if not name:
            return
        ok, msg = self._validate_name(name)
        if not ok:
            messagebox.showwarning('名称无效', msg)
            return
        self.tree.insert('', 'end', text=name,
                         values=('新建', ''), tags=('new',), open=False)
        self._update_status()
        self._log(f'\u2713 新建文件夹: {name}')

    def _new_subfolder(self):
        selected = self.tree.selection()
        if not selected:
            messagebox.showwarning('提示', '请先选择一个父文件夹。')
            return
        parent_id = selected[0]
        name = simpledialog.askstring('新建子文件夹', '请输入子文件夹名称:')
        if not name:
            return
        ok, msg = self._validate_name(name)
        if not ok:
            messagebox.showwarning('名称无效', msg)
            return
        self.tree.insert(parent_id, 'end', text=name,
                         values=('新建', ''), tags=('new',), open=False)
        self.tree.item(parent_id, open=True)
        self._update_status()
        self._log(f'\u2713 新建子文件夹: {name}')

    def _move_up(self):
        selected = self.tree.selection()
        if not selected:
            return
        item_id = selected[0]
        parent_id = self.tree.parent(item_id)
        siblings = list(self.tree.get_children(parent_id))
        idx = siblings.index(item_id)
        if idx > 0:
            self.tree.move(item_id, parent_id, idx - 1)
            self._log(f'\u2713 上移: {self.tree.item(item_id, "text")}')

    def _move_down(self):
        selected = self.tree.selection()
        if not selected:
            return
        item_id = selected[0]
        parent_id = self.tree.parent(item_id)
        siblings = list(self.tree.get_children(parent_id))
        idx = siblings.index(item_id)
        if idx < len(siblings) - 1:
            self.tree.move(item_id, parent_id, idx + 1)
            self._log(f'\u2713 下移: {self.tree.item(item_id, "text")}')

    def _rename(self):
        selected = self.tree.selection()
        if not selected:
            messagebox.showwarning('提示', '请先选择一个文件夹。')
            return
        item_id = selected[0]
        is_existing = self._is_existing(item_id)
        old_name = self.tree.item(item_id, 'text')
        new_name = simpledialog.askstring('重命名', '新名称:', initialvalue=old_name)
        if not new_name or new_name == old_name:
            return
        ok, msg = self._validate_name(new_name)
        if not ok:
            messagebox.showwarning('名称无效', msg)
            return

        if is_existing:
            # 现有文件夹：实际在磁盘上重命名（os.rename 只改目录名，不影响内部文件）
            base_path = self.path_var.get().strip()
            if not base_path or not os.path.isdir(base_path):
                messagebox.showwarning('提示', '目标路径无效，无法重命名。')
                return
            parts = [old_name]
            parent_id = self.tree.parent(item_id)
            while parent_id:
                parts.insert(0, self.tree.item(parent_id, 'text'))
                parent_id = self.tree.parent(parent_id)
            old_path = os.path.join(base_path, *parts)
            new_path = os.path.join(os.path.dirname(old_path), new_name)

            if not os.path.isdir(old_path):
                messagebox.showwarning('提示', f'磁盘上未找到 "{old_path}"')
                return
            if os.path.exists(new_path):
                messagebox.showwarning('提示', f'目标名称已存在: {new_name}')
                return
            try:
                os.rename(old_path, new_path)
            except Exception as e:
                messagebox.showerror('重命名失败', str(e))
                return

            # 更新 _last_read_paths 中受影响的路径（当前文件夹及其子文件夹）
            if hasattr(self, '_last_read_paths') and self._last_read_paths:
                to_update = [p for p in self._last_read_paths
                             if p == old_path or p.startswith(old_path + os.sep)]
                for p in to_update:
                    self._last_read_paths.discard(p)
                    self._last_read_paths.add(new_path + p[len(old_path):])

            # 更新 Treeview：显示名 + original 字段
            self.tree.item(item_id, text=new_name, values=('现有', new_name))
            self._log(f'\u2713 重命名(磁盘): {old_name} -> {new_name}')
        else:
            # 新建文件夹：只改树
            self.tree.item(item_id, text=new_name)
            self._log(f'\u2713 重命名: {old_name} -> {new_name}')

    def _delete(self):
        selected = self.tree.selection()
        if not selected:
            messagebox.showwarning('提示', '请先选择一个文件夹。')
            return
        item_id = selected[0]
        name = self.tree.item(item_id, 'text')
        is_existing = self._is_existing(item_id)
        base_path = self.path_var.get().strip()

        if is_existing and base_path and os.path.isdir(base_path):
            # 现有文件夹：实际从磁盘删除到回收站
            # 从当前节点向上收集所有父级名称
            parts = [name]
            parent_id = self.tree.parent(item_id)
            while parent_id:
                parts.insert(0, self.tree.item(parent_id, 'text'))
                parent_id = self.tree.parent(parent_id)
            full_path = os.path.join(base_path, *parts)

            if not os.path.isdir(full_path):
                if messagebox.askyesno('确认删除', f'磁盘上未找到 "{name}"，只从列表中移除？'):
                    self.tree.delete(item_id)
                    self._update_status()
                    self._log(f'\u2713 从列表移除: {name}')
                return

            if not messagebox.askyesno(
                    '确认删除',
                    f'将把 "{full_path}" 移到回收站！\n\n此操作可从回收站恢复。\n\n继续？'):
                return
            ok, err = send_to_trash(full_path)
            if not ok:
                messagebox.showerror('删除失败', f'无法删除 "{full_path}"\n{err}')
                return
            self.tree.delete(item_id)
            self._update_status()
            self._log(f'\u2713 已移到回收站: {full_path}')
        else:
            # 新建文件夹（磁盘上还不存在）或未设路径：只删树节点
            if messagebox.askyesno('确认删除', f'确定删除 "{name}" 吗？'):
                self.tree.delete(item_id)
                self._update_status()
                self._log(f'\u2713 删除: {name}')

    def _on_double_click(self, event):
        """双击重命名。"""
        region = self.tree.identify('region', event.x, event.y)
        if region != 'cell':
            return
        item_id = self.tree.identify('item', event.x, event.y)
        if not item_id:
            return
        self._rename()

    def _generate(self):
        path = self.path_var.get().strip()
        if not path:
            messagebox.showwarning('提示', '请先选择目标路径。')
            return
        if not os.path.isdir(path):
            messagebox.showwarning('提示', f'路径不存在:\n{path}')
            return

        tree_data = self._serialize_tree()

        # 找出被删除的现有文件夹：对比上次读取时的路径和当前树中仍存在的路径
        deleted_paths = []
        if hasattr(self, '_last_read_paths') and self._last_read_paths:
            current_existing = set()
            self._collect_existing_into(path, '', current_existing)
            deleted_paths = [
                p for p in self._last_read_paths
                if p not in current_existing and os.path.isdir(p)
            ]

        ext, nw = self._count_tree_items(tree_data)

        confirm_msg = f'将在以下路径执行操作:\n{path}\n\n'
        if deleted_paths:
            confirm_msg += f'删除文件夹: {len(deleted_paths)} 个 (移到回收站)\n'
        confirm_msg += f'现有文件夹: {ext} 个 (不修改)\n'
        confirm_msg += f'新建文件夹: {nw} 个\n\n继续？'

        if not messagebox.askyesno('确认执行', confirm_msg):
            return

        # 1. 删除被移除的现有文件夹
        deleted_count = 0
        for dp in deleted_paths:
            if os.path.isdir(dp):
                ok, err = send_to_trash(dp)
                if ok:
                    deleted_count += 1
                    self._log(f'\u2713 已移到回收站: {dp}')
                else:
                    self._log(f'\u2717 删除失败: {dp} - {err}')

        # 2. 创建新建文件夹
        created = 0
        skipped = 0

        def create(item, parent_path):
            nonlocal created, skipped
            name = item['name']
            full = os.path.join(parent_path, name)
            is_existing = item.get('existing', False)
            if is_existing:
                if not os.path.isdir(full):
                    skipped += 1
                    self._log(f'\u26a0 现有文件夹不存在，跳过: {full}')
                for child in item.get('children', []):
                    create(child, full)
                return
            if os.path.exists(full):
                skipped += 1
                self._log(f'\u26a0 已存在，跳过: {full}')
            else:
                try:
                    os.makedirs(full)
                    created += 1
                    self._log(f'\u2713 创建: {full}')
                except Exception as e:
                    self._log(f'\u2717 创建失败: {full} - {e}')
                    return
            for child in item.get('children', []):
                create(child, full)

        for item in tree_data:
            create(item, path)

        summary = f'执行完成！\n删除: {deleted_count} 个\n创建: {created} 个\n跳过: {skipped} 个'
        self._log(f'\u2713 执行完成: 删除 {deleted_count}, 创建 {created}, 跳过 {skipped}')
        messagebox.showinfo('完成', summary)

    def _open_in_explorer(self):
        """在资源管理器中打开当前路径"""
        path = self.path_var.get().strip()
        if not path:
            messagebox.showwarning('提示', '请先选择目标路径。')
            return
        if not os.path.isdir(path):
            messagebox.showwarning('提示', f'路径不存在:\n{path}')
            return
        os.startfile(path)
        self._log(f'\u2713 已在资源管理器中打开: {path}')

    # ============================================================
    #  批量操作
    # ============================================================

    def _batch_edit(self):
        """批量编辑——文本框 + 行首复选框"""
        CB_ON = '\u2611'   # ☑
        CB_OFF = '\u2610'  # ☐
        SEP = '  '
        INDENT = '  '
        PROT_END = 1 + len(SEP)  # col 3: first editable column

        dialog = tk.Toplevel(self.root)
        dialog.title('批量编辑')
        dialog.geometry('620x720')
        dialog.transient(self.root)
        dialog.grab_set()

        ttk.Label(dialog, text=(
            f'{CB_ON} = 选中（可编辑/可删除）  '
            f'{CB_OFF} = 未选中（保护中，不可改）\n'
            '点击行首框切换  回车新建行  Tab缩进  Ctrl+Enter 应用'
        ), font=('Microsoft YaHei UI', 10)).pack(pady=(10, 5), padx=15, anchor='w')

        toolbar = ttk.Frame(dialog)
        toolbar.pack(fill='x', padx=15, pady=(2, 2))

        text_w = scrolledtext.ScrolledText(
            dialog, font=('Consolas', 11), wrap='none', undo=True)
        text_w.pack(fill='both', expand=True, padx=15, pady=(2, 5))

        text_w.tag_configure('existing', foreground='#999999')
        text_w.tag_configure('new', foreground='#0066cc')

        # Track existing folder original names via text marks
        existing_marks = {}   # mark_name -> original_name
        mark_counter = [0]

        original_tree = self._serialize_tree()

        def populate(tree_data, indent=0):
            for item in tree_data:
                is_existing = item.get('existing', False)
                if is_existing:
                    cb_char = CB_OFF
                    tag = 'existing'
                    mn = f'mk_{mark_counter[0]}'
                    mark_counter[0] += 1
                    text_w.mark_set(mn, 'end-1c')
                    text_w.mark_gravity(mn, 'left')
                    existing_marks[mn] = item['name']
                else:
                    cb_char = CB_ON
                    tag = 'new'

                text_w.insert('end', cb_char, tag)
                text_w.insert('end', SEP + INDENT * indent + item['name'] + '\n', tag)
                populate(item.get('children', []), indent + 1)

        populate(original_tree)
        # Remove trailing newline
        if text_w.get('end-2c', 'end-1c') == '\n':
            text_w.delete('end-2c', 'end-1c')

        # ---- helpers ----

        def get_line_text(ln):
            return text_w.get(f'{ln}.0', f'{ln}.end')

        def is_checked(ln):
            return get_line_text(ln).startswith(CB_ON)

        def is_unchecked(ln):
            return get_line_text(ln).startswith(CB_OFF)

        def get_total_lines():
            return int(text_w.index('end-1c').split('.')[0])

        def get_line_indent(ln):
            line = get_line_text(ln)
            content = line[PROT_END:]
            stripped = content.lstrip(' ')
            return (len(content) - len(stripped)) // len(INDENT)

        def get_line_name(ln):
            return get_line_text(ln)[PROT_END:].lstrip(' ')

        def get_line_tag(ln):
            return 'existing' if 'existing' in text_w.tag_names(f'{ln}.0') else 'new'

        def find_mark_for_line(ln):
            for mn, orig in existing_marks.items():
                if int(text_w.index(mn).split('.')[0]) == ln:
                    return mn, orig
            return None, None

        def toggle_checkbox(ln):
            line = get_line_text(ln)
            if not line or not (line.startswith(CB_ON) or line.startswith(CB_OFF)):
                return
            tag = get_line_tag(ln)
            if line.startswith(CB_OFF):
                text_w.delete(f'{ln}.0', f'{ln}.1')
                text_w.insert(f'{ln}.0', CB_ON, tag)
            else:
                text_w.delete(f'{ln}.0', f'{ln}.1')
                text_w.insert(f'{ln}.0', CB_OFF, tag)
                _, orig = find_mark_for_line(ln)
                if orig:
                    indent = get_line_indent(ln)
                    text_w.delete(f'{ln}.1', f'{ln}.end')
                    text_w.insert(f'{ln}.1', SEP + INDENT * indent + orig, tag)

        def set_checkbox(ln, checked):
            line = get_line_text(ln)
            if not line:
                return
            if checked and line.startswith(CB_OFF):
                toggle_checkbox(ln)
            elif not checked and line.startswith(CB_ON):
                toggle_checkbox(ln)

        # 如果文本框为空（路径下没有文件夹），预填一个 ☑ 空行，
        # 让用户有起始点可以输入文件夹名
        if get_total_lines() == 0 or not get_line_text(1).strip():
            text_w.delete('1.0', 'end')
            text_w.insert('1.0', CB_ON + SEP, 'new')
            text_w.mark_set('insert', f'1.{PROT_END}')
            text_w.focus_set()

        # ---- click: toggle checkbox ----

        def on_click(event):
            index = text_w.index(f'@{event.x},{event.y}')
            parts = index.split('.')
            col = int(parts[1])
            if col == 0:
                toggle_checkbox(int(parts[0]))
                return 'break'

        text_w.bind('<Button-1>', on_click, add='+')

        # ---- keyboard ----
        # 关键：必须用 add='+' 绑定，否则会替换 Text 控件自身的默认输入处理，
        # 导致文本框无法输入任何文字。
        # 用 add='+' 后，只在需要拦截时返回 'break'，不返回则默认行为照常执行。

        def on_key_press(event):
            # Ctrl+C / Ctrl+A 放行
            if event.state & 0x4 and event.keysym.lower() in ('c', 'a'):
                return

            cursor = text_w.index('insert')
            ln = int(cursor.split('.')[0])
            col = int(cursor.split('.')[1])
            line_text = get_line_text(ln)

            # Enter: 新建行，带 ☑ + 同级缩进
            if event.keysym == 'Return':
                indent = get_line_indent(ln)
                new_line = CB_ON + SEP + INDENT * indent
                text_w.insert(f'{ln}.end', '\n' + new_line, 'new')
                text_w.mark_set('insert', f'{ln + 1}.{len(new_line)}')
                return 'break'

            # Tab: 缩进 / Shift+Tab: 减少缩进
            if event.keysym == 'Tab':
                tag = get_line_tag(ln)
                if event.state & 0x1:
                    indent = get_line_indent(ln)
                    if indent > 0:
                        text_w.delete(f'{ln}.{PROT_END}',
                                       f'{ln}.{PROT_END + len(INDENT)}')
                else:
                    text_w.insert(f'{ln}.{PROT_END}', INDENT, tag)
                return 'break'

            # 锁定行（☐）：禁止编辑
            if is_unchecked(ln):
                return 'break'

            # 有选区时：检查选区是否全部在解锁行
            try:
                sel_start = text_w.index('sel.first')
                sel_end = text_w.index('sel.last')
                sl = int(sel_start.split('.')[0])
                el = int(sel_end.split('.')[0])
                sc = int(sel_start.split('.')[1])
                if el > sl:
                    for i in range(sl, el + 1):
                        if is_unchecked(i):
                            return 'break'
                else:
                    if sc < PROT_END:
                        return 'break'
            except tk.TclError:
                pass

            # 保护复选框 + 分隔符不被 BackSpace 删掉
            if event.keysym == 'BackSpace':
                if 0 < col <= PROT_END:
                    return 'break'
                if col == 0 and ln > 1:
                    prev = get_line_text(ln - 1)
                    if not prev or is_unchecked(ln - 1):
                        return 'break'

            # 保护复选框 + 分隔符不被 Delete 删掉
            if event.keysym in ('Delete', 'KP_Delete'):
                if col < PROT_END:
                    return 'break'
                if col >= len(line_text) and ln < get_total_lines():
                    nxt = get_line_text(ln + 1)
                    if not nxt or is_unchecked(ln + 1):
                        return 'break'

            # 其他按键：放行，让 Text 控件自己处理输入

        text_w.bind('<KeyPress>', on_key_press, add='+')

        def on_paste(event):
            """处理粘贴，将外部文本转换为带复选框前缀的格式。"""
            ln = int(text_w.index('insert').split('.')[0])
            if is_unchecked(ln):
                return 'break'

            try:
                content = text_w.clipboard_get()
            except tk.TclError:
                return 'break'

            # 清理换行符，去掉空行
            content = content.replace('\r', '')
            lines = [l for l in content.split('\n') if l.strip()]

            if not lines:
                return 'break'

            # 获取当前行内容，判断是否为空
            current_text = text_w.get(f'{ln}.0', f'{ln}.end')
            if current_text.startswith(CB_ON) or current_text.startswith(CB_OFF):
                current_name = current_text[PROT_END:].lstrip(' ')
            else:
                current_name = current_text.lstrip(' ')

            # 获取当前行的缩进级别
            if current_text.startswith(CB_ON) or current_text.startswith(CB_OFF):
                content_after = current_text[PROT_END:]
                indent_spaces = len(content_after) - len(content_after.lstrip(' '))
                indent_level = indent_spaces // len(INDENT)
            else:
                indent_spaces = len(current_text) - len(current_text.lstrip(' '))
                indent_level = indent_spaces // len(INDENT)

            # 计算原始文本的基准缩进（第一行）
            first_indent = len(lines[0]) - len(lines[0].lstrip(' '))
            base_level = first_indent // len(INDENT)

            # 构建带前缀的新行
            new_lines = []
            for line in lines:
                stripped = line.lstrip(' ')
                line_spaces = len(line) - len(line.lstrip(' '))
                extra_level = (line_spaces // len(INDENT)) - base_level
                total_level = max(0, indent_level + extra_level)
                new_lines.append(CB_ON + SEP + INDENT * total_level + stripped)

            new_content = '\n'.join(new_lines)

            if not current_name:
                # 当前行为空，直接替换
                text_w.delete(f'{ln}.0', f'{ln}.end')
                text_w.insert(f'{ln}.0', new_content, 'new')
            else:
                # 当前行有内容，在后面插入新行
                text_w.mark_set('insert', f'{ln}.end')
                text_w.insert('insert', '\n' + new_content, 'new')

            # 确保没有末尾多余换行
            if text_w.get('end-2c', 'end-1c') == '\n':
                text_w.delete('end-2c', 'end-1c')

            return 'break'

        text_w.bind('<<Paste>>', on_paste, add='+')

        # ---- toolbar buttons ----
        # 合并全选/全不选为一个切换按钮，删除选中改为"删除"

        toggle_state = [False]  # False=当前是全选状态，按一下变成全不选

        def toggle_lock():
            if toggle_state[0]:
                # 当前是全不选，切换为全选
                for ln in range(1, get_total_lines() + 1):
                    set_checkbox(ln, True)
                toggle_btn.configure(text='全选')
                toggle_state[0] = False
            else:
                # 当前是全选，切换为全不选
                for ln in range(1, get_total_lines() + 1):
                    set_checkbox(ln, False)
                toggle_btn.configure(text='全选')
                toggle_state[0] = True

        def delete_selected():
            checked = [ln for ln in range(1, get_total_lines() + 1)
                       if is_checked(ln)]
            if not checked:
                messagebox.showinfo('提示', '没有选中的行可删除。', parent=dialog)
                return
            names = [get_line_name(ln) for ln in checked]
            if not messagebox.askyesno(
                    '确认删除',
                    '将删除以下选中的行:\n' + '\n'.join(names),
                    parent=dialog):
                return
            for ln in sorted(checked, reverse=True):
                # Clean up marks on this line
                to_del = [mn for mn in list(existing_marks.keys())
                          if int(text_w.index(mn).split('.')[0]) == ln]
                for mn in to_del:
                    text_w.mark_unset(mn)
                    del existing_marks[mn]
                text_w.delete(f'{ln}.0', f'{ln + 1}.0')

        toggle_btn = ttk.Button(toolbar, text='全选', command=toggle_lock)
        toggle_btn.pack(side='left', padx=(0, 4))
        ttk.Button(toolbar, text='删除',
                   command=delete_selected).pack(side='left', padx=(0, 4))

        # ---- bottom buttons ----

        btn_frame = ttk.Frame(dialog)
        btn_frame.pack(fill='x', padx=15, pady=(5, 10))

        def on_apply():
            total = get_total_lines()
            lines_data = []

            for ln in range(1, total + 1):
                line = get_line_text(ln)
                if not line.strip():
                    continue

                checked = line.startswith(CB_ON)
                content_after = line[PROT_END:]
                stripped = content_after.lstrip(' ')
                indent_spaces = len(content_after) - len(stripped)
                level = indent_spaces // len(INDENT)
                name = stripped

                if not name:
                    continue

                tag = get_line_tag(ln)
                is_existing = tag == 'existing'
                original_name = ''
                if is_existing:
                    _, orig = find_mark_for_line(ln)
                    original_name = orig or name

                # Skip unchecked new folders
                if not checked and not is_existing:
                    continue

                # Unchecked existing: use original name
                if not checked and is_existing:
                    name = original_name

                # Validate checked items
                if checked:
                    ok, msg = self._validate_name(name)
                    if not ok:
                        messagebox.showwarning(
                            '名称无效', f'第{ln}行 "{name}": {msg}',
                            parent=dialog)
                        return

                lines_data.append({
                    'level': level,
                    'name': name,
                    'existing': is_existing,
                    'original_name': original_name if is_existing else '',
                })

            # Build tree from flat list
            new_tree = []
            stack = [(-1, new_tree)]
            for ld in lines_data:
                item = {
                    'name': ld['name'],
                    'existing': ld['existing'],
                    'original_name': ld['original_name'],
                    'children': []
                }
                while stack and stack[-1][0] >= ld['level']:
                    stack.pop()
                stack[-1][1].append(item)
                stack.append((ld['level'], item['children']))

            ext, nw = self._count_tree_items(new_tree)

            if not messagebox.askyesno(
                    '确认应用',
                    f'应用后将替换当前目录结构:\n'
                    f'  现有文件夹: {ext} 个\n'
                    f'  新建文件夹: {nw} 个\n\n'
                    f'继续？',
                    parent=dialog):
                return

            self._deserialize_tree(new_tree)
            self._log(f'\u2713 批量编辑完成: {ext} 现有, {nw} 新建')
            dialog.destroy()

        ttk.Button(btn_frame, text='取消',
                   command=dialog.destroy).pack(side='right')
        ttk.Button(btn_frame, text='应用',
                   command=on_apply).pack(side='right', padx=(0, 8))
        dialog.bind('<Control-Return>', lambda e: on_apply())
        self.root.wait_window(dialog)

    @staticmethod
    def _count_tree_items(tree_data):
        """统计树中现有/新建文件夹数量"""
        ext = nw = 0
        for item in tree_data:
            if item.get('existing'):
                ext += 1
            else:
                nw += 1
            e, n = App._count_tree_items(item.get('children', []))
            ext += e
            nw += n
        return ext, nw

    # ============================================================
    #  辅助方法
    # ============================================================

    def _is_existing(self, item_id):
        values = self.tree.item(item_id, 'values')
        return values and values[0] == '现有'

    def _validate_name(self, name):
        if not name.strip():
            return False, '名称不能为空'
        bad = INVALID_CHARS & set(name)
        if bad:
            return False, f'包含非法字符: {" ".join(sorted(bad))}'
        return True, ''

    def _count_new(self):
        return sum(1 for item_id in self._all_items()
                   if not self._is_existing(item_id))

    def _all_items(self):
        result = []

        def _collect(item_id):
            for child in self.tree.get_children(item_id):
                result.append(child)
                _collect(child)

        _collect('')
        return result

    def _find_child_by_name(self, parent_id, name):
        """通过名称查找子节点"""
        for child_id in self.tree.get_children(parent_id):
            if self.tree.item(child_id, 'text') == name:
                return child_id
        return ''

    def _expand_all(self):
        for item_id in self._all_items():
            self.tree.item(item_id, open=True)

    def _update_status(self):
        existing = sum(1 for item_id in self._all_items()
                       if self._is_existing(item_id))
        new = sum(1 for item_id in self._all_items()
                  if not self._is_existing(item_id))
        self.status_var.set(f'现有: {existing} | 新建: {new}')

    # ============================================================
    #  日志
    # ============================================================

    def _log(self, msg):
        self.log_panel.add_log(msg)

    def _clear_log(self):
        self.log_panel.clear()

    # ============================================================
    #  序列化
    # ============================================================

    def _serialize_tree(self):
        def _ser(item_id):
            values = self.tree.item(item_id, 'values')
            orig = values[1] if values and len(values) > 1 else ''
            return {
                'name': self.tree.item(item_id, 'text'),
                'existing': self._is_existing(item_id),
                'original_name': orig,
                'children': [_ser(c)
                             for c in self.tree.get_children(item_id)],
            }

        return [_ser(item_id) for item_id in self.tree.get_children()]

    def _deserialize_tree(self, data):
        self.tree.delete(*self.tree.get_children())

        def _add(item_data, parent_id):
            is_existing = item_data.get('existing', False)
            status = '现有' if is_existing else '新建'
            tag = 'existing' if is_existing else 'new'
            orig = item_data.get('original_name', '')
            item_id = self.tree.insert(
                parent_id, 'end', text=item_data['name'],
                values=(status, orig), tags=(tag,), open=False
            )
            for child in item_data.get('children', []):
                _add(child, item_id)

        for item_data in data:
            _add(item_data, '')
        self._expand_all()
        self._update_status()

    # ============================================================
    #  关闭
    # ============================================================

    def _on_close(self):
        cfg = {
            'vault_path': self.path_var.get().strip(),
            'saved_paths': self.saved_paths,
            'tree': self._serialize_tree(),
        }
        save_config(cfg)
        self.root.destroy()


# ============================================================
#  入口
# ============================================================

if __name__ == '__main__':
    root = tk.Tk()
    App(root)
    root.mainloop()
