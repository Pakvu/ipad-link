"""iPad Link - PC 키보드·마우스를 iPad와 함께 쓰는 프로그램"""
import asyncio
import ctypes
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import messagebox

HERE = os.path.dirname(os.path.abspath(__file__))
FROZEN = getattr(sys, "frozen", False)  # exe로 실행 중
sys.path.insert(0, HERE)
HOME = os.path.expanduser("~")
CONFIG = os.path.join(HOME, "ipadlink.json")
OLD_CONFIG = os.path.join(HOME, "ipad_control.json")
DEFAULT = {"side": "right", "offset": 0.5, "edge": True, "toggle": ["key", 0x77],
           "han": [0x15, 0xA5], "on_start": True}
STARTUP = os.path.join(os.environ.get("APPDATA", HOME),
                       r"Microsoft\Windows\Start Menu\Programs\Startup")


# 색상
CARD_R = 22   # 모든 카드의 모서리 반지름
BG, CARD, CARD2, LINE = "#0f1117", "#1a1d27", "#2a2f3e", "#383e50"
TEXT, MUTED, ACCENT, SCREEN_ON = "#eef0f6", "#8b92a8", "#5b7cfa", "#223061"
GREEN, AMBER, RED = "#3ddc97", "#ffb454", "#ff6b6b"


def rounded_image(w, h, r, fill, outline, line, under):
    """가장자리를 부드럽게 처리한 둥근 사각형. r = h/2 이면 알약 모양"""
    r = min(r, w / 2, h / 2)
    image = tk.PhotoImage(width=w, height=h)
    rgb = lambda c: tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))
    base, inner = rgb(under), rgb(fill)
    border = rgb(outline) if outline else inner
    line = line if outline else 0
    edge = int(max(r, line)) + 1

    def pixel(x, y):
        dx = max(r - (x + 0.5), (x + 0.5) - (w - r), 0)
        dy = max(r - (y + 0.5), (y + 0.5) - (h - r), 0)
        if dx and dy:
            d = (dx * dx + dy * dy) ** 0.5 - r      # 모서리
        else:
            d = -min(x + 0.5, w - x - 0.5, y + 0.5, h - y - 0.5)
        cover = min(1.0, max(0.0, 0.5 - d))
        if not cover:
            return
        inside = min(1.0, max(0.0, 0.5 - (d + line)))
        color = [b * (1 - cover) + o * (cover - inside) + f * inside
                 for b, o, f in zip(base, border, inner)]
        image.put("#%02x%02x%02x" % tuple(int(v + 0.5) for v in color), (x, y))

    if w > 2 * edge and h > 2 * edge:
        image.put(fill, to=(edge, edge, w - edge, h - edge))
    for y in range(h):
        for x in range(w):
            if x < edge or x >= w - edge or y < edge or y >= h - edge:
                pixel(x, y)
    return image


def dark_title_bar(root):
    """Windows 11 제목 표시줄을 어둡게"""
    try:
        root.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        on = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(on), 4)
    except Exception:
        pass


