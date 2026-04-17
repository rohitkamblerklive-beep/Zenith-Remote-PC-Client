import http.server
import socketserver
import uuid
import io
import urllib.parse
import mss
from PIL import Image, ImageTk
import psutil
import json
import time
import os
import threading
import socket
import traceback
import ctypes
import base64
import re
import subprocess
import tkinter as tk
from tkinter import ttk, messagebox
import ctypes
import base64
import re
import subprocess

# Dashboard Styling
COLOR_BG = "#0B0D12"
COLOR_SIDEBAR = "#161A23"
COLOR_ACCENT = "#00E5FF"
COLOR_TEXT = "#E0E0E0"
COLOR_CARD = "#1C212B"
COLOR_SUCCESS = "#00FFAB"
COLOR_WARNING = "#FFAB00"
COLOR_ERROR = "#FF2E63"
# --- SELF-HEALING DEPENDENCY CHECK ---
def check_dependencies():
    import sys
    missing = []
    # Critical for GUI/QR
    try:
        from PIL import ImageTk, Image
    except ImportError: missing.append("Pillow (pip install Pillow)")
    
    # Critical for Core Features
    try: import psutil
    except ImportError: missing.append("psutil (pip install psutil)")
    
    try: from zeroconf import Zeroconf
    except ImportError: missing.append("zeroconf (pip install zeroconf)")
    
    try: import qrcode
    except ImportError: missing.append("qrcode (pip install qrcode)")
    
    try: import mss
    except ImportError: missing.append("mss (pip install mss)")
    
    if missing:
        print("\n" + "!" * 60)
        print(" MISSING CRITICAL LIBRARIES DETECTED ".center(60, "!"))
        print("!" * 60)
        print("\nTHE RECEIVER CANNOT START WITHOUT THESE COMPONENTS.")
        print("-" * 60)
        print("Please run the following command to fix everything:")
        print("\npip install Pillow psutil zeroconf qrcode mss")
        print("-" * 60)
        print("!" * 60 + "\n")
        # Keep window open for user to read
        input("Press ENTER to exit...")
        sys.exit(1)

# Check before doing anything else
try:
    check_dependencies()
except Exception as e:
    print(f"Internal Check Error: {e}")

from PIL import ImageTk, Image
import psutil
from zeroconf import ServiceInfo, Zeroconf
import qrcode
import mss

try:
    import sounddevice as sd
    import numpy as np
    HAS_AUDIO = True
except ImportError:
    HAS_AUDIO = False
    print("Warning: 'sounddevice' or 'numpy' not found. Remote Audio disabled.")

try:
    import vgamepad as vg
    HAS_VGAMEPAD = True
except Exception as e:
    HAS_VGAMEPAD = False
    print(f"Warning: Virtual Gamepad initialization failed ({e}). Gaming features disabled.")
    print("TIP: Install 'ViGEmBus' driver on this PC to enable Controller Emulation.")

HAS_PSUTIL = True
HAS_QR = True
HAS_ZEROCONF = True
HAS_MSS = True
# -------------------------------------

# Configuration
PORT = 9999
HTTP_PORT = 10000
FILE_PORT = 10001
DISCOVERY_PORT = 9998
HTTP_PORT_REMOTE = 9997
GLOBAL_STATS_BUFFER = []
MAX_STATS_BUFFER = 50
NGROK_TUNNEL = None
NGROK_PROC = None
GLOBAL_URL = None
REMOTE_ADDRESS = None
LAST_PHONE_ADDR = None
LAST_BT_ADDR = None
BT_SOCK_CLIENT = None
DIAGNOSTIC_MODE = False
AUDIO_MODE = False
AUDIO_THREAD = None
AUDIO_SOCK = None
ACTIVE_PROFILE = "KEYBOARD_MOUSE"
V_PAD = None
SENSITIVITY = 1.2
sock = None
zc = None

CUSTOM_APPS = {}
try:
    if os.path.exists("apps.json"):
        with open("apps.json", "r") as f:
            CUSTOM_APPS = json.load(f)
            print(f"Loaded {len(CUSTOM_APPS)} custom apps from apps.json")
except Exception as e:
    print(f"Error loading apps.json: {e}")
    
# --- TRUST STORE & PAIRING ---
TRUSTED_DEVICES_FILE = "trusted_devices.json"
TRUSTED_DEVICES = {}
try:
    if os.path.exists(TRUSTED_DEVICES_FILE):
        with open(TRUSTED_DEVICES_FILE, "r") as f:
            TRUSTED_DEVICES = json.load(f)
            print(f"Loaded {len(TRUSTED_DEVICES)} trusted devices.")
except Exception as e:
    print(f"Error loading trusted_devices.json: {e}")

def save_trusted_devices():
    try:
        with open(TRUSTED_DEVICES_FILE, "w") as f:
            json.dump(TRUSTED_DEVICES, f)
    except Exception as e:
        print(f"Error saving trusted devices: {e}")

CURRENT_PAIRING_CODE = None
QR_TRUST_TOKEN = None # For seamless pairing via QR
PAIRING_WINDOW = None

HTTP_CONTEXT = threading.local()

def send_stat(msg):
    """Send status/stat message to all connected clients."""
    global LAST_PHONE_ADDR, BT_SOCK_CLIENT
    
    # Debug outgoing
    if not msg.startswith("STATS:"): # Don't log spammy stats
        print(f"[SEND] {msg}")

    # Check if we are in an HTTP thread context
    if hasattr(HTTP_CONTEXT, 'buffer'):
        HTTP_CONTEXT.buffer.append(msg)
    
    try:
        data = (msg + "\n").encode('utf-8')
        
        # Buffer stats for Global Mode (HTTP Polling)
        if msg.startswith("STATS:") or msg.startswith("DIAG_PROCS:") or msg.startswith("HELLO_ACK:"):
            global GLOBAL_STATS_BUFFER
            GLOBAL_STATS_BUFFER.append(msg)
            if len(GLOBAL_STATS_BUFFER) > MAX_STATS_BUFFER:
                GLOBAL_STATS_BUFFER.pop(0)

        # Send via UDP if we have a recent phone client
        if LAST_PHONE_ADDR and LAST_PHONE_ADDR[0] != "127.0.0.1":
            try:
                # Use a fresh socket to avoid state issues or use global sock
                temp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                # Send to the phone's IP on the Standard Port (9999) where NexusService listens
                temp_sock.sendto(data, (LAST_PHONE_ADDR[0], 9999))
            except Exception as e:
                print(f"[UDP] Send Error: {e}")
        # Send via Bluetooth if connected
        if BT_SOCK_CLIENT:
            try:
                BT_SOCK_CLIENT.send(data)
            except Exception as e:
                print(f"[BT] Send Error: {e}")
                
        # Update Dashboard Logs
        if 'dashboard' in globals() and dashboard and hasattr(dashboard, 'log_text'):
            if not msg.startswith("STATS:"):
                dashboard.add_log(f"[SEND] {msg}")
    except: pass

def generate_pairing_code():
    import random
    return f"{random.randint(100000, 999999)}"

def show_pairing_code():
    global CURRENT_PAIRING_CODE, PAIRING_WINDOW
    if CURRENT_PAIRING_CODE is not None:
        return # PIN already active, don't regenerate
        
    CURRENT_PAIRING_CODE = generate_pairing_code()
    
    # Run in main thread or use after() logic if called from thread
    def create_win():
        global PAIRING_WINDOW
        if PAIRING_WINDOW and PAIRING_WINDOW.winfo_exists():
            PAIRING_WINDOW.lift()
            PAIRING_WINDOW.attributes('-topmost', True)
            return # Window already exists and is active
            
        PAIRING_WINDOW = tk.Toplevel()
        PAIRING_WINDOW.title("Zenith Security")
        PAIRING_WINDOW.geometry("400x250")
        PAIRING_WINDOW.configure(bg="#0B0D12")
        PAIRING_WINDOW.attributes('-topmost', True)
        
        tk.Label(PAIRING_WINDOW, text="NEW DEVICE ATTEMPTING TO CONNECT", 
                 fg="white", bg="#0B0D12", font=("Courier", 10)).pack(pady=20)
        
        tk.Label(PAIRING_WINDOW, text=CURRENT_PAIRING_CODE, 
                 fg="#00E5FF", bg="#0B0D12", font=("Courier", 40, "bold")).pack(pady=10)
        
        tk.Label(PAIRING_WINDOW, text="ENTER THIS PIN ON YOUR PHONE", 
                 fg="#8E8E8E", bg="#0B0D12", font=("Courier", 9)).pack(pady=10)
        
    if 'overlay' in globals() and overlay and hasattr(overlay, 'root'):
        overlay.root.after(0, create_win)
    else:
        print("[SECURITY] GUI not ready for pairing popup.")

def hide_pairing_code():
    global PAIRING_WINDOW, CURRENT_PAIRING_CODE
    CURRENT_PAIRING_CODE = None
    if 'overlay' in globals() and overlay and hasattr(overlay, 'root') and PAIRING_WINDOW:
        overlay.root.after(0, PAIRING_WINDOW.destroy)
        PAIRING_WINDOW = None

# Windows Battery Stats Struct
class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ('ACLineStatus', ctypes.c_byte),
        ('BatteryFlag', ctypes.c_byte),
        ('BatteryLifePercent', ctypes.c_byte),
        ('Reserved1', ctypes.c_byte),
        ('BatteryLifeTime', ctypes.c_ulong),
        ('BatteryFullLifeTime', ctypes.c_ulong),
    ]

# Redundant globals removed (now at top)

def find_wasapi_loopback_device():
    if not HAS_AUDIO: return None
    devices = sd.query_devices()
    # Look for loopback or output devices with WASAPI
    for i, dev in enumerate(devices):
        if dev['max_output_channels'] > 0 and 'wasapi' in dev['hostapi_name'].lower():
            # In many systems, the loopback device name contains "loopback"
            if "loopback" in dev['name'].lower():
                return i
    # Fallback: look for default output device with WASAPI
    default_out = sd.default.device[1]
    if default_out != -1:
        dev = devices[default_out]
        if 'wasapi' in dev['hostapi_name'].lower():
            return default_out
    return None

def audio_streamer(client_address):
    global AUDIO_MODE, AUDIO_SOCK
    if not HAS_AUDIO: return
    
    device_idx = find_wasapi_loopback_device()
    if device_idx is None:
        print("[AUDIO] No WASAPI Loopback device found.")
        return

    print(f"[AUDIO] Starting stream from device {device_idx}")
    
    sample_rate = 44100
    channels = 1
    chunk_size = 1024
    
    # UDP socket for audio (different port)
    AUDIO_SOCK = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    target_addr = (client_address[0], 9998) # Android listens on 9998

    def callback(indata, frames, time, status):
        if status: print(status)
        if AUDIO_MODE:
            try:
                # Convert to 16-bit PCM
                pcm_data = (indata * 32767).astype(np.int16).tobytes()
                AUDIO_SOCK.sendto(pcm_data, target_addr)
            except: pass

    try:
        with sd.InputStream(device=device_idx, channels=channels, samplerate=sample_rate, 
                           callback=callback, blocksize=chunk_size):
            while AUDIO_MODE:
                sd.sleep(100)
    except Exception as e:
        print(f"[AUDIO] Error: {e}")
    finally:
        if AUDIO_SOCK:
            AUDIO_SOCK.close()
            AUDIO_SOCK = None
        print("[AUDIO] Stream stopped.")

def vibration_callback(client, target, large_motor, small_motor, led_number, user_data):
    send_stat(f"RUMBLE:{large_motor}:{small_motor}")
if HAS_VGAMEPAD:
    try:
        V_PAD = vg.VX360Gamepad()
        V_PAD.register_notification(callback_function=vibration_callback)
    except Exception as e:
        print(f"Warning: Virtual Gamepad initialization failed. Ensure ViGEmBus driver is installed. Error: {e}")
        HAS_VGAMEPAD = False

def get_battery_percent():
    status = SYSTEM_POWER_STATUS()
    if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return int(status.BatteryLifePercent)
    return -1

