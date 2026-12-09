"""iPad Link 엔진: BLE 키보드·마우스 + 입력 가로채기 (화면은 iPadLink.pyw)"""
import asyncio
import ctypes
import threading
import time
import uuid
from collections import deque
from ctypes import wintypes as W

from winrt.windows.devices.bluetooth import (
    BluetoothLEDevice,
    BluetoothLEPreferredConnectionParameters,
)
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattCharacteristicProperties as Prop,
    GattLocalCharacteristicParameters,
    GattLocalDescriptorParameters,
    GattProtectionLevel as Level,
    GattServiceProvider,
    GattServiceProviderAdvertisingParameters,
)
from winrt.windows.storage.streams import DataWriter

LOG = print  # 화면 쪽에서 바꿔 끼운다

def uid(short):
    return uuid.UUID(f"0000{short:04x}-0000-1000-8000-00805f9b34fb")


def buf(data):
    writer = DataWriter()
    writer.write_bytes(bytes(data))
    return writer.detach_buffer()


# 버튼 3개 + X, Y, 휠 (보고서 ID 1)
REPORT_MAP = bytes.fromhex(
    "05010902A10185010901A100"          # 마우스
    "050919012903150025019503750181 02".replace(" ", "") +
    "950175058103"                      # 남는 5비트
    "0501093009310938 1581257F750895038106".replace(" ", "") +
    "C0C0"
)


# 키보드 (보고서 ID 2)
REPORT_MAP += bytes.fromhex(
    "05010906A101850205 07".replace(" ", "") +
    "19E029E71500250175019508 8102".replace(" ", "") +
    "950175088101"
    "050819012905950575019102"   # LED 출력(Caps Lock 등)
    "950175039101"
    "95067508150026FF000507" +
    "19002AFF008100C0"
)
# 지구본 키 (보고서 ID 3)
REPORT_MAP += bytes.fromhex(
    "050C0901A1018503150026FF0319002AFF03751095018100C0"
)


async def add_char(service, short, props, value=None):
    p = GattLocalCharacteristicParameters()
    p.characteristic_properties = props
    p.read_protection_level = Level.ENCRYPTION_REQUIRED
    p.write_protection_level = Level.ENCRYPTION_REQUIRED
    if value is not None:
        p.static_value = buf(value)
    result = await service.create_characteristic_async(uid(short), p)
    if result.characteristic is None:
        raise RuntimeError(f"특성 0x{short:04X} 생성 실패: {result.error}")
    return result.characteristic



async def add_report(service, report_id):
    char = await add_char(service, 0x2A4D, Prop.READ | Prop.NOTIFY)
    ref = GattLocalDescriptorParameters()
    ref.read_protection_level = Level.ENCRYPTION_REQUIRED
    ref.static_value = buf([report_id, 0x01])
    await char.create_descriptor_async(uid(0x2908), ref)
    return char


# ---------------- 입력 가로채기 ----------------
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
HOOKPROC = ctypes.WINFUNCTYPE(W.LPARAM, ctypes.c_int, W.WPARAM, W.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, W.HINSTANCE, W.DWORD]
user32.SetWindowsHookExW.restype = W.HHOOK
user32.CallNextHookEx.argtypes = [W.HHOOK, ctypes.c_int, W.WPARAM, W.LPARAM]
user32.CallNextHookEx.restype = W.LPARAM
kernel32.GetModuleHandleW.argtypes = [W.LPCWSTR]
kernel32.GetModuleHandleW.restype = W.HMODULE