def load_config():
    cfg = dict(DEFAULT)
    try:
        with open(CONFIG, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        try:  # 이전 버전에서 등록한 전환 버튼 가져오기
            with open(OLD_CONFIG) as f:
                cfg["toggle"] = list(json.load(f))
        except (OSError, ValueError):
            pass
    return cfg


def key_name(vk):
    special = {0x15: "한/영", 0xA5: "오른쪽 Alt", 0xA3: "오른쪽 Ctrl",
               0xA1: "오른쪽 Shift", 0x14: "Caps Lock", 0x91: "Scroll Lock",
               0x13: "Pause"}
    if vk in special:
        return special[vk]
    if 0x70 <= vk <= 0x87:
        return f"F{vk - 0x6F}"
    scan = ctypes.windll.user32.MapVirtualKeyW(vk, 0)
    extended = 1 << 24 if vk in range(0x21, 0x2F) else 0
    text = ctypes.create_unicode_buffer(40)
    ctypes.windll.user32.GetKeyNameTextW((scan << 16) | extended, text, 40)
    return text.value or f"키 0x{vk:02X}"


def button_name(button):
    kind, code = button
    if kind == "mouse":
        return {3: "마우스 휠 클릭", 4: "마우스 옆 버튼 1", 5: "마우스 옆 버튼 2"}[code]
    return key_name(code)


def make_shortcut(path, arguments="", exe=None):
    """바로가기 만들기 (PowerShell 사용)"""
    if FROZEN:
        target, args = sys.executable, arguments.strip()
        folder = os.path.dirname(sys.executable)
    else:
        target = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        args = '"' + os.path.abspath(__file__) + '"' + arguments
        folder = HERE
    if exe:
        target, args, folder = exe, arguments.strip(), os.path.dirname(exe)
    # exe는 자체 아이콘, 스크립트 실행은 icon.ico 사용
    if target.lower().endswith("ipadlink.exe"):
        icon = target + ",0"
    else:
        icon = os.path.join(HERE, "icon.ico") + ",0"
    q = lambda t: "'" + t.replace("'", "''") + "'"
    script = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(path)});"
              f"$s.TargetPath={q(target)};$s.Arguments={q(args)};"
              f"$s.WorkingDirectory={q(folder)};"
              f"$s.IconLocation={q(icon)};$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", script],
                   check=True, creationflags=0x08000000)


def set_icon(root):
    try:
        root.iconbitmap(default=os.path.join(getattr(sys, "_MEIPASS", HERE), "icon.ico"))
    except tk.TclError:
        pass