def get_system_theme():
    """Detect if Windows is in Dark or Light mode."""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        return "LIGHT" if value == 1 else "DARK"
    except Exception:
        return "DARK" # Default to Dark

def get_all_ips():
    """Get all local IPv4 addresses except loopback."""
    ips = []
    try:
        # Get all interfaces
        for interface in socket.getaddrinfo(socket.gethostname(), None):
            ip = interface[4][0]
            if "." in ip and ip != "127.0.0.1" and ip not in ips:
                ips.append(ip)
    except:
        pass
    
    # Fallback to the connect method if above fails or is empty
    if not ips:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('10.255.255.255', 1))
            ips = [s.getsockname()[0]]
        except Exception:
            ips = ['127.0.0.1']
        finally:
            s.close()
    return ips

def get_mac_address():
    """Get the MAC address of the primary interface."""
    mac = ':'.join(['{:02x}'.format((uuid.getnode() >> ele) & 0xff)
                    for ele in range(0, 8*6, 8)][::-1])
    return mac

# --- HARDWARE LEVEL INPUT EMULATION (For GTA and high-end games) ---
# DirectInput scan codes
SCAN_CODES = {
    'w': 0x11, 'a': 0x1E, 's': 0x1F, 'd': 0x20,
    'space': 0x39, 'esc': 0x01, 'r': 0x13, 'e': 0x12,
    'q': 0x10, 'f': 0x21, 'enter': 0x1C, 'tab': 0x0F,
    'lshift': 0x2A, 'lctrl': 0x1D, 'm': 0x32, 'v': 0x2F,
    '1': 0x02, '2': 0x03, '3': 0x04, '4': 0x05, 
    'up': 0x48, 'down': 0x50, 'left': 0x4B, 'right': 0x4D,
}

PUL = ctypes.POINTER(ctypes.c_ulong)
class KeyBdInput(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", PUL)]

class HardwareInput(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_short), ("wParamH", ctypes.c_ushort)]

class MouseInput(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("dwExtraInfo", PUL)]

class Input_I(ctypes.Union):
    _fields_ = [("ki", KeyBdInput), ("mi", MouseInput), ("hi", HardwareInput)]

class Input(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("ii", Input_I)]

def low_level_press(key_str):
    if key_str in SCAN_CODES:
        hex_code = SCAN_CODES[key_str]
        extra = ctypes.c_ulong(0)
        ii_ = Input_I()
        ii_.ki = KeyBdInput(0, hex_code, 0x0008, 0, ctypes.pointer(extra))
        x = Input(ctypes.c_ulong(1), ii_)
        ctypes.windll.user32.SendInput(1, ctypes.pointer(x), ctypes.sizeof(x))

def low_level_release(key_str):
    if key_str in SCAN_CODES:
        hex_code = SCAN_CODES[key_str]
        extra = ctypes.c_ulong(0)
        ii_ = Input_I()
        ii_.ki = KeyBdInput(0, hex_code, 0x0008 | 0x0002, 0, ctypes.pointer(extra))
        x = Input(ctypes.c_ulong(1), ii_)
        ctypes.windll.user32.SendInput(1, ctypes.pointer(x), ctypes.sizeof(x))

# State tracking to prevent key stuttering
GAME_KEY_STATES = {k: False for k in SCAN_CODES.keys()}

def set_game_key(key_str, is_down):
    if key_str not in GAME_KEY_STATES: return
    if is_down and not GAME_KEY_STATES[key_str]:
        low_level_press(key_str)
        GAME_KEY_STATES[key_str] = True
    elif not is_down and GAME_KEY_STATES[key_str]:
        low_level_release(key_str)
        GAME_KEY_STATES[key_str] = False
# -------------------------------------------------------------------

def get_primary_ip():
    ips = get_all_ips()
    # Prioritize typical local network ranges
    for ip in ips:
        if ip.startswith("192.168.") or ip.startswith("10."):
            return ip
    return ips[0] if ips else "127.0.0.1"

def advertise_service():
    """Register the Zenith Remote service on the network using mDNS."""
    if not HAS_ZEROCONF: 
        print("[mDNS] Zeroconf not installed. Discovery disabled.")
        return None
    try:
        import platform
        ips = get_all_ips()
        hostname = socket.gethostname()
        
        # Enhanced metadata for zero-config pairing UI
        desc = {
            'pc_name': hostname.encode(),
            'os': f"{platform.system()} {platform.release()}".encode(),
            'mac': get_mac_address().encode(),
            'ver': b"1.2.0",
            'type': b"desktop"
        }
        
        service_name = f"Zenith-Remote-{hostname}"
        
        info = ServiceInfo(
            "_zenith-remote._udp.local.",
            f"{service_name}._zenith-remote._udp.local.",
            addresses=[socket.inet_aton(ip) for ip in ips],
            port=PORT,
            properties=desc,
            server=f"{hostname.lower()}.local.",
        )
        zeroconf_obj = Zeroconf()
        print(f"mDNS: Advertising as '{service_name}' with metadata...")
        
        try:
            zeroconf_obj.register_service(info)
        except Exception as e:
            # Fallback if name conflict
            info.name = f"Zenith-Remote-{hostname}-{int(time.time()) % 1000}._zenith-remote._udp.local."
            zeroconf_obj.register_service(info)
            
        return zeroconf_obj
    except Exception as e:
        print(f"mDNS Error: {e}")
        return None

def show_qr_pairing():
    """Display a QR code window for easy pairing."""
    global QR_TRUST_TOKEN
    if not HAS_QR:
        print("[QR] qrcode module not installed. QR pairing window disabled.")
        return
    
    QR_TRUST_TOKEN = str(uuid.uuid4())[:8] # Short secure token
    ip = get_primary_ip()
    qr_data = f"nexus://{ip}?token={QR_TRUST_TOKEN}"
    
    qr = qrcode.QRCode(version=1, box_size=10, border=4)
    qr.add_data(qr_data)
    qr.make(fit=True)
    img = qr.make_image(fill_color="white", back_color="#0B0D12")
    
    # Create window
    qr_window = tk.Toplevel()
    qr_window.title("Zenith Pair")
    qr_window.geometry("350x420")
    qr_window.configure(bg="#0B0D12")
    qr_window.attributes('-topmost', True)
    qr_window.resizable(False, False)

    # Convert to PhotoImage (Requires PIL.ImageTk)
    try:
        tk_img = ImageTk.PhotoImage(img.resize((300, 300)))
        label_img = tk.Label(qr_window, image=tk_img, bg="#0B0D12")
        label_img.image = tk_img 
        label_img.pack(pady=10)
    except Exception as e:
         print(f"[QR] Could not render image: {e}")
         tk.Label(qr_window, text="QR RENDER FAILED", fg="red", bg="#0B0D12").pack(pady=10)

    label_text = tk.Label(qr_window, text=f"SCAN TO CONNECT\n{ip}", 
                         fg="#00E5FF", bg="#0B0D12", font=("Courier", 12, "bold"))
    label_text.pack(pady=10)
    
    btn_close = tk.Button(qr_window, text="CLOSE", command=qr_window.destroy,
                         bg="#161A23", fg="white", font=("Courier", 10),
                         padx=20, pady=5, border=0)
    btn_close.pack(pady=10)


def show_remote_address_window(addr):
    """Display a small window with the global connection address and a QR code."""
    global QR_TRUST_TOKEN
    def create_win():
        try:
            remote_win = tk.Toplevel()
            remote_win.title("Nexus Global")
            remote_win.geometry("350x480")
            remote_win.configure(bg="#0B0D12")
            remote_win.attributes('-topmost', True)
            remote_win.resizable(False, False)

            tk.Label(remote_win, text="GLOBAL CONNECTION ACTIVE", 
                     fg="#00E5FF", bg="#0B0D12", font=("Courier", 12, "bold")).pack(pady=15)
            
            # QR Code for easy connection
            if HAS_QR:
                global QR_TRUST_TOKEN
                if not QR_TRUST_TOKEN:
                    QR_TRUST_TOKEN = str(uuid.uuid4())[:8]
                # Use same nexus:// scheme with token
                qr_data = f"nexus://{addr}?token={QR_TRUST_TOKEN}"
                qr = qrcode.QRCode(version=1, box_size=8, border=2)
                qr.add_data(qr_data)
                qr.make(fit=True)
                img = qr.make_image(fill_color="white", back_color="#0B0D12")
                
                try:
                    tk_img = ImageTk.PhotoImage(img.resize((250, 250)))
                    label_img = tk.Label(remote_win, image=tk_img, bg="#0B0D12")
                    label_img.image = tk_img 
                    label_img.pack(pady=5)
                except Exception as e:
                    print(f"[QR] Could not render Global QR: {e}")

            # Selectable entry for easy copying
            ent = tk.Entry(remote_win, fg="#00E5FF", bg="#161A23", font=("Courier", 10), 
                           justify="center", border=0)
            ent.insert(0, addr)
            ent.config(state="readonly")
            ent.pack(pady=10, padx=30, fill="x")

            tk.Label(remote_win, text="Scan with Phone or type manually", 
                     fg="#8E8E8E", bg="#0B0D12", font=("Courier", 8)).pack(pady=5)
            
            btn_close = tk.Button(remote_win, text="CLOSE", command=remote_win.destroy,
                                 bg="#161A23", fg="white", font=("Courier", 9),
                                 padx=20, pady=5, border=0)
            btn_close.pack(pady=10)
        except Exception as e:
            print(f"[UI] Error creating Global window: {e}")

    # Ensure overlay is ready and mainloop is about to start or running
    if 'overlay' in globals() and overlay and hasattr(overlay, 'root'):
        try:
            overlay.root.after(1000, create_win)
        except:
            # Fallback if root is not ready for 'after'
            print("[UI] Postponing Global window display...")
            time.sleep(2)
            try: overlay.root.after(0, create_win)
            except: pass

# mDNS service placeholder
zc = None

# Windows Fast Mouse Move
def move_mouse(dx, dy):
    try:
        # Using SendInput (0) for hardware-level movement that games like GTA V expect
        extra = ctypes.c_ulong(0)
        ii_ = Input_I()
        # MOUSEEVENTF_MOVE = 0x0001
        ii_.mi = MouseInput(int(dx), int(dy), 0, 0x0001, 0, ctypes.pointer(extra))
        x = Input(ctypes.c_ulong(0), ii_) # type 0 is Mouse
        ctypes.windll.user32.SendInput(1, ctypes.pointer(x), ctypes.sizeof(x))
    except:
        pass

# Fast Key Press
def press_key(key_code):
    # 0x27 is Right Arrow, 0x25 is Left Arrow
    ctypes.windll.user32.keybd_event(key_code, 0, 0, 0)
    ctypes.windll.user32.keybd_event(key_code, 0, 2, 0)

# Global socket placeholder (now at top)

def init_network():
    global sock
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.bind(("0.0.0.0", PORT))
        print(f"READY: Listening for commands on port {PORT}...")
    except OSError as e:
        # Check for [WinError 10048] Only one usage of each socket address is normally permitted
        if getattr(e, 'winerror', None) == 10048:
            print(f"\nCRITICAL ERROR: Port {PORT} is already in use!")
            print("Please close any other running instances of Zenith Remote or restart your PC.")
        raise e