class MouseInfo(ctypes.Structure):
    _fields_ = [("pt", W.POINT), ("data", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", ctypes.c_size_t)]


class KeyInfo(ctypes.Structure):
    _fields_ = [("vk", W.DWORD), ("scan", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", ctypes.c_size_t)]


# Windows 키 코드 -> HID 키 코드
KEYS = {0x41 + i: 0x04 + i for i in range(26)}
KEYS.update({0x31 + i: 0x1E + i for i in range(9)})
KEYS.update({0x70 + i: 0x3A + i for i in range(12)})
KEYS.update({
    0x30: 0x27, 0x0D: 0x28, 0x1B: 0x29, 0x08: 0x2A, 0x09: 0x2B, 0x20: 0x2C,
    0xBD: 0x2D, 0xBB: 0x2E, 0xDB: 0x2F, 0xDD: 0x30, 0xDC: 0x31, 0xBA: 0x33,
    0xDE: 0x34, 0xC0: 0x35, 0xBC: 0x36, 0xBE: 0x37, 0xBF: 0x38, 0x14: 0x39,
    0x2D: 0x49, 0x24: 0x4A, 0x21: 0x4B, 0x2E: 0x4C, 0x23: 0x4D, 0x22: 0x4E,
    0x27: 0x4F, 0x25: 0x50, 0x28: 0x51, 0x26: 0x52,
})
# Ctrl, Shift, Alt, Win(iPad의 Command)
MODS = {0xA2: 0x01, 0xA0: 0x02, 0xA4: 0x04, 0x5B: 0x08,
        0xA3: 0x10, 0xA1: 0x20, 0xA5: 0x40, 0x5C: 0x80}


# 화면 끝 전환 (iPad는 커서 위치를 알려주지 않아 마우스 이동량으로 추정한다)
PAD_SPAN = 1400   # iPad 화면 가로를 건너는 데 해당하는 이동량
PAD_SPAN_V = 1050  # 세로
# 배치 그림의 크기 (화면의 그림과 같은 비율이어야 한다)
PC_W, PC_H, PAD_W, PAD_H = 150, 84, 64, 48
DIRS = {"right": (1, 0), "left": (-1, 0), "bottom": (0, 1), "top": (0, -1)}


def pad_range(side, offset):
    """PC 화면 가장자리 중 iPad와 맞닿은 구간 (0~1)"""
    span = PAD_H / PC_H if side in ("left", "right") else PAD_W / PC_W
    return offset - span / 2, offset + span / 2
PAD_PUSH = 80     # PC 쪽 끝에서 이만큼 더 밀면 PC로 복귀
PC_REARM = 150    # PC로 돌아온 뒤 가장자리에서 이만큼 떨어져야 다시 넘어간다


class Bridge:
    def __init__(self, cfg, save):
        self.cfg = cfg          # side, edge, toggle, han
        self.save = save        # 설정 저장 함수
        self.enabled = False    # 화면의 켜기/끄기
        self.learning = None    # None, "toggle", "han"
        self.remote = False
        self.ready = False
        self.buttons = 0
        self.mods = 0
        self.keys = []
        self.wheel = 0
        self.queue = deque()
        self.lock = threading.Lock()
        self.center = (0, 0)
        self.learned_held = None
        self.toggle_held = False
        self.hangul_held = False
        self.english = False
        self.sent = [0] * 8
        self.alt_alone = False
        self.hangul_time = 0.0
        self.back = (0, 0)
        self.armed = True       # 화면 끝 전환 허용 여부
        self.depth = 0          # iPad에서 PC 쪽 끝으로부터의 추정 거리

    # --- 보낼 내용 쌓기 ---
    def mouse(self, dx=0, dy=0, wheel=0):
        with self.lock:
            last = self.queue[-1] if self.queue else None
            if last and last[0] == "m" and last[1] == self.buttons:
                last[2] += dx
                last[3] += dy
                last[4] += wheel
            else:
                self.queue.append(["m", self.buttons, dx, dy, wheel])

    def keyboard(self, mods=None, keys=None):
        mods = self.mods if mods is None else mods
        keys = self.keys if keys is None else keys
        # 영어 모드: 가장 최근에 누른 키가 알파벳(0x04~0x1D)이면 Option을 붙인다
        option = (self.english and not mods & 0x99
                  and bool(keys) and 0x04 <= keys[-1] <= 0x1D)
        if option:
            mods |= 0x04
        data = [mods, 0] + (keys + [0] * 6)[:6]
        with self.lock:
            # Option이 아직 안 눌려 있으면 먼저 누른다.
            # 이때 누르고 있던 키는 그대로 유지해야 다시 입력되지 않는다.
            if option and not self.sent[0] & 0x04:
                self.queue.append(["k", [mods, 0] + self.sent[2:]])
            self.queue.append(["k", data])
            self.sent = data

    def screen_switch(self):
        """iPad의 화면 키보드(입력기) 전환: Ctrl+Space"""
        self.keyboard(0x01, [])
        self.keyboard(0x01, [0x2C])
        self.keyboard(0x01, [])
        self.keyboard(self.mods, [])

    # --- 화면 전환 ---
    @staticmethod
    def screen_box():
        """모든 모니터를 합친 화면의 왼쪽, 위, 너비, 높이"""
        return tuple(user32.GetSystemMetrics(n) for n in (76, 77, 78, 79))

    def enter(self, back):
        self.remote = True
        w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
        self.center = (w // 2, h // 2)
        self.back = back
        user32.SetCursorPos(*self.center)
        self.armed = False
        self.depth = 0
        if self.cfg["edge"]:  # iPad 커서를 PC 쪽 끝에 맞춰 위치 추정의 기준으로 삼는다
            ux, uy = DIRS.get(self.cfg.get("side"), (1, 0))
            with self.lock:
                self.queue.append(["s", self.buttons, -ux * 4000, -uy * 4000, 0])
        LOG("iPad 조작 중")

    def leave(self):
        if not self.remote:
            return
        self.remote = False
        self.armed = False
        self.buttons, self.mods, self.keys = 0, 0, []
        self.mouse()
        self.keyboard()
        user32.SetCursorPos(*self.back)
        LOG("PC 조작 중")

    # --- 버튼 등록 ---
    def learn(self, button):
        """등록할 수 있으면 저장. 결과 문구를 돌려준다"""
        kind, code = button
        target = self.learning
        if kind == "key" and code == 0x1B:
            self.learning = None
            return "등록 취소"
        typing = (0x30 <= code <= 0x5A) or code in (0x08, 0x09, 0x0D, 0x20)
        if kind == "key" and (typing or code in (0xA0, 0xA2, 0xA4)):
            return "글자 키와 왼쪽 Shift·Ctrl·Alt는 쓸 수 없어요. 다른 키를 누르세요"
        if target == "han":
            if kind != "key":
                return "한/영 키는 키보드 키만 가능해요"
            if list(button) == self.cfg["toggle"]:
                return "전환 버튼과 같은 키는 쓸 수 없어요"
            self.cfg["han"] = [code]
        else:
            if kind == "key" and code in self.cfg["han"]:
                return "한/영 키와 같은 키는 쓸 수 없어요"
            self.cfg["toggle"] = [kind, code]
        self.learning = None
        self.save()
        return "등록 완료"

    # --- 전환 버튼 ---
    def handle_toggle(self, button, down):
        """전환 버튼(또는 등록 중인 버튼)이면 True를 돌려 입력을 막는다"""
        if self.learning and down:
            self.learned_held = button
            LOG(self.learn(button))
            return True
        if button == self.learned_held and not down:
            self.learned_held = None
            return True
        if not self.enabled or list(button) != self.cfg["toggle"]:
            return False
        if down and not self.toggle_held:  # 누르고 있어도 한 번만
            if self.remote:
                self.leave()
            elif self.ready:
                point = W.POINT()
                user32.GetCursorPos(ctypes.byref(point))
                self.enter((point.x, point.y))
            else:
                LOG("iPad가 연결되지 않았어요")
        self.toggle_held = down
        return True

    # --- 후크 ---
    def on_mouse(self, msg, info):
        x, y = info.pt.x, info.pt.y
        # 휠 클릭(3), 옆 버튼(4, 5)
        if msg in (0x207, 0x208, 0x20B, 0x20C):
            number = 3 if msg < 0x20B else 3 + (info.data >> 16)
            if self.handle_toggle(("mouse", number), msg in (0x207, 0x20B)):
                return True
        if not self.remote:
            if msg == 0x200 and self.cfg["edge"]:
                side = self.cfg.get("side", "right")
                ux, uy = DIRS.get(side, (1, 0))
                left, top, width, height = self.screen_box()
                if ux:
                    distance = left + width - 1 - x if ux > 0 else x - left
                    along = (y - top) / max(1, height - 1)
                else:
                    distance = top + height - 1 - y if uy > 0 else y - top
                    along = (x - left) / max(1, width - 1)
                if distance >= PC_REARM:
                    self.armed = True
                elif (distance <= 0 and self.armed and self.ready
                        and not user32.GetAsyncKeyState(1) & 0x8000):
                    low, high = pad_range(side, self.cfg.get("offset", 0.5))
                    if low <= along <= high:  # iPad와 맞닿은 구간에서만 넘어간다
                        self.enter((x - ux * 40, y - uy * 40))
                        return True
            return False
        if msg == 0x200:
            dx, dy = x - self.center[0], y - self.center[1]
            if self.cfg["edge"]:
                ux, uy = DIRS.get(self.cfg.get("side"), (1, 0))
                limit = PAD_SPAN if ux else PAD_SPAN_V
                self.depth = min(limit, self.depth + dx * ux + dy * uy)
                if self.depth < -PAD_PUSH:
                    if not self.buttons:  # 끌기 중에는 넘어가지 않는다
                        left, top, width, height = self.screen_box()
                        bx, by = self.back
                        if ux:
                            bx = left + width - 41 if ux > 0 else left + 40
                        else:
                            by = top + height - 41 if uy > 0 else top + 40
                        self.back = (bx, by)
                        self.leave()
                        return True
                    self.depth = -PAD_PUSH
            self.mouse(dx, dy)
        elif msg in (0x201, 0x202, 0x204, 0x205, 0x207, 0x208):
            self.alt_alone = False
            bit = {0x201: 1, 0x202: 1, 0x204: 2, 0x205: 2, 0x207: 4, 0x208: 4}[msg]
            if msg in (0x201, 0x204, 0x207):
                self.buttons |= bit
            else:
                self.buttons &= ~bit
            self.mouse()
        elif msg == 0x20A:
            self.wheel += ctypes.c_short(info.data >> 16).value
            steps = int(self.wheel / 120)
            if steps:
                self.wheel -= steps * 120
                self.mouse(wheel=steps)
        return True

    def on_key(self, msg, info):
        vk, down = info.vk, msg in (0x100, 0x104)
        if self.handle_toggle(("key", vk), down):
            return True
        if not self.remote:
            return False
        if vk == 0x25 and down and self.mods & 0x11 and self.mods & 0x44:
            self.leave()
        elif vk in self.cfg["han"]:  # 한/영 키
            now = time.perf_counter()
            if down and not self.hangul_held and now - self.hangul_time > 0.4:
                self.hangul_time = now
                self.english = not self.english
                self.screen_switch()  # 화면 키보드도 함께 전환
                LOG("입력 모드: " + ("영어" if self.english else "한글"))
            # 일부 키보드는 떼는 신호가 없어 vk 0x15는 반복 방지를 두지 않는다
            self.hangul_held = down and vk != 0x15
        elif vk in MODS:
            was_held = self.mods & MODS[vk]
            self.mods = self.mods | MODS[vk] if down else self.mods & ~MODS[vk]
            self.keyboard()
            if vk == 0xA4:  # 왼쪽 Alt만 톡 누르면 화면 키보드만 전환
                if down and not was_held:
                    self.alt_alone = self.mods == 0x04
                elif not down and self.alt_alone:
                    self.alt_alone = False
                    self.screen_switch()
                    LOG("화면 키보드만 전환")
            elif down:
                self.alt_alone = False
        elif vk in KEYS:
            self.alt_alone = False
            code = KEYS[vk]
            if down and code not in self.keys:
                self.keys.append(code)
            elif not down and code in self.keys:
                self.keys.remove(code)
            self.keyboard()
        return True

    def hook_thread(self):
        def make(handler, struct):
            def proc(code, wparam, lparam):
                try:
                    if code == 0 and handler(wparam, struct.from_address(lparam)):
                        return 1
                except Exception as e:
                    self.remote = False
                    LOG(f"오류: {e}")
                return user32.CallNextHookEx(None, code, wparam, lparam)
            return HOOKPROC(proc)

        self.procs = (make(self.on_mouse, MouseInfo), make(self.on_key, KeyInfo))
        module = kernel32.GetModuleHandleW(None)
        for kind, proc in zip((14, 13), self.procs):
            if not user32.SetWindowsHookExW(kind, proc, module, 0):
                LOG(f"입력 후크 설치 실패: {ctypes.get_last_error()}")
        msg = W.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass


def clamp(v):
    return max(-127, min(127, v))


MOUSE_INTERVAL = 0.015  # 마우스 전송 간격(초). 밀리면 0.02~0.03으로


async def speed_up(char):
    """iPad와의 연결 간격을 짧게 해 달라고 요청 (Windows 11)"""
    try:
        client = list(char.subscribed_clients)[0]
        device = await BluetoothLEDevice.from_id_async(client.session.device_id.id)
        request = device.request_preferred_connection_parameters(
            BluetoothLEPreferredConnectionParameters.throughput_optimized)
        return device, request  # 객체를 유지해야 설정이 유지됨
    except Exception as e:
        LOG(f"빠른 연결 요청 실패: {e}")


async def send_loop(bridge, mouse, keyboard):
    next_mouse = 0.0
    fast = None
    was_ready = False
    while True:
        bridge.ready = (bridge.enabled and len(mouse.subscribed_clients) > 0
                        and len(keyboard.subscribed_clients) > 0)
        if not bridge.ready and bridge.remote:
            bridge.leave()
        if bridge.ready and not was_ready:
            fast = await speed_up(mouse)
        was_ready = bridge.ready
        with bridge.lock:
            item = bridge.queue[0] if bridge.queue else None
            # 이동은 간격이 될 때까지 큐에 두고 계속 합친다
            if item and item[0] == "m" and time.perf_counter() < next_mouse:
                item = None
            elif item:
                bridge.queue.popleft()
        if item is None:
            await asyncio.sleep(0.002)
            continue
        if item[0] == "k":
            await keyboard.notify_value_async(buf(item[1]))
            await asyncio.sleep(0.008)
            continue
        _, buttons, dx, dy, wheel = item
        while True:
            sx, sy, sw = clamp(dx), clamp(dy), clamp(wheel)
            await mouse.notify_value_async(buf([buttons, sx & 0xFF, sy & 0xFF, sw & 0xFF]))
            dx, dy, wheel = dx - sx, dy - sy, wheel - sw
            if not (dx or dy or wheel):
                break
        next_mouse = time.perf_counter() + MOUSE_INTERVAL


async def run(bridge):
    """프로그램이 켜져 있는 동안 계속 실행. bridge.enabled에 따라 광고를 켜고 끈다"""
    ctypes.windll.winmm.timeBeginPeriod(1)  # 타이머 정밀도 1ms
    result = await GattServiceProvider.create_async(uid(0x1812))
    provider = result.service_provider
    if provider is None:
        raise RuntimeError(f"HID 서비스 생성 실패: {result.error}")
    service = provider.service

    bat = (await GattServiceProvider.create_async(uid(0x180F))).service_provider
    if bat is not None:
        await add_char(bat.service, 0x2A19, Prop.READ, [100])

    await add_char(service, 0x2A4E, Prop.READ | Prop.WRITE_WITHOUT_RESPONSE, [0x01])
    await add_char(service, 0x2A4A, Prop.READ, [0x11, 0x01, 0x00, 0x02])
    await add_char(service, 0x2A4B, Prop.READ, REPORT_MAP)
    await add_char(service, 0x2A4C, Prop.WRITE_WITHOUT_RESPONSE)
    mouse = await add_report(service, 1)
    keyboard = await add_report(service, 2)
    media = await add_report(service, 3)

    # 키보드 LED 출력 보고서 (iPad가 써 넣는 값)
    led = await add_char(service, 0x2A4D,
                         Prop.READ | Prop.WRITE | Prop.WRITE_WITHOUT_RESPONSE)
    ref = GattLocalDescriptorParameters()
    ref.read_protection_level = Level.ENCRYPTION_REQUIRED
    ref.static_value = buf([2, 0x02])
    await led.create_descriptor_async(uid(0x2908), ref)

    adv = GattServiceProviderAdvertisingParameters()
    adv.is_connectable = True
    adv.is_discoverable = True
    providers = [p for p in (provider, bat) if p is not None]

    async def control():
        on = False
        while True:
            if bridge.enabled != on:
                on = bridge.enabled
                if not on:
                    bridge.leave()
                    await asyncio.sleep(0.1)  # 키 떼기 신호를 보낼 시간
                for p in providers:
                    p.start_advertising(adv) if on else p.stop_advertising()
                LOG("연동 켜짐" if on else "연동 꺼짐")
            await asyncio.sleep(0.2)

    await asyncio.gather(send_loop(bridge, mouse, keyboard), control())