class App:
    def __init__(self, root):
        import engine
        self.root = root
        self.cfg = load_config()
        self.messages = queue.Queue()
        engine.LOG = self.messages.put
        self.bridge = engine.Bridge(self.cfg, self.save)
        self.failed = False
        self.autostart_path = os.path.join(STARTUP, "iPadLink.lnk")
        set_icon(root)
        self.build()
        threading.Thread(target=self.bridge.hook_thread, daemon=True).start()
        threading.Thread(target=self.engine_thread, args=(engine,), daemon=True).start()
        if self.cfg["on_start"]:
            self.bridge.enabled = True
        if os.path.exists(os.path.join(STARTUP, "ipad_control.lnk")):
            self.messages.put("이전 자동 실행이 남아 있어요. 아래 '자동 실행'을 체크하면 교체됩니다")
        self.refresh()

    def engine_thread(self, engine):
        try:
            asyncio.run(engine.run(self.bridge))
        except Exception as e:
            self.failed = True
            self.messages.put(f"블루투스 시작 실패: {e}")

    def save(self):
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f)

    # ---------- 화면 ----------
    W, H = 400, 760

    def build(self):
        root = self.root
        root.title("iPad Link")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.k = root.winfo_fpixels("1i") / 96  # 화면 배율
        k = min(self.k, (root.winfo_screenheight() - 90) / self.H)
        self.k = k
        self.canvas = tk.Canvas(root, width=int(self.W * k), height=int(self.H * k),
                                bg=BG, highlightthickness=0)
        self.canvas.pack()
        self.history = []
        self.images = {}
        self.boxes = []
        self.drawn = None
        self.hover = None
        self.edge = tk.BooleanVar(value=self.cfg["edge"])
        self.dragging = False
        c = self.canvas
        c.bind("<B1-Motion>", self.drag_pad)
        c.bind("<ButtonRelease-1>", self.drop_pad)
        self.on_start = tk.BooleanVar(value=self.cfg["on_start"])
        self.autostart = tk.BooleanVar(value=os.path.exists(self.autostart_path))
        dark_title_bar(root)

    def box(self, x1, y1, x2, y2, r, fill, outline="", width=1, tags=()):
        """둥근 사각형"""
        k = self.k
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        under = BG  # 바로 아래에 깔린 색 (가장자리를 섞을 때 사용)
        for a, b, c, d, color in self.boxes:
            if a <= cx <= c and b <= cy <= d:
                under = color
        self.boxes.append((x1, y1, x2, y2, fill))
        w, h = max(1, round((x2 - x1) * k)), max(1, round((y2 - y1) * k))
        key = (w, h, r * k, fill, outline, max(1, width * k), under)
        if key not in self.images:
            self.images[key] = rounded_image(*key)
        return self.canvas.create_image(round(x1 * k), round(y1 * k), anchor="nw",
                                        image=self.images[key], tags=tags)

    def text(self, x, y, value, size=10, color=None, bold=False, anchor="w", tags=()):
        font = ("Malgun Gothic", -max(1, round(size * 1.33 * self.k)),
                "bold" if bold else "normal")
        return self.canvas.create_text(x * self.k, y * self.k, text=value, font=font,
                                       fill=color or TEXT, anchor=anchor, tags=tags)

    def clickable(self, tag, command):
        c = self.canvas
        c.tag_bind(tag, "<Button-1>", lambda e: command())
        c.tag_bind(tag, "<Enter>", lambda e: c.configure(cursor="hand2"))
        c.tag_bind(tag, "<Leave>", lambda e: c.configure(cursor=""))

    def switch(self, x, y, var, command, tag):
        """iOS 비율의 스위치 (51x31, 손잡이 27을 줄인 크기)"""
        on = var.get()
        self.box(x, y, x + 46, y + 28, 14, ACCENT if on else LINE, tags=tag)
        left = x + (20 if on else 2)
        self.box(left, y + 2, left + 24, y + 26, 12, "#ffffff", tags=tag)

        def flip():
            var.set(not var.get())
            command()
            self.drawn = None
        self.clickable(tag, flip)

    def draw(self, state):
        c = self.canvas
        c.delete("all")
        self.boxes = []
        enabled, ready, remote, english, failed, learning, toggle, han = state[:8]

        self.text(24, 32, "iPad Link", 17, bold=True)
        if failed:
            label, color = "오류", RED
        elif not enabled:
            label, color = "꺼짐", MUTED
        elif not ready:
            label, color = "연결 대기", AMBER
        else:
            label, color = "연결됨", GREEN
        self.box(282, 20, 376, 46, 13, CARD)
        self.box(296, 29, 304, 37, 4, color)
        self.text(338, 33, label, 9, color, True, "center")

        # PC와 iPad의 배치 (iPad를 끌어서 위치를 바꾼다)
        import engine
        self.box(16, 62, 384, 312, CARD_R, CARD)
        pc_on = ready and not remote
        pad_on = ready and remote
        x1, y1 = 125, 145
        x2, y2 = x1 + engine.PC_W, y1 + engine.PC_H
        self.box(x1, y1, x2, y2, 10, SCREEN_ON if pc_on else BG,
                 ACCENT if pc_on else LINE, 2)
        self.text((x1 + x2) / 2, (y1 + y2) / 2, "PC", 13, TEXT if pc_on else MUTED,
                  True, "center")
        side, offset = self.cfg["side"], self.cfg["offset"]
        gap = 8
        if side in ("left", "right"):
            py = y1 + offset * engine.PC_H - engine.PAD_H / 2
            px = x2 + gap if side == "right" else x1 - gap - engine.PAD_W
        else:
            px = x1 + offset * engine.PC_W - engine.PAD_W / 2
            py = y2 + gap if side == "bottom" else y1 - gap - engine.PAD_H
        live = self.edge.get()
        outline = ACCENT if pad_on else (LINE if live else CARD2)
        self.box(px, py, px + engine.PAD_W, py + engine.PAD_H, 9,
                 SCREEN_ON if pad_on else BG, outline, 2, "pad")
        self.text(px + engine.PAD_W / 2, py + engine.PAD_H / 2, "iPad", 11,
                  TEXT if pad_on else MUTED, True, "center", "pad")
        c.tag_bind("pad", "<Button-1>", lambda e: setattr(self, "dragging", True))
        c.tag_bind("pad", "<Enter>", lambda e: c.configure(cursor="fleur"))
        c.tag_bind("pad", "<Leave>", lambda e: c.configure(
            cursor="fleur" if self.dragging else ""))
        self.text(200, 78, "iPad를 끌어서 놓고 싶은 위치로 옮기세요", 8, MUTED,
                  anchor="center")
        if ready:
            self.box(30, 70, 84, 96, 13, BG)
            self.text(57, 83, "ENG" if english else "한글", 9, TEXT, True, "center")
        message = ("블루투스를 시작하지 못했어요" if failed else
                   "아래 버튼으로 연동을 켜세요" if not enabled else
                   "iPad의 Bluetooth에서 이 PC를 선택하세요" if not ready else
                   f"지금 {'iPad' if remote else 'PC'}를 조작하고 있어요")
        self.text(200, 298, message, 9, MUTED, anchor="center")

        # 켜기 / 끄기
        self.box(16, 324, 384, 372, 24, CARD2 if enabled else ACCENT, tags="power")
        self.text(200, 348, "연동 끄기" if enabled else "연동 켜기", 12,
                  TEXT if enabled else "white", True, "center", "power")
        self.clickable("power", self.toggle_power)

        # 버튼 설정
        self.box(16, 384, 384, 496, CARD_R, CARD)
        rows = (("toggle", "PC ↔ iPad 전환", button_name(toggle), 412),
                ("han", "한/영 전환", " / ".join(key_name(v) for v in han), 464))
        for target, title, value, y in rows:
            waiting = learning == target
            tag = "learn_" + target
            self.text(34, y, title, 10)
            self.box(188, y - 16, 366, y + 16, 16, ACCENT if waiting else CARD2, tags=tag)
            self.text(277, y, "누르세요… (Esc 취소)" if waiting else value + "  ✎",
                      9, "white" if waiting else TEXT, True, "center", tag)
            self.clickable(tag, lambda t=target: self.start_learning(t))
        c.create_line(34 * self.k, 438 * self.k, 366 * self.k, 438 * self.k, fill=LINE)

        # 옵션
        self.box(16, 508, 384, 642, CARD_R, CARD)
        self.text(34, 536, "화면 끝으로 넘어가기", 10)
        self.switch(320, 522, self.edge, self.options, "sw_edge")
        self.text(34, 574, "열면 바로 연동 켜기", 10)
        self.switch(320, 560, self.on_start, self.options, "sw_start")
        self.text(34, 612, "Windows 시작 시 자동 실행", 10)
        self.switch(320, 598, self.autostart, self.set_autostart, "sw_auto")

        buttons = [("icon", "바탕화면 아이콘 만들기", self.desktop_icon)]
        if self.cfg.get("hub"):
            buttons.insert(0, ("hub", "Hub 폴더 열기", self.open_hub))
        wide = 180 if len(buttons) == 2 else 368
        for i, (tag, title, command) in enumerate(buttons):
            x = 16 + i * 188
            self.box(x, 654, x + wide, 692, 19, CARD, LINE, 1, tag)
            self.text(x + wide / 2, 673, title, 9, anchor="center", tags=tag)
            self.clickable(tag, command)

        last = self.history[-1] if self.history else ""
        self.canvas.create_text(200 * self.k, 713 * self.k, text=last, fill=TEXT,
                                font=("Malgun Gothic", -round(11 * self.k)),
                                width=360 * self.k, justify="center")
        self.text(200, 742, "비상 복귀 Ctrl+Alt+←  ·  최소화해도 계속 작동", 8, MUTED,
                  anchor="center")

    def toggle_power(self):
        self.bridge.enabled = not self.bridge.enabled

    def start_learning(self, target):
        self.bridge.learning = target
        what = "마우스 옆 버튼·휠 클릭 또는 키" if target == "toggle" else "한/영으로 쓸 키"
        self.messages.put(f"{what}를 한 번 누르세요 (취소: Esc)")

    def options(self):
        self.cfg.update(edge=self.edge.get(), on_start=self.on_start.get())
        self.save()

    def drag_pad(self, event):
        """iPad를 끌면 가장 가까운 변에 붙고, 그 변 위의 위치를 정한다"""
        if not self.dragging:
            return
        import engine
        mx, my = event.x / self.k, event.y / self.k
        cx, cy = 125 + engine.PC_W / 2, 145 + engine.PC_H / 2
        dx, dy = (mx - cx) / (engine.PC_W / 2), (my - cy) / (engine.PC_H / 2)
        if abs(dx) >= abs(dy):
            side = "right" if dx > 0 else "left"
            offset = (my - (cy - engine.PC_H / 2)) / engine.PC_H
        else:
            side = "bottom" if dy > 0 else "top"
            offset = (mx - (cx - engine.PC_W / 2)) / engine.PC_W
        offset = round(min(1.0, max(0.0, offset)), 2)
        if (side, offset) != (self.cfg["side"], self.cfg["offset"]):
            self.cfg.update(side=side, offset=offset)
            self.drawn = None
            self.refresh(again=False)

    def drop_pad(self, event):
        if self.dragging:
            self.dragging = False
            self.canvas.configure(cursor="")
            self.save()

    def set_autostart(self):
        try:
            if self.autostart.get():
                make_shortcut(self.autostart_path, " --minimized")
                old = os.path.join(STARTUP, "ipad_control.lnk")
                if os.path.exists(old):
                    os.remove(old)
                    self.messages.put("이전 자동 실행을 교체했어요")
                self.messages.put("자동 실행 등록")
            elif os.path.exists(self.autostart_path):
                os.remove(self.autostart_path)
                self.messages.put("자동 실행 해제")
        except Exception as e:
            self.autostart.set(os.path.exists(self.autostart_path))
            self.messages.put(f"자동 실행 설정 실패: {e}")

    def desktop_icon(self):
        try:
            buf = ctypes.create_unicode_buffer(260)
            ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)
            make_shortcut(os.path.join(buf.value, "iPad Link.lnk"))
            self.messages.put("바탕화면에 'iPad Link' 아이콘을 만들었어요")
        except Exception as e:
            self.messages.put(f"아이콘 만들기 실패: {e}")

    def open_hub(self):
        def work():  # 연결이 느려도 창이 멈추지 않게
            try:
                os.startfile(self.cfg["hub"])
            except OSError:
                self.messages.put("Hub를 열 수 없어요. Tailscale이 켜져 있는지 확인하세요")
        threading.Thread(target=work, daemon=True).start()

    def refresh(self, again=True):
        while not self.messages.empty():
            self.history = (self.history + [self.messages.get()])[-5:]
        br = self.bridge
        state = (br.enabled, br.ready, br.remote, br.english, self.failed, br.learning,
                 tuple(self.cfg["toggle"]), tuple(self.cfg["han"]),
                 self.history[-1] if self.history else "", self.autostart.get(),
                 self.cfg["side"], self.cfg["offset"], self.edge.get())
        if state != self.drawn:  # 바뀐 것이 있을 때만 다시 그림
            self.drawn = state
            self.draw(state)
        if again:
            self.root.after(150, self.refresh)

    def close(self):
        self.bridge.enabled = False
        self.bridge.leave()
        self.root.after(500, self.root.destroy)