class LaserOverlay:
    def __init__(self):
        self.root = tk.Tk()
        self.root.attributes('-fullscreen', True)
        self.root.attributes('-topmost', True)
        
        self.transparent_color = '#000001'
        self.root.config(bg=self.transparent_color)
        self.root.wm_attributes('-transparentcolor', self.transparent_color)
        self.root.overrideredirect(True)

        self.canvas = tk.Canvas(self.root, bg=self.transparent_color, highlightthickness=0)
        self.canvas.pack(fill=tk.BOTH, expand=True)
        
        self.dot_radius = 8
        self.dot = self.canvas.create_oval(-100, -100, -100, -100, fill='red', outline='red')
        
        self.is_active = False
        self.ink_objects = []  # Store canvas IDs of drawn lines
        self.ink_data = [] # Store raw coordinates for persistence
        self.last_ink_pos = None
        
        self.load_ink_persistence()
        
        self.root.update()
        hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
        style = ctypes.windll.user32.GetWindowLongW(hwnd, -20)
        ctypes.windll.user32.SetWindowLongW(hwnd, -20, style | 0x80000 | 0x20)
        
        self.loop()
        # self.run() should be called outside to not block thread creation

    def set_active(self, active):
        self.is_active = active

    def loop(self):
        if self.is_active:
            class POINT(ctypes.Structure):
                _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
            pt = POINT()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
            cx, cy = pt.x, pt.y
            r = self.dot_radius
            self.canvas.coords(self.dot, cx-r, cy-r, cx+r, cy+r)
        else:
            self.canvas.coords(self.dot, -100, -100, -100, -100)
            
        self.root.after(16, self.loop)

    def clear_ink(self):
        self.canvas.delete("all")
        self.ink_objects = []
        self.ink_data = []
        self.save_ink_persistence()

    def save_ink_persistence(self):
        try:
            with open("ink_persistence.json", "w") as f:
                json.dump(self.ink_data, f)
        except Exception as e:
            print(f"[INK] Save error: {e}")

    def load_ink_persistence(self):
        if os.path.exists("ink_persistence.json"):
            try:
                with open("ink_persistence.json", "r") as f:
                    self.ink_data = json.load(f)
                for line in self.ink_data:
                    if len(line) >= 4:
                        lid = self.canvas.create_line(line[0], line[1], line[2], line[3],
                                                      fill='red', width=4, capstyle=tk.ROUND, smooth=True)
                        self.ink_objects.append(lid)
                print(f"[INK] Restored {len(self.ink_data)} segments from persistence.")
            except Exception as e:
                print(f"[INK] Load error: {e}")

    def add_ink_segment(self, x1, y1, x2, y2):
        line_id = self.canvas.create_line(x1, y1, x2, y2, 
                                          fill='red', width=4, capstyle=tk.ROUND, smooth=True)
        self.ink_objects.append(line_id)
        self.ink_data.append([x1, y1, x2, y2])
        # Save every 10 segments to avoid too much I/O but maintain persistence
        if len(self.ink_data) % 10 == 0:
            self.save_ink_persistence()

    def end_ink(self):
        if self.last_ink_pos:
            self.save_ink_persistence()
        self.last_ink_pos = None

    def start_ink(self, x_rel, y_rel):
        # Using native metrics to bypass scaling issues
        w = ctypes.windll.user32.GetSystemMetrics(0)
        h = ctypes.windll.user32.GetSystemMetrics(1)
        target_x = x_rel * w
        target_y = y_rel * h
        print(f"[INK] START -> Rel:({x_rel:.3f}, {y_rel:.3f}) | Screen:({int(target_x)}, {int(target_y)})")
        self.last_ink_pos = (target_x, target_y)

    def move_ink(self, x_rel, y_rel):
        if self.last_ink_pos:
            w = ctypes.windll.user32.GetSystemMetrics(0)
            h = ctypes.windll.user32.GetSystemMetrics(1)
            curr_pos = (x_rel * w, y_rel * h)
            self.add_ink_segment(self.last_ink_pos[0], self.last_ink_pos[1], curr_pos[0], curr_pos[1])
            self.last_ink_pos = curr_pos

    def get_clipboard(self):
        try:
            return self.root.clipboard_get()
        except:
            return ""

    def set_clipboard(self, text):
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update() # Required on some systems to finalize
            return True
        except:
            return False

    def run(self):
        # Already set to Toplevel if it's not the root
        # show_qr_pairing() # We will move this to a button on Dashboard
        self.root.mainloop()

class ZenithDashboard:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Zenith Remote - Command Center")
        self.root.geometry("850x550")
        self.root.configure(bg=COLOR_BG)
        # self.root.resizable(False, False)
        
        # Center the window
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        x = (sw/2) - (850/2)
        y = (sh/2) - (550/2)
        self.root.geometry('%dx%d+%d+%d' % (850, 550, x, y))

        self.setup_styles()
        self.create_widgets()
        
        # Runtime Data
        self.last_stats_update = 0
        self.is_running = True
        
        # Overlay and Threads are started later
        self.overlay = None
        
        self.update_stats_loop()

    def setup_styles(self):
        style = ttk.Style()
        style.theme_use('default')
        style.configure("Zenith.TFrame", background=COLOR_BG)
        style.configure("Sidebar.TFrame", background=COLOR_SIDEBAR)

    def create_widgets(self):
        # Sidebar
        self.sidebar = tk.Frame(self.root, bg=COLOR_SIDEBAR, width=200)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        tk.Label(self.sidebar, text="ZENITH", fg=COLOR_ACCENT, bg=COLOR_SIDEBAR, 
                 font=("Orbitron", 18, "bold")).pack(pady=20)
        
        # Sidebar Buttons
        self.add_nav_button("DASHBOARD", self.show_dashboard)
        self.add_nav_button("CONNECTIONS", self.show_connections)
        self.add_nav_button("LOGS", self.show_logs)
        self.add_nav_button("SETTINGS", self.show_settings)
        self.add_nav_button("ABOUT", self.show_about)
        
        tk.Frame(self.sidebar, bg=COLOR_BG, height=1).pack(fill="x", pady=20)
        self.add_nav_button("EXIT ENGINE", self.on_closing)

        # Main Area
        self.main_container = tk.Frame(self.root, bg=COLOR_BG)
        self.main_container.pack(side="right", fill="both", expand=True, padx=20, pady=20)

        # Initial View
        self.show_dashboard()

    def show_vgamepad_warning(self):
        if not HAS_VGAMEPAD:
            warn_frame = tk.Frame(self.main_container, bg="#2A161A", padx=20, pady=12)
            warn_frame.pack(fill="x", padx=30, pady=(0, 15))
            
            tk.Label(warn_frame, text="⚠️ GAMING ENGINE OFFLINE: ViGEmBus driver not found on this system.", 
                     fg=COLOR_ERROR, bg="#2A161A", font=("Courier", 9, "bold")).pack(side="left")
            
            import webbrowser
            btn = tk.Button(warn_frame, text="DOWNLOAD FIX", bg=COLOR_ERROR, fg=COLOR_TEXT, 
                      font=("Courier", 8, "bold"), bd=1, relief="flat", padx=15,
                      command=lambda: webbrowser.open("https://github.com/ViGEm/ViGEmBus/releases/latest"),
                      cursor="hand2")
            btn.pack(side="right")

    def add_nav_button(self, text, command, is_exit=False):
        btn = tk.Button(self.sidebar, text=text, fg=COLOR_TEXT, bg=COLOR_SIDEBAR, 
                        font=("Courier", 10), bd=0, activebackground=COLOR_ACCENT, 
                        activeforeground=COLOR_BG, pady=12, anchor="w", padx=20,
                        command=command)
        btn.pack(fill="x")

    def show_dashboard(self):
        self.clear_main()
        
        # Driver Check First
        self.show_vgamepad_warning()
        
        tk.Label(self.main_container, text="SYSTEM HUD", fg=COLOR_ACCENT, bg=COLOR_BG, 
                 font=("Courier", 14, "bold")).pack(anchor="w", pady=(0, 20))
        
        # Stats Cards container
        cards_frame = tk.Frame(self.main_container, bg=COLOR_BG)
        cards_frame.pack(fill="x")

        self.cpu_card = self.create_stat_card(cards_frame, "CPU LOAD", "0%", 0)
        self.ram_card = self.create_stat_card(cards_frame, "RAM USAGE", "0%", 1)
        self.net_card = self.create_stat_card(cards_frame, "NETWORK", "0 KB/S", 2)

        # Connection Status
        status_frame = tk.Frame(self.main_container, bg=COLOR_CARD, bd=1, relief="flat", padx=20, pady=20)
        status_frame.pack(fill="x", pady=20)
        
        tk.Label(status_frame, text="SERVICE ENGINE STATUS", fg=COLOR_TEXT, bg=COLOR_CARD, font=("Courier", 10)).pack(anchor="w")
        self.lbl_local_ip = tk.Label(status_frame, text=f"LOCAL: {get_primary_ip()}:{PORT}", fg=COLOR_ACCENT, bg=COLOR_CARD, font=("Courier", 12, "bold"))
        self.lbl_local_ip.pack(anchor="w", pady=5)
        
        self.lbl_global_url = tk.Label(status_frame, text="GLOBAL: INITIALIZING...", fg="#8E8E8E", bg=COLOR_CARD, font=("Courier", 11, "bold"))
        self.lbl_global_url.pack(anchor="w")
        
        self.btn_global_qr = tk.Button(status_frame, text="VIEW GLOBAL QR", bg=COLOR_SIDEBAR, fg=COLOR_ACCENT, 
                                     font=("Courier", 8, "bold"), bd=1, padx=10, pady=2, command=self.show_global_qr)
        self.btn_global_qr.pack(anchor="w", pady=5)
        self.btn_global_qr.pack_forget() # Hidden until online

        # Command Buttons
        btn_frame = tk.Frame(self.main_container, bg=COLOR_BG)
        btn_frame.pack(fill="x", pady=20)
        
        tk.Button(btn_frame, text="SCAN LAN QR", bg=COLOR_ACCENT, fg=COLOR_BG, 
                  font=("Courier", 10, "bold"), padx=25, pady=12, bd=0,
                  command=show_qr_pairing).pack(side="left", padx=(0, 15))
        
        tk.Button(btn_frame, text="RESTART GLOBAL TUNNEL", bg=COLOR_SIDEBAR, fg=COLOR_TEXT, 
                  font=("Courier", 10), padx=20, pady=12, bd=0,
                  command=self.restart_global).pack(side="left", padx=10)

    def create_stat_card(self, parent, title, value, col):
        card = tk.Frame(parent, bg=COLOR_CARD, padx=15, pady=15, bd=1)
        card.grid(row=0, column=col, padx=5, sticky="nsew")
        parent.grid_columnconfigure(col, weight=1)
        
        tk.Label(card, text=title, fg="#8E8E8E", bg=COLOR_CARD, font=("Courier", 9)).pack(anchor="w")
        val_lbl = tk.Label(card, text=value, fg=COLOR_ACCENT, bg=COLOR_CARD, font=("Courier", 18, "bold"))
        val_lbl.pack(anchor="w", pady=5)
        return val_lbl

    def clear_main(self):
        for widget in self.main_container.winfo_children():
            widget.destroy()

    def show_connections(self):
        self.clear_main()
        tk.Label(self.main_container, text="TRUSTED DEVICES", fg=COLOR_ACCENT, bg=COLOR_BG, 
                 font=("Courier", 14, "bold")).pack(anchor="w", pady=(0, 20))
        
        for dev_id, info in TRUSTED_DEVICES.items():
            dev_frame = tk.Frame(self.main_container, bg=COLOR_CARD, padx=15, pady=10)
            dev_frame.pack(fill="x", pady=5)
            tk.Label(dev_frame, text=f"DEVICE: {dev_id}", fg=COLOR_TEXT, bg=COLOR_CARD, font=("Courier", 10)).pack(side="left")
            tk.Label(dev_frame, text=f"MODE: {info.get('mode', 'WIFI')}", fg="#8E8E8E", bg=COLOR_CARD, font=("Courier", 8)).pack(side="left", padx=20)
            
            tk.Button(dev_frame, text="UNPAIR", fg=COLOR_ERROR, bg=COLOR_CARD, bd=0, font=("Courier", 8, "bold"),
                      command=lambda d=dev_id: self.unpair_device(d)).pack(side="right")

    def show_logs(self):
        self.clear_main()
        tk.Label(self.main_container, text="REAL-TIME LOGS", fg=COLOR_ACCENT, bg=COLOR_BG, 
                 font=("Courier", 14, "bold")).pack(anchor="w", pady=(0, 20))
        
        self.log_text = tk.Text(self.main_container, bg=COLOR_SIDEBAR, fg="#00FF41", 
                                font=("Consolas", 9), bd=0, padx=10, pady=10)
        self.log_text.pack(fill="both", expand=True)
        self.log_text.insert("1.0", "[SYS] Monitoring active commands...\n")
        self.log_text.config(state="disabled")

    def show_settings(self):
        self.clear_main()
        tk.Label(self.main_container, text="APP SETTINGS", fg=COLOR_ACCENT, bg=COLOR_BG, 
                 font=("Courier", 14, "bold")).pack(anchor="w", pady=(0, 20))
        
        tk.Label(self.main_container, text="SENSITIVITY", fg=COLOR_TEXT, bg=COLOR_BG, font=("Courier", 10)).pack(anchor="w")
        scale = tk.Scale(self.main_container, from_=0.1, to=5.0, resolution=0.1, orient="horizontal",
                         bg=COLOR_BG, fg=COLOR_ACCENT, highlightthickness=0, bd=0)
        scale.set(SENSITIVITY)
        scale.pack(fill="x", pady=10)
        
        def save_sens():
            global SENSITIVITY
            SENSITIVITY = scale.get()
            messagebox.showinfo("Zenith", f"Sensitivity updated to {SENSITIVITY}")
            
        tk.Button(self.main_container, text="SAVE SETTINGS", bg=COLOR_ACCENT, fg=COLOR_BG,
                  font=("Courier", 10, "bold"), command=save_sens).pack(pady=20)

    def add_log(self, text):
        if hasattr(self, 'log_text') and self.log_text.winfo_exists():
            self.log_text.config(state="normal")
            self.log_text.insert("end", f"[{time.strftime('%H:%M:%S')}] {text}\n")
            self.log_text.see("end")
            self.log_text.config(state="disabled")

    def unpair_device(self, dev_id):
        if dev_id in TRUSTED_DEVICES:
            del TRUSTED_DEVICES[dev_id]
            save_trusted_devices()
            self.show_connections()
            messagebox.showinfo("Zenith", f"Device {dev_id} unpaired.")

    def restart_global(self):
        global NGROK_PROC, REMOTE_ADDRESS
        if NGROK_PROC:
             NGROK_PROC.terminate()
             NGROK_PROC = None
        REMOTE_ADDRESS = None
        self.lbl_global_url.config(text="GLOBAL: RESTARTING...", fg=COLOR_WARNING)
        threading.Thread(target=start_ngrok_http, daemon=True).start()

    def show_global_qr(self):
        if REMOTE_ADDRESS:
            show_remote_address_window(REMOTE_ADDRESS)
        else:
            messagebox.showwarning("Zenith", "Global Mode is not active.")

    def update_stats_loop(self):
        if not self.is_running: return
        
        # Update cards if in Dashboard view
        if hasattr(self, 'cpu_card') and self.cpu_card.winfo_exists():
            cpu = psutil.cpu_percent()
            ram = psutil.virtual_memory().percent
            self.cpu_card.config(text=f"{cpu}%")
            self.ram_card.config(text=f"{ram}%")
            
            if REMOTE_ADDRESS:
                self.lbl_global_url.config(text=f"GLOBAL: {REMOTE_ADDRESS}", fg=COLOR_SUCCESS)
                self.btn_global_qr.pack(anchor="w", pady=5)
            else:
                self.lbl_global_url.config(text="GLOBAL: CONNECTING...", fg=COLOR_WARNING)
                self.btn_global_qr.pack_forget()

        self.root.after(2000, self.update_stats_loop)

    def show_about(self):
        self.clear_main()
        tk.Label(self.main_container, text="ABOUNT ZENITH REMOTE", fg=COLOR_ACCENT, bg=COLOR_BG, 
                 font=("Courier", 14, "bold")).pack(anchor="w", pady=(0, 20))
        
        info = f"Version: 1.2.0 (Elite Edition)\nAuthor: Zenith Pro Teams\nArchitecture: Python/Tkinter/Low-Level C-API\n\nLicense: Pro Enterprise"
        tk.Label(self.main_container, text=info, fg=COLOR_TEXT, bg=COLOR_BG, font=("Courier", 10), justify="left").pack(anchor="w")

    def on_closing(self):
        if messagebox.askokcancel("Quit", "Are you sure you want to exit Zenith Remote?\nBackground service will stop."):
            self.is_running = False
            self.root.destroy()
            os._exit(0) # Force kill all threads

    def run(self):
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.root.mainloop()