# ---------------- 설치 / 제거 ----------------
UNINSTALL_KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\iPadLink"


def install_dir():
    return os.path.join(os.environ.get("LOCALAPPDATA", HOME), "Programs", "iPadLink")


def installed_exe():
    return os.path.join(install_dir(), "iPadLink.exe")


def desktop_path():
    buf = ctypes.create_unicode_buffer(260)
    ctypes.windll.shell32.SHGetFolderPathW(None, 0x10, None, 0, buf)
    return os.path.join(buf.value, "iPad Link.lnk")


def start_menu_path():
    return os.path.join(os.path.dirname(STARTUP), "iPad Link.lnk")


def is_running():
    kernel32 = ctypes.WinDLL("kernel32")
    handle = kernel32.OpenMutexW(0x00100000, False, "iPadLinkSingleInstance")
    if handle:
        kernel32.CloseHandle(ctypes.c_void_p(handle))
    return bool(handle)


def install():
    """자기 자신을 설치 폴더로 복사하고 아이콘과 제거 항목을 만든다"""
    import winreg
    target = installed_exe()
    os.makedirs(install_dir(), exist_ok=True)
    shutil.copyfile(sys.executable, target)
    # 설치 파일 옆에 개인 서버 주소 파일이 있으면 설정에 저장
    extra = os.path.join(os.path.dirname(sys.executable), "ipadlink_hub.txt")
    if os.path.exists(extra):
        cfg = load_config()
        with open(extra, encoding="utf-8-sig") as f:
            cfg["hub"] = f.read().strip()
        with open(CONFIG, "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY) as key:
        for name, value in (("DisplayName", "iPad Link"), ("DisplayIcon", target),
                            ("InstallLocation", install_dir()),
                            ("UninstallString", f'"{target}" --uninstall')):
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
    links = [(start_menu_path(), ""), (desktop_path(), "")]
    autostart = os.path.join(STARTUP, "iPadLink.lnk")
    old = os.path.join(STARTUP, "ipad_control.lnk")
    if os.path.exists(autostart) or os.path.exists(old):
        links.append((autostart, " --minimized"))  # 이전 자동 실행을 새 앱으로
    failed = False
    for path, args in links:
        try:
            make_shortcut(path, args, exe=target)
        except Exception:
            failed = True
    if not failed and os.path.exists(old):
        os.remove(old)
    return not failed


def uninstall():
    import winreg
    if not messagebox.askyesno("iPad Link", "iPad Link를 제거할까요?"):
        return
    if is_running():
        messagebox.showinfo("iPad Link", "실행 중인 iPad Link 창을 닫고 다시 시도하세요.")
        return
    for path in (start_menu_path(), desktop_path(), os.path.join(STARTUP, "iPadLink.lnk")):
        if os.path.exists(path):
            os.remove(path)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_KEY)
    except OSError:
        pass
    messagebox.showinfo("iPad Link", "제거했어요.")
    # 실행 중인 파일은 바로 못 지우므로 종료 뒤에 지운다
    subprocess.Popen(f'cmd /c ping 127.0.0.1 -n 4 >nul & rmdir /s /q "{install_dir()}"',
                     creationflags=0x08000000, cwd=HOME)