def handle_command(msg, addr=None, is_bt=False, is_http=False):
    global SENSITIVITY, ACTIVE_PROFILE, V_PAD, HAS_VGAMEPAD, BT_SOCK_CLIENT
    global LAST_PHONE_ADDR, LAST_BT_ADDR, DIAGNOSTIC_MODE, AUDIO_MODE, AUDIO_THREAD, AUDIO_SOCK
    
    # Debug logging to file
    try:
        if 'dashboard' in globals() and dashboard:
            dashboard.add_log(f"[RECV] {msg}")
        with open("debug_recv.log", "a") as f:
            f.write(f"[{time.strftime('%H:%M:%S')}] RECV: {msg} from {addr} (BT={is_bt})\n")
    except: pass

    if is_bt:
        LAST_BT_ADDR = addr
        device_id = addr # In BT, address is often the key
    else:
        # Don't set LAST_PHONE_ADDR for localhost (prevents recursion loops)
        if addr and addr[0] != "127.0.0.1":
            LAST_PHONE_ADDR = addr
        device_id = addr[0] if addr else "unknown"

    # --- SECURITY CHECK ---
    is_trusted = (device_id in TRUSTED_DEVICES) or is_http
    
    # Discovery commands (Always allowed to respond with status, but trigger pairing if new)
    if msg in ["HELLO", "HANDSHAKE"]:
        print(f"[RECV] Discovery: {msg} from {device_id}")
        send_stat("PONG")
        mac = get_mac_address()
        send_stat(f"HELLO_ACK:MAC:{mac}")
        if not is_trusted:
            send_stat("PAIRING_NEEDED")
            show_pairing_code()
        return

    if not is_trusted:
        if msg.startswith("PAIR_CODE:"):
            code = msg.split(":")[1]
            if code == CURRENT_PAIRING_CODE:
                TRUSTED_DEVICES[device_id] = {
                    "last_seen": time.time(),
                    "mode": "BT" if is_bt else "WIFI"
                }
                save_trusted_devices()
                send_stat("PAIR_SUCCESS")
                hide_pairing_code()
                print(f"[SECURITY] Device {device_id} paired successfully.")
            else:
                send_stat("PAIR_FAIL")
                print(f"[SECURITY] Invalid pairing code from {device_id}.")
        elif msg.startswith("PAIR_TOKEN:"):
            token = msg.split(":")[1]
            if QR_TRUST_TOKEN and token == QR_TRUST_TOKEN:
                TRUSTED_DEVICES[device_id] = {
                    "last_seen": time.time(),
                    "mode": "HTTP" if is_http else ("BT" if is_bt else "WIFI")
                }
                save_trusted_devices()
                send_stat("PAIR_SUCCESS")
                print(f"[SECURITY] Device {device_id} paired seamlessly via QR Token.")
            else:
                print(f"[SECURITY] Invalid trust token from {device_id}.")
        else:
            # PROACTIVE PAIRING: Trigger for any protected command
            print(f"[SECURITY] Unauthorized command '{msg}' from {device_id}. Requesting pairing...")
            send_stat("PAIRING_NEEDED")
            show_pairing_code()
        return

    # Trusted devices can execute everything else
    if msg == "HELLO" or msg == "HANDSHAKE":
        pass
    elif msg == "NEXT":
        print("Command: NEXT")
        press_key(0x27)
    elif msg == "PREV":
        print("Command: PREV")
        press_key(0x25)
    elif msg.startswith("MOVE:"):
        try:
            payload = msg.split(':', 1)[1]
            if ',' in payload: x, y = payload.split(',')
            else: x, y = payload.split(':')
            dx = float(x) * SENSITIVITY * 15
            dy = float(y) * SENSITIVITY * 15
            print(f"Command: MOVE {dx:.1f}, {dy:.1f}")
            move_mouse(dx, dy)
        except Exception as e:
            print(f"Move Error: {e}")
    elif msg.startswith("T_MOVE:"):
        try:
            payload = msg.split(':', 1)[1]
            if ',' in payload: x, y = payload.split(',')
            else: x, y = payload.split(':')
            dx = float(x) * SENSITIVITY * 10
            dy = float(y) * SENSITIVITY * 10
            move_mouse(dx, dy)
        except: pass
    elif msg.startswith("T_MOVE_ABS:"):
        try:
            payload = msg.split(':', 1)[1]
            if ',' in payload: x_rel, y_rel = payload.split(',')
            else: x_rel, y_rel = payload.split(':')
            w = ctypes.windll.user32.GetSystemMetrics(0)
            h = ctypes.windll.user32.GetSystemMetrics(1)
            target_x = int(float(x_rel) * w)
            target_y = int(float(y_rel) * h)
            ctypes.windll.user32.SetCursorPos(target_x, target_y)
        except: pass
    elif msg.startswith("SCROLL:"):
        parts = msg.split(':')
        if len(parts) == 2:
            dy = float(parts[1]) * SENSITIVITY * 20
            ctypes.windll.user32.mouse_event(0x0800, 0, 0, int(dy), 0)
    elif msg == "CLICK_LEFT":
        ctypes.windll.user32.mouse_event(0x0002, 0, 0, 0, 0)
        ctypes.windll.user32.mouse_event(0x0004, 0, 0, 0, 0)
    elif msg == "CLICK_RIGHT":
        ctypes.windll.user32.mouse_event(0x0008, 0, 0, 0, 0)
        ctypes.windll.user32.mouse_event(0x0010, 0, 0, 0, 0)
    elif msg == "MOUSE_DOWN":
        ctypes.windll.user32.mouse_event(0x0002, 0, 0, 0, 0)
    elif msg == "MOUSE_UP":
        ctypes.windll.user32.mouse_event(0x0004, 0, 0, 0, 0)
    elif msg == "MEDIA_PLAY_PAUSE": press_key(0xB3)
    elif msg == "MEDIA_NEXT": press_key(0xB0)
    elif msg == "VOLUME_MUTE": press_key(0xAD)
    elif msg == "LASER_ON": overlay.set_active(True)
    elif msg == "LOCK_PC": ctypes.windll.user32.LockWorkStation()
    elif msg == "SHUTDOWN_PC": os.system("shutdown /s /f /t 0")
    elif msg == "RESTART_PC": os.system("shutdown /r /f /t 0")
    elif msg == "SLEEP_PC": 
        # Using PowerShell to ensure Sleep (Suspend to RAM) instead of Hibernate or Shutdown
        os.system("powershell -WindowStyle Hidden -Command \"Add-Type -AssemblyName System.Windows.Forms; [Application]::SetSuspendState([PowerState]::Suspend, $false, $false)\"")
    elif msg == "LASER_OFF": overlay.set_active(False)
    elif msg.startswith("KBD:"):
        char = msg[4:]
        for c in char:
            res = ctypes.windll.user32.VkKeyScanW(ord(c))
            vk = res & 0xFF
            shift = (res >> 8) & 0x1
            if shift: ctypes.windll.user32.keybd_event(0x10, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
            if shift: ctypes.windll.user32.keybd_event(0x10, 0, 2, 0)
    elif msg.startswith("KBD_SPECIAL:"):
        key = msg.split(":")[1]
        if key == "BACKSPACE": press_key(0x08)
        elif key == "ENTER": press_key(0x0D)
    elif msg == "VOL_UP": press_key(0xAF)
    elif msg == "VOL_DOWN": press_key(0xAE)
    elif msg == "KEY_BACKSPACE": press_key(0x08)
    elif msg == "KEY_ENTER": press_key(0x0D)
    elif msg == "KEY_ARROW_UP": press_key(0x26)
    elif msg == "KEY_ARROW_DOWN": press_key(0x28)
    elif msg == "KEY_ARROW_LEFT": press_key(0x25)
    elif msg == "KEY_ARROW_RIGHT": press_key(0x27)
    elif msg == "KEY_HOME": press_key(0x24)
    elif msg == "KEY_END": press_key(0x23)
    elif msg == "KEY_PAGEUP": press_key(0x21)
    elif msg == "KEY_PAGEDOWN": press_key(0x22)
    elif msg == "KEY_TAB": press_key(0x09)
    elif msg == "KEY_F1": press_key(0x70)
    elif msg == "KEY_F2": press_key(0x71)
    elif msg == "KEY_F3": press_key(0x72)
    elif msg == "KEY_F4": press_key(0x73)
    elif msg == "KEY_F5": press_key(0x74)
    elif msg == "KEY_F6": press_key(0x75)
    elif msg == "KEY_F7": press_key(0x76)
    elif msg == "KEY_F8": press_key(0x77)
    elif msg == "KEY_F9": press_key(0x78)
    elif msg == "KEY_F10": press_key(0x79)
    elif msg == "KEY_F11": press_key(0x7A)
    elif msg == "KEY_F12": press_key(0x7B)
    elif msg == "KEY_B": press_key(0x42) # 'B' for Black Screen
    elif msg == "KEY_W": press_key(0x57) # 'W' for White Screen
    elif msg == "KEY_ESC": press_key(0x1B)
    elif msg == "ALT_TAB":
        ctypes.windll.user32.keybd_event(0x12, 0, 0, 0) # Alt down
        ctypes.windll.user32.keybd_event(0x09, 0, 0, 0) # Tab down
        ctypes.windll.user32.keybd_event(0x09, 0, 2, 0) # Tab up
        ctypes.windll.user32.keybd_event(0x12, 0, 2, 0) # Alt up
        ctypes.windll.user32.keybd_event(0x10, 0, 2, 0) # Shift up
        ctypes.windll.user32.keybd_event(0x12, 0, 2, 0) # Alt up
    elif msg == "MACRO_WIN_D":
        ctypes.windll.user32.keybd_event(0x5B, 0, 0, 0) # Win down
        ctypes.windll.user32.keybd_event(0x44, 0, 0, 0) # D down
        ctypes.windll.user32.keybd_event(0x44, 0, 2, 0) # D up
        ctypes.windll.user32.keybd_event(0x5B, 0, 2, 0) # Win up
    elif msg == "MACRO_WIN_L":
        ctypes.windll.user32.LockWorkStation()
    elif msg == "MACRO_ALT_F4":
        ctypes.windll.user32.keybd_event(0x12, 0, 0, 0) # Alt down
        ctypes.windll.user32.keybd_event(0x73, 0, 0, 0) # F4 down
        ctypes.windll.user32.keybd_event(0x73, 0, 2, 0) # F4 up
        ctypes.windll.user32.keybd_event(0x12, 0, 2, 0) # Alt up
    elif msg == "MACRO_TASK_MGR":
        ctypes.windll.user32.keybd_event(0x11, 0, 0, 0) # Ctrl down
        ctypes.windll.user32.keybd_event(0x10, 0, 0, 0) # Shift down
        ctypes.windll.user32.keybd_event(0x1B, 0, 0, 0) # Esc down
        ctypes.windll.user32.keybd_event(0x1B, 0, 2, 0) # Esc up
        ctypes.windll.user32.keybd_event(0x10, 0, 2, 0) # Shift up
        ctypes.windll.user32.keybd_event(0x11, 0, 2, 0) # Ctrl up
    elif msg.startswith("KBD_MOD:"):
        parts = msg.split(":")
        if len(parts) >= 3:
            mod, action = parts[1], parts[2]
            vk = 0
            if mod == "CTRL": vk = 0x11
            elif mod == "ALT": vk = 0x12
            elif mod == "SHIFT": vk = 0x10
            elif mod == "WIN": vk = 0x5B
            
            if vk != 0:
                if action == "DOWN": ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
                else: ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
    elif msg == "LAUNCH_PPT": os.system("start powerpnt.exe")
    elif msg == "LAUNCH_CHROME": os.system("start chrome.exe")
    elif msg == "LAUNCH_EXPLORER": os.system("start explorer.exe")
    elif msg.startswith("LAUNCH_APP:"):
        app_name = msg.split(":", 1)[1]
        for k, v in CUSTOM_APPS.items():
            if k == app_name:
                os.system(f'start "" "{v}"')
                break
    elif msg.startswith("INK_START:"):
        parts = msg.split(":")
        if len(parts) == 3: overlay.start_ink(float(parts[1]), float(parts[2]))
    elif msg.startswith("INK_MOVE:"):
        parts = msg.split(":")
        if len(parts) == 3: overlay.move_ink(float(parts[1]), float(parts[2]))
    elif msg == "INK_END": overlay.end_ink()
    elif msg == "INK_CLEAR": overlay.clear_ink()
    elif msg == "GET_SHORTCUTS":
        shortcuts_list = []
        for k, v in CUSTOM_APPS.items():
            shortcuts_list.append(f"{k}|{v}")
        send_stat("SHORTCUTS_DATA:" + "\n".join(shortcuts_list))
    elif msg.startswith("ADD_SHORTCUT:"):
        parts = msg.split(":", 1)[1].split("|")
        if len(parts) == 2:
            name, path = parts
            CUSTOM_APPS[name] = path
            try:
                with open("apps.json", "w") as f:
                    json.dump(CUSTOM_APPS, f, indent=4)
                send_stat(f"SHORTCUT_ADDED:{name}")
                print(f"[APPS] Added custom shortcut: {name} -> {path}")
            except Exception as e:
                print(f"Error saving apps.json: {e}")
    elif msg == "LIST_TASKS":
        print("Command: LIST_TASKS")
        try:
            if HAS_PSUTIL:
                processes = []
                # Get all running processes with their stats
                for proc in psutil.process_iter(['name', 'cpu_percent', 'memory_percent']):
                    try:
                        # Use a low interval for cpu_percent to get current usage
                        pinfo = proc.info
                        if pinfo['cpu_percent'] > 0.1 or pinfo['memory_percent'] > 0.5:
                            processes.append(f"{pinfo['name']}|{pinfo['cpu_percent']:.1f}|{pinfo['memory_percent']:.1f}")
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        pass
                
                # Sort by CPU usage descending and take top 20
                processes.sort(key=lambda x: float(x.split('|')[1]), reverse=True)
                top_procs = processes[:25]
                data = "PSUTIL_DATA:" + "\n".join(top_procs)
                send_stat(f"TASK_LIST_DATA:{data}")
            else:
                # Fallback to tasklist if psutil missing
                output = os.popen('tasklist /v /fi "STATUS eq RUNNING" /fo csv').read()
                send_stat(f"TASK_LIST_DATA:{output[:1000]}")
        except Exception as e:
            print(f"List Tasks Error: {e}")
    elif msg.startswith("REQ_LIVE_FRAME"):
        if HAS_MSS:
            try:
                # Parse optional quality and monitor (e.g., REQ_LIVE_FRAME:40:2)
                quality = 15
                mon_idx = 1
                if ":" in msg:
                    parts = msg.split(":")
                    try: quality = int(parts[1])
                    except: pass
                    if len(parts) > 2:
                        try: mon_idx = int(parts[2])
                        except: pass
                
                # Thread-safe grab
                with mss.mss() as sct:
                    # Validate monitor index
                    if mon_idx >= len(sct.monitors): mon_idx = 1
                    monitor = sct.monitors[mon_idx]
                    sct_img = sct.grab(monitor)
                img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
                # Bluetooth is SLOW. Tiny res + high compression.
                img.thumbnail((320, 180), Image.Resampling.NEAREST) # NEAREST for speed on BT
                img_byte_arr = io.BytesIO()
                img.save(img_byte_arr, format='JPEG', quality=quality, optimize=False) # Dynamic quality
                img_base64 = base64.b64encode(img_byte_arr.getvalue()).decode('utf-8')
                send_stat(f"LIVE_FRAME_DATA:{img_base64}")
            except Exception as e:
                print(f"Live Frame Error: {e}")
    elif msg.startswith("KILL_TASK:"):
        task_name = msg.split(":")[1]
        print(f"Command: KILL_TASK {task_name}")
        os.system(f"taskkill /f /im \"{task_name}\"")
        send_stat("TASK_KILLED")
    elif msg.startswith("CLIP_SET:"):
        try:
            b64_data = msg.split(":", 1)[1]
            text = base64.b64decode(b64_data).decode('utf-8')
            if overlay.set_clipboard(text):
                send_stat("CLIP_SYNC_OK:PUSH")
            else:
                send_stat("CLIP_SYNC_ERR")
        except Exception as e:
            print(f"Clip Set Error: {e}")
            send_stat("CLIP_SYNC_ERR")
    elif msg == "CLIP_GET":
        try:
            text = overlay.get_clipboard()
            b64_data = base64.b64encode(text.encode('utf-8')).decode('utf-8')
            send_stat(f"CLIP_DATA:{b64_data}")
        except Exception as e:
            print(f"Clip Get Error: {e}")
            send_stat("CLIP_SYNC_ERR")
    elif msg.startswith("LIST_DIR:"):
        path = msg.split(":", 1)[1]
        print(f"Command: LIST_DIR {path}")
        try:
            if path == "HOME":
                items = []
                # List all available logical drives (C:, D:, etc)
                bitmask = ctypes.windll.kernel32.GetLogicalDrives()
                for letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                    if bitmask & 1:
                        drive_path = f"{letter}:\\"
                        items.append({"name": f"Local Disk ({letter}:)", "is_dir": True, "path": drive_path})
                    bitmask >>= 1
                
                # List standard user folders
                user_profile = os.environ.get('USERPROFILE')
                if user_profile:
                    folders = ["Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music"]
                    for f in folders:
                        full_p = os.path.join(user_profile, f)
                        if os.path.exists(full_p):
                            items.append({"name": f, "is_dir": True, "path": full_p})
                send_stat(f"FILE_LIST_DATA:{json.dumps(items)}")
            else:
                if os.path.isdir(path):
                    items = []
                    # Add parent directory option if not at root of a drive
                    parent = os.path.dirname(path)
                    if parent and parent != path:
                         items.append({"name": "..", "is_dir": True, "path": parent})
                    
                    for entry in os.scandir(path):
                        try:
                            s = entry.stat()
                            items.append({
                                "name": entry.name,
                                "is_dir": entry.is_dir(),
                                "path": entry.path,
                                "size": s.st_size if not entry.is_dir() else 0,
                                "mtime": int(s.st_mtime)
                            })
                        except: pass
                    
                    # Sort: Folders first, then files
                    items.sort(key=lambda x: (not x['is_dir'], x['name'].lower()))
                    
                    # Limit to 300 items to prevent UDP packet overflow (>65KB)
                    if len(items) > 300:
                         items = items[:300]
                         
                    data_json = json.dumps(items)
                    send_stat(f"FILE_LIST_DATA:{data_json}")
                else:
                    send_stat("ERROR:Path not found")
        except Exception as e:
            print(f"List Dir Error: {e}")
            send_stat(f"ERROR:List Dir failed: {str(e)}")
    elif msg.startswith("RENAME_FILE:"):
        try:
            parts = msg.split(":", 1)[1].split("|")
            if len(parts) == 2:
                old_path, new_name = parts
                dir_name = os.path.dirname(old_path)
                new_path = os.path.join(dir_name, new_name)
                os.rename(old_path, new_path)
                send_stat("RENAME_SUCCESS")
                print(f"[FILE] Renamed: {old_path} -> {new_path}")
        except Exception as e:
            print(f"Rename Error: {e}")
            send_stat(f"ERROR:Rename failed: {str(e)}")
    elif msg == "MACRO_WIN_L":
        print("Macro: Win+L")
        ctypes.windll.user32.LockWorkStation()
    elif msg.startswith("SET_PROFILE:"):
        profile = msg.split(":")[1]
        ACTIVE_PROFILE = profile
        print(f"[RECV] Profile Switched: {ACTIVE_PROFILE}")
        if ACTIVE_PROFILE in ["XBOX_CONTROLLER", "GTA_V"] and not HAS_VGAMEPAD:
            send_stat("ERROR:vgamepad not installed on PC")
            ACTIVE_PROFILE = "KEYBOARD_MOUSE"
            print("[ERROR] Switch failed: vgamepad missing on PC")
        
        # Reset gamepad state on profile switch
        if HAS_VGAMEPAD and V_PAD:
            V_PAD.reset()
            V_PAD.update()

    elif msg.startswith("GAME_JOY:"):
        # Log every 20th move to avoid spam
        if not hasattr(handle_command, 'joy_count'): handle_command.joy_count = 0
        handle_command.joy_count += 1
        if handle_command.joy_count % 20 == 0: print(f"[RECV] JOY: {msg[9:]}")
        try:
            coords = msg.split(":")[1].split(",")
            jx, jy = float(coords[0]), float(coords[1])
            
            if ACTIVE_PROFILE == "KEYBOARD_MOUSE":
                set_game_key('w', jy < -0.4)
                set_game_key('s', jy > 0.4)
                set_game_key('a', jx < -0.4)
                set_game_key('d', jx > 0.4)
            elif (ACTIVE_PROFILE == "XBOX_CONTROLLER" or ACTIVE_PROFILE == "GTA_V") and HAS_VGAMEPAD and V_PAD:
                # GTA V often feels better with a slight exponential curve for driving
                if ACTIVE_PROFILE == "GTA_V":
                    jx = (jx**3) # Exponential steering
                V_PAD.left_joystick_float(x_value_float=jx, y_value_float=-jy)
                V_PAD.update()
        except: pass

    elif msg.startswith("GAME_LOOK:"):
        try:
            coords = msg.split(":")[1].split(",")
            lx, ly = float(coords[0]), float(coords[1])
            if ACTIVE_PROFILE == "KEYBOARD_MOUSE":
                if abs(lx) > 0.1 or abs(ly) > 0.1:
                    dx = lx * SENSITIVITY * 25
                    dy = ly * SENSITIVITY * 25
                    move_mouse(dx, dy)
            elif (ACTIVE_PROFILE == "XBOX_CONTROLLER" or ACTIVE_PROFILE == "GTA_V") and HAS_VGAMEPAD and V_PAD:
                V_PAD.right_joystick_float(x_value_float=lx, y_value_float=-ly)
                V_PAD.update()
        except: pass

    elif msg.startswith("GAME_GYRO:"):
        if not hasattr(handle_command, 'gyro_count'): handle_command.gyro_count = 0
        handle_command.gyro_count += 1
        if handle_command.gyro_count % 100 == 0: print(f"[RECV] GYRO Data flowing...")
        try:
            parts = msg.split(":")[1].split(",")
            gx, gy, gz = float(parts[0]), float(parts[1]), float(parts[2])
            
            # Sensitivity factors for gyro
            GYRO_SENSE_MOUSE = 20.0
            GYRO_SENSE_CONTROLLER = 1.2 # Slightly higher for GTA
            
            if ACTIVE_PROFILE == "KEYBOARD_MOUSE":
                if abs(gy) > 0.01 or abs(gx) > 0.01:
                    dx = -gy * GYRO_SENSE_MOUSE * SENSITIVITY
                    dy = -gx * GYRO_SENSE_MOUSE * SENSITIVITY
                    move_mouse(dx, dy)
            elif (ACTIVE_PROFILE == "XBOX_CONTROLLER" or ACTIVE_PROFILE == "GTA_V") and HAS_VGAMEPAD and V_PAD:
                rx = max(-1.0, min(1.0, -gy * GYRO_SENSE_CONTROLLER))
                ry = max(-1.0, min(1.0, gx * GYRO_SENSE_CONTROLLER))
                V_PAD.right_joystick_float(x_value_float=rx, y_value_float=ry)
                V_PAD.update()
        except: pass

    elif msg.startswith("GAME_PRESS:"):
        btn = msg.split(":")[1]
        print(f"[RECV] PRESS: {btn}")
        if ACTIVE_PROFILE == "KEYBOARD_MOUSE":
            mapping = {
                "BTN_A": "space", "BTN_B": "esc", "BTN_X": "r", "BTN_Y": "e",
                "BTN_L1": "q", "BTN_R1": "f", "BTN_L2": "lshift", "BTN_R2": "lctrl",
                "BTN_START": "enter", "BTN_SELECT": "tab",
                "BTN_UP": "up", "BTN_DOWN": "down", "BTN_LEFT": "left", "BTN_RIGHT": "right",
                "BTN_GUIDE": "esc", "BTN_L3": "lshift", "BTN_R3": "lctrl",
                "KEY_1": "1", "KEY_2": "2", "KEY_3": "3", "KEY_4": "4",
                "KEY_F": "f", "KEY_V": "v", "KEY_TAB": "tab"
            }
            if btn in mapping: set_game_key(mapping[btn], True)
        elif (ACTIVE_PROFILE == "XBOX_CONTROLLER" or ACTIVE_PROFILE == "GTA_V") and HAS_VGAMEPAD and V_PAD:
            v_map = {
                "BTN_A": vg.XUSB_BUTTON.XUSB_GAMEPAD_A,
                "BTN_B": vg.XUSB_BUTTON.XUSB_GAMEPAD_B,
                "BTN_X": vg.XUSB_BUTTON.XUSB_GAMEPAD_X,
                "BTN_Y": vg.XUSB_BUTTON.XUSB_GAMEPAD_Y,
                "BTN_L1": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER,
                "BTN_R1": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER,
                "BTN_START": vg.XUSB_BUTTON.XUSB_GAMEPAD_START,
                "BTN_SELECT": vg.XUSB_BUTTON.XUSB_GAMEPAD_BACK,
                "BTN_GUIDE": vg.XUSB_BUTTON.XUSB_GAMEPAD_GUIDE,
                "BTN_UP": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_UP,
                "BTN_DOWN": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_DOWN,
                "BTN_LEFT": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_LEFT,
                "BTN_RIGHT": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_RIGHT,
                "BTN_L3": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_THUMB,
                "BTN_R3": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_THUMB
            }
            if btn in v_map:
                V_PAD.press_button(button=v_map[btn])
            elif btn == "BTN_L2": V_PAD.left_trigger_float(value_float=1.0)
            elif btn == "BTN_R2": V_PAD.right_trigger_float(value_float=1.0)
            V_PAD.update()

    elif msg.startswith("GAME_TRIGGER:"):
        try:
            parts = msg.split(":")[1].split(",")
            btn = parts[0]
            val = float(parts[1])
            if (ACTIVE_PROFILE == "XBOX_CONTROLLER" or ACTIVE_PROFILE == "GTA_V") and HAS_VGAMEPAD and V_PAD:
                if btn == "BTN_L2": V_PAD.left_trigger_float(value_float=val)
                elif btn == "BTN_R2": V_PAD.right_trigger_float(value_float=val)
                V_PAD.update()
        except: pass

    elif msg.startswith("GAME_RELEASE:"):
        btn = msg.split(":")[1]
        if ACTIVE_PROFILE == "KEYBOARD_MOUSE":
            mapping = {
                "BTN_A": "space", "BTN_B": "esc", "BTN_X": "r", "BTN_Y": "e",
                "BTN_L1": "q", "BTN_R1": "f", "BTN_L2": "lshift", "BTN_R2": "lctrl",
                "BTN_START": "enter", "BTN_SELECT": "tab",
                "BTN_UP": "up", "BTN_DOWN": "down", "BTN_LEFT": "left", "BTN_RIGHT": "right",
                "BTN_GUIDE": "esc", "BTN_L3": "lshift", "BTN_R3": "lctrl",
                "KEY_1": "1", "KEY_2": "2", "KEY_3": "3", "KEY_4": "4",
                "KEY_F": "f", "KEY_V": "v", "KEY_TAB": "tab"
            }
            if btn in mapping: set_game_key(mapping[btn], False)
        elif (ACTIVE_PROFILE == "XBOX_CONTROLLER" or ACTIVE_PROFILE == "GTA_V") and HAS_VGAMEPAD and V_PAD:
            v_map = {
                "BTN_A": vg.XUSB_BUTTON.XUSB_GAMEPAD_A,
                "BTN_B": vg.XUSB_BUTTON.XUSB_GAMEPAD_B,
                "BTN_X": vg.XUSB_BUTTON.XUSB_GAMEPAD_X,
                "BTN_Y": vg.XUSB_BUTTON.XUSB_GAMEPAD_Y,
                "BTN_L1": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER,
                "BTN_R1": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER,
                "BTN_START": vg.XUSB_BUTTON.XUSB_GAMEPAD_START,
                "BTN_SELECT": vg.XUSB_BUTTON.XUSB_GAMEPAD_BACK,
                "BTN_GUIDE": vg.XUSB_BUTTON.XUSB_GAMEPAD_GUIDE,
                "BTN_UP": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_UP,
                "BTN_DOWN": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_DOWN,
                "BTN_LEFT": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_LEFT,
                "BTN_RIGHT": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_RIGHT,
                "BTN_L3": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_THUMB,
                "BTN_R3": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_THUMB
            }
            if btn in v_map:
                V_PAD.release_button(button=v_map[btn])
            elif btn == "BTN_L2": V_PAD.left_trigger_float(value_float=0.0)
            elif btn == "BTN_R2": V_PAD.right_trigger_float(value_float=0.0)
            V_PAD.update()

    elif msg.startswith("OPEN_FILE:"):
        path = msg.split(":", 1)[1]
        print(f"Command: OPEN_FILE {path}")
        try:
            os.startfile(path)
            send_stat("FILE_OPEN_SUCCESS")
        except Exception as e:
            print(f"Open File Error: {e}")
            send_stat(f"ERROR:{str(e)}")
    elif msg == "MACRO_ALT_F4":
        print("Macro: Alt+F4")
        ctypes.windll.user32.keybd_event(0x12, 0, 0, 0) # Alt
        ctypes.windll.user32.keybd_event(0x73, 0, 0, 0) # F4
        ctypes.windll.user32.keybd_event(0x73, 0, 2, 0)
        ctypes.windll.user32.keybd_event(0x12, 0, 2, 0)
    elif msg == "MACRO_WIN_D":
        print("Macro: Win+D")
        ctypes.windll.user32.keybd_event(0x5B, 0, 0, 0) # Win
        ctypes.windll.user32.keybd_event(0x44, 0, 0, 0) # D
        ctypes.windll.user32.keybd_event(0x44, 0, 2, 0)
        ctypes.windll.user32.keybd_event(0x5B, 0, 2, 0)
    elif msg == "MACRO_TASK_MGR":
        print("Macro: Ctrl+Shift+Esc")
        ctypes.windll.user32.keybd_event(0x11, 0, 0, 0) # Ctrl
        ctypes.windll.user32.keybd_event(0x10, 0, 0, 0) # Shift
        ctypes.windll.user32.keybd_event(0x1B, 0, 0, 0) # Esc
        ctypes.windll.user32.keybd_event(0x1B, 0, 2, 0)
        ctypes.windll.user32.keybd_event(0x10, 0, 2, 0)
        ctypes.windll.user32.keybd_event(0x11, 0, 2, 0)
    elif msg.startswith("SHELL_CMD:"):
        cmd_str = msg.split(":", 1)[1]
        print(f"Shell Exec: {cmd_str}")
        try:
            import subprocess
            proc = subprocess.Popen(cmd_str, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            stdout, stderr = proc.communicate(timeout=10)
            output = stdout if stdout else stderr
            if not output: output = "[No Output]"
            send_stat(f"SHELL_DATA:{output}")
        except Exception as e:
            send_stat(f"ERROR:Shell execution failed: {str(e)}")
    elif msg == "MACRO_WIN_L":
        print("Macro: Win+L")
        ctypes.windll.user32.LockWorkStation()

    elif msg == "START_DIAGNOSTICS":
        DIAGNOSTIC_MODE = True
        print("[SYSTEM] DIAGNOSTICS: ON")
    elif msg == "STOP_DIAGNOSTICS":
        DIAGNOSTIC_MODE = False
        print("[SYSTEM] DIAGNOSTICS: OFF")

    elif msg == "START_AUDIO":
        if not AUDIO_MODE:
            AUDIO_MODE = True
            AUDIO_THREAD = threading.Thread(target=audio_streamer, args=(client_address,), daemon=True)
            AUDIO_THREAD.start()
            print("[AUDIO] Stream requested.")

    elif msg == "STOP_AUDIO":
        AUDIO_MODE = False
        print("[AUDIO] Stream stop requested.")

# Redundant send_stat removed

def udp_listener():
    print(f"UDP Listener started on port {PORT}")
    while True:
        try:
            data, addr = sock.recvfrom(1024)
            full_msg = data.decode('utf-8')
            # Handle possible bundled commands in one packet (though rare for UDP)
            for msg in full_msg.split("\n"):
                if msg.strip():
                    handle_command(msg.strip(), addr, is_bt=False)
        except: pass

def bt_listener():
    global BT_SOCK_CLIENT
    
    # Try multiple Bluetooth Address Families
    # 32 is AF_BTH on Windows, which is often more reliable than AF_BLUETOOTH if it's missing
    AF_BTH = 32 if os.name == 'nt' else getattr(socket, "AF_BLUETOOTH", None)
    
    if AF_BTH is None and not hasattr(socket, "AF_BLUETOOTH"):
        print("[BT] Error: Bluetooth socket support not found in this Python environment.")
        return

    used_af = AF_BTH if AF_BTH is not None else socket.AF_BLUETOOTH

    try:
        bind_addr = getattr(socket, "BDADDR_ANY", "00:00:00:00:00:00")
        bt_server = socket.socket(used_af, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
        
        # Try multiple channels in case channel 1 is reserved or in-use
        bound_channel = -1
        for channel in range(1, 8):
            try:
                bt_server.bind((bind_addr, channel))
                bound_channel = channel
                break
            except Exception as e:
                if channel == 7: # Last try
                    raise e
                continue
                
        bt_server.listen(1)
        print(f"[BT] RFCOMM Listener started (AF={used_af}) on Channel {bound_channel}. Waiting for connection...")
        
        while True:
            try:
                client_sock, address = bt_server.accept()
                BT_SOCK_CLIENT = client_sock
                print(f"[BT] Accepted connection from {address}")
                buffer = ""
                try:
                    while True:
                        data = client_sock.recv(1024)
                        if not data: break
                        buffer += data.decode('utf-8')
                        while "\n" in buffer:
                            line, buffer = buffer.split("\n", 1)
                            if line.strip():
                                handle_command(line.strip(), address, is_bt=True)
                except Exception as e:
                    print(f"[BT] Connection error: {e}")
                finally:
                    client_sock.close()
                    BT_SOCK_CLIENT = None
                    print("[BT] Connection closed. Waiting for new client...")
            except Exception as e:
                print(f"[BT] Accept error: {e}")
                time.sleep(1)
    except Exception as e:
        print(f"[BT] Critical Server Error: {e}")
        print("[BT] Hint: Ensure Bluetooth is ON and you are paired with the phone.")

# Function moved to top to fix NameError in callbacks

def stats_broadcaster():
    global DIAGNOSTIC_MODE
    last_net_io = psutil.net_io_counters() if HAS_PSUTIL else None
    while True:
        # High frequency stats bundled together (CPU/RAM/GPU)
        if HAS_PSUTIL:
            cpu = int(psutil.cpu_percent())
            ram = int(psutil.virtual_memory().percent)
            # Bundle multiple stats into one message
            send_stat(f"STATS:CPU:{cpu}:RAM:{ram}:GPU:0") 

            if DIAGNOSTIC_MODE:
                # Top 5 Processes by CPU
                try:
                    processes = []
                    for proc in psutil.process_iter(['name', 'cpu_percent']):
                        pinfo = proc.info
                        if pinfo['cpu_percent'] > 1.0: # Filter small ones
                            processes.append(f"{pinfo['name']}|{pinfo['cpu_percent']:.1f}")
                    
                    processes.sort(key=lambda x: float(x.split('|')[1]), reverse=True)
                    top_procs = processes[:5]
                    if top_procs:
                        send_stat(f"DIAG_PROCS:{'#'.join(top_procs)}")
                except: pass

        # Lower frequency stats bundled (Disk/Net/Uptime/Batt)
        if not hasattr(stats_broadcaster, 'slow_tick'): stats_broadcaster.slow_tick = 0
        stats_broadcaster.slow_tick += 1
        
        if stats_broadcaster.slow_tick % 6 == 0: # Every ~3s (if sleep is 0.5s)
            slow_stats = ["STATS"]
            
            batt = get_battery_percent()
            if batt != -1: slow_stats.append(f"BATT:{batt}")
            
            if HAS_PSUTIL:
                try:
                    disk = int(psutil.disk_usage('/').percent)
                    slow_stats.append(f"DISK:{disk}")
                except: pass

                try:
                    curr_net_io = psutil.net_io_counters()
                    duration = 3.0
                    sent = (curr_net_io.bytes_sent - last_net_io.bytes_sent) / 1024 / duration
                    recv = (curr_net_io.bytes_recv - last_net_io.bytes_recv) / 1024 / duration
                    last_net_io = curr_net_io
                    slow_stats.append(f"NET_SENT:{int(sent)}")
                    slow_stats.append(f"NET_RECV:{int(recv)}")
                except: pass

                try:
                    uptime_min = int((time.time() - psutil.boot_time()) / 60)
                    slow_stats.append(f"UPTIME:{uptime_min}")
                    proc_count = len(psutil.pids())
                    slow_stats.append(f"PROCS:{proc_count}")
                except: pass
            
            theme = get_system_theme()
            slow_stats.append(f"THEME:{theme}")

            if len(slow_stats) > 1:
                send_stat(":".join(slow_stats))

        # Adjust sleep interval based on mode
        interval = 0.5 if DIAGNOSTIC_MODE else 1.0
        time.sleep(interval)

class ZenithHTTPHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        try:
            # Skip browser warning for ngrok
            # self.send_header('ngrok-skip-browser-warning', 'true')
            
            # 1. PING
            if self.path == "/ping":
                self.send_response(200)
                self.send_header('Content-Type', 'text/plain')
                self.end_headers()
                self.wfile.write(b"PONG")
                return

            # 2. STATS (Polling)
            if self.path == '/stats':
                try:
                    global GLOBAL_STATS_BUFFER
                    response = "\n".join(GLOBAL_STATS_BUFFER)
                    GLOBAL_STATS_BUFFER = [] # Clear after poll
                    
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/plain')
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    self.wfile.write(response.encode('utf-8'))
                    return
                except Exception as e:
                    print(f"[HTTP] Stats Error: {e}")
                    self.send_error(500)
                    return

            # 3. DOWNLOAD
            if self.path.startswith('/download'):
                try:
                    if '?' not in self.path:
                        self.send_error(400, "Missing path parameter")
                        return
                    query = self.path.split('?')[1]
                    file_path = None
                    for param in query.split('&'):
                        if param.startswith('path='):
                            file_path = urllib.parse.unquote(param.split('=')[1])
                    
                    if not file_path or not os.path.exists(file_path):
                        self.send_error(404, "File not found")
                        return
                    
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/octet-stream')
                    self.send_header('Content-Length', os.path.getsize(file_path))
                    self.send_header('Content-Disposition', f'attachment; filename="{os.path.basename(file_path)}"')
                    self.send_header('Connection', 'close')
                    self.end_headers()
                    
                    # Stream file in chunks to avoid memory issues
                    with open(file_path, 'rb') as f:
                        while True:
                            chunk = f.read(65536) # 64KB chunks
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                    return
                except Exception as e:
                    print(f"[HTTP] Download Error: {e}")
                    self.send_error(500)
                    return

            # 4. SCREEN CAPTURE (Live View)
            if self.path.startswith('/screen.jpg'):
                if not HAS_MSS:
                    self.send_error(503, "MSS module missing")
                    return
                try:
                    quality = 70 
                    mon_idx = 1
                    if '?' in self.path:
                        try:
                            query = self.path.split('?')[1]
                            for param in query.split('&'):
                                if param.startswith('quality='):
                                    quality = int(param.split('=')[1])
                                    quality = max(1, min(100, quality))
                                elif param.startswith('monitor='):
                                    mon_idx = int(param.split('=')[1])
                        except: pass

                    with mss.mss() as sct:
                        if mon_idx >= len(sct.monitors): mon_idx = 0 
                        monitor = sct.monitors[mon_idx]
                        sct_img = sct.grab(monitor)
                    
                    img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
                    
                    # Standardized resampling
                    resample = Image.BICUBIC
                    if hasattr(Image, 'Resampling'):
                        resample = Image.Resampling.BILINEAR if quality < 60 else Image.Resampling.LANCZOS

                    # 720p is often sufficient and faster over tunnels
                    if img.width > 1280:
                        img.thumbnail((1280, 720), resample) 
                    
                    img_byte_arr = io.BytesIO()
                    img.save(img_byte_arr, format='JPEG', quality=quality, optimize=False)
                    img_bytes = img_byte_arr.getvalue()
                    
                    self.send_response(200)
                    self.send_header('Content-Type', 'image/jpeg')
                    self.send_header('Content-Length', str(len(img_bytes)))
                    self.send_header('Cache-Control', 'no-store, must-revalidate')
                    self.send_header('Connection', 'close')
                    self.end_headers()
                    self.wfile.write(img_bytes)
                    return
                except Exception as e:
                    print(f"[HTTP] Capture Error: {e}")
                    self.send_error(500)
                    return

            # 5. ROOT / STATUS
            if self.path == "/" or self.path == "":
                self.send_response(200)
                self.send_header('Content-Type', 'text/html')
                self.end_headers()
                self.wfile.write(b"<html><body style='background:#0f172a;color:#38bdf8;font-family:sans-serif;text-align:center;padding-top:50px;'>"
                                b"<h1>Zenith Remote</h1><p>Node Status: <span style='color:#4ade80;'>ACTIVE</span></p>"
                                b"<div style='background:#1e293b;padding:20px;display:inline-block;border-radius:10px;border:1px solid #334155;'>"
                                b"Tunneling active via Ngrok.<br>Ready to receive commands.</div>"
                                b"</body></html>")
                return

            self.send_error(404, "Not Found")
        except Exception as e:
            print(f"[HTTP] Fatal GET Error: {e}")
            try: self.send_error(500)
            except: pass

    def do_POST(self):
        try:
            # 1. FILE UPLOAD
            if self.path.startswith('/upload'):
                try:
                    file_name = "upload_" + str(int(time.time()))
                    if '?' in self.path:
                        query = self.path.split('?')[1]
                        for param in query.split('&'):
                            if param.startswith('name='):
                                file_name = urllib.parse.unquote(param.split('=')[1])
                    
                    content_length = int(self.headers.get('Content-Length', 0))
                    post_data = self.rfile.read(content_length)
                    
                    save_path = os.path.join(os.getcwd(), file_name)
                    with open(save_path, 'wb') as f:
                        f.write(post_data)
                    
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/plain')
                    self.end_headers()
                    self.wfile.write(b"SUCCESS")
                    print(f"[HTTP] File uploaded to {save_path}")
                    return
                except Exception as e:
                    print(f"[HTTP] Upload Error: {e}")
                    self.send_error(500)
                    return

            # 2. COMMAND HANDLING
            content_length = int(self.headers.get('Content-Length', 0))
            if content_length > 0:
                post_data = self.rfile.read(content_length).decode('utf-8').strip()
                if post_data:
                    HTTP_CONTEXT.buffer = []
                    try:
                        handle_command(post_data, (self.client_address[0], 0), is_bt=False, is_http=True)
                        response_body = "OK"
                        if hasattr(HTTP_CONTEXT, 'buffer') and HTTP_CONTEXT.buffer:
                            response_body = "\n".join(HTTP_CONTEXT.buffer)
                        
                        self.send_response(200)
                        self.send_header('Content-Type', 'text/plain')
                        self.send_header('Connection', 'close')
                        self.end_headers()
                        self.wfile.write(response_body.encode('utf-8'))
                    finally:
                        if hasattr(HTTP_CONTEXT, 'buffer'):
                            del HTTP_CONTEXT.buffer
                    return
            else:
                self.send_error(400, "Empty Data")
        except Exception as e:
            print(f"[HTTP] Error processing POST: {e}")
            try: self.send_error(500)
            except: pass

    def log_message(self, format, *args):
        # Suppress logging every individual request to keep terminal clean
        pass


def http_thumbnail_server():
    if not HAS_MSS: return
    try:
        handler = ZenithHTTPHandler
        with socketserver.ThreadingTCPServer(("0.0.0.0", HTTP_PORT), handler) as httpd:
            print(f"Live Thumbnail server started on port {HTTP_PORT}")
            httpd.serve_forever()
    except Exception as e:
        print(f"HTTP Server failed: {e}")

def file_transfer_server():
    """TCP Server for high-speed file uploads and downloads."""
    try:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("0.0.0.0", FILE_PORT))
        server.listen(5)
        print(f"File Transfer server started on port {FILE_PORT}")
        
        while True:
            try:
                client, addr = server.accept()
                threading.Thread(target=handle_file_client, args=(client,), daemon=True).start()
            except Exception as e:
                print(f"File Accept Error: {e}")
    except Exception as e:
        print(f"File Server Critical Error: {e}")

def tcp_command_server():
    """TCP Server for remote connections (3G/4G/5G)."""
    try:
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("0.0.0.0", PORT))
        server.listen(5)
        print(f"TCP Command server started on port {PORT}")
        
        while True:
            try:
                client, addr = server.accept()
                threading.Thread(target=handle_tcp_client, args=(client, addr), daemon=True).start()
            except Exception as e:
                print(f"TCP Command Accept Error: {e}")
    except Exception as e:
        print(f"TCP Command Server Critical Error: {e}")

def handle_tcp_client(client, addr):
    try:
        buffer = ""
        while True:
            data = client.recv(1024)
            if not data: break
            buffer += data.decode('utf-8', errors='ignore')
            while "\n" in buffer:
                line, buffer = buffer.split("\n", 1)
                if line.strip():
                    handle_command(line.strip(), addr, is_bt=False)
    except Exception as e:
        print(f"TCP Client Error from {addr}: {e}")
    finally:
        client.close()

def remote_http_server():
    """Small HTTP server to receive commands over internet (tunneled)."""
    try:
        handler = ZenithHTTPHandler
        # Allow reuse to avoid "Address already in use" on fast restarts
        socketserver.TCPServer.allow_reuse_address = True
        with socketserver.ThreadingTCPServer(("0.0.0.0", HTTP_PORT_REMOTE), handler) as httpd:
            print(f"[REMOTE] Remote HTTP Resolver active on port {HTTP_PORT_REMOTE}")
            httpd.serve_forever()
    except Exception as e:
        print(f"[REMOTE] Remote HTTP Server failed: {e}")

def kill_existing_ngrok():
    """Kill any hanging ngrok processes to avoid 'Endpoint already online' errors."""
    try:
        import psutil
        for proc in psutil.process_iter(['name']):
            if proc.info['name'] and 'ngrok' in proc.info['name'].lower():
                print(f"[REMOTE] Cleaning up orphaned process: {proc.info['name']}")
                proc.kill()
    except: pass

def start_ngrok_http():
    """Start ngrok HTTP tunnel using the most resilient method available."""
    global REMOTE_ADDRESS, NGROK_PROC
    kill_existing_ngrok()
    print("[REMOTE] Initializing Global Tunnel Engine...")
    try:
        import sys, subprocess, json, urllib.request, time, shutil
        # 1. Resolve Paths
        if getattr(sys, 'frozen', False):
            bundled_dir = sys._MEIPASS
            external_dir = os.path.dirname(sys.executable)
        else:
            bundled_dir = os.path.dirname(os.path.abspath(__file__))
            external_dir = bundled_dir
            
        token_file = os.path.join(external_dir, "ngrok_authtoken.txt")
        if not os.path.exists(token_file):
            token_file = os.path.join(bundled_dir, "ngrok_authtoken.txt")

        if not os.path.exists(token_file):
            print(f"[REMOTE] Critical: 'ngrok_authtoken.txt' missing from {external_dir}")
            return

        with open(token_file, "r") as f:
            token = f.read().strip()
        
        if not token or len(token) < 20: 
            print("[REMOTE] Critical: Invalid or empty ngrok token.")
            return

        # 2. Try pyngrok (Professional Managed Solution)
        try:
            from pyngrok import ngrok
            print("[REMOTE] Attempting pyngrok tunnel initialization...")
            
            # Use the more compatible set_auth_token method
            ngrok.set_auth_token(token)
            
            # Connect the tunnel
            ngrok_tunnel = ngrok.connect(HTTP_PORT_REMOTE, "http")
            REMOTE_ADDRESS = ngrok_tunnel.public_url
            print(f"[REMOTE] pyngrok Active: {REMOTE_ADDRESS}")
            
            if dashboard:
                dashboard.add_log(f"Global Tunnel: {REMOTE_ADDRESS}")
            return
        except Exception as py_err:
            print(f"[REMOTE] pyngrok attempt failed: {py_err}. Falling back to native system call.")

        # 3. Native Fallback (Detect ngrok on system)
        ngrok_exe = shutil.which("ngrok")
        if not ngrok_exe:
             # Check common hidden locations where pyngrok or choco might hide it
             home = os.path.expanduser("~")
             search_paths = [
                 os.path.join(external_dir, "ngrok.exe"),
                 os.path.join(bundled_dir, "ngrok.exe"),
                 os.path.join(home, ".ngrok2", "ngrok.exe"),
                 os.path.join(os.environ.get("PROGRAMFILES", "C:"), "ngrok", "ngrok.exe"),
                 "C:\\ngrok\\ngrok.exe"
             ]
             for path in search_paths:
                 if os.path.exists(path):
                     ngrok_exe = path
                     break
        
        if not ngrok_exe:
            print("[REMOTE] Critical: 'ngrok.exe' not found on PATH or in local directory.")
            return

        print(f"[REMOTE] Starting native ngrok process: {ngrok_exe}")
        CREATE_NO_WINDOW = 0x08000000
        NGROK_PROC = subprocess.Popen([ngrok_exe, "http", str(HTTP_PORT_REMOTE), "--authtoken", token], 
                            creationflags=CREATE_NO_WINDOW, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        
        # Poll ngrok local API for the public URL
        for _ in range(15):
            time.sleep(1)
            try:
                with urllib.request.urlopen("http://127.0.0.1:4040/api/tunnels") as resp:
                    data = json.loads(resp.read().decode())
                    for t in data.get("tunnels", []):
                        if t.get("proto") == "https":
                            REMOTE_ADDRESS = t["public_url"]
                            print(f"[REMOTE] Native ngrok Active: {REMOTE_ADDRESS}")
                            break
                    if REMOTE_ADDRESS: break
            except: pass

        if not REMOTE_ADDRESS:
            print("[REMOTE] Failed to retrieve native tunnel URL from 127.0.0.1:4040")

    except Exception as e:
        print(f"[REMOTE] Global Startup Fatal Error: {e}")
        import traceback
        traceback.print_exc()

    except Exception as e:
        print(f"[REMOTE] Global Startup Error: {e}")

def handle_file_client(client):
    try:
        # Protocol: Header string with metadata
        # ZENITH_FILE:UPLOAD/DOWNLOAD|FILENAME|SIZE
        header_raw = client.recv(1024).decode('utf-8', errors='ignore').strip()
        if not header_raw.startswith("ZENITH_FILE:"):
            client.close()
            return

        print(f"[FILE] Request: {header_raw}")
        parts = header_raw[len("ZENITH_FILE:"):].split("|")
        action = parts[0] # UPLOAD (to PC) or DOWNLOAD (from PC)
        filename = parts[1]

        if action == "UPLOAD":
            size = int(parts[2])
            # Save to user's Downloads folder
            downloads_dir = os.path.join(os.path.expanduser("~"), "Downloads")
            save_path = os.path.join(downloads_dir, filename)
            
            # Deconflict filenames
            base, ext = os.path.splitext(save_path)
            counter = 1
            while os.path.exists(save_path):
                save_path = f"{base}_{counter}{ext}"
                counter += 1
            
            client.send(b"READY")
            
            received = 0
            with open(save_path, "wb") as f:
                while received < size:
                    chunk = client.recv(min(size - received, 65536))
                    if not chunk: break
                    f.write(chunk)
                    received += len(chunk)
            
            if received >= size:
                print(f"[FILE] Successfully received: {save_path}")
                client.send(b"SUCCESS")
            else:
                print(f"[FILE] Transfer interrupted: {filename}")

        elif action == "DOWNLOAD":
            # Filename is the full path sent from phone (from LIST_DIR)
            if os.path.exists(filename) and os.path.isfile(filename):
                size = os.path.getsize(filename)
                client.send(f"SIZE:{size}".encode('utf-8'))
                
                # Wait for phone to be ready
                resp = client.recv(1024).decode('utf-8', errors='ignore').strip()
                if resp == "READY":
                    with open(filename, "rb") as f:
                        # Stream the file
                        while True:
                            chunk = f.read(65536)
                            if not chunk: break
                            client.sendall(chunk)
                print(f"[FILE] Successfully sent: {filename}")
            else:
                client.send(b"ERROR:FILE_NOT_FOUND")

    except Exception as e:
        print(f"File Client Error: {e}")
        try: client.send(f"ERROR:{str(e)}".encode('utf-8'))
        except: pass
    finally:
        client.close()

# Start background threads
dashboard = None
try:
    # Initialize Network first
    init_network()
    
    # Start Smart Auto-Discovery (mDNS)
    zc = advertise_service()

    # Initialize Dashboard (Main Root)
    dashboard = ZenithDashboard()
    
    # Initialize overlay as Toplevel
    overlay = LaserOverlay()
    overlay.root.destroy() # Destroy the second Tk()
    overlay.root = tk.Toplevel(dashboard.root)
    overlay.root.attributes('-fullscreen', True)
    overlay.root.attributes('-topmost', True)
    overlay.root.config(bg=overlay.transparent_color)
    overlay.root.wm_attributes('-transparentcolor', overlay.transparent_color)
    overlay.root.overrideredirect(True)
    overlay.canvas = tk.Canvas(overlay.root, bg=overlay.transparent_color, highlightthickness=0)
    overlay.canvas.pack(fill=tk.BOTH, expand=True)
    overlay.dot = overlay.canvas.create_oval(-100, -100, -100, -100, fill='red', outline='red')
    overlay.loop()

    # Start background threads
    threading.Thread(target=udp_listener, daemon=True).start()
    threading.Thread(target=bt_listener, daemon=True).start()
    threading.Thread(target=stats_broadcaster, daemon=True).start()
    threading.Thread(target=file_transfer_server, daemon=True).start()
    threading.Thread(target=tcp_command_server, daemon=True).start()
    
    # Start Remote HTTP Resolver for Global Mode
    threading.Thread(target=remote_http_server, daemon=True).start()
    # Start ngrok HTTP tunnel (Free/Card-less)
    threading.Thread(target=start_ngrok_http, daemon=True).start()

    if HAS_MSS:
        threading.Thread(target=http_thumbnail_server, daemon=True).start()

    # Start GUI Dashboard (This blocks)
    dashboard.run()
except Exception as e:
    with open("crash_log.txt", "w") as f:
        import traceback
        f.write(f"CRASH AT {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        f.write(str(e) + "\n")
        f.write(traceback.format_exc())
    print(f"CRITICAL ERROR: {e}. See crash_log.txt for details.")
    # Keep window open so user can see error
    time.sleep(10)