def offer_install():
    """다운로드한 exe를 실행했을 때의 설치 화면"""
    if is_running():
        messagebox.showinfo("iPad Link", "실행 중인 iPad Link 창을 닫고 설치 파일을 다시 실행하세요.")
        return
    if not messagebox.askyesno("iPad Link 설치", "iPad Link를 설치할까요?\n\n"
                               "바탕화면과 시작 메뉴에 아이콘이 생겨요."):
        return
    try:
        ok = install()
    except Exception as e:
        messagebox.showerror("iPad Link", f"설치하지 못했어요.\n{e}")
        return
    if not ok:
        messagebox.showwarning("iPad Link", "설치는 됐지만 아이콘을 만들지 못했어요.\n"
                               f"{installed_exe()} 를 직접 실행하세요.")
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen([installed_exe()], env=env, cwd=install_dir())


def main():
    if "--selftest" in sys.argv:  # 배포 파일 점검용
        import engine
        tk.Tk().destroy()
        with open(sys.argv[-1], "w") as f:
            f.write("ok")
        return
    if FROZEN:
        here = os.path.normcase(os.path.abspath(sys.executable))
        if "--uninstall" in sys.argv or here != os.path.normcase(installed_exe()):
            ctypes.windll.user32.SetProcessDPIAware()
            root = tk.Tk()
            root.withdraw()
            set_icon(root)
            uninstall() if "--uninstall" in sys.argv else offer_install()
            root.destroy()
            return
    ctypes.windll.user32.SetProcessDPIAware()
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW(None, False, "iPadLinkSingleInstance")
    already = ctypes.get_last_error() == 183
    root = tk.Tk()
    if already:
        root.withdraw()
        messagebox.showinfo("iPad Link", "이미 실행 중이에요. 작업 표시줄을 확인하세요.")
        return
    try:
        App(root)
    except Exception as e:
        root.withdraw()
        messagebox.showerror("iPad Link", f"시작하지 못했어요.\n{e}")
        return
    if "--minimized" in sys.argv:
        root.iconify()
    root.mainloop()


if __name__ == "__main__":
    main()
