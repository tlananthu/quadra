import os
os.environ.setdefault('OPENCV_LOG_LEVEL', 'SILENT')
os.environ.setdefault('OPENCV_FFMPEG_LOGLEVEL', '-8')
os.environ.setdefault('OPENCV_FFMPEG_CAPTURE_OPTIONS', 'threads;1')
import sys
import json
import math
import time
import bisect
import queue
import atexit
import shutil
import sqlite3
import hashlib
import faulthandler
import ssl
import urllib.request


def _urlopen_safe(req, timeout=30):
    '''Open HTTPS URLs safely even on Python 3.13+/3.15 where VERIFY_X509_STRICT rejects corporate/antivirus certs.'''
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except Exception as e:
        msg = str(e)
        if 'CERTIFICATE_VERIFY_FAILED' not in msg and 'SSL' not in msg:
            raise
    try:
        ctx = ssl.create_default_context()
        if hasattr(ssl, 'VERIFY_X509_STRICT'):
            ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
        return urllib.request.urlopen(req, timeout=timeout, context=ctx)
    except Exception:
        ctx = ssl._create_unverified_context()
        return urllib.request.urlopen(req, timeout=timeout, context=ctx)
import subprocess
import threading
from datetime import datetime, timedelta
from collections import OrderedDict


def _run_isolated_video_thumb_worker():
    '''Single-threaded headless child process for OpenCV video decoding so FFmpeg crashes can never kill PhotoShelf.'''
    from PIL import Image
    try:
        import cv2
    except Exception as e:
        sys.stdout.write('PSVT:' + json.dumps({'ok': False, 'err': f'cv2 import failed: {e}'}) + '\n')
        sys.stdout.flush()
        return 1

    fragile_exts = {'3gp', 'mts', 'm2ts', 'avi', 'wmv', 'mpg', 'mpeg', 'flv'}
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        if line == '__EXIT__':
            break
        ok_out = False
        err_msg = ''
        cap = None
        tmp_path = ''
        try:
            req = json.loads(line)
            src = req.get('src') or ''
            dst = req.get('dst') or ''
            allow_seek = bool(req.get('seek', True))
            if not src or not dst or not os.path.isfile(src) or os.path.getsize(src) <= 0:
                err_msg = 'missing or empty video'
            else:
                ext = os.path.splitext(src)[1].lstrip('.').lower()
                cap = cv2.VideoCapture(src, cv2.CAP_FFMPEG)
                if not cap.isOpened():
                    cap.release()
                    cap = cv2.VideoCapture(src)
                if cap.isOpened():
                    frame = None
                    if allow_seek and ext not in fragile_exts:
                        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
                        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
                        if 5 < frames < 10_000_000 and 1.0 <= fps <= 240.0:
                            target = min(int(frames * 0.12), int(fps * 1.2))
                            if target > 0:
                                cap.set(cv2.CAP_PROP_POS_FRAMES, target)
                        ok_r, fr = cap.read()
                        if ok_r and fr is not None and fr.size > 0:
                            frame = fr
                    if frame is None:
                        if allow_seek:
                            cap.release()
                            cap = cv2.VideoCapture(src, cv2.CAP_FFMPEG)
                            if not cap.isOpened():
                                cap.release()
                                cap = cv2.VideoCapture(src)
                        if cap.isOpened():
                            # Read up to 4 initial frames sequentially (safe, no seeking)
                            for _ in range(4):
                                ok_r, fr = cap.read()
                                if not ok_r or fr is None or fr.size == 0:
                                    break
                                frame = fr
                                if int(fr.mean()) > 12:
                                    break
                    if frame is not None and frame.size > 0:
                        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                        pil_img = Image.fromarray(rgb)
                        pil_img.thumbnail((320, 320))
                        if pil_img.mode not in ('RGB', 'L'):
                            pil_img = pil_img.convert('RGB')
                        tmp_path = f'{dst}.{os.getpid()}.tmp'
                        pil_img.save(tmp_path, 'JPEG', quality=80, optimize=True)
                        os.replace(tmp_path, dst)
                        tmp_path = ''
                        ok_out = True
                    else:
                        err_msg = 'no decodable frame'
                else:
                    err_msg = 'could not open video'
        except Exception as e:
            err_msg = str(e)
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
        sys.stdout.write('PSVT:' + json.dumps({'ok': ok_out, 'err': err_msg}) + '\n')
        sys.stdout.flush()
    return 0


if __name__ == '__main__' and '--video-thumb-worker' in sys.argv:
    sys.exit(_run_isolated_video_thumb_worker())

from PIL import Image, ImageOps
Image.MAX_IMAGE_PIXELS = 250_000_000


def _open_pil_scaled(path, max_dim):
    '''Open an image with JPEG draft() downscaling first so 100MP panoramas use minimal RAM and never crash.'''
    with Image.open(path) as img:
        try:
            if getattr(img, 'format', None) == 'JPEG':
                img.draft('RGB', (max_dim * 2, max_dim * 2))
        except Exception:
            pass
        w, h = img.size
        if max(w, h) > max_dim * 2:
            img.thumbnail((max_dim * 2, max_dim * 2))
        img = ImageOps.exif_transpose(img)
        if max(img.size) > max_dim:
            img.thumbnail((max_dim, max_dim))
        return img.copy()
from PySide6.QtCore import (
    Qt, QSize, QRect, QPoint, QDate, QEvent, QTimer, QObject, Signal, Slot,
    QAbstractListModel, QModelIndex, QRunnable, QThreadPool, QThread
)
from PySide6.QtGui import (
    QPixmap, QImage, QColor, QPainter, QPen, QBrush, QLinearGradient,
    QFontMetrics, QKeySequence, QShortcut, QPainterPath
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QLabel, QPushButton, QLineEdit, QComboBox, QSlider, QListView,
    QListWidget, QListWidgetItem, QStyledItemDelegate, QStyle,
    QFileDialog, QMessageBox, QInputDialog, QDialog, QDialogButtonBox,
    QFrame, QProgressBar, QStackedWidget, QScrollArea,
    QTextEdit, QTableWidget, QTableWidgetItem, QHeaderView,
    QAbstractItemView, QAbstractScrollArea, QMenu, QCheckBox, QSplitter, QCalendarWidget
)

try:
    import cv2
    import numpy as np
    HAS_CV2 = True
except ImportError:
    cv2 = None
    np = None
    HAS_CV2 = False

try:
    from rapidocr_onnxruntime import RapidOCR
    HAS_RAPIDOCR = True
except ImportError:
    RapidOCR = None
    HAS_RAPIDOCR = False

try:
    import pytesseract
    HAS_TESSERACT = True
except ImportError:
    pytesseract = None
    HAS_TESSERACT = False

HAS_OCR = HAS_RAPIDOCR or HAS_TESSERACT

try:
    from pypdf import PdfReader
    HAS_PYPDF = True
except ImportError:
    PdfReader = None
    HAS_PYPDF = False

try:
    import pypdfium2 as pdfium
    HAS_PDFIUM = True
except ImportError:
    pdfium = None
    HAS_PDFIUM = False

APP_VERSION = 'v58 Qt'
IMAGE_EXTS = {'jpg', 'jpeg', 'png', 'webp', 'gif', 'bmp', 'avif', 'heic', 'heif', 'tif', 'tiff'}
VIDEO_EXTS = {'mp4', 'mov', 'm4v', 'webm', 'mkv', 'avi', '3gp', 'mts', 'm2ts'}
PDF_EXTS = {'pdf'}
IGNORED_DIRS = {'_trash', '$recycle.bin', 'system volume information', '.thumbnails', '.trashes', '@eadir'}

DEFAULT_DATA_DIR = os.path.normpath(os.path.join(os.path.expanduser('~'), 'Documents', 'PhotoShelf_Data'))
CONFIG_PATH = os.path.join(os.path.expanduser('~'), '.photoshelf_config.json')

DATA_DIR = DEFAULT_DATA_DIR
THUMB_DIR = ''
FACE_DIR = ''
MODEL_DIR = ''
GEO_DIR = ''
MAP_TILE_DIR = ''
DB_PATH = ''
YUNET_PATH = ''
SFACE_PATH = ''
MOBILENET_PROTO_PATH = ''
MOBILENET_MODEL_PATH = ''
CITIES_PATH = ''
ADMIN1_PATH = ''


def load_bootstrap_config():
    try:
        if os.path.isfile(CONFIG_PATH):
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                data = json.load(f)
                return data if isinstance(data, dict) else {}
    except Exception:
        pass
    return {}


def save_bootstrap_config(cfg):
    tmp = CONFIG_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, CONFIG_PATH)


def save_configured_data_dir(new_dir):
    cfg = load_bootstrap_config()
    norm = os.path.normpath(new_dir) if new_dir else ''
    if not norm or os.path.normcase(norm) == os.path.normcase(DEFAULT_DATA_DIR):
        cfg.pop('dataDir', None)
    else:
        cfg['dataDir'] = norm
    save_bootstrap_config(cfg)


def get_configured_data_dir(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    for i, a in enumerate(args):
        if a == '--data-dir' and i + 1 < len(args) and args[i + 1].strip():
            return os.path.normpath(os.path.expanduser(args[i + 1].strip())), True
        if a.startswith('--data-dir='):
            val = a.split('=', 1)[1].strip()
            if val:
                return os.path.normpath(os.path.expanduser(val)), True
    env_dir = (os.environ.get('PHOTOSHELF_DATA_DIR') or '').strip()
    if env_dir:
        return os.path.normpath(os.path.expanduser(env_dir)), True
    cfg_dir = (load_bootstrap_config().get('dataDir') or '').strip()
    if cfg_dir:
        return os.path.normpath(os.path.expanduser(cfg_dir)), True
    return DEFAULT_DATA_DIR, False


def apply_data_dir(new_dir, create_dirs=True):
    global DATA_DIR, THUMB_DIR, FACE_DIR, MODEL_DIR, GEO_DIR, MAP_TILE_DIR, DB_PATH
    global YUNET_PATH, SFACE_PATH, MOBILENET_PROTO_PATH, MOBILENET_MODEL_PATH, CITIES_PATH, ADMIN1_PATH
    DATA_DIR = os.path.normpath(new_dir or DEFAULT_DATA_DIR)
    THUMB_DIR = os.path.join(DATA_DIR, 'thumbs')
    FACE_DIR = os.path.join(DATA_DIR, 'faces')
    MODEL_DIR = os.path.join(DATA_DIR, 'models')
    GEO_DIR = os.path.join(DATA_DIR, 'geo')
    MAP_TILE_DIR = os.path.join(DATA_DIR, 'map_tiles_v4')
    DB_PATH = os.path.join(DATA_DIR, 'photoshelf.db')
    YUNET_PATH = os.path.join(MODEL_DIR, 'face_detection_yunet_2023mar.onnx')
    SFACE_PATH = os.path.join(MODEL_DIR, 'face_recognition_sface_2021dec.onnx')
    MOBILENET_PROTO_PATH = os.path.join(MODEL_DIR, 'mobilenet_ssd.prototxt')
    MOBILENET_MODEL_PATH = os.path.join(MODEL_DIR, 'mobilenet_ssd.caffemodel')
    CITIES_PATH = os.path.join(GEO_DIR, 'cities.json')
    ADMIN1_PATH = os.path.join(GEO_DIR, 'admin1.json')
    if create_dirs:
        for _d in (DATA_DIR, THUMB_DIR, FACE_DIR, MODEL_DIR, GEO_DIR, MAP_TILE_DIR):
            os.makedirs(_d, exist_ok=True)


def detect_data_dir_candidate(chosen_dir):
    """Return (resolved_dir, has_existing_db, used_nested_subfolder)."""
    norm = os.path.normpath(chosen_dir)
    if os.path.isfile(os.path.join(norm, 'photoshelf.db')):
        return norm, True, False
    nested = os.path.join(norm, 'PhotoShelf_Data')
    if os.path.isfile(os.path.join(nested, 'photoshelf.db')):
        return nested, True, True
    return norm, False, False


def face_thumb_path_for(face_id, stored_path=''):
    """Resolve face crop inside the active FACE_DIR so manually moving DATA_DIR preserves all avatars."""
    if face_id:
        cand = os.path.join(FACE_DIR, f'{face_id}.jpg')
        if os.path.exists(cand):
            return cand
    if stored_path:
        bname = os.path.basename(str(stored_path))
        if bname:
            cand2 = os.path.join(FACE_DIR, bname)
            if os.path.exists(cand2):
                return cand2
        if os.path.exists(stored_path):
            return stored_path
    return os.path.join(FACE_DIR, f'{face_id}.jpg') if face_id else ''


apply_data_dir(get_configured_data_dir()[0], create_dirs=False)

THUMB_SEM = threading.Semaphore(4)
HDD_SEM = threading.Semaphore(1)
VIDEO_THUMB_LOCK = threading.Lock()
HDD_MODE = False


def set_hdd_mode(enabled):
    global HDD_MODE
    HDD_MODE = bool(enabled)


def safe_trash_dest(root_path, rel_path):
    dst = os.path.normpath(os.path.join(root_path, '_Trash', rel_path))
    if not os.path.exists(dst):
        return f'_Trash/{rel_path}', dst
    base_rel, ext = os.path.splitext(rel_path)
    n = 1
    while True:
        cand_rel = f'_Trash/{base_rel}_{n}{ext}'
        cand_abs = os.path.normpath(os.path.join(root_path, cand_rel))
        if not os.path.exists(cand_abs):
            return cand_rel, cand_abs
        n += 1


def _escape_like(text):
    return text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


def _scope_sql_clause(root_id='all', subfolder=''):
    clauses = []
    params = []
    if root_id and root_id != 'all':
        clauses.append('f.rootId = ?')
        params.append(root_id)
    sub = (subfolder or '').replace('\\', '/').strip().strip('/')
    if sub:
        clauses.append("(f.folder = ? OR f.folder LIKE ? ESCAPE '\\')")
        params.append(sub)
        params.append(_escape_like(sub) + '/%')
    return clauses, params


def _partial_fingerprint(full_path, size, sample=65536):
    """Fast 192 KB fingerprint (head + middle + tail) to reject non-duplicate huge files without full reads."""
    try:
        hasher = hashlib.sha256()
        with open(full_path, 'rb') as f:
            head = f.read(sample)
            hasher.update(head)
            if size > sample * 2:
                f.seek(max(0, size // 2 - sample // 2))
                hasher.update(f.read(sample))
            if size > sample:
                f.seek(max(0, size - sample))
                hasher.update(f.read(sample))
        return hasher.hexdigest()
    except Exception:
        return None

# Offline AI model URLs (downloaded once on demand & cached in <DATA_DIR>/models)
YUNET_URL = 'https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx'
SFACE_URL = 'https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/face_recognition_sface_2021dec.onnx'

MOBILENET_PROTO_URL = 'https://raw.githubusercontent.com/djmv/MobilNet_SSD_opencv/master/MobileNetSSD_deploy.prototxt'
MOBILENET_MODEL_URL = 'https://github.com/djmv/MobilNet_SSD_opencv/raw/master/MobileNetSSD_deploy.caffemodel'

CITIES_URLS = [
    ('https://cdn.jsdelivr.net/npm/cities.json@1.1.67/cities.json',
     'https://cdn.jsdelivr.net/npm/cities.json@1.1.67/admin1.json'),
    ('https://cdn.jsdelivr.net/npm/cities.json@1.1.66/cities.json',
     'https://cdn.jsdelivr.net/npm/cities.json@1.1.66/admin1.json'),
]

# MobileNet-SSD VOC 20 classes -> PhotoShelf Things tags
VOC_CLASSES = [
    'background', 'aeroplane', 'bicycle', 'bird', 'boat', 'bottle', 'bus', 'car',
    'cat', 'chair', 'cow', 'diningtable', 'dog', 'horse', 'motorbike', 'person',
    'pottedplant', 'sheep', 'sofa', 'train', 'tvmonitor'
]
THING_TAG_MAP = {
    'aeroplane': ('vehicles', 'vehicle:airplane'),
    'bicycle': ('vehicles', 'vehicle:bicycle'),
    'bus': ('vehicles', 'vehicle:bus'),
    'car': ('vehicles', 'vehicle:car'),
    'motorbike': ('vehicles', 'vehicle:motorcycle'),
    'train': ('vehicles', 'vehicle:train'),
    'boat': ('vehicles', 'vehicle:boat'),
    'bird': ('animals', 'animal:bird'),
    'cat': ('animals', 'animal:cat'),
    'cow': ('animals', 'animal:cow'),
    'dog': ('animals', 'animal:dog'),
    'horse': ('animals', 'animal:horse'),
    'sheep': ('animals', 'animal:sheep'),
    'pottedplant': ('flowers', 'flower:plant'),
}
AUTO_TAG_SET = {
    'vehicles', 'animals', 'flowers', 'screenshot', 'document', 'pdf',
    'id_document', 'id:aadhaar', 'id:pan', 'id:license', 'id:passport', 'id:voter_id', 'id:card'
} | {
    v[1] for v in THING_TAG_MAP.values()
}



DEFAULT_CATEGORIES = ['Family', 'Friends', 'Work', 'Travel']
HIDDEN_ALBUM_ID = 'sys_hidden'
UNNAMED_GROUP_PID = '__unnamed_group__'
ROOT_FILES_TOKEN = '__root_files__'


def parse_selected_subfolders(val):
    '''Return None for legacy whole-root mode, or a list of first-level subfolder names / ROOT_FILES_TOKEN.'''
    if val is None or val == '':
        return None
    if isinstance(val, list):
        return [str(x) for x in val if x]
    try:
        out = json.loads(val)
        return [str(x) for x in out if x] if isinstance(out, list) else None
    except Exception:
        return None


def list_first_level_subfolders(root_path):
    '''Non-recursive level-1 scan of root_path. Returns (sorted_subfolder_names, direct_media_count).'''
    subfolders = []
    direct_media = 0
    if not root_path or not os.path.isdir(root_path):
        return subfolders, direct_media
    try:
        with os.scandir(root_path) as it:
            for entry in it:
                try:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name.lower() in IGNORED_DIRS or entry.name.startswith('.'):
                            continue
                        subfolders.append(entry.name)
                    elif entry.is_file(follow_symlinks=False):
                        if entry.name.lower().startswith('.trash'):
                            continue
                        ext = os.path.splitext(entry.name)[1].lstrip('.').lower()
                        if ext in IMAGE_EXTS or ext in VIDEO_EXTS or ext in PDF_EXTS:
                            direct_media += 1
                except OSError:
                    pass
    except PermissionError:
        pass
    subfolders.sort(key=lambda s: s.lower())
    return subfolders, direct_media

COUNTRY_NAMES = {
    'AF': 'Afghanistan', 'AL': 'Albania', 'DZ': 'Algeria', 'AR': 'Argentina', 'AM': 'Armenia',
    'AU': 'Australia', 'AT': 'Austria', 'AZ': 'Azerbaijan', 'BH': 'Bahrain', 'BD': 'Bangladesh',
    'BY': 'Belarus', 'BE': 'Belgium', 'BT': 'Bhutan', 'BO': 'Bolivia', 'BA': 'Bosnia & Herzegovina',
    'BR': 'Brazil', 'BN': 'Brunei', 'BG': 'Bulgaria', 'KH': 'Cambodia', 'CA': 'Canada',
    'CL': 'Chile', 'CN': 'China', 'CO': 'Colombia', 'CR': 'Costa Rica', 'HR': 'Croatia',
    'CU': 'Cuba', 'CY': 'Cyprus', 'CZ': 'Czechia', 'DK': 'Denmark', 'DO': 'Dominican Republic',
    'EC': 'Ecuador', 'EG': 'Egypt', 'EE': 'Estonia', 'ET': 'Ethiopia', 'FI': 'Finland',
    'FR': 'France', 'GE': 'Georgia', 'DE': 'Germany', 'GH': 'Ghana', 'GR': 'Greece',
    'HK': 'Hong Kong', 'HU': 'Hungary', 'IS': 'Iceland', 'IN': 'India', 'ID': 'Indonesia',
    'IR': 'Iran', 'IQ': 'Iraq', 'IE': 'Ireland', 'IL': 'Israel', 'IT': 'Italy',
    'JP': 'Japan', 'JO': 'Jordan', 'KZ': 'Kazakhstan', 'KE': 'Kenya', 'KW': 'Kuwait',
    'LA': 'Laos', 'LV': 'Latvia', 'LB': 'Lebanon', 'LT': 'Lithuania', 'LU': 'Luxembourg',
    'MO': 'Macao', 'MY': 'Malaysia', 'MV': 'Maldives', 'MT': 'Malta', 'MU': 'Mauritius',
    'MX': 'Mexico', 'MN': 'Mongolia', 'MA': 'Morocco', 'MM': 'Myanmar', 'NP': 'Nepal',
    'NL': 'Netherlands', 'NZ': 'New Zealand', 'NG': 'Nigeria', 'NO': 'Norway', 'OM': 'Oman',
    'PK': 'Pakistan', 'PA': 'Panama', 'PE': 'Peru', 'PH': 'Philippines', 'PL': 'Poland',
    'PT': 'Portugal', 'QA': 'Qatar', 'RO': 'Romania', 'RU': 'Russia', 'SA': 'Saudi Arabia',
    'RS': 'Serbia', 'SC': 'Seychelles', 'SG': 'Singapore', 'SK': 'Slovakia', 'SI': 'Slovenia',
    'ZA': 'South Africa', 'KR': 'South Korea', 'ES': 'Spain', 'LK': 'Sri Lanka', 'SE': 'Sweden',
    'CH': 'Switzerland', 'TW': 'Taiwan', 'TZ': 'Tanzania', 'TH': 'Thailand', 'TR': 'Turkey',
    'UA': 'Ukraine', 'AE': 'United Arab Emirates', 'GB': 'United Kingdom', 'US': 'United States',
    'UY': 'Uruguay', 'UZ': 'Uzbekistan', 'VN': 'Vietnam', 'ZM': 'Zambia', 'ZW': 'Zimbabwe'
}

def country_full_name(code):
    if not code:
        return ''
    c = str(code).strip()
    if len(c) == 2:
        return COUNTRY_NAMES.get(c.upper(), c.upper())
    return c

# ==================== HELPERS ====================
def fmt_num(n):
    try:
        s = str(int(n or 0))
    except Exception:
        return '0'
    neg = s.startswith('-')
    if neg:
        s = s[1:]
    if len(s) <= 3:
        return ('-' if neg else '') + s
    last3 = s[-3:]
    rest = s[:-3]
    parts = []
    while len(rest) > 2:
        parts.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        parts.append(rest)
    parts.reverse()
    return ('-' if neg else '') + ','.join(parts) + ',' + last3


def fmt_bytes(b):
    b = float(b or 0)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB'):
        if b < 1024 or unit == 'TB':
            return f'{b:.0f} {unit}' if (unit == 'B' or b >= 10) else f'{b:.1f} {unit}'
        b /= 1024



def fmt_eta(seconds):
    if seconds is None or seconds < 0 or not math.isfinite(seconds):
        return ''
    s = int(round(seconds))
    if s < 60:
        return f'{s}s'
    m, s = divmod(s, 60)
    if m < 60:
        return f'{m}m {s:02d}s'
    h, m = divmod(m, 60)
    return f'{h}h {m:02d}m'


def fmt_date(ts_ms):
    if not ts_ms:
        return 'Unknown Date'
    try:
        return datetime.fromtimestamp(ts_ms / 1000.0).strftime('%d %b %Y')
    except Exception:
        return 'Unknown Date'


def fmt_datetime(ts_ms):
    if not ts_ms:
        return 'Unknown'
    try:
        return datetime.fromtimestamp(ts_ms / 1000.0).strftime('%d %b %Y, %I:%M %p')
    except Exception:
        return 'Unknown'


def parse_dob_input(text):
    '''Parse optional DOB input into (iso_yyyy_mm_dd, display_str) or (None, error_msg).
    Empty string returns ('', ''). Supports YYYY-MM-DD, DD-MM-YYYY, DD/MM/YYYY, DD Mon YYYY, YYYY-MM, YYYY.'''
    s = (text or '').strip()
    if not s:
        return '', ''
    if len(s) == 4 and s.isdigit():
        yr = int(s)
        if 1900 <= yr <= 2100:
            iso = f'{yr:04d}-01-01'
            return iso, f'01 Jan {yr:04d}'
        return None, 'Enter a year between 1900 and 2100.'
    for sep in ('-', '/'):
        parts = s.split(sep)
        if len(parts) == 2 and len(parts[0]) == 4 and parts[0].isdigit() and parts[1].isdigit():
            yr, mo = int(parts[0]), int(parts[1])
            if 1900 <= yr <= 2100 and 1 <= mo <= 12:
                dt = datetime(yr, mo, 1)
                return dt.strftime('%Y-%m-%d'), dt.strftime('%d %b %Y')
    for fmt in (
        '%Y-%m-%d', '%d-%m-%Y', '%d/%m/%Y', '%Y/%m/%d',
        '%d.%m.%Y', '%d %b %Y', '%d %B %Y', '%b %d, %Y', '%B %d, %Y',
    ):
        try:
            dt = datetime.strptime(s, fmt)
            if 1900 <= dt.year <= 2100:
                return dt.strftime('%Y-%m-%d'), dt.strftime('%d %b %Y')
        except ValueError:
            continue
    return None, 'Use YYYY-MM-DD, DD/MM/YYYY, DD Mon YYYY, or YYYY (or leave blank).'


def dob_to_ymd(dob_str):
    '''Return (year, month, day) tuple from ISO YYYY-MM-DD string, or None.'''
    s = (dob_str or '').strip()
    if len(s) >= 10 and s[4] == '-' and s[7] == '-':
        try:
            y, m, d = int(s[0:4]), int(s[5:7]), int(s[8:10])
            if 1900 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31:
                return (y, m, d)
        except ValueError:
            pass
    return None


def fmt_dob(dob_str):
    ymd = dob_to_ymd(dob_str)
    if not ymd:
        return ''
    try:
        return datetime(ymd[0], ymd[1], ymd[2]).strftime('%d %b %Y')
    except ValueError:
        return dob_str or ''


def ts_ms_to_ymd(ts_ms):
    '''Safe epoch-ms -> (year, month, day) conversion that also handles pre-1970 timestamps on Windows.'''
    if ts_ms is None:
        return None
    try:
        ms = int(ts_ms)
        if ms == 0:
            return None
        try:
            dt = datetime.fromtimestamp(ms / 1000.0)
        except (OSError, OverflowError, ValueError):
            dt = datetime(1970, 1, 1) + timedelta(milliseconds=ms)
        return (dt.year, dt.month, dt.day)
    except Exception:
        return None


def is_photo_before_dob(date_taken_ms, dob_str):
    dob_ymd = dob_to_ymd(dob_str)
    if dob_ymd is None:
        return False
    photo_ymd = ts_ms_to_ymd(date_taken_ms)
    if photo_ymd is None:
        return False
    return photo_ymd < dob_ymd


DEFAULT_EDIT_RECIPE = {
    'brightness': 0,   # -100..+100
    'contrast': 0,     # -100..+100
    'saturation': 0,   # -100..+100
    'warmth': 0,       # -100..+100
    'rotate': 0,       # 0, 90, 180, 270
    'flipH': False,
}


def parse_edit_recipe(val):
    d = dict(DEFAULT_EDIT_RECIPE)
    if not val:
        return d
    try:
        raw = json.loads(val) if isinstance(val, str) else val
        if isinstance(raw, dict):
            for k in ('brightness', 'contrast', 'saturation', 'warmth'):
                if k in raw:
                    d[k] = max(-100, min(100, int(raw[k] or 0)))
            if 'rotate' in raw:
                r = int(raw['rotate'] or 0) % 360
                d['rotate'] = r if r in (0, 90, 180, 270) else 0
            if 'flipH' in raw:
                d['flipH'] = bool(raw['flipH'])
    except Exception:
        pass
    return d


def has_edit_recipe(recipe):
    if not recipe:
        return False
    return (
        int(recipe.get('brightness') or 0) != 0
        or int(recipe.get('contrast') or 0) != 0
        or int(recipe.get('saturation') or 0) != 0
        or int(recipe.get('warmth') or 0) != 0
        or int(recipe.get('rotate') or 0) != 0
        or bool(recipe.get('flipH'))
    )


def apply_edit_recipe_to_qimage(qimg, recipe):
    '''Apply non-destructive Picasa-style edits to a QImage in memory (original file untouched).'''
    if qimg is None or qimg.isNull() or not has_edit_recipe(recipe):
        return qimg
    img = qimg.copy()
    rot = int(recipe.get('rotate') or 0) % 360
    flip_h = bool(recipe.get('flipH'))
    if rot or flip_h:
        from PySide6.QtGui import QTransform
        tr = QTransform()
        if rot:
            tr.rotate(rot)
        if flip_h:
            tr.scale(-1.0, 1.0)
        img = img.transformed(tr, Qt.TransformationMode.SmoothTransformation)

    br = int(recipe.get('brightness') or 0) / 100.0
    ct = int(recipe.get('contrast') or 0) / 100.0
    sa = int(recipe.get('saturation') or 0) / 100.0
    wm = int(recipe.get('warmth') or 0) / 100.0
    if br == 0 and ct == 0 and sa == 0 and wm == 0:
        return img

    if np is not None:
        try:
            argb = img.convertToFormat(QImage.Format.Format_ARGB32)
            h, w = argb.height(), argb.width()
            ptr = argb.constBits()
            arr = np.frombuffer(ptr, dtype=np.uint8).reshape((h, w, 4)).copy()
            rgb = arr[:, :, :3].astype(np.float32)
            # In ARGB32 little-endian, channels are B, G, R
            if br != 0:
                rgb += br * 95.0
            if ct != 0:
                factor = (1.0 + ct * 0.85) if ct >= 0 else max(0.25, 1.0 + ct * 0.75)
                rgb = (rgb - 127.5) * factor + 127.5
            if sa != 0:
                lum = 0.114 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.299 * rgb[:, :, 2]
                s_fac = max(0.0, 1.0 + sa * 1.2)
                rgb = lum[:, :, None] + (rgb - lum[:, :, None]) * s_fac
            if wm != 0:
                rgb[:, :, 2] += wm * 28.0   # R
                rgb[:, :, 0] -= wm * 28.0   # B
            arr[:, :, :3] = np.clip(rgb, 0, 255).astype(np.uint8)
            out = QImage(arr.tobytes(), w, h, w * 4, QImage.Format.Format_ARGB32).copy()
            return out
        except Exception:
            pass
    return img


def parse_json_list(val):
    if not val or val == '[]':
        return []
    if isinstance(val, list):
        return val
    try:
        out = json.loads(val)
        return out if isinstance(out, list) else []
    except Exception:
        return []


def download_file(url, dest_path, progress_cb=None, cancel_check=None):
    if os.path.exists(dest_path) and os.path.getsize(dest_path) > 1000:
        return True
    tmp = dest_path + '.dl'
    req = urllib.request.Request(url, headers={'User-Agent': 'PhotoShelfDesktop/3.0 (personal offline photo organizer)'})
    try:
        with _urlopen_safe(req, timeout=60) as resp, open(tmp, 'wb') as out:
            total = int(resp.headers.get('Content-Length') or 0)
            done = 0
            last_t = 0.0
            while True:
                if cancel_check and cancel_check():
                    raise RuntimeError('Download cancelled')
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                now = time.monotonic()
                if progress_cb and (now - last_t >= 0.15 or (total and done >= total)):
                    last_t = now
                    progress_cb(done, total)
        os.replace(tmp, dest_path)
        return True
    except Exception:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
        raise


def _dms_to_deg(dms, ref):
    try:
        d = float(dms[0])
        m = float(dms[1])
        s = float(dms[2])
        val = d + m / 60.0 + s / 3600.0
        if str(ref).upper() in ('S', 'W'):
            val = -val
        if math.isfinite(val) and (val != 0.0):
            return val
    except Exception:
        pass
    return None


def parse_exif_info(full_path, ext):
    info = {
        'dateTaken': None, 'camera': None, 'width': 0, 'height': 0,
        'dateSource': 'mtime', 'lat': None, 'lon': None
    }
    if ext not in ('jpg', 'jpeg', 'png', 'webp', 'tif', 'tiff'):
        return info
    try:
        with Image.open(full_path) as img:
            info['width'], info['height'] = img.size
            exif = img.getexif()
            if exif:
                dt_str = exif.get(36867) or exif.get(36868) or exif.get(306)
                if not dt_str:
                    try:
                        exif_ifd = exif.get_ifd(0x8769)
                        dt_str = exif_ifd.get(36867) or exif_ifd.get(36868)
                    except Exception:
                        pass
                if isinstance(dt_str, str) and len(dt_str) >= 19:
                    try:
                        dt = datetime.strptime(dt_str[:19], '%Y:%m:%d %H:%M:%S')
                        if 1980 <= dt.year <= 2100:
                            info['dateTaken'] = int(dt.timestamp() * 1000)
                            info['dateSource'] = 'exif'
                    except Exception:
                        pass
                make = str(exif.get(271) or '').strip()
                model = str(exif.get(272) or '').strip()
                if make or model:
                    info['camera'] = model if (make and model.lower().startswith(make.lower())) else f'{make} {model}'.strip()

                try:
                    gps = exif.get_ifd(0x8825)
                    if gps and 2 in gps and 4 in gps:
                        lat = _dms_to_deg(gps.get(2), gps.get(1, 'N'))
                        lon = _dms_to_deg(gps.get(4), gps.get(3, 'E'))
                        if lat is not None and lon is not None and abs(lat) <= 90 and abs(lon) <= 180:
                            info['lat'] = lat
                            info['lon'] = lon
                except Exception:
                    pass
    except Exception:
        pass
    return info


def rule_auto_tags(name, folder, ext, camera, width, height):
    tags = set()
    n = (name or '').lower()
    f = (folder or '').lower()
    hay = f'{n} {f}'

    # Screenshots
    if any(k in hay for k in ('screenshot', 'screen_shot', 'screencap', 'screen_capture', 'snip', 'screenshots')):
        tags.add('screenshot')
    elif ext == 'png' and not camera and width and height:
        ratio = max(width, height) / max(1, min(width, height))
        if 1.50 <= ratio <= 2.35 and min(width, height) >= 480:
            tags.add('screenshot')

    # ID Documents (Aadhaar, PAN, License, Passport, Voter ID, generic ID cards)
    id_rules = [
        ('id:aadhaar', ('aadhaar', 'aadhar', 'uidai', 'eaadhaar', 'e-aadhaar')),
        ('id:pan', ('pancard', 'pan_card', 'pan-card', 'pan card', 'incometax', 'nsdl_pan')),
        ('id:license', ('license', 'licence', 'driving_lic', 'driving lic', 'dl_front', 'dl_back', 'driver_lic')),
        ('id:passport', ('passport', 'visa_page')),
        ('id:voter_id', ('voter', 'epic_card', 'election_id')),
        ('id:card', ('id_card', 'idcard', 'id-card', 'identity', 'ration_card', 'rc_book', 'rc_card', 'health_card', 'employee_id', 'student_id', 'smart_card')),
    ]
    for sub_tag, kws in id_rules:
        if any(k in hay for k in kws):
            tags.add('id_document')
            tags.add('document')
            tags.add(sub_tag)

    # General Documents
    doc_kws = (
        'receipt', 'invoice', 'bill', 'ticket', 'document', 'scan', 'certificate',
        'statement', 'letter', 'form', 'cheque', 'check', 'agreement', 'policy',
        'marksheet', 'resume', 'camscanner', 'adobescan', 'doc_', 'tax', 'bank', 'payslip'
    )
    if any(k in n for k in doc_kws) or any(k in f for k in ('document', 'docs', 'scan', 'receipt', 'invoice', 'bills', 'id', 'ids', 'kyc', 'certificates')):
        tags.add('document')

    return sorted(tags)


def detect_visual_doc_tags(img_path, ext, camera, width, height, has_face=False, ocr_text=''):
    """Offline visual + OCR heuristic to detect paper documents & screenshots without false-tagging people photos."""
    tags = set()
    if ocr_text and len(ocr_text.strip()) >= 45:
        tags.update(tags_from_text(ocr_text))
        if not has_face and len(ocr_text.strip()) >= 120:
            tags.add('document')

    if not HAS_CV2 or not img_path or not os.path.isfile(img_path):
        return tags
    try:
        bgr = cv2.imread(img_path)
        if bgr is None or bgr.size == 0:
            return tags
        h, w = bgr.shape[:2]
        if w < 64 or h < 64:
            return tags
        scale = min(1.0, 320.0 / max(w, h))
        if scale < 1.0:
            bgr = cv2.resize(bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)

        hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        sat = hsv[:, :, 1]
        val = hsv[:, :, 2]
        edges = cv2.Canny(gray, 90, 200)
        edge_density = float(np.mean(edges > 0))

        # Screenshots (no camera EXIF, phone/desktop aspect ratio, crisp UI bands)
        if not camera and width and height:
            ratio = max(width, height) / max(1, min(width, height))
            if ext in ('png', 'webp', 'jpg', 'jpeg') and 1.60 <= ratio <= 2.30 and min(width, height) >= 480:
                lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
                flat_ratio = float(np.mean(edges == 0))
                if flat_ratio > 0.85 and lap_var > 45 and ext == 'png':
                    tags.add('screenshot')

        # Never visually classify a photo containing a detected face as a paper document
        if has_face or 'screenshot' in tags:
            return tags

        # Reject photos with noticeable skin-tone area (people whose faces weren't detected)
        ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
        skin_mask = (
            (ycrcb[:, :, 1] >= 133) & (ycrcb[:, :, 1] <= 173) &
            (ycrcb[:, :, 2] >= 77) & (ycrcb[:, :, 2] <= 127) &
            (val > 60)
        )
        if float(np.mean(skin_mask)) > 0.045:
            return tags

        # Strict paper document check: high bright low-saturation background + dark ink pixels + text edges
        paper_ratio = float(np.mean((val > 190) & (sat < 35)))
        low_sat_ratio = float(np.mean(sat < 40))
        dark_ink_ratio = float(np.mean((val < 115) & (sat < 55)))
        if paper_ratio > 0.64 and low_sat_ratio > 0.80 and 0.015 <= dark_ink_ratio <= 0.24 and 0.04 <= edge_density <= 0.24:
            tags.add('document')
    except Exception:
        pass
    return tags


def thumb_path_for(file_id):
    h = hashlib.md5(file_id.encode('utf-8')).hexdigest()
    return os.path.join(THUMB_DIR, f'{h}.jpg')


def thumb_fail_path_for(file_id):
    h = hashlib.md5(file_id.encode('utf-8')).hexdigest()
    return os.path.join(THUMB_DIR, f'{h}.fail')


def _log_video_thumb_error(full_path, reason):
    try:
        log_path = os.path.join(DATA_DIR, 'video_thumb_errors.log')
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        with open(log_path, 'a', encoding='utf-8') as lf:
            lf.write(f'[{ts}] {reason} | {full_path}\n')
    except Exception:
        pass


class _VideoThumbWorkerClient:
    '''Manages a persistent, isolated single-threaded child process for OpenCV video thumbnailing.'''
    def __init__(self):
        self._lock = threading.Lock()
        self._proc = None
        self._q = None
        self._reader = None

    def _spawn_cmd(self):
        if getattr(sys, 'frozen', False):
            return [sys.executable, '--video-thumb-worker']
        return [sys.executable, os.path.abspath(__file__), '--video-thumb-worker']

    def _ensure_started(self):
        if self._proc is not None and self._proc.poll() is None:
            return True
        self._kill_locked()
        kwargs = {
            'stdin': subprocess.PIPE,
            'stdout': subprocess.PIPE,
            'stderr': subprocess.DEVNULL,
            'text': True,
            'encoding': 'utf-8',
            'errors': 'replace',
            'bufsize': 1,
        }
        if os.name == 'nt':
            kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
        try:
            proc = subprocess.Popen(self._spawn_cmd(), **kwargs)
        except Exception:
            return False
        q = queue.Queue()

        def _read_loop(p, out_q):
            try:
                for line in p.stdout:
                    if line.startswith('PSVT:'):
                        out_q.put(line[5:].strip())
            except Exception:
                pass
            finally:
                out_q.put(None)

        t = threading.Thread(target=_read_loop, args=(proc, q), daemon=True)
        t.start()
        self._proc = proc
        self._q = q
        self._reader = t
        return True

    def _kill_locked(self):
        p = self._proc
        self._proc = None
        self._q = None
        self._reader = None
        if p is not None:
            try:
                if p.poll() is None:
                    p.kill()
                    p.wait(timeout=1.5)
            except Exception:
                pass
            for stream in (p.stdin, p.stdout):
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass

    def shutdown(self):
        with self._lock:
            p = self._proc
            if p is not None and p.poll() is None and p.stdin is not None:
                try:
                    p.stdin.write('__EXIT__\n')
                    p.stdin.flush()
                    p.wait(timeout=1.0)
                except Exception:
                    pass
            self._kill_locked()

    def extract(self, full_path, thumb_path, seek=True, timeout=12.0):
        with self._lock:
            if not self._ensure_started():
                return False, 'worker_spawn_failed'
            try:
                payload = json.dumps({'src': full_path, 'dst': thumb_path, 'seek': bool(seek)}) + '\n'
                self._proc.stdin.write(payload)
                self._proc.stdin.flush()
            except Exception:
                self._kill_locked()
                return False, 'worker_pipe_broken'

            try:
                resp_str = self._q.get(timeout=timeout)
            except queue.Empty:
                self._kill_locked()
                return False, 'timeout'

            if resp_str is None:
                rc = self._proc.poll() if self._proc is not None else None
                self._kill_locked()
                return False, f'worker_crashed(exit={rc})'

            try:
                data = json.loads(resp_str)
                if data.get('ok') and os.path.exists(thumb_path) and os.path.getsize(thumb_path) > 0:
                    return True, ''
                return False, str(data.get('err') or 'decode_failed')
            except Exception:
                return False, 'bad_worker_response'


_VIDEO_WORKER_CLIENT = _VideoThumbWorkerClient()
atexit.register(_VIDEO_WORKER_CLIENT.shutdown)


def _save_pil_thumb(img, thumb_path):
    tmp_path = f'{thumb_path}.{threading.get_ident()}.tmp'
    try:
        img.thumbnail((320, 320))
        if img.mode not in ('RGB', 'L'):
            img = img.convert('RGB')
        img.save(tmp_path, 'JPEG', quality=80, optimize=True)
        os.replace(tmp_path, thumb_path)
        return thumb_path
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return None


def make_video_thumb(full_path, thumb_path):
    # 1. Prefer ffmpeg CLI if available (isolated native process, broadest codec support)
    ffmpeg_bin = shutil.which('ffmpeg')
    if ffmpeg_bin:
        tmp_path = f'{thumb_path}.{threading.get_ident()}.tmp.jpg'
        run_kwargs = {'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL, 'timeout': 10}
        if os.name == 'nt':
            run_kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)
        for seek_ts in ('00:00:01', '00:00:00'):
            try:
                subprocess.run(
                    [ffmpeg_bin, '-y', '-ss', seek_ts, '-i', full_path, '-vframes', '1',
                     '-vf', 'scale=320:320:force_original_aspect_ratio=decrease', tmp_path],
                    **run_kwargs
                )
                if os.path.exists(tmp_path) and os.path.getsize(tmp_path) > 0:
                    os.replace(tmp_path, thumb_path)
                    return thumb_path
            except Exception:
                pass
            finally:
                if os.path.exists(tmp_path):
                    try:
                        os.remove(tmp_path)
                    except OSError:
                        pass

    # 2. Isolated single-threaded OpenCV child process (crash/segfault safe)
    if HAS_CV2:
        ok, err = _VIDEO_WORKER_CLIENT.extract(full_path, thumb_path, seek=True, timeout=12.0)
        if ok:
            return thumb_path
        # If seeking crashed or timed out the worker, retry once in safe frame-0 mode
        if err.startswith('worker_crashed') or err in ('timeout', 'worker_pipe_broken'):
            ok2, err2 = _VIDEO_WORKER_CLIENT.extract(full_path, thumb_path, seek=False, timeout=12.0)
            if ok2:
                return thumb_path
            _log_video_thumb_error(full_path, f'{err}; safe_retry={err2}')
        elif err:
            _log_video_thumb_error(full_path, err)

    return None



def extract_pdf_text(full_path, max_pages=6, max_chars=4000, max_mb=100):
    if not HAS_PYPDF or not full_path or not os.path.isfile(full_path):
        return ''
    try:
        if max_mb > 0 and os.path.getsize(full_path) > max_mb * 1024 * 1024:
            return ''
    except OSError:
        return ''
    try:
        reader = PdfReader(full_path)
        parts = []
        total = 0
        for page in reader.pages[:max_pages]:
            txt = (page.extract_text() or '').strip()
            if txt:
                parts.append(txt)
                total += len(txt)
                if total >= max_chars:
                    break
        return '\n'.join(parts)[:max_chars]
    except Exception:
        return ''


def make_pdf_thumb(full_path, thumb_path):
    if HAS_PDFIUM and full_path and os.path.isfile(full_path):
        try:
            doc = pdfium.PdfDocument(full_path)
            if len(doc) > 0:
                page = doc[0]
                bitmap = page.render(scale=0.6)
                pil_img = bitmap.to_pil()
                doc.close()
                return _save_pil_thumb(pil_img, thumb_path)
            doc.close()
        except Exception:
            pass
    return None


def tags_from_text(text):
    if not text:
        return set()
    t = text.lower()
    out = set()
    if any(k in t for k in ('aadhaar', 'aadhar', 'uidai', 'unique identification authority')):
        out.update(('id_document', 'document', 'id:aadhaar'))
    if any(k in t for k in ('permanent account number', 'income tax department', 'pan card')):
        out.update(('id_document', 'document', 'id:pan'))
    if any(k in t for k in ('driving licence', 'driving license', 'motor vehicles', 'transport department')):
        out.update(('id_document', 'document', 'id:license'))
    if any(k in t for k in ('republic of india', 'passport no', 'date of expiry')):
        out.update(('id_document', 'document', 'id:passport'))
    if any(k in t for k in ('election commission', 'elector photo identity')):
        out.update(('id_document', 'document', 'id:voter_id'))
    if any(k in t for k in ('invoice', 'receipt', 'statement', 'account number', 'total amount', 'gstin', 'bill date', 'balance')):
        out.add('document')
    return out


def ensure_thumb_file(file_id, full_path):
    tpath = thumb_path_for(file_id)
    if os.path.exists(tpath):
        return tpath
    fpath = thumb_fail_path_for(file_id)
    if os.path.exists(fpath):
        return None
    if not full_path or not os.path.isfile(full_path):
        return None
    ext = os.path.splitext(full_path)[1].lstrip('.').lower()
    sem = HDD_SEM if HDD_MODE else THUMB_SEM
    if ext in VIDEO_EXTS:
        with VIDEO_THUMB_LOCK:
            if os.path.exists(tpath):
                return tpath
            if os.path.exists(fpath):
                return None
            with sem:
                res = make_video_thumb(full_path, tpath)
            if not res:
                try:
                    with open(fpath, 'w', encoding='utf-8') as ff:
                        ff.write(full_path)
                except OSError:
                    pass
            return res
    if ext in PDF_EXTS:
        with sem:
            if os.path.exists(tpath):
                return tpath
            if os.path.exists(fpath):
                return None
            res = make_pdf_thumb(full_path, tpath)
            if not res:
                try:
                    with open(fpath, 'w', encoding='utf-8') as ff:
                        ff.write(full_path)
                except OSError:
                    pass
            return res
    if ext not in IMAGE_EXTS:
        return None
    try:
        with sem:
            if os.path.exists(tpath):
                return tpath
            img = _open_pil_scaled(full_path, 320)
            return _save_pil_thumb(img, tpath)
    except Exception:
        return None


def open_in_explorer(full_path):
    if not full_path:
        return
    norm = os.path.normpath(full_path)
    if os.path.isfile(norm):
        subprocess.Popen(['explorer', '/select,', norm])
    elif os.path.isdir(norm):
        subprocess.Popen(['explorer', norm])


# ==================== OFFLINE GEONAMES RESOLVER ====================
def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    rad = math.pi / 180.0
    dlat = (lat2 - lat1) * rad
    dlon = (lon2 - lon1) * rad
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1 * rad) * math.cos(lat2 * rad) * math.sin(dlon / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


class OfflineGeoIndex:
    def __init__(self):
        self.grid = {}
        self.admin1 = {}
        self.city_count = 0

    def is_loaded(self):
        return self.city_count > 0

    def load_from_disk(self):
        if not os.path.exists(CITIES_PATH):
            self.grid = {}
            self.admin1 = {}
            self.city_count = 0
            return False
        try:
            with open(CITIES_PATH, 'r', encoding='utf-8') as f:
                cities = json.load(f)
            admin1_raw = []
            if os.path.exists(ADMIN1_PATH):
                with open(ADMIN1_PATH, 'r', encoding='utf-8') as f:
                    admin1_raw = json.load(f)
            self.admin1 = {}
            if isinstance(admin1_raw, list):
                for a in admin1_raw:
                    if isinstance(a, dict) and a.get('code') and a.get('name'):
                        self.admin1[a['code']] = a['name']
            elif isinstance(admin1_raw, dict):
                for k, v in admin1_raw.items():
                    self.admin1[k] = v if isinstance(v, str) else v.get('name', '')

            grid = {}
            cnt = 0
            for c in cities:
                try:
                    lat = float(c['lat'])
                    lon = float(c.get('lng', c.get('lon')))
                except Exception:
                    continue
                key = (math.floor(lat), math.floor(lon))
                a1_code = f"{c.get('country', '')}.{c.get('admin1', '')}" if c.get('admin1') else ''
                grid.setdefault(key, []).append((c.get('name', ''), lat, lon, c.get('country', ''), a1_code))
                cnt += 1
            self.grid = grid
            self.city_count = cnt
            return cnt > 0
        except Exception:
            return False

    def resolve(self, lat, lon):
        if not self.city_count or lat is None or lon is None:
            return None
        glat, glon = math.floor(lat), math.floor(lon)
        best = None
        best_dist = 1e9
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                for entry in self.grid.get((glat + dy, glon + dx), ()):
                    d = haversine_km(lat, lon, entry[1], entry[2])
                    if d < best_dist:
                        best_dist = d
                        best = entry
        if not best or best_dist > 120.0:
            return None
        city, _, _, cc, a1_code = best
        state_name = self.admin1.get(a1_code, '')
        return {
            'city': city,
            'state': state_name,
            'country': country_full_name(cc),
            'label': ', '.join(x for x in (city, state_name, country_full_name(cc)) if x)
        }


GEO_INDEX = OfflineGeoIndex()


# ==================== SQLITE LAYER ====================
def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL;')
    conn.execute('PRAGMA synchronous=NORMAL;')
    conn.execute('PRAGMA cache_size=-65536;')
    conn.execute('PRAGMA temp_store=MEMORY;')
    return conn


def init_db():
    with get_db() as conn:
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS roots (
                rootId TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                path TEXT NOT NULL UNIQUE,
                addedAt INTEGER,
                lastScannedAt INTEGER,
                selectedSubfolders TEXT DEFAULT NULL
            );
            CREATE TABLE IF NOT EXISTS files (
                id TEXT PRIMARY KEY,
                rootId TEXT NOT NULL,
                relPath TEXT NOT NULL,
                name TEXT NOT NULL,
                folder TEXT NOT NULL,
                ext TEXT NOT NULL,
                type TEXT NOT NULL,
                size INTEGER,
                lastModified INTEGER,
                dateTaken INTEGER,
                camera TEXT,
                width INTEGER DEFAULT 0,
                height INTEGER DEFAULT 0,
                trashed INTEGER DEFAULT 0,
                trashPath TEXT,
                fav INTEGER DEFAULT 0,
                tags TEXT DEFAULT '[]',
                albums TEXT DEFAULT '[]',
                notes TEXT DEFAULT '',
                dateSource TEXT DEFAULT 'mtime',
                sha256 TEXT,
                lat REAL,
                lon REAL,
                placeCity TEXT DEFAULT '',
                placeState TEXT DEFAULT '',
                placeCountry TEXT DEFAULT '',
                faceScanned INTEGER DEFAULT 0,
                thingsScanned INTEGER DEFAULT 0,
                docScanned INTEGER DEFAULT 0,
                ocrText TEXT DEFAULT '',
                ocrScanned INTEGER DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS albums (
                albumId TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                createdAt INTEGER
            );
            CREATE TABLE IF NOT EXISTS date_albums (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                startMonth INTEGER NOT NULL,
                startDay INTEGER NOT NULL,
                endMonth INTEGER NOT NULL,
                endDay INTEGER NOT NULL,
                everyYear INTEGER DEFAULT 1,
                yearFrom INTEGER DEFAULT 0,
                yearTo INTEGER DEFAULT 0,
                excludedIds TEXT DEFAULT '[]',
                createdAt INTEGER
            );
            CREATE TABLE IF NOT EXISTS people (
                personId TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                coverFaceId TEXT,
                categories TEXT DEFAULT '[]',
                dob TEXT DEFAULT '',
                ignored INTEGER DEFAULT 0,
                createdAt INTEGER
            );
            CREATE TABLE IF NOT EXISTS faces (
                faceId TEXT PRIMARY KEY,
                fileId TEXT NOT NULL,
                personId TEXT,
                embedding TEXT,
                thumbPath TEXT,
                score REAL DEFAULT 0.5,
                ignored INTEGER DEFAULT 0,
                confirmed INTEGER DEFAULT 1,
                rejectedPids TEXT DEFAULT '[]',
                bbox TEXT DEFAULT '',
                createdAt INTEGER
            );
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_files_root ON files(rootId);
            CREATE INDEX IF NOT EXISTS idx_files_date ON files(dateTaken DESC);
            CREATE INDEX IF NOT EXISTS idx_files_trashed ON files(trashed);
            CREATE INDEX IF NOT EXISTS idx_faces_person ON faces(personId);
            CREATE INDEX IF NOT EXISTS idx_faces_file ON faces(fileId);
            CREATE INDEX IF NOT EXISTS idx_faces_pid_ign_conf ON faces(personId, ignored, confirmed);
            CREATE INDEX IF NOT EXISTS idx_files_trashed_type ON files(trashed, type);
            CREATE INDEX IF NOT EXISTS idx_files_trashed_date ON files(trashed, dateTaken DESC);
            CREATE TABLE IF NOT EXISTS file_albums (
                fileId TEXT NOT NULL,
                albumId TEXT NOT NULL,
                PRIMARY KEY (fileId, albumId)
            );
            CREATE INDEX IF NOT EXISTS idx_fa_album ON file_albums(albumId);
            CREATE TABLE IF NOT EXISTS file_tags (
                fileId TEXT NOT NULL,
                tag TEXT NOT NULL,
                PRIMARY KEY (fileId, tag)
            );
            CREATE INDEX IF NOT EXISTS idx_ft_tag ON file_tags(tag);
        ''')
        cols = {r['name'] for r in conn.execute('PRAGMA table_info(files)').fetchall()}
        migrations = [
            ('trashPath', 'TEXT'),
            ('fav', 'INTEGER DEFAULT 0'),
            ('tags', "TEXT DEFAULT '[]'"),
            ('albums', "TEXT DEFAULT '[]'"),
            ('notes', "TEXT DEFAULT ''"),
            ('dateSource', "TEXT DEFAULT 'mtime'"),
            ('sha256', 'TEXT'),
            ('lat', 'REAL'),
            ('lon', 'REAL'),
            ('placeCity', "TEXT DEFAULT ''"),
            ('placeState', "TEXT DEFAULT ''"),
            ('placeCountry', "TEXT DEFAULT ''"),
            ('faceScanned', 'INTEGER DEFAULT 0'),
            ('thingsScanned', 'INTEGER DEFAULT 0'),
            ('docScanned', 'INTEGER DEFAULT 0'),
            ('ocrText', "TEXT DEFAULT ''"),
            ('ocrScanned', 'INTEGER DEFAULT 0'),
        ]
        for col, col_def in migrations:
            if col not in cols:
                conn.execute(f'ALTER TABLE files ADD COLUMN {col} {col_def}')
        pcols = {r['name'] for r in conn.execute('PRAGMA table_info(people)').fetchall()}
        if 'categories' not in pcols:
            conn.execute("ALTER TABLE people ADD COLUMN categories TEXT DEFAULT '[]'")
        if 'dob' not in pcols:
            conn.execute("ALTER TABLE people ADD COLUMN dob TEXT DEFAULT ''")
        rcols = {r['name'] for r in conn.execute('PRAGMA table_info(roots)').fetchall()}
        if 'selectedSubfolders' not in rcols:
            conn.execute("ALTER TABLE roots ADD COLUMN selectedSubfolders TEXT DEFAULT NULL")
        fcols = {r['name'] for r in conn.execute('PRAGMA table_info(faces)').fetchall()}
        if 'confirmed' not in fcols:
            conn.execute("ALTER TABLE faces ADD COLUMN confirmed INTEGER DEFAULT 1")
        if 'rejectedPids' not in fcols:
            conn.execute("ALTER TABLE faces ADD COLUMN rejectedPids TEXT DEFAULT '[]'")
        if 'bbox' not in fcols:
            conn.execute("ALTER TABLE faces ADD COLUMN bbox TEXT DEFAULT ''")
        f_cols_check = {r['name'] for r in conn.execute('PRAGMA table_info(files)').fetchall()}
        if 'editRecipe' not in f_cols_check:
            conn.execute("ALTER TABLE files ADD COLUMN editRecipe TEXT DEFAULT '{}'")
        if 'mmdd' not in f_cols_check:
            conn.execute("ALTER TABLE files ADD COLUMN mmdd INTEGER DEFAULT 0")
        if 'yr' not in f_cols_check:
            conn.execute("ALTER TABLE files ADD COLUMN yr INTEGER DEFAULT 0")
        conn.execute('CREATE INDEX IF NOT EXISTS idx_files_mmdd ON files(trashed, mmdd, yr)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_files_place ON files(trashed, placeCity)')
        try:
            conn.execute('''
                CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(
                    fileId UNINDEXED,
                    name,
                    folder,
                    placeCity,
                    camera,
                    notes,
                    ocrText,
                    tags,
                    tokenize='unicode61'
                )
            ''')
        except Exception:
            pass


class AsyncDbWriter:
    '''Single FIFO background thread for non-blocking SQLite writes (optimistic UI for People actions).
    Guarantees strict write ordering, zero UI wait, and clean flush on shutdown or Undo.'''
    def __init__(self):
        self._q = queue.Queue()
        self._thread = threading.Thread(target=self._run, name='PhotoShelfDbWriter', daemon=True)
        self._thread.start()

    def enqueue(self, ops):
        '''ops: list of (sql, params, is_many) executed together in one atomic SQLite transaction.'''
        if ops:
            self._q.put(list(ops))

    def flush(self, timeout=5.0):
        done_ev = threading.Event()
        self._q.put(done_ev)
        done_ev.wait(timeout=timeout)

    def shutdown(self):
        self._q.put(None)
        self._thread.join(timeout=3.0)

    def _run(self):
        while True:
            item = self._q.get()
            if item is None:
                self._q.task_done()
                break
            if isinstance(item, threading.Event):
                item.set()
                self._q.task_done()
                continue
            try:
                with get_db() as conn:
                    for sql, params, is_many in item:
                        if is_many:
                            conn.executemany(sql, params)
                        else:
                            conn.execute(sql, params)
            except Exception:
                pass
            finally:
                self._q.task_done()


def sync_file_tags(conn, id_tags_pairs):
    '''Keep file_tags index table in sync whenever files.tags is written by scanners or AI workers.'''
    if not id_tags_pairs:
        return
    ids = [(fid,) for fid, _ in id_tags_pairs]
    conn.executemany('DELETE FROM file_tags WHERE fileId = ?', ids)
    rows = []
    for fid, tags_val in id_tags_pairs:
        if not tags_val or tags_val == '[]':
            continue
        for tg in parse_json_list(tags_val):
            if tg:
                rows.append((fid, tg))
    if rows:
        conn.executemany('INSERT OR IGNORE INTO file_tags (fileId, tag) VALUES (?, ?)', rows)


def sync_fts_for_ids(conn, file_ids):
    '''Keep FTS5 search index in sync for specific file IDs after edits.'''
    if not file_ids:
        return
    try:
        ids = list(dict.fromkeys(file_ids))
        conn.executemany('DELETE FROM files_fts WHERE fileId = ?', [(fid,) for fid in ids])
        qm = ','.join('?' for _ in ids)
        conn.execute(f'''
            INSERT INTO files_fts (fileId, name, folder, placeCity, camera, notes, ocrText, tags)
            SELECT id, COALESCE(name,''), COALESCE(folder,''), COALESCE(placeCity,''),
                   COALESCE(camera,''), COALESCE(notes,''), COALESCE(ocrText,''), COALESCE(tags,'')
            FROM files WHERE id IN ({qm})
        ''', tuple(ids))
    except Exception:
        pass


# ==================== FAST ASYNC THUMBNAIL CACHE ====================
class ThumbSignals(QObject):
    loaded = Signal(str, QImage)


class ThumbTask(QRunnable):
    def __init__(self, file_id, full_path, signals):
        super().__init__()
        self.file_id = file_id
        self.full_path = full_path
        self.signals = signals

    def run(self):
        tpath = ensure_thumb_file(self.file_id, self.full_path)
        if not tpath:
            return
        img = QImage(tpath)
        if not img.isNull():
            w, h = img.width(), img.height()
            side = min(w, h)
            if side > 0 and w != h:
                img = img.copy((w - side) // 2, (h - side) // 2, side, side)
            if img.width() > 260:
                img = img.scaled(260, 260, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            self.signals.loaded.emit(self.file_id, img)


class ThumbCache(QObject):
    ready = Signal(str)

    def __init__(self, max_items=1200):
        super().__init__()
        self.max_items = max_items
        self._cache = OrderedDict()
        self._pending = set()
        self._seq = 0
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(4)
        self._signals = ThumbSignals()
        self._signals.loaded.connect(self._on_loaded)

    def get(self, file_id, full_path):
        pm = self._cache.get(file_id)
        if pm is not None:
            self._cache.move_to_end(file_id)
            return pm
        if file_id not in self._pending:
            if len(self._pending) > 96:
                self._pool.clear()
                self._pending.clear()
            self._pending.add(file_id)
            self._seq += 1
            self._pool.start(ThumbTask(file_id, full_path, self._signals), self._seq)
        return None

    @Slot(str, QImage)
    def _on_loaded(self, file_id, qimg):
        self._pending.discard(file_id)
        pm = QPixmap.fromImage(qimg)
        if pm.isNull():
            return
        self._cache[file_id] = pm
        self._cache.move_to_end(file_id)
        while len(self._cache) > self.max_items:
            self._cache.popitem(last=False)
        self.ready.emit(file_id)

    def set_hdd_mode(self, enabled):
        self._pool.setMaxThreadCount(1 if enabled else 4)

    def has(self, file_id):
        return file_id in self._cache

    @Slot(str, QImage)
    def put_preloaded(self, file_id, qimg):
        if file_id in self._cache or qimg.isNull():
            return
        pm = QPixmap.fromImage(qimg)
        if pm.isNull():
            return
        self._cache[file_id] = pm
        while len(self._cache) > self.max_items:
            self._cache.popitem(last=False)

    def clear_pending(self):
        self._pool.clear()
        self._pending.clear()

    def reset(self):
        self.clear_pending()
        self._pool.waitForDone(1500)
        self._cache.clear()


class FaceThumbSignals(QObject):
    loaded = Signal(str, QImage)


def auto_lighten_dark_qimage(qimg):
    '''Automatically lift shadows/brightness on dark face thumbnails without washing out well-lit faces.'''
    if qimg is None or qimg.isNull() or np is None:
        return qimg
    try:
        argb = qimg.convertToFormat(QImage.Format.Format_ARGB32)
        h, w = argb.height(), argb.width()
        arr = np.frombuffer(argb.constBits(), dtype=np.uint8).reshape((h, w, 4))
        lum = 0.114 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.299 * arr[:, :, 2]
        mean_lum = float(lum.mean())
        if mean_lum >= 96.0:
            return qimg
        # Smooth gamma lift proportional to how dark the face is (gamma 0.48..0.85)
        gamma = max(0.48, min(0.85, 0.45 + (mean_lum / 96.0) * 0.40))
        lut = np.clip(((np.arange(256, dtype=np.float32) / 255.0) ** gamma) * 255.0, 0, 255).astype(np.uint8)
        out_arr = arr.copy()
        out_arr[:, :, 0] = lut[arr[:, :, 0]]
        out_arr[:, :, 1] = lut[arr[:, :, 1]]
        out_arr[:, :, 2] = lut[arr[:, :, 2]]
        return QImage(out_arr.tobytes(), w, h, w * 4, QImage.Format.Format_ARGB32).copy()
    except Exception:
        return qimg


class FaceThumbTask(QRunnable):
    def __init__(self, key, img_path, circle, size, signals):
        super().__init__()
        self.key = key
        self.img_path = img_path
        self.circle = circle
        self.size = size
        self.signals = signals

    def run(self):
        if not self.img_path or not os.path.exists(self.img_path):
            return
        img = QImage(self.img_path)
        if img.isNull():
            return
        w, h = img.width(), img.height()
        side = min(w, h)
        if side > 0 and w != h:
            img = img.copy((w - side) // 2, (h - side) // 2, side, side)
        if img.width() != self.size:
            img = img.scaled(self.size, self.size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        img = auto_lighten_dark_qimage(img)
        self.signals.loaded.emit(self.key, img)


class FaceThumbCache(QObject):
    ready = Signal(str)

    def __init__(self, max_items=2400):
        super().__init__()
        self.max_items = max_items
        self._cache = OrderedDict()
        self._pending = set()
        self._seq = 0
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(4)
        self._signals = FaceThumbSignals()
        self._signals.loaded.connect(self._on_loaded)

    def get(self, face_id, img_path, size=180):
        key = f'{face_id}:{size}'
        pm = self._cache.get(key)
        if pm is not None:
            self._cache.move_to_end(key)
            return pm
        if key not in self._pending and img_path:
            if len(self._pending) > 120:
                self._pool.clear()
                self._pending.clear()
            self._pending.add(key)
            self._seq += 1
            self._pool.start(FaceThumbTask(key, img_path, False, size, self._signals), self._seq)
        return None

    def has(self, face_id, size=180):
        return f'{face_id}:{size}' in self._cache

    @Slot(str, QImage)
    def put_preloaded(self, key, qimg):
        if key in self._cache or qimg.isNull():
            return
        pm = QPixmap.fromImage(qimg)
        if pm.isNull():
            return
        self._cache[key] = pm
        while len(self._cache) > self.max_items:
            self._cache.popitem(last=False)

    def clear_pending(self):
        self._pool.clear()
        self._pending.clear()

    @Slot(str, QImage)
    def _on_loaded(self, key, qimg):
        self._pending.discard(key)
        pm = QPixmap.fromImage(qimg)
        if pm.isNull():
            return
        self._cache[key] = pm
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_items:
            self._cache.popitem(last=False)
        self.ready.emit(key)

    def reset(self):
        self._pool.clear()
        self._pending.clear()
        self._pool.waitForDone(1000)
        self._cache.clear()


class CollageSignals(QObject):
    loaded = Signal(str, QImage)


class CollageTask(QRunnable):
    def __init__(self, key, paths, width, height, signals):
        super().__init__()
        self.key = key
        self.paths = list(paths)
        self.width = width
        self.height = height
        self.signals = signals

    def run(self):
        img = QImage(self.width, self.height, QImage.Format.Format_ARGB32)
        img.fill(QColor('#1f242e'))
        picks = [p for p in self.paths if p and os.path.exists(p)][:4]
        if picks:
            p = QPainter(img)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
            if len(picks) == 1:
                src = QImage(picks[0])
                if not src.isNull():
                    sc = src.scaled(self.width, self.height, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                    cx = max(0, (sc.width() - self.width) // 2)
                    cy = max(0, (sc.height() - self.height) // 2)
                    p.drawImage(0, 0, sc, cx, cy, self.width, self.height)
            else:
                hw, hh = self.width // 2 - 1, self.height // 2 - 1
                coords = [(0, 0), (hw + 2, 0), (0, hh + 2), (hw + 2, hh + 2)]
                for idx, tp in enumerate(picks):
                    src = QImage(tp)
                    if not src.isNull():
                        x, y = coords[idx]
                        sc = src.scaled(hw, hh, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                        cx = max(0, (sc.width() - hw) // 2)
                        cy = max(0, (sc.height() - hh) // 2)
                        p.drawImage(x, y, sc, cx, cy, hw, hh)
            p.end()
        self.signals.loaded.emit(self.key, img)


class CollageCache(QObject):
    def __init__(self, max_items=400):
        super().__init__()
        self.max_items = max_items
        self._cache = OrderedDict()
        self._targets = {}
        self._pool = QThreadPool()
        self._pool.setMaxThreadCount(3)
        self._signals = CollageSignals()
        self._signals.loaded.connect(self._on_loaded)

    def bind(self, label_widget, file_ids, width=218, height=136):
        picks = [thumb_path_for(fid) for fid in file_ids[:4]]
        key = f'{width}x{height}:' + '|'.join(picks)
        pm = self._cache.get(key)
        if pm is not None:
            self._cache.move_to_end(key)
            label_widget.setPixmap(pm)
            return
        placeholder = QPixmap(width, height)
        placeholder.fill(QColor('#1f242e'))
        label_widget.setPixmap(placeholder)
        already = key in self._targets
        self._targets.setdefault(key, []).append(label_widget)
        if not already:
            self._pool.start(CollageTask(key, picks, width, height, self._signals))

    @Slot(str, QImage)
    def _on_loaded(self, key, qimg):
        targets = self._targets.pop(key, [])
        pm = QPixmap.fromImage(qimg)
        if pm.isNull():
            return
        self._cache[key] = pm
        self._cache.move_to_end(key)
        while len(self._cache) > self.max_items:
            self._cache.popitem(last=False)
        for lbl in targets:
            try:
                lbl.setPixmap(pm)
            except RuntimeError:
                pass

    def clear(self):
        self._pool.clear()
        self._targets.clear()
        self._cache.clear()


# ==================== BACKGROUND WORKERS ====================
class StartupLoadWorker(QThread):
    progress = Signal(str, int)
    loaded = Signal(dict)

    def run(self):
        self.progress.emit('Opening library database...', 8)
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.execute('PRAGMA journal_mode=WAL;')
        conn.execute('PRAGMA synchronous=NORMAL;')
        conn.execute('PRAGMA cache_size=-65536;')
        conn.execute('PRAGMA temp_store=MEMORY;')

        try:
            self.progress.emit('Loading folders & settings...', 15)
            conn.row_factory = sqlite3.Row
            roots = [dict(r) for r in conn.execute('SELECT * FROM roots ORDER BY addedAt ASC').fetchall()]
            albums = [dict(a) for a in conn.execute('SELECT * FROM albums ORDER BY name ASC').fetchall()]
            date_albums = [dict(da) for da in conn.execute('SELECT * FROM date_albums ORDER BY createdAt DESC').fetchall()]
            people = [dict(p) for p in conn.execute('SELECT * FROM people ORDER BY name ASC').fetchall()]
            smap = {r['key']: r['value'] for r in conn.execute('SELECT key, value FROM settings').fetchall()}

            # One-time fast backfill for Phase 1 SQLite indexes (file_albums, file_tags, mmdd/yr)
            if smap.get('phase1_idx_v1') != '1':
                self.progress.emit('Building fast album/tag/date indexes (one-time)...', 20)
                fa_rows = []
                ft_rows = []
                md_rows = []
                for fid, dt_ms, tags_raw, albs_raw in conn.execute('SELECT id, dateTaken, tags, albums FROM files').fetchall():
                    if dt_ms:
                        ymd = ts_ms_to_ymd(dt_ms)
                        if ymd:
                            md_rows.append((ymd[1] * 100 + ymd[2], ymd[0], fid))
                    if albs_raw and albs_raw != '[]':
                        for aid in parse_json_list(albs_raw):
                            if aid:
                                fa_rows.append((fid, aid))
                    if tags_raw and tags_raw != '[]':
                        for tg in parse_json_list(tags_raw):
                            if tg:
                                ft_rows.append((fid, tg))
                if fa_rows:
                    conn.executemany('INSERT OR IGNORE INTO file_albums (fileId, albumId) VALUES (?, ?)', fa_rows)
                if ft_rows:
                    conn.executemany('INSERT OR IGNORE INTO file_tags (fileId, tag) VALUES (?, ?)', ft_rows)
                if md_rows:
                    conn.executemany('UPDATE files SET mmdd = ?, yr = ? WHERE id = ?', md_rows)
                conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('phase1_idx_v1', '1')")
                conn.commit()
                smap['phase1_idx_v1'] = '1'

            # One-time fast backfill for Phase 3 FTS5 global search index
            if smap.get('phase3_fts_v1') != '1':
                self.progress.emit('Building global search index (one-time)...', 24)
                try:
                    conn.execute('DELETE FROM files_fts')
                    conn.execute('''
                        INSERT INTO files_fts (fileId, name, folder, placeCity, camera, notes, ocrText, tags)
                        SELECT id, COALESCE(name,''), COALESCE(folder,''), COALESCE(placeCity,''),
                               COALESCE(camera,''), COALESCE(notes,''), COALESCE(ocrText,''), COALESCE(tags,'')
                        FROM files
                    ''')
                    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('phase3_fts_v1', '1')")
                    conn.commit()
                    smap['phase3_fts_v1'] = '1'
                except Exception:
                    pass

            roots_by_id = {}
            for d in roots:
                d['status'] = 'connected' if os.path.isdir(d['path']) else 'missing'
                d['selectedSubfolders'] = parse_selected_subfolders(d.get('selectedSubfolders'))
                roots_by_id[d['rootId']] = d

            # Fast indexed startup: load only the latest 800 items using idx_files_trashed_date
            self.progress.emit('Loading recent media...', 28)
            conn.row_factory = None
            cur = conn.execute(
                'SELECT * FROM files WHERE trashed = 0 ORDER BY dateTaken DESC LIMIT 800'
            )
            col_names = [d[0] for d in cur.description]
            col_idx = {c: i for i, c in enumerate(col_names)}
            idx_id = col_idx['id']
            idx_fav = col_idx.get('fav')
            idx_tr = col_idx.get('trashed')
            idx_tags = col_idx.get('tags')
            idx_albs = col_idx.get('albums')
            raw_files = cur.fetchall()
            total_f = len(raw_files)
            cutoff_ts = int(raw_files[-1][col_idx['dateTaken']] or 0) if raw_files else 0

            # One-time fast repair for yr/mmdd and file_tags (never re-scans entire DB on subsequent launches)
            if smap.get('phase1_repairs_v2') != '1':
                fix_md = []
                for fid, dt_ms in conn.execute(
                    'SELECT id, dateTaken FROM files WHERE dateTaken > 0 AND (yr = 0 OR yr IS NULL OR mmdd = 0 OR mmdd IS NULL)'
                ).fetchall():
                    ymd = ts_ms_to_ymd(dt_ms)
                    if ymd:
                        fix_md.append((ymd[1] * 100 + ymd[2], ymd[0], fid))
                if fix_md:
                    conn.executemany('UPDATE files SET mmdd = ?, yr = ? WHERE id = ?', fix_md)
                missing_ft = conn.execute(
                    "SELECT id, tags FROM files WHERE tags IS NOT NULL AND tags != '' AND tags != '[]' "
                    "AND id NOT IN (SELECT DISTINCT fileId FROM file_tags)"
                ).fetchall()
                if missing_ft:
                    sync_file_tags(conn, [(r[0], r[1]) for r in missing_ft])
                conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('phase1_repairs_v2', '1')")
                conn.commit()
                smap['phase1_repairs_v2'] = '1'

            # Compute TRUE library-wide counts via indexed queries (zero full-table text LIKE scans)
            active_cnt = int((conn.execute('SELECT COUNT(*) FROM files WHERE trashed = 0').fetchone() or (0,))[0] or 0)
            trashed_cnt = int((conn.execute('SELECT COUNT(*) FROM files WHERE trashed = 1').fetchone() or (0,))[0] or 0)
            fav_cnt = int((conn.execute('SELECT COUNT(*) FROM files WHERE trashed = 0 AND fav = 1').fetchone() or (0,))[0] or 0)
            doc_cnt = int((conn.execute(
                "SELECT COUNT(DISTINCT ft.fileId) FROM file_tags ft "
                "JOIN files f ON f.id = ft.fileId AND f.trashed = 0 "
                "WHERE ft.tag IN ('document', 'id_document', 'screenshot', 'pdf')"
            ).fetchone() or (0,))[0] or 0)
            place_cnt = int((conn.execute(
                "SELECT COUNT(DISTINCT placeCity) FROM files WHERE trashed = 0 AND placeCity != ''"
            ).fetchone() or (0,))[0] or 0)
            root_counts = {
                r[0]: int(r[1] or 0)
                for r in conn.execute('SELECT rootId, COUNT(*) FROM files WHERE trashed = 0 GROUP BY rootId').fetchall()
            }
            older_cnt = max(0, active_cnt - total_f)
            db_counts = {
                'active': active_cnt,
                'trashed': trashed_cnt,
                'fav': fav_cnt,
                'documents': doc_cnt,
                'places': place_cnt,
                'by_root': root_counts,
            }

            skel_rows = conn.execute('''
                SELECT COALESCE(yr, 0) AS y, COALESCE(mmdd / 100, 0) AS m, COUNT(*) AS c
                FROM files
                WHERE trashed = 0 AND id NOT IN (SELECT fileId FROM file_albums WHERE albumId = ?)
                GROUP BY y, m
                ORDER BY y DESC, m DESC
            ''', (HIDDEN_ALBUM_ID,)).fetchall()
            timeline_skeleton = [{'yr': int(r[0] or 0), 'mo': int(r[1] or 0), 'count': int(r[2] or 0)} for r in skel_rows]
            place_facets = [
                (r[0], int(r[1] or 0))
                for r in conn.execute("SELECT placeCity, COUNT(*) FROM files WHERE trashed = 0 AND placeCity != '' GROUP BY placeCity ORDER BY COUNT(*) DESC, placeCity ASC").fetchall()
            ]
            camera_facets = [
                (r[0], int(r[1] or 0))
                for r in conn.execute("SELECT camera, COUNT(*) FROM files WHERE trashed = 0 AND COALESCE(camera, '') != '' GROUP BY camera ORDER BY COUNT(*) DESC, camera ASC").fetchall()
            ]
            db_facets = {'places': place_facets, 'cameras': camera_facets}
            self.progress.emit(f'Preparing {fmt_num(total_f)} recent items...', 55)

            files_by_id = {}
            n_cols = len(col_names)
            for row in raw_files:
                d = {col_names[j]: row[j] for j in range(n_cols)}
                if idx_fav is not None:
                    d['fav'] = bool(row[idx_fav])
                if idx_tr is not None:
                    d['trashed'] = bool(row[idx_tr])
                if idx_tags is not None:
                    tv = row[idx_tags]
                    d['tags'] = [] if (not tv or tv == '[]') else parse_json_list(tv)
                if idx_albs is not None:
                    av = row[idx_albs]
                    d['albums'] = [] if (not av or av == '[]') else parse_json_list(av)
                files_by_id[row[idx_id]] = d

            self.progress.emit('Loading people & face tags...', 78)
            albums_by_id = {a['albumId']: a for a in albums}
            date_albums_by_id = {}
            for dd in date_albums:
                dd['excludedIds'] = set(parse_json_list(dd.get('excludedIds')))
                date_albums_by_id[dd['id']] = dd

            people_by_id = {}
            ignored_people_by_id = {}
            for dp in people:
                dp['categories'] = parse_json_list(dp.get('categories'))
                dp['dob'] = (dp.get('dob') or '').strip()
                dp['ignored'] = bool(dp.get('ignored'))
                if dp['ignored']:
                    ignored_people_by_id[dp['personId']] = dp
                else:
                    people_by_id[dp['personId']] = dp

            face_rows = conn.execute(
                'SELECT faceId, fileId, personId, thumbPath, score, ignored, '
                'COALESCE(confirmed, 1), COALESCE(rejectedPids, "[]"), COALESCE(bbox, ""), createdAt '
                'FROM faces WHERE personId IS NOT NULL'
            ).fetchall()

            faces_by_id = {}
            faces_by_file = {}
            faces_by_person = {}
            ignored_faces_by_id = {}
            ignored_faces_by_person = {}
            for fr in face_rows:
                fid, file_id, pid, tpath, sc, ign, conf, rej_raw, bbox_raw, cat = fr
                is_ign = bool(ign)
                d = {
                    'faceId': fid, 'fileId': file_id, 'personId': pid,
                    'thumbPath': tpath, 'score': sc, 'ignored': is_ign,
                    'confirmed': bool(conf),
                    'rejectedPids': [] if (not rej_raw or rej_raw == '[]') else parse_json_list(rej_raw),
                    'bbox': bbox_raw or '',
                    'createdAt': cat,
                }
                if is_ign or (pid in ignored_people_by_id):
                    ignored_faces_by_id[fid] = d
                    if pid:
                        ignored_faces_by_person.setdefault(pid, []).append(fid)
                else:
                    faces_by_id[fid] = d
                    faces_by_file.setdefault(file_id, []).append(fid)
                    if pid:
                        faces_by_person.setdefault(pid, []).append(fid)

            self.progress.emit('Building timeline...', 95)
            self.loaded.emit({
                'roots_by_id': roots_by_id,
                'files_by_id': files_by_id,
                'albums_by_id': albums_by_id,
                'date_albums_by_id': date_albums_by_id,
                'people_by_id': people_by_id,
                'ignored_people_by_id': ignored_people_by_id,
                'faces_by_id': faces_by_id,
                'faces_by_file': faces_by_file,
                'faces_by_person': faces_by_person,
                'ignored_faces_by_id': ignored_faces_by_id,
                'ignored_faces_by_person': ignored_faces_by_person,
                'smap': smap,
                'cutoff_ts': cutoff_ts,
                'older_cnt': older_cnt,
                'db_counts': db_counts,
                'timeline_skeleton': timeline_skeleton,
                'db_facets': db_facets,
            })
        finally:
            conn.close()


class HistoryLoadWorker(QThread):
    '''Loads the next 6-month chunk (or all remaining) on demand without freezing the UI.'''
    loaded_chunk = Signal(dict, int, int)

    def __init__(self, before_ts, load_all=False):
        super().__init__()
        self.before_ts = int(before_ts or 0)
        self.load_all = bool(load_all)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.execute('PRAGMA journal_mode=WAL;')
        conn.execute('PRAGMA synchronous=NORMAL;')
        conn.execute('PRAGMA cache_size=-65536;')
        conn.execute('PRAGMA temp_store=MEMORY;')
        try:
            if self.load_all:
                new_cutoff = 0
                cur = conn.execute(
                    'SELECT * FROM files WHERE COALESCE(dateTaken, 0) < ? ORDER BY dateTaken DESC',
                    (self.before_ts,)
                )
            else:
                # Find the newest item older than before_ts, then load 6 months back from it
                nxt_row = conn.execute(
                    'SELECT MAX(dateTaken) FROM files WHERE COALESCE(dateTaken, 0) < ?',
                    (self.before_ts,)
                ).fetchone()
                if not nxt_row or nxt_row[0] is None:
                    self.loaded_chunk.emit({}, 0, 0)
                    return
                anchor_ts = int(nxt_row[0] or 0)
                new_cutoff = max(0, anchor_ts - 183 * 86400 * 1000)
                cur = conn.execute(
                    'SELECT * FROM files WHERE COALESCE(dateTaken, 0) < ? AND COALESCE(dateTaken, 0) >= ? ORDER BY dateTaken DESC',
                    (self.before_ts, new_cutoff)
                )
            col_names = [d[0] for d in cur.description]
            col_idx = {c: i for i, c in enumerate(col_names)}
            idx_id = col_idx['id']
            idx_fav = col_idx.get('fav')
            idx_tr = col_idx.get('trashed')
            idx_tags = col_idx.get('tags')
            idx_albs = col_idx.get('albums')
            n_cols = len(col_names)
            raw_rows = cur.fetchall()
            older = {}
            for row in raw_rows:
                d = {col_names[j]: row[j] for j in range(n_cols)}
                if idx_fav is not None:
                    d['fav'] = bool(row[idx_fav])
                if idx_tr is not None:
                    d['trashed'] = bool(row[idx_tr])
                if idx_tags is not None:
                    tv = row[idx_tags]
                    d['tags'] = [] if (not tv or tv == '[]') else parse_json_list(tv)
                if idx_albs is not None:
                    av = row[idx_albs]
                    d['albums'] = [] if (not av or av == '[]') else parse_json_list(av)
                older[row[idx_id]] = d

            if self.load_all:
                rem_cnt = 0
            else:
                rem_row = conn.execute(
                    'SELECT COUNT(*) FROM files WHERE COALESCE(dateTaken, 0) < ?',
                    (new_cutoff,)
                ).fetchone()
                rem_cnt = int(rem_row[0] or 0) if rem_row else 0
            if not self._cancel:
                self.loaded_chunk.emit(older, new_cutoff, rem_cnt)
        finally:
            conn.close()


class TimelineWindowWorker(QThread):
    '''Phase 2: Fetches only the visible (yr, mo) months from SQLite on demand in ~15 ms.'''
    loaded_window = Signal(dict, list)

    def __init__(self, ym_pairs):
        super().__init__()
        self.ym_pairs = [(int(y), int(m)) for (y, m) in ym_pairs]
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        if not self.ym_pairs:
            return
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.execute('PRAGMA journal_mode=WAL;')
        conn.execute('PRAGMA synchronous=NORMAL;')
        conn.execute('PRAGMA cache_size=-65536;')
        conn.execute('PRAGMA temp_store=MEMORY;')
        try:
            or_parts = []
            params = []
            for y, m in self.ym_pairs:
                or_parts.append('(COALESCE(yr, 0) = ? AND COALESCE(mmdd / 100, 0) = ?)')
                params.extend([y, m])
            sql = f"SELECT * FROM files WHERE trashed = 0 AND ({' OR '.join(or_parts)}) ORDER BY dateTaken DESC"
            cur = conn.execute(sql, tuple(params))
            col_names = [d[0] for d in cur.description]
            col_idx = {c: i for i, c in enumerate(col_names)}
            idx_id = col_idx['id']
            idx_fav = col_idx.get('fav')
            idx_tr = col_idx.get('trashed')
            idx_tags = col_idx.get('tags')
            idx_albs = col_idx.get('albums')
            n_cols = len(col_names)
            fetched = {}
            for row in cur.fetchall():
                if self._cancel:
                    return
                d = {col_names[j]: row[j] for j in range(n_cols)}
                if idx_fav is not None:
                    d['fav'] = bool(row[idx_fav])
                if idx_tr is not None:
                    d['trashed'] = bool(row[idx_tr])
                if idx_tags is not None:
                    tv = row[idx_tags]
                    d['tags'] = [] if (not tv or tv == '[]') else parse_json_list(tv)
                if idx_albs is not None:
                    av = row[idx_albs]
                    d['albums'] = [] if (not av or av == '[]') else parse_json_list(av)
                fetched[row[idx_id]] = d
            if not self._cancel:
                self.loaded_window.emit(fetched, self.ym_pairs)
        finally:
            conn.close()


class PersonFacesLoadWorker(QThread):
    '''Background worker for People right panel: hydrates files from SQLite, computes cosine match
    scores from embeddings, and pre-computes date group headers off the UI thread.'''
    loaded = Signal(str, bool, dict, dict, list, bool)  # pid, is_ignored, new_files, scores_map, ordered_fids, reset_scroll

    def __init__(self, pid, is_ignored, existing_file_ids, reset_scroll=True):
        super().__init__()
        self.pid = pid
        self.is_ignored = bool(is_ignored)
        self.existing_file_ids = set(existing_file_ids)
        self.reset_scroll = bool(reset_scroll)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.execute('PRAGMA journal_mode=WAL;')
        conn.execute('PRAGMA synchronous=NORMAL;')
        conn.execute('PRAGMA cache_size=-65536;')
        conn.execute('PRAGMA temp_store=MEMORY;')
        try:
            if self._cancel:
                return
            # 1. Fetch all non-trashed files for this person
            if self.is_ignored:
                cur = conn.execute(
                    'SELECT * FROM files WHERE trashed = 0 AND id IN (SELECT DISTINCT fileId FROM faces WHERE personId = ?)',
                    (self.pid,)
                )
            else:
                cur = conn.execute(
                    'SELECT * FROM files WHERE trashed = 0 AND id IN (SELECT DISTINCT fileId FROM faces WHERE personId = ? AND ignored = 0)',
                    (self.pid,)
                )
            col_names = [d[0] for d in cur.description]
            col_idx = {c: i for i, c in enumerate(col_names)}
            idx_id = col_idx['id']
            idx_fav = col_idx.get('fav')
            idx_tr = col_idx.get('trashed')
            idx_tags = col_idx.get('tags')
            idx_albs = col_idx.get('albums')
            idx_dt = col_idx.get('dateTaken')
            n_cols = len(col_names)

            new_files = {}
            file_dates = {}
            for row in cur.fetchall():
                if self._cancel:
                    return
                fid = row[idx_id]
                file_dates[fid] = int(row[idx_dt] or 0) if idx_dt is not None else 0
                if fid in self.existing_file_ids:
                    continue
                d = {col_names[j]: row[j] for j in range(n_cols)}
                if idx_fav is not None:
                    d['fav'] = bool(row[idx_fav])
                if idx_tr is not None:
                    d['trashed'] = bool(row[idx_tr])
                if idx_tags is not None:
                    tv = row[idx_tags]
                    d['tags'] = [] if (not tv or tv == '[]') else parse_json_list(tv)
                if idx_albs is not None:
                    av = row[idx_albs]
                    d['albums'] = [] if (not av or av == '[]') else parse_json_list(av)
                new_files[fid] = d

            if self._cancel:
                return

            # 2. Fetch faces & embeddings for this person and compute cosine match scores off the UI thread
            ign_clause = '' if self.is_ignored else ' AND ignored = 0'
            frows = conn.execute(
                f'SELECT faceId, fileId, score, COALESCE(confirmed, 1), embedding FROM faces WHERE personId = ?{ign_clause}',
                (self.pid,)
            ).fetchall()

            valid_faces = []
            vecs = {}
            conf_vecs = []
            for face_id, file_id, sc, conf, emb_raw in frows:
                if self._cancel:
                    return
                if file_id not in file_dates:
                    continue
                base_sc = float(sc or 0.5)
                valid_faces.append((face_id, file_id, base_sc, bool(conf)))
                if emb_raw and np is not None:
                    try:
                        v = np.array(json.loads(emb_raw), dtype=np.float32)
                        nrm = float(np.linalg.norm(v))
                        if nrm > 0:
                            vn = v / nrm
                            vecs[face_id] = vn
                            if conf:
                                conf_vecs.append(vn)
                    except Exception:
                        pass

            scores_map = {}
            if valid_faces and np is not None and vecs:
                ref_vecs = conf_vecs if conf_vecs else list(vecs.values())
                cent = np.mean(ref_vecs, axis=0)
                cn = float(np.linalg.norm(cent))
                if cn > 0:
                    cent = cent / cn
                for face_id, _file_id, base_sc, _conf in valid_faces:
                    v = vecs.get(face_id)
                    if v is not None:
                        sim = float(np.dot(v, cent))
                        scores_map[face_id] = max(0.0, min(1.0, sim))
                    else:
                        scores_map[face_id] = base_sc
            else:
                for face_id, _file_id, base_sc, _conf in valid_faces:
                    scores_map[face_id] = base_sc

            if self._cancel:
                return

            # 3. Sort descending by dateTaken (newest first), tie-broken by matchScore then faceId
            valid_faces.sort(
                key=lambda x: (-file_dates.get(x[1], 0), -round(scores_map.get(x[0], 0.5), 6), x[0])
            )
            ordered_fids = [x[0] for x in valid_faces]

            if not self._cancel:
                self.loaded.emit(self.pid, self.is_ignored, new_files, scores_map, ordered_fids, self.reset_scroll)
        finally:
            conn.close()


class UnnamedFacesLoadWorker(QThread):
    '''Background worker for the single Picasa-style "Unnamed People" group:
    loads all unnamed faces across all unnamed clusters, computes best Named-person Picasa suggestions,
    and orders them chronologically on a timeline (newest first).'''
    loaded = Signal(dict, dict, dict, list, bool)  # new_files, scores_map, suggest_map, ordered_fids, reset_scroll

    def __init__(self, unnamed_pids, threshold, existing_file_ids, reset_scroll=True):
        super().__init__()
        self.unnamed_pids = list(unnamed_pids or [])
        self.threshold = float(threshold or 0.38)
        self.existing_file_ids = set(existing_file_ids)
        self.reset_scroll = bool(reset_scroll)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        if not self.unnamed_pids:
            self.loaded.emit({}, {}, {}, [], self.reset_scroll)
            return
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.execute('PRAGMA journal_mode=WAL;')
        conn.execute('PRAGMA synchronous=NORMAL;')
        conn.execute('PRAGMA cache_size=-65536;')
        conn.execute('PRAGMA temp_store=MEMORY;')
        try:
            if self._cancel:
                return
            qm = ','.join('?' for _ in self.unnamed_pids)
            cur = conn.execute(
                f'SELECT * FROM files WHERE trashed = 0 AND id IN (SELECT DISTINCT fileId FROM faces WHERE ignored = 0 AND personId IN ({qm}))',
                tuple(self.unnamed_pids)
            )
            col_names = [d[0] for d in cur.description]
            col_idx = {c: i for i, c in enumerate(col_names)}
            idx_id = col_idx['id']
            idx_fav = col_idx.get('fav')
            idx_tr = col_idx.get('trashed')
            idx_tags = col_idx.get('tags')
            idx_albs = col_idx.get('albums')
            idx_dt = col_idx.get('dateTaken')
            n_cols = len(col_names)

            new_files = {}
            file_dates = {}
            for row in cur.fetchall():
                if self._cancel:
                    return
                fid = row[idx_id]
                file_dates[fid] = int(row[idx_dt] or 0) if idx_dt is not None else 0
                if fid in self.existing_file_ids:
                    continue
                d = {col_names[j]: row[j] for j in range(n_cols)}
                if idx_fav is not None:
                    d['fav'] = bool(row[idx_fav])
                if idx_tr is not None:
                    d['trashed'] = bool(row[idx_tr])
                if idx_tags is not None:
                    tv = row[idx_tags]
                    d['tags'] = [] if (not tv or tv == '[]') else parse_json_list(tv)
                if idx_albs is not None:
                    av = row[idx_albs]
                    d['albums'] = [] if (not av or av == '[]') else parse_json_list(av)
                new_files[fid] = d

            if self._cancel:
                return

            # Build Named people confirmed profiles for Picasa-style suggestions
            named_profiles = []
            used_pids_by_file = {}
            if np is not None:
                p_rows = conn.execute('SELECT personId, name, COALESCE(dob, "") FROM people WHERE ignored = 0').fetchall()
                named_meta = {}
                for pid, nm, dob_s in p_rows:
                    nm = nm or ''
                    if not (nm.startswith('Person ') and nm[7:].isdigit()):
                        named_meta[pid] = (nm, dob_to_ymd(dob_s))
                if named_meta:
                    vecs_by_pid = {}
                    for f_pid, f_file, f_conf, emb_raw in conn.execute(
                        'SELECT personId, fileId, COALESCE(confirmed, 1), embedding FROM faces WHERE ignored = 0 AND personId IS NOT NULL'
                    ).fetchall():
                        if f_pid not in named_meta:
                            continue
                        used_pids_by_file.setdefault(f_file, set()).add(f_pid)
                        if not f_conf or not emb_raw:
                            continue
                        try:
                            v = np.array(json.loads(emb_raw), dtype=np.float32)
                            nrm = float(np.linalg.norm(v))
                            if nrm > 0:
                                vecs_by_pid.setdefault(f_pid, []).append(v / nrm)
                        except Exception:
                            pass
                    for pid, (nm, dob_ymd) in named_meta.items():
                        vlist = vecs_by_pid.get(pid, [])
                        if not vlist:
                            continue
                        c = np.mean(vlist, axis=0)
                        cn = float(np.linalg.norm(c))
                        if cn > 0:
                            c = c / cn
                        exemplars = [vlist[0]]
                        for v in vlist[1:]:
                            if len(exemplars) >= 10:
                                break
                            if max(float(np.dot(v, ex)) for ex in exemplars) < 0.82:
                                exemplars.append(v)
                        named_profiles.append((pid, nm, c, np.stack(exemplars, axis=0), dob_ymd))

            suggest_thr = max(self.threshold - 0.06, 0.28)
            frows = conn.execute(
                f'SELECT faceId, fileId, score, embedding, COALESCE(rejectedPids, "[]") '
                f'FROM faces WHERE ignored = 0 AND personId IN ({qm})',
                tuple(self.unnamed_pids)
            ).fetchall()

            valid_faces = []
            scores_map = {}
            suggest_map = {}  # faceId -> (suggestedPid, suggestedName, sim)
            for face_id, file_id, sc, emb_raw, rej_raw in frows:
                if self._cancel:
                    return
                if file_id not in file_dates:
                    continue
                base_sc = float(sc or 0.5)
                scores_map[face_id] = base_sc
                if named_profiles and emb_raw and np is not None:
                    try:
                        v = np.array(json.loads(emb_raw), dtype=np.float32)
                        nrm = float(np.linalg.norm(v))
                        if nrm > 0:
                            v = v / nrm
                            rej = set(parse_json_list(rej_raw)) if (rej_raw and rej_raw != '[]') else set()
                            used_here = used_pids_by_file.get(file_id, set())
                            photo_ymd = ts_ms_to_ymd(file_dates.get(file_id))
                            best_pid = None
                            best_nm = ''
                            best_sim = 0.0
                            for npid, nm, cent, ex_mat, dob_ymd in named_profiles:
                                if npid in rej or npid in used_here:
                                    continue
                                if photo_ymd is not None and dob_ymd is not None and photo_ymd < dob_ymd:
                                    continue
                                sim = max(float(np.dot(v, cent)), float(np.max(ex_mat @ v)) * 0.96)
                                if sim >= suggest_thr and sim > best_sim:
                                    best_sim = sim
                                    best_pid = npid
                                    best_nm = nm
                            if best_pid:
                                scores_map[face_id] = max(0.0, min(1.0, best_sim))
                                suggest_map[face_id] = (best_pid, best_nm, best_sim)
                    except Exception:
                        pass
                valid_faces.append((face_id, file_id))

            # Sort chronologically on a timeline (newest first), tie-broken by suggestion match score
            valid_faces.sort(
                key=lambda x: (-file_dates.get(x[1], 0), -round(scores_map.get(x[0], 0.0), 6), x[0])
            )
            ordered_fids = [x[0] for x in valid_faces]
            if not self._cancel:
                self.loaded.emit(new_files, scores_map, suggest_map, ordered_fids, self.reset_scroll)
        finally:
            conn.close()


class ScanWorker(QThread):
    progress = Signal(str, str, int, int, str)
    batch_added = Signal(list)
    finished_scan = Signal(str)

    def __init__(self, root_ids, only_subfolders=None):
        super().__init__()
        self.root_ids = list(root_ids)
        self.only_subfolders = dict(only_subfolders) if only_subfolders else None
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        total_added = 0
        total_skipped = 0
        names = []

        for root_id in self.root_ids:
            if self._cancel:
                break
            with get_db() as conn:
                row = conn.execute('SELECT * FROM roots WHERE rootId = ?', (root_id,)).fetchone()
                existing_rows = conn.execute(
                    'SELECT id, size, lastModified, tags FROM files WHERE rootId = ?', (root_id,)
                ).fetchall()
            if not row or not os.path.isdir(row['path']):
                continue

            root_path = row['path']
            root_name = row['name']
            names.append(root_name)
            existing_map = {r['id']: (r['size'], r['lastModified'], r['tags']) for r in existing_rows}

            if self.only_subfolders is not None and root_id in self.only_subfolders:
                target_subs = list(self.only_subfolders[root_id])
            else:
                target_subs = parse_selected_subfolders(row['selectedSubfolders'] if 'selectedSubfolders' in row.keys() else None)

            if target_subs is not None and len(target_subs) == 0:
                continue

            if target_subs is None:
                scan_label = root_name
            elif len(target_subs) == 1:
                one_lbl = '(Root files)' if target_subs[0] == ROOT_FILES_TOKEN else target_subs[0]
                scan_label = f'{root_name} / {one_lbl}'
            else:
                scan_label = f'{root_name} ({len(target_subs)} folders)'

            self.progress.emit(f'Scanning {scan_label}', 'Listing files...', 0, 0, '')
            found = []
            walk_last = [time.monotonic()]

            def walk(cur_dir, rel_prefix):
                if self._cancel:
                    return
                try:
                    with os.scandir(cur_dir) as it:
                        for entry in it:
                            if self._cancel:
                                return
                            if entry.is_dir(follow_symlinks=False):
                                if entry.name.lower() in IGNORED_DIRS or entry.name.startswith('.'):
                                    continue
                                sub = f'{rel_prefix}/{entry.name}' if rel_prefix else entry.name
                                walk(entry.path, sub)
                            elif entry.is_file(follow_symlinks=False):
                                ext = os.path.splitext(entry.name)[1].lstrip('.').lower()
                                if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS and ext not in PDF_EXTS:
                                    continue
                                rel_path = f'{rel_prefix}/{entry.name}' if rel_prefix else entry.name
                                found.append((entry.path, rel_path, entry.name, rel_prefix or '/', ext))
                                now_w = time.monotonic()
                                if now_w - walk_last[0] >= 0.35:
                                    walk_last[0] = now_w
                                    self.progress.emit(
                                        f'Listing {scan_label}',
                                        f'Found {fmt_num(len(found))} media file(s)... ({rel_prefix or "/"})',
                                        0, 0, ''
                                    )
                except PermissionError:
                    pass

            if target_subs is None:
                walk(root_path, '')
            else:
                if ROOT_FILES_TOKEN in target_subs:
                    try:
                        with os.scandir(root_path) as it:
                            for entry in it:
                                if self._cancel:
                                    break
                                if entry.is_file(follow_symlinks=False):
                                    ext = os.path.splitext(entry.name)[1].lstrip('.').lower()
                                    if ext in IMAGE_EXTS or ext in VIDEO_EXTS or ext in PDF_EXTS:
                                        found.append((entry.path, entry.name, entry.name, '/', ext))
                    except PermissionError:
                        pass
                for sub_name in target_subs:
                    if self._cancel:
                        break
                    if sub_name == ROOT_FILES_TOKEN:
                        continue
                    sub_abs = os.path.normpath(os.path.join(root_path, sub_name))
                    if os.path.isdir(sub_abs):
                        walk(sub_abs, sub_name)
            if self._cancel:
                break

            total = len(found)
            added = 0
            skipped = 0
            batch = []
            last_emit = 0.0

            def flush():
                if not batch:
                    return
                with get_db() as conn:
                    conn.executemany('''
                        INSERT INTO files
                        (id, rootId, relPath, name, folder, ext, type, size, lastModified, dateTaken,
                         camera, width, height, trashed, dateSource, lat, lon, placeCity, placeState, placeCountry, tags, ocrText, ocrScanned, mmdd, yr)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            size=excluded.size,
                            lastModified=excluded.lastModified,
                            dateTaken=COALESCE(excluded.dateTaken, files.dateTaken),
                            mmdd=CASE WHEN excluded.mmdd > 0 THEN excluded.mmdd ELSE files.mmdd END,
                            yr=CASE WHEN excluded.yr > 0 THEN excluded.yr ELSE files.yr END,
                            camera=COALESCE(excluded.camera, files.camera),
                            width=CASE WHEN excluded.width > 0 THEN excluded.width ELSE files.width END,
                            height=CASE WHEN excluded.height > 0 THEN excluded.height ELSE files.height END,
                            lat=COALESCE(excluded.lat, files.lat),
                            lon=COALESCE(excluded.lon, files.lon),
                            placeCity=CASE WHEN excluded.placeCity != '' THEN excluded.placeCity ELSE files.placeCity END,
                            placeState=CASE WHEN excluded.placeState != '' THEN excluded.placeState ELSE files.placeState END,
                            placeCountry=CASE WHEN excluded.placeCountry != '' THEN excluded.placeCountry ELSE files.placeCountry END,
                            trashed=0
                    ''', batch)
                    sync_file_tags(conn, [(b[0], b[19]) for b in batch if b[19] and b[19] != '[]'])
                batch.clear()

            for idx, (full_path, rel_path, name, folder, ext) in enumerate(found, 1):
                if self._cancel:
                    break
                fid = f'{root_id}::{rel_path}'
                try:
                    st = os.stat(full_path)
                except OSError:
                    continue

                if name.lower().startswith('.trash'):
                    trash_rel, dst = safe_trash_dest(root_path, rel_path)
                    try:
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        shutil.move(full_path, dst)
                        mtime_ms = int(st.st_mtime * 1000)
                        ftype = 'pdf' if ext in PDF_EXTS else ('video' if ext in VIDEO_EXTS else 'image')
                        with get_db() as conn:
                            conn.execute('''
                                INSERT INTO files
                                (id, rootId, relPath, name, folder, ext, type, size, lastModified, dateTaken, trashed, trashPath)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                                ON CONFLICT(id) DO UPDATE SET trashed=1, trashPath=excluded.trashPath
                            ''', (fid, root_id, rel_path, name, folder, ext, ftype, st.st_size, mtime_ms, mtime_ms, trash_rel))
                    except Exception:
                        pass
                    continue

                mtime_ms = int(st.st_mtime * 1000)
                prev = existing_map.get(fid)
                if prev and prev[0] == st.st_size and prev[1] == mtime_ms:
                    skipped += 1
                else:
                    ftype = 'pdf' if ext in PDF_EXTS else ('video' if ext in VIDEO_EXTS else 'image')
                    exif = (
                        parse_exif_info(full_path, ext)
                        if ftype == 'image'
                        else {'dateTaken': None, 'camera': None, 'width': 0, 'height': 0, 'dateSource': 'mtime', 'lat': None, 'lon': None}
                    )
                    dt_ms = exif['dateTaken'] or mtime_ms
                    place = GEO_INDEX.resolve(exif['lat'], exif['lon']) if (exif['lat'] is not None and GEO_INDEX.is_loaded()) else None
                    r_tags = set(rule_auto_tags(name, folder, ext, exif['camera'], exif['width'], exif['height']))
                    ocr_txt = ''
                    ocr_done = 0
                    if ftype == 'pdf':
                        r_tags.update(('pdf', 'document'))
                        ocr_txt = extract_pdf_text(full_path)
                        if ocr_txt:
                            r_tags.update(tags_from_text(ocr_txt))
                            ocr_done = 1
                    _ymd = ts_ms_to_ymd(dt_ms)
                    _mmdd = (_ymd[1] * 100 + _ymd[2]) if _ymd else 0
                    _yr = _ymd[0] if _ymd else 0
                    batch.append((
                        fid, root_id, rel_path, name, folder, ext, ftype,
                        st.st_size, mtime_ms, dt_ms, exif['camera'],
                        exif['width'], exif['height'], exif['dateSource'],
                        exif['lat'], exif['lon'],
                        place['city'] if place else '',
                        place['state'] if place else '',
                        place['country'] if place else '',
                        json.dumps(sorted(r_tags)),
                        ocr_txt, ocr_done, _mmdd, _yr
                    ))
                    added += 1

                now = time.monotonic()
                batch_limit = 50 if (total_added + added) <= 200 else 500
                if len(batch) >= batch_limit or (batch and (now - last_emit) >= 3.0):
                    live_items = [{
                        'id': b[0], 'rootId': b[1], 'relPath': b[2], 'name': b[3], 'folder': b[4],
                        'ext': b[5], 'type': b[6], 'size': b[7], 'lastModified': b[8], 'dateTaken': b[9],
                        'camera': b[10], 'width': b[11], 'height': b[12], 'trashed': False, 'trashPath': None,
                        'fav': False, 'tags': parse_json_list(b[19]), 'albums': [], 'notes': '',
                        'dateSource': b[13], 'sha256': None, 'lat': b[14], 'lon': b[15],
                        'placeCity': b[16], 'placeState': b[17], 'placeCountry': b[18],
                        'faceScanned': 0, 'thingsScanned': 0, 'docScanned': 0,
                        'ocrText': b[20], 'ocrScanned': b[21],
                        'mmdd': b[22], 'yr': b[23]
                    } for b in batch]
                    flush()
                    self.batch_added.emit(live_items)

                emit_gap = 0.6 if HDD_MODE else 0.25
                if idx == 1 or idx == total or (now - last_emit) >= emit_gap:
                    last_emit = now
                    existing_tp = thumb_path_for(fid)
                    if os.path.exists(existing_tp):
                        tpath = existing_tp
                    elif ext in IMAGE_EXTS:
                        tpath = ensure_thumb_file(fid, full_path)
                    else:
                        tpath = ''
                    self.progress.emit(
                        f'Scanning {scan_label}',
                        f'{fmt_num(idx)} / {fmt_num(total)} · +{fmt_num(added)} new · {name}',
                        idx, total, tpath or ''
                    )

            flush()
            total_added += added
            total_skipped += skipped
            if not self._cancel:
                with get_db() as conn:
                    conn.execute(
                        'UPDATE roots SET lastScannedAt = ? WHERE rootId = ?',
                        (int(time.time() * 1000), root_id)
                    )

        if self._cancel:
            self.finished_scan.emit(f'Scan stopped ({fmt_num(total_added)} new saved).')
        else:
            lbl = ', '.join(names) if names else 'Folders'
            self.finished_scan.emit(f'{lbl}: {fmt_num(total_added)} new, {fmt_num(total_skipped)} unchanged.')


class ThumbPregenWorker(QThread):
    progress = Signal(str, str, int, int, str)
    finished_pregen = Signal(int)

    def __init__(self, gentle_delay=0.0):
        super().__init__()
        self.gentle_delay = gentle_delay
        self._cancel = False
        self._pause_until = 0.0

    def cancel(self):
        self._cancel = True

    def pause_for(self, seconds=1.8):
        self._pause_until = max(self._pause_until, time.monotonic() + float(seconds))

    def run(self):
        with get_db() as conn:
            rows = conn.execute('''
                SELECT f.id, f.name, f.type, r.path AS rootPath, f.relPath
                FROM files f
                JOIN roots r ON r.rootId = f.rootId
                WHERE f.trashed = 0 AND f.type IN ('image', 'video', 'pdf')
                ORDER BY f.dateTaken DESC
            ''').fetchall()

        missing = [
            r for r in rows
            if not os.path.exists(thumb_path_for(r['id'])) and not os.path.exists(thumb_fail_path_for(r['id']))
        ]
        total = len(missing)
        if total == 0:
            self.finished_pregen.emit(0)
            return

        generated = 0
        skipped = 0
        last_emit = 0.0
        for idx, r in enumerate(missing, 1):
            if self._cancel:
                break
            while not self._cancel and time.monotonic() < self._pause_until:
                time.sleep(0.15)
            if self._cancel:
                break
            full_path = os.path.normpath(os.path.join(r['rootPath'], r['relPath']))
            kind = 'PDF' if r['type'] == 'pdf' else ('Video' if r['type'] == 'video' else 'Photo')
            if r['type'] == 'video':
                self.progress.emit(
                    'Caching Thumbnails',
                    f'{fmt_num(idx)} / {fmt_num(total)} · {kind}: {r["name"]}',
                    idx, total, ''
                )
            tpath = ensure_thumb_file(r['id'], full_path)
            if tpath:
                generated += 1
            else:
                skipped += 1
            now = time.monotonic()
            if idx == 1 or idx == total or (now - last_emit) >= 0.18:
                last_emit = now
                extra = f' · {fmt_num(skipped)} skipped' if skipped else ''
                self.progress.emit(
                    'Caching Thumbnails',
                    f'{fmt_num(idx)} / {fmt_num(total)} · {kind}: {r["name"]}{extra}',
                    idx, total, tpath or ''
                )
            time.sleep(0.025 if HDD_MODE else 0.003)

        self.finished_pregen.emit(generated)


class PlaceScanWorker(QThread):
    progress = Signal(str, str, int, int, str)
    finished_places = Signal(str)

    def __init__(self, download_geo=False):
        super().__init__()
        self.download_geo = download_geo
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        if self.download_geo or not os.path.exists(CITIES_PATH):
            self.progress.emit('Downloading Cities DB', 'Fetching offline GeoNames JSON...', 0, 0, '')
            ok = False
            for c_url, a_url in CITIES_URLS:
                try:
                    download_file(c_url, CITIES_PATH, lambda d, t: self.progress.emit('Downloading Cities DB', f'cities.json: {fmt_bytes(d)}' + (f' / {fmt_bytes(t)}' if t else ''), d, t, ''), lambda: self._cancel)
                    try:
                        download_file(a_url, ADMIN1_PATH)
                    except Exception:
                        pass
                    ok = True
                    break
                except Exception:
                    continue
            if not ok:
                self.finished_places.emit('Could not download GeoNames cities.json (check internet).')
                return

        if not GEO_INDEX.is_loaded():
            self.progress.emit('Loading Cities DB', 'Building spatial index...', 0, 0, '')
            if not GEO_INDEX.load_from_disk():
                self.finished_places.emit('Failed to load offline cities database.')
                return

        with get_db() as conn:
            rows = conn.execute('''
                SELECT f.id, f.name, f.ext, f.lat, f.lon, f.placeCity, r.path AS rootPath, f.relPath
                FROM files f
                JOIN roots r ON r.rootId = f.rootId
                WHERE f.trashed = 0 AND f.type = 'image' AND (f.placeCity IS NULL OR f.placeCity = '')
            ''').fetchall()

        total = len(rows)
        updated = 0
        batch = []
        last_emit = 0.0
        for idx, r in enumerate(rows, 1):
            if self._cancel:
                break
            lat, lon = r['lat'], r['lon']
            if lat is None or lon is None:
                fp = os.path.normpath(os.path.join(r['rootPath'], r['relPath']))
                if os.path.isfile(fp) and r['ext'] in ('jpg', 'jpeg', 'tif', 'tiff'):
                    ex = parse_exif_info(fp, r['ext'])
                    lat, lon = ex['lat'], ex['lon']
            if lat is not None and lon is not None:
                pl = GEO_INDEX.resolve(lat, lon)
                if pl:
                    batch.append((lat, lon, pl['city'], pl['state'], pl['country'], r['id']))
                    updated += 1
            if len(batch) >= 200:
                with get_db() as conn:
                    conn.executemany(
                        'UPDATE files SET lat=?, lon=?, placeCity=?, placeState=?, placeCountry=? WHERE id=?',
                        batch
                    )
                batch.clear()
            now = time.monotonic()
            if idx == 1 or idx == total or (now - last_emit) >= 0.18:
                last_emit = now
                tpath = thumb_path_for(r['id'])
                self.progress.emit(
                    'Scanning EXIF Places',
                    f'{fmt_num(idx)} / {fmt_num(total)} · {fmt_num(updated)} located · {r["name"]}',
                    idx, total, tpath if os.path.exists(tpath) else ''
                )

        if batch:
            with get_db() as conn:
                conn.executemany(
                    'UPDATE files SET lat=?, lon=?, placeCity=?, placeState=?, placeCountry=? WHERE id=?',
                    batch
                )

        # Infer location for videos (without EXIF GPS) from nearest located photo within +-2 hours
        vid_inferred = 0
        if not self._cancel:
            with get_db() as conn:
                loc_photos = conn.execute(
                    "SELECT dateTaken, lat, lon, placeCity, placeState, placeCountry "
                    "FROM files WHERE trashed = 0 AND type = 'image' AND dateTaken > 0 AND placeCity != '' "
                    "ORDER BY dateTaken ASC"
                ).fetchall()
                unloc_videos = conn.execute(
                    "SELECT id, dateTaken FROM files "
                    "WHERE trashed = 0 AND type = 'video' AND dateTaken > 0 AND (placeCity IS NULL OR placeCity = '')"
                ).fetchall()
            if loc_photos and unloc_videos:
                ts_list = [int(r['dateTaken']) for r in loc_photos]
                max_gap_ms = 2 * 3600 * 1000  # 2 hours
                v_batch = []
                for vr in unloc_videos:
                    if self._cancel:
                        break
                    vts = int(vr['dateTaken'] or 0)
                    if vts <= 0:
                        continue
                    pos = bisect.bisect_left(ts_list, vts)
                    best_r = None
                    best_d = max_gap_ms + 1
                    for cand_i in (pos - 1, pos):
                        if 0 <= cand_i < len(loc_photos):
                            d = abs(ts_list[cand_i] - vts)
                            if d < best_d:
                                best_d = d
                                best_r = loc_photos[cand_i]
                    if best_r is not None and best_d <= max_gap_ms:
                        v_batch.append((
                            best_r['lat'], best_r['lon'],
                            best_r['placeCity'], best_r['placeState'], best_r['placeCountry'],
                            vr['id']
                        ))
                if v_batch:
                    with get_db() as conn:
                        conn.executemany(
                            'UPDATE files SET lat=?, lon=?, placeCity=?, placeState=?, placeCountry=? WHERE id=?',
                            v_batch
                        )
                    vid_inferred = len(v_batch)

        v_txt = f', inferred {fmt_num(vid_inferred)} video(s) from nearby photos' if vid_inferred else ''
        self.finished_places.emit(
            f'Places ready ({fmt_num(GEO_INDEX.city_count)} offline cities): located {fmt_num(updated)} photo(s){v_txt}.'
        )


class FaceScanWorker(QThread):
    progress = Signal(str, str, int, int, str)
    finished_faces = Signal(str)

    def __init__(self, threshold=0.38, rescan=False, gentle_delay=0.0, scope_root='all', scope_subfolder='', max_files=0, max_mb=50):
        super().__init__()
        self.threshold = threshold
        self.rescan = rescan
        self.gentle_delay = gentle_delay
        self.scope_root = scope_root
        self.scope_subfolder = scope_subfolder
        self.max_files = int(max_files or 0)
        self.max_mb = int(max_mb or 0)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        if not HAS_CV2:
            self.finished_faces.emit('Install opencv-python-headless to enable Face Tagging (pip install opencv-python-headless).')
            return

        try:
            if not os.path.exists(YUNET_PATH):
                self.progress.emit('Downloading Face AI', 'Downloading YuNet detector (230 KB)...', 0, 0, '')
                download_file(YUNET_URL, YUNET_PATH, lambda d, t: self.progress.emit('Downloading Face AI', f'YuNet detector: {fmt_bytes(d)}' + (f' / {fmt_bytes(t)}' if t else ''), d, t, ''), lambda: self._cancel)
            if not os.path.exists(SFACE_PATH):
                self.progress.emit('Downloading Face AI', 'Downloading SFace recognizer (37 MB)...', 0, 0, '')
                download_file(SFACE_URL, SFACE_PATH, lambda d, t: self.progress.emit('Downloading Face AI', f'SFace recognizer: {fmt_bytes(d)}' + (f' / {fmt_bytes(t)}' if t else ''), d, t, ''), lambda: self._cancel)
        except Exception as e:
            self.finished_faces.emit(f'Could not download Face AI models: {e}')
            return

        try:
            detector = cv2.FaceDetectorYN.create(YUNET_PATH, '', (320, 320), 0.78, 0.3, 25)
            recognizer = cv2.FaceRecognizerSF.create(SFACE_PATH, '')
        except Exception as e:
            self.finished_faces.emit(f'OpenCV Face AI init failed: {e}')
            return

        with get_db() as conn:
            if self.rescan:
                s_cl, s_pr = _scope_sql_clause(self.scope_root, self.scope_subfolder)
                if s_cl:
                    sql_reset = f"SELECT f.id FROM files f WHERE f.type = 'image' AND {' AND '.join(s_cl)}"
                    reset_ids = [x['id'] for x in conn.execute(sql_reset, s_pr).fetchall()]
                    if reset_ids:
                        conn.executemany('UPDATE files SET faceScanned = 0 WHERE id = ?', [(i,) for i in reset_ids])
                        conn.executemany('DELETE FROM faces WHERE fileId = ?', [(i,) for i in reset_ids])
                else:
                    conn.execute('UPDATE files SET faceScanned = 0')
                    conn.execute('DELETE FROM faces')
                    conn.execute('DELETE FROM people')
            where_parts = ["f.trashed = 0", "f.type = 'image'", "COALESCE(f.faceScanned, 0) = 0"]
            params = []
            s_cl, s_pr = _scope_sql_clause(self.scope_root, self.scope_subfolder)
            where_parts.extend(s_cl)
            params.extend(s_pr)
            lim_sql = f' LIMIT {self.max_files}' if self.max_files > 0 else ''
            rows = conn.execute(f'''
                SELECT f.id, f.name, f.size, f.dateTaken, r.path AS rootPath, f.relPath
                FROM files f
                JOIN roots r ON r.rootId = f.rootId
                WHERE {' AND '.join(where_parts)}
                ORDER BY f.dateTaken DESC{lim_sql}
            ''', params).fetchall()
            existing_people = conn.execute('SELECT personId, name, COALESCE(dob, "") AS dob FROM people WHERE ignored = 0').fetchall()
            existing_faces = conn.execute(
                'SELECT personId, embedding, COALESCE(confirmed, 1) AS confirmed FROM faces WHERE ignored = 0 AND personId IS NOT NULL'
            ).fetchall()

        if not rows:
            self.finished_faces.emit('All photos are already scanned for faces.')
            return

        by_pid = {}
        for ef in existing_faces:
            if not ef['confirmed']:
                continue
            try:
                vec = np.array(json.loads(ef['embedding']), dtype=np.float32)
                nrm = float(np.linalg.norm(vec))
                if nrm > 0:
                    by_pid.setdefault(ef['personId'], []).append(vec / nrm)
            except Exception:
                pass

        # Each profile entry: [pid, centroid_vec, count, exemplars_list, is_named, dob_ymd]
        centroids = []
        max_num = 0
        for p in existing_people:
            nm = p['name'] or ''
            is_named = not (nm.startswith('Person ') and nm[7:].isdigit())
            if not is_named:
                max_num = max(max_num, int(nm[7:]))
            dob_ymd = dob_to_ymd(p['dob'])
            vecs = by_pid.get(p['personId'], [])
            if vecs:
                c = np.mean(vecs, axis=0)
                nrm = float(np.linalg.norm(c))
                if nrm > 0:
                    c = c / nrm
                # Pick up to 12 diverse exemplars to handle aging & angles without centroid drift
                exemplars = [vecs[0]]
                for v in vecs[1:]:
                    if len(exemplars) >= 12:
                        break
                    if max(float(np.dot(v, ex)) for ex in exemplars) < 0.82:
                        exemplars.append(v)
                centroids.append([p['personId'], c, len(vecs), exemplars, is_named, dob_ymd])

        confirm_thr = max(self.threshold + 0.07, 0.45)
        suggest_thr = max(self.threshold - 0.04, 0.31)

        total = len(rows)
        found_faces = 0
        new_people_buf = []
        new_faces_buf = []
        done_files_buf = []
        last_emit = 0.0

        def flush():
            if not new_people_buf and not new_faces_buf and not done_files_buf:
                return
            with get_db() as conn:
                if new_people_buf:
                    conn.executemany(
                        'INSERT OR IGNORE INTO people (personId, name, coverFaceId, ignored, createdAt) VALUES (?, ?, ?, 0, ?)',
                        new_people_buf
                    )
                if new_faces_buf:
                    conn.executemany(
                        'INSERT OR IGNORE INTO faces (faceId, fileId, personId, embedding, thumbPath, score, ignored, confirmed, rejectedPids, bbox, createdAt) VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)',
                        new_faces_buf
                    )
                if done_files_buf:
                    conn.executemany('UPDATE files SET faceScanned = 1 WHERE id = ?', done_files_buf)
            new_people_buf.clear()
            new_faces_buf.clear()
            done_files_buf.clear()

        for idx, r in enumerate(rows, 1):
            if self._cancel:
                break
            fp = os.path.normpath(os.path.join(r['rootPath'], r['relPath']))
            used_offline_thumb = False
            if os.path.isfile(fp):
                decode_src = fp
            else:
                tp_fb = thumb_path_for(r['id'])
                if os.path.isfile(tp_fb):
                    decode_src = tp_fb
                    used_offline_thumb = True
                else:
                    continue
            if self.max_mb > 0 and (r['size'] or 0) > self.max_mb * 1024 * 1024:
                done_files_buf.append((r['id'],))
                continue
            try:
                pil_im = _open_pil_scaled(decode_src, 960)
                if pil_im.mode != 'RGB':
                    pil_im = pil_im.convert('RGB')
                bgr = cv2.cvtColor(np.array(pil_im), cv2.COLOR_RGB2BGR)
            except Exception:
                done_files_buf.append((r['id'],))
                continue

            h_img, w_img = bgr.shape[:2]
            if w_img < 32 or h_img < 32:
                done_files_buf.append((r['id'],))
                continue

            detector.setInputSize((w_img, h_img))
            _, dets = detector.detect(bgr)
            now_ms = int(time.time() * 1000)

            if dets is not None and len(dets) > 0:
                photo_ymd = ts_ms_to_ymd(r['dateTaken'])
                # Extract all valid faces in this photo first for Same-Photo Mutual Exclusion
                photo_faces = []
                for det in dets:
                    bx, by, bw, bh = int(det[0]), int(det[1]), int(det[2]), int(det[3])
                    score = float(det[-1])
                    if bw < 28 or bh < 28 or score < 0.78:
                        continue
                    try:
                        aligned = recognizer.alignCrop(bgr, det)
                        feat = recognizer.feature(aligned).flatten().astype(np.float32)
                        nrm = np.linalg.norm(feat)
                        if nrm <= 0:
                            continue
                        feat = feat / nrm
                    except Exception:
                        continue
                    photo_faces.append((bx, by, bw, bh, score, feat))

                # Score all (face, person) pairs & track top-2 scores per face for Ambiguity Margin Guard
                all_pairs = []
                face_top2 = {}
                for fi, (_bx, _by, _bw, _bh, _sc, feat) in enumerate(photo_faces):
                    sims_here = []
                    for ei, entry in enumerate(centroids):
                        if photo_ymd is not None and entry[5] is not None and photo_ymd < entry[5]:
                            continue
                        sim_c = float(np.dot(feat, entry[1]))
                        ex_list = entry[3]
                        sim_ex = max((float(np.dot(feat, ex)) for ex in ex_list), default=0.0) if ex_list else 0.0
                        sim = max(sim_c, sim_ex * 0.96)
                        if sim >= suggest_thr:
                            all_pairs.append((sim, fi, ei))
                            sims_here.append(sim)
                    sims_here.sort(reverse=True)
                    face_top2[fi] = (sims_here[0] if len(sims_here) > 0 else 0.0, sims_here[1] if len(sims_here) > 1 else 0.0)

                # Greedy highest-similarity assignment enforcing Same-Photo Mutual Exclusion
                all_pairs.sort(key=lambda x: x[0], reverse=True)
                assigned_face = {}
                used_entry_idxs = set()
                for sim, fi, ei in all_pairs:
                    if fi in assigned_face or ei in used_entry_idxs:
                        continue
                    assigned_face[fi] = (ei, sim)
                    used_entry_idxs.add(ei)

                for fi, (bx, by, bw, bh, score, feat) in enumerate(photo_faces):
                    fid_key = f"{r['id']}_{bx}_{by}_{now_ms}"
                    face_id = 'face_' + hashlib.md5(fid_key.encode('utf-8')).hexdigest()[:12]
                    pad = int(max(bw, bh) * 0.28)
                    x1, y1 = max(0, bx - pad), max(0, by - pad)
                    x2, y2 = min(w_img, bx + bw + pad), min(h_img, by + bh + pad)
                    crop = bgr[y1:y2, x1:x2]
                    fthumb = os.path.join(FACE_DIR, f'{face_id}.jpg')
                    if crop.size > 0:
                        crop_rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
                        c_pil = Image.fromarray(crop_rgb)
                        c_pil.thumbnail((160, 160))
                        c_pil.save(fthumb, 'JPEG', quality=84)

                    match_info = assigned_face.get(fi)
                    if match_info is None:
                        max_num += 1
                        pid = 'person_' + hashlib.md5(face_id.encode('utf-8')).hexdigest()[:10]
                        new_people_buf.append((pid, f'Person {max_num}', face_id, now_ms))
                        centroids.append([pid, feat.copy(), 1, [feat.copy()], False, None])
                        is_confirmed = 1
                    else:
                        ei, best_sim = match_info
                        best_entry = centroids[ei]
                        pid = best_entry[0]
                        top1, top2 = face_top2.get(fi, (best_sim, 0.0))
                        ambiguous = (top2 > 0.0) and ((best_sim - top2) < 0.05)
                        is_confirmed = 1 if (best_sim >= confirm_thr and not ambiguous) else 0
                        # Only update centroid & exemplars with high-confidence non-ambiguous confirmed faces
                        if is_confirmed:
                            n = best_entry[2]
                            updated_c = (best_entry[1] * n + feat) / (n + 1)
                            unrm = float(np.linalg.norm(updated_c))
                            if unrm > 0:
                                best_entry[1] = updated_c / unrm
                            best_entry[2] = n + 1
                            if len(best_entry[3]) < 12 and max(float(np.dot(feat, ex)) for ex in best_entry[3]) < 0.82:
                                best_entry[3].append(feat.copy())

                    bbox_str = f'{bx / w_img:.5f},{by / h_img:.5f},{bw / w_img:.5f},{bh / h_img:.5f}'
                    new_faces_buf.append((
                        face_id, r['id'], pid, json.dumps(feat.tolist()), f'{face_id}.jpg', score, is_confirmed, '[]', bbox_str, now_ms
                    ))
                    found_faces += 1

            done_files_buf.append((r['id'],))
            if len(done_files_buf) >= 20:
                flush()
            if self.gentle_delay > 0:
                time.sleep(self.gentle_delay)

            now = time.monotonic()
            if idx == 1 or idx == total or (now - last_emit) >= 0.2:
                last_emit = now
                tpath = thumb_path_for(r['id'])
                off_lbl = ' · offline thumb' if used_offline_thumb else ''
                self.progress.emit(
                    'Scanning Faces (AI)',
                    f'{fmt_num(idx)} / {fmt_num(total)} · +{fmt_num(found_faces)} faces{off_lbl} · {r["name"]}',
                    idx, total, tpath if os.path.exists(tpath) else ''
                )

        flush()
        msg = f'Face scan {"stopped" if self._cancel else "complete"}: {fmt_num(found_faces)} face(s) tagged across {fmt_num(len(centroids))} people.'
        self.finished_faces.emit(msg)


class FaceSuggestWorker(QThread):
    '''Picasa-style suggestion pass: compares unnamed-cluster faces against named people confirmed exemplars.'''
    progress = Signal(str, str, int, int, str)
    finished_suggest = Signal(str)

    def __init__(self, threshold=0.38, target_pid=None):
        super().__init__()
        self.threshold = float(threshold)
        self.target_pid = target_pid
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        if np is None:
            self.finished_suggest.emit('Install numpy / opencv-python-headless to compute face suggestions.')
            return

        suggest_thr = max(self.threshold - 0.04, 0.31)
        with get_db() as conn:
            people = conn.execute('SELECT personId, name, COALESCE(dob, "") AS dob FROM people WHERE ignored = 0').fetchall()
            faces = conn.execute(
                'SELECT fc.faceId, fc.fileId, fc.personId, fc.embedding, '
                'COALESCE(fc.confirmed, 1) AS confirmed, COALESCE(fc.rejectedPids, "[]") AS rejectedPids, fl.dateTaken '
                'FROM faces fc LEFT JOIN files fl ON fl.id = fc.fileId '
                'WHERE fc.ignored = 0 AND fc.embedding IS NOT NULL'
            ).fetchall()

        named_pids = set()
        unnamed_pids = set()
        pname_map = {}
        dob_map = {}
        for p in people:
            pid = p['personId']
            nm = p['name'] or ''
            pname_map[pid] = nm
            dob_map[pid] = dob_to_ymd(p['dob'])
            if nm.startswith('Person ') and nm[7:].isdigit():
                unnamed_pids.add(pid)
            else:
                named_pids.add(pid)

        target_set = {self.target_pid} if (self.target_pid and self.target_pid in pname_map) else named_pids
        if not target_set:
            self.finished_suggest.emit('Name at least one person first so PhotoShelf can find matching suggestions.')
            return

        # Build multi-exemplar profiles for target people using confirmed faces only
        vecs_by_pid = {}
        used_pids_by_file = {}
        candidates = []
        for fc in faces:
            pid = fc['personId']
            file_id = fc['fileId']
            if pid and pid in named_pids:
                used_pids_by_file.setdefault(file_id, set()).add(pid)
            try:
                v = np.array(json.loads(fc['embedding']), dtype=np.float32)
                nrm = float(np.linalg.norm(v))
                if nrm <= 0:
                    continue
                v = v / nrm
            except Exception:
                continue
            if pid in target_set and fc['confirmed']:
                vecs_by_pid.setdefault(pid, []).append(v)
            elif pid in unnamed_pids or pid is None:
                rej = set(parse_json_list(fc['rejectedPids']))
                candidates.append((fc['faceId'], file_id, pid, v, rej, ts_ms_to_ymd(fc['dateTaken'])))

        profiles = []
        for pid in target_set:
            vlist = vecs_by_pid.get(pid, [])
            if not vlist:
                continue
            c = np.mean(vlist, axis=0)
            cn = float(np.linalg.norm(c))
            if cn > 0:
                c = c / cn
            exemplars = [vlist[0]]
            for v in vlist[1:]:
                if len(exemplars) >= 12:
                    break
                if max(float(np.dot(v, ex)) for ex in exemplars) < 0.82:
                    exemplars.append(v)
            profiles.append((pid, c, np.stack(exemplars, axis=0), dob_map.get(pid)))

        if not profiles or not candidates:
            self.finished_suggest.emit('No new face suggestions found.')
            return

        total = len(candidates)
        updates = []
        last_emit = 0.0
        for idx, (fid, file_id, old_pid, vec, rej, photo_ymd) in enumerate(candidates, 1):
            if self._cancel:
                break
            used_here = used_pids_by_file.get(file_id, set())
            best_pid = None
            best_sim = 0.0
            for pid, cent, ex_mat, dob_ymd in profiles:
                if pid == old_pid or pid in rej or pid in used_here:
                    continue
                if photo_ymd is not None and dob_ymd is not None and photo_ymd < dob_ymd:
                    continue
                sim_c = float(np.dot(vec, cent))
                sim_ex = float(np.max(ex_mat @ vec))
                sim = max(sim_c, sim_ex * 0.96)
                if sim >= suggest_thr and sim > best_sim:
                    best_sim = sim
                    best_pid = pid
            if best_pid:
                used_pids_by_file.setdefault(file_id, set()).add(best_pid)
                updates.append((best_pid, fid))
            now = time.monotonic()
            if idx == 1 or idx == total or (now - last_emit) >= 0.18:
                last_emit = now
                self.progress.emit(
                    'Finding Face Suggestions',
                    f'Checked {fmt_num(idx)} / {fmt_num(total)} faces · {fmt_num(len(updates))} suggested',
                    idx, total, ''
                )

        if updates:
            with get_db() as conn:
                conn.executemany('UPDATE faces SET personId = ?, confirmed = 0 WHERE faceId = ?', updates)
        scope_txt = f' for {pname_map.get(self.target_pid, "")}' if self.target_pid else ''
        self.finished_suggest.emit(f'Found {fmt_num(len(updates))} new face suggestion(s){scope_txt}.')


class ThingsScanWorker(QThread):
    progress = Signal(str, str, int, int, str)
    finished_things = Signal(str)

    def __init__(self, gentle_delay=0.0, scope_root='all', scope_subfolder='', max_files=0):
        super().__init__()
        self.gentle_delay = gentle_delay
        self.scope_root = scope_root
        self.scope_subfolder = scope_subfolder
        self.max_files = int(max_files or 0)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        if not HAS_CV2:
            self.finished_things.emit('Install opencv-python-headless to enable Things Tagging.')
            return

        net = None
        model_warn = ''
        try:
            if not os.path.exists(MOBILENET_PROTO_PATH) or os.path.getsize(MOBILENET_PROTO_PATH) < 1000:
                self.progress.emit('Downloading Things AI', 'Downloading MobileNet-SSD config...', 0, 0, '')
                download_file(MOBILENET_PROTO_URL, MOBILENET_PROTO_PATH)
            if not os.path.exists(MOBILENET_MODEL_PATH) or os.path.getsize(MOBILENET_MODEL_PATH) < 1000000:
                self.progress.emit('Downloading Things AI', 'Downloading MobileNet-SSD model (23 MB)...', 0, 0, '')
                download_file(MOBILENET_MODEL_URL, MOBILENET_MODEL_PATH, lambda d, t: self.progress.emit('Downloading Things AI', f'MobileNet-SSD: {fmt_bytes(d)}' + (f' / {fmt_bytes(t)}' if t else ''), d, t, ''), lambda: self._cancel)
            net = cv2.dnn.readNetFromCaffe(MOBILENET_PROTO_PATH, MOBILENET_MODEL_PATH)
        except Exception as e:
            model_warn = f' (AI model offline: {e}; applied rule tags only)'

        with get_db() as conn:
            where_parts = ["f.trashed = 0", "f.type = 'image'", "COALESCE(f.thingsScanned, 0) = 0"]
            params = []
            s_cl, s_pr = _scope_sql_clause(self.scope_root, self.scope_subfolder)
            where_parts.extend(s_cl)
            params.extend(s_pr)
            lim_sql = f' LIMIT {self.max_files}' if self.max_files > 0 else ''
            rows = conn.execute(f'''
                SELECT f.id, f.name, f.folder, f.ext, f.camera, f.width, f.height, f.tags, r.path AS rootPath, f.relPath
                FROM files f
                JOIN roots r ON r.rootId = f.rootId
                WHERE {' AND '.join(where_parts)}
                ORDER BY f.dateTaken DESC{lim_sql}
            ''', params).fetchall()

        if not rows:
            self.finished_things.emit('All photos are already scanned for things/objects.')
            return

        total = len(rows)
        tagged_photos = 0
        batch = []
        last_emit = 0.0

        for idx, r in enumerate(rows, 1):
            if self._cancel:
                break
            fp = os.path.normpath(os.path.join(r['rootPath'], r['relPath']))
            cur_tags = set(parse_json_list(r['tags']))
            before = len(cur_tags)

            for rt in rule_auto_tags(r['name'], r['folder'], r['ext'], r['camera'], r['width'], r['height']):
                cur_tags.add(rt)

            if net is not None and os.path.isfile(fp):
                try:
                    tpath = ensure_thumb_file(r['id'], fp) or fp
                    img = cv2.imread(tpath)
                    if img is not None:
                        blob = cv2.dnn.blobFromImage(cv2.resize(img, (300, 300)), 0.007843, (300, 300), 127.5)
                        net.setInput(blob)
                        dets = net.forward()
                        for i in range(dets.shape[2]):
                            conf = float(dets[0, 0, i, 2])
                            if conf < 0.52:
                                continue
                            cls_id = int(dets[0, 0, i, 1])
                            if 0 <= cls_id < len(VOC_CLASSES):
                                cname = VOC_CLASSES[cls_id]
                                if cname in THING_TAG_MAP:
                                    cat_tag, item_tag = THING_TAG_MAP[cname]
                                    cur_tags.add(cat_tag)
                                    cur_tags.add(item_tag)
                except Exception:
                    pass

            if len(cur_tags) > before:
                tagged_photos += 1
            batch.append((json.dumps(sorted(cur_tags)), r['id']))

            if len(batch) >= 40:
                with get_db() as conn:
                    conn.executemany('UPDATE files SET tags = ?, thingsScanned = 1 WHERE id = ?', batch)
                    sync_file_tags(conn, [(fid, tjson) for tjson, fid in batch])
                batch.clear()
            if self.gentle_delay > 0:
                time.sleep(self.gentle_delay)

            now = time.monotonic()
            if idx == 1 or idx == total or (now - last_emit) >= 0.18:
                last_emit = now
                tpath = thumb_path_for(r['id'])
                self.progress.emit(
                    'Scanning Things (AI)',
                    f'{fmt_num(idx)} / {fmt_num(total)} · {fmt_num(tagged_photos)} tagged · {r["name"]}',
                    idx, total, tpath if os.path.exists(tpath) else ''
                )

        if batch:
            with get_db() as conn:
                conn.executemany('UPDATE files SET tags = ?, thingsScanned = 1 WHERE id = ?', batch)
                sync_file_tags(conn, [(fid, tjson) for tjson, fid in batch])

        self.finished_things.emit(
            f'Things scan {"stopped" if self._cancel else "complete"}: auto-tagged {fmt_num(tagged_photos)} photo(s){model_warn}.'
        )




class DocScanWorker(QThread):
    progress = Signal(str, str, int, int, str)
    finished_docs = Signal(str)

    def __init__(self, rescan=False, gentle_delay=0.0, scope_root='all', scope_subfolder='', max_files=0):
        super().__init__()
        self.rescan = rescan
        self.gentle_delay = gentle_delay
        self.scope_root = scope_root
        self.scope_subfolder = scope_subfolder
        self.max_files = int(max_files or 0)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        with get_db() as conn:
            s_cl, s_pr = _scope_sql_clause(self.scope_root, self.scope_subfolder)
            if self.rescan:
                if s_cl:
                    conn.execute(f"UPDATE files SET docScanned = 0 WHERE id IN (SELECT f.id FROM files f WHERE f.type = 'image' AND {' AND '.join(s_cl)})", s_pr)
                else:
                    conn.execute('UPDATE files SET docScanned = 0')
            where_parts = ["f.trashed = 0", "f.type = 'image'", "COALESCE(f.docScanned, 0) = 0"]
            params = []
            where_parts.extend(s_cl)
            params.extend(s_pr)
            lim_sql = f' LIMIT {self.max_files}' if self.max_files > 0 else ''
            rows = conn.execute(f'''
                SELECT f.id, f.name, f.folder, f.ext, f.camera, f.width, f.height, f.tags, COALESCE(f.ocrText, '') AS ocrText, r.path AS rootPath, f.relPath
                FROM files f
                JOIN roots r ON r.rootId = f.rootId
                WHERE {' AND '.join(where_parts)}
                ORDER BY f.dateTaken DESC{lim_sql}
            ''', params).fetchall()
            face_files = {
                r['fileId'] for r in conn.execute('SELECT DISTINCT fileId FROM faces WHERE ignored = 0').fetchall()
            }

        if not rows:
            self.finished_docs.emit('All photos are already scanned for documents, screenshots & IDs.')
            return

        total = len(rows)
        tagged_cnt = 0
        batch = []
        last_emit = 0.0

        for idx, r in enumerate(rows, 1):
            if self._cancel:
                break
            fp = os.path.normpath(os.path.join(r['rootPath'], r['relPath']))
            cur_tags = set(parse_json_list(r['tags']))
            if self.rescan:
                cur_tags.difference_update({'document', 'screenshot', 'id_document', 'id:card'})
            before = len(cur_tags)

            for t in rule_auto_tags(r['name'], r['folder'], r['ext'], r['camera'], r['width'], r['height']):
                cur_tags.add(t)

            if os.path.isfile(fp):
                tpath = ensure_thumb_file(r['id'], fp) or fp
                vtags = detect_visual_doc_tags(
                    tpath, r['ext'], r['camera'], r['width'], r['height'],
                    has_face=(r['id'] in face_files),
                    ocr_text=r['ocrText']
                )
                cur_tags.update(vtags)

            if len(cur_tags) > before:
                tagged_cnt += 1
            batch.append((json.dumps(sorted(cur_tags)), r['id']))

            if len(batch) >= 60:
                with get_db() as conn:
                    conn.executemany('UPDATE files SET tags = ?, docScanned = 1 WHERE id = ?', batch)
                    sync_file_tags(conn, [(fid, tjson) for tjson, fid in batch])
                batch.clear()
            if self.gentle_delay > 0:
                time.sleep(self.gentle_delay)

            now = time.monotonic()
            if idx == 1 or idx == total or (now - last_emit) >= 0.18:
                last_emit = now
                tp = thumb_path_for(r['id'])
                self.progress.emit(
                    'Scanning Docs, Screenshots & IDs',
                    f'{fmt_num(idx)} / {fmt_num(total)} · {fmt_num(tagged_cnt)} tagged · {r["name"]}',
                    idx, total, tp if os.path.exists(tp) else ''
                )

        if batch:
            with get_db() as conn:
                conn.executemany('UPDATE files SET tags = ?, docScanned = 1 WHERE id = ?', batch)
                sync_file_tags(conn, [(fid, tjson) for tjson, fid in batch])

        self.finished_docs.emit(
            f'Docs & IDs scan {"stopped" if self._cancel else "complete"}: tagged {fmt_num(tagged_cnt)} photo(s).'
        )




class OcrScanWorker(QThread):
    progress = Signal(str, str, int, int, str)
    finished_ocr = Signal(str)

    def __init__(self, rescan=False, gentle_delay=0.0, scope_root='all', scope_subfolder='', max_files=0, docs_only=True, max_mb=50):
        super().__init__()
        self.rescan = rescan
        self.gentle_delay = gentle_delay
        self.scope_root = scope_root
        self.scope_subfolder = scope_subfolder
        self.max_files = int(max_files or 0)
        self.docs_only = bool(docs_only)
        self.max_mb = int(max_mb or 0)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        if not HAS_OCR and not HAS_PYPDF:
            self.finished_ocr.emit('Install rapidocr-onnxruntime (and pypdf for PDFs): pip install rapidocr-onnxruntime pypdf pypdfium2')
            return

        ocr_engine = None
        if HAS_RAPIDOCR:
            try:
                self.progress.emit('Loading OCR Engine', 'Initializing RapidOCR (offline ONNX)...', 0, 0, '')
                ocr_engine = RapidOCR()
            except Exception:
                ocr_engine = None

        with get_db() as conn:
            s_cl, s_pr = _scope_sql_clause(self.scope_root, self.scope_subfolder)
            if self.rescan:
                if s_cl:
                    conn.execute(f"UPDATE files SET ocrScanned = 0 WHERE id IN (SELECT f.id FROM files f WHERE f.type IN ('image', 'pdf') AND {' AND '.join(s_cl)})", s_pr)
                else:
                    conn.execute('UPDATE files SET ocrScanned = 0')
            where_parts = ["f.trashed = 0", "f.type IN ('image', 'pdf')", "COALESCE(f.ocrScanned, 0) = 0"]
            if self.docs_only:
                where_parts.append('''(f.type = 'pdf' OR f.tags LIKE '%"document"%' OR f.tags LIKE '%"screenshot"%' OR f.tags LIKE '%"id_document"%')''')
            params = []
            where_parts.extend(s_cl)
            params.extend(s_pr)
            lim_sql = f' LIMIT {self.max_files}' if self.max_files > 0 else ''
            rows = conn.execute(f'''
                SELECT f.id, f.name, f.type, f.size, f.tags, r.path AS rootPath, f.relPath
                FROM files f
                JOIN roots r ON r.rootId = f.rootId
                WHERE {' AND '.join(where_parts)}
                ORDER BY f.dateTaken DESC{lim_sql}
            ''', params).fetchall()

        if not rows:
            self.finished_ocr.emit('All photos & PDFs are already OCR-indexed.')
            return

        total = len(rows)
        found_text_cnt = 0
        batch = []
        last_emit = 0.0

        for idx, r in enumerate(rows, 1):
            if self._cancel:
                break
            fp = os.path.normpath(os.path.join(r['rootPath'], r['relPath']))
            cur_tags = set(parse_json_list(r['tags']))
            extracted = ''

            if os.path.isfile(fp):
                if r['type'] == 'pdf':
                    extracted = extract_pdf_text(fp)
                elif self.max_mb > 0 and (r['size'] or 0) > self.max_mb * 1024 * 1024:
                    extracted = ''
                elif ocr_engine is not None:
                    try:
                        im = _open_pil_scaled(fp, 1280)
                        if im.mode != 'RGB':
                            im = im.convert('RGB')
                        arr = np.array(im) if np is not None else im
                        res, _ = ocr_engine(arr)
                        if res:
                            extracted = ' '.join(str(item[1]) for item in res if len(item) >= 2 and item[1])[:4000]
                    except Exception:
                        extracted = ''
                elif HAS_TESSERACT:
                    try:
                        im = _open_pil_scaled(fp, 1280)
                        extracted = (pytesseract.image_to_string(im) or '').strip()[:4000]
                    except Exception:
                        extracted = ''

            if extracted:
                found_text_cnt += 1
                cur_tags.update(tags_from_text(extracted))

            batch.append((extracted, json.dumps(sorted(cur_tags)), r['id']))
            if len(batch) >= 25:
                with get_db() as conn:
                    conn.executemany('UPDATE files SET ocrText = ?, tags = ?, ocrScanned = 1 WHERE id = ?', batch)
                    sync_file_tags(conn, [(fid, tjson) for _txt, tjson, fid in batch])
                batch.clear()
            if self.gentle_delay > 0:
                time.sleep(self.gentle_delay)

            now = time.monotonic()
            if idx == 1 or idx == total or (now - last_emit) >= 0.2:
                last_emit = now
                tp = thumb_path_for(r['id'])
                self.progress.emit(
                    'Indexing Photo & PDF Text (OCR)',
                    f'{fmt_num(idx)} / {fmt_num(total)} · {fmt_num(found_text_cnt)} with text · {r["name"]}',
                    idx, total, tp if os.path.exists(tp) else ''
                )

        if batch:
            with get_db() as conn:
                conn.executemany('UPDATE files SET ocrText = ?, tags = ?, ocrScanned = 1 WHERE id = ?', batch)
                sync_file_tags(conn, [(fid, tjson) for _txt, tjson, fid in batch])

        self.finished_ocr.emit(
            f'OCR scan {"stopped" if self._cancel else "complete"}: indexed text in {fmt_num(found_text_cnt)} file(s).'
        )




class MapOfflineWorker(QThread):
    progress = Signal(str, str, int, int, str)
    finished_map = Signal(str)

    def __init__(self, clusters, dark_tiles=True):
        super().__init__()
        self.clusters = list(clusters)
        self.dark_tiles = dark_tiles
        self._cancel = False

    def cancel(self):
        self._cancel = True

    @staticmethod
    def _latlon_to_tile(lat, lon, z):
        lat = max(-85.0511, min(85.0511, lat))
        n = 2 ** z
        tx = int((lon + 180.0) / 360.0 * n) % n
        lat_rad = math.radians(lat)
        ty = int((1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n)
        ty = max(0, min(n - 1, ty))
        return tx, ty

    def run(self):
        if not self.clusters:
            self.finished_map.emit('No GPS photo locations found to download offline map tiles.')
            return

        style = 'dark' if self.dark_tiles else 'light'
        tiles = set()
        # Download overview zooms (5..8) + city detail zooms (9..12) around every photo cluster
        for cl in self.clusters:
            lat, lon = cl['lat'], cl['lon']
            for z in (5, 6, 7, 8, 9, 10, 11, 12):
                cx, cy = self._latlon_to_tile(lat, lon, z)
                rad = 1 if z <= 10 else 2
                n = 2 ** z
                for dx in range(-rad, rad + 1):
                    for dy in range(-rad, rad + 1):
                        ty = cy + dy
                        if 0 <= ty < n:
                            tiles.add((z, (cx + dx) % n, ty))

        missing = []
        for z, x, y in sorted(tiles):
            p = os.path.join(MAP_TILE_DIR, style, str(z), str(x), f'{y}.png')
            if not os.path.exists(p) or os.path.getsize(p) < 200:
                missing.append((z, x, y, p))

        total = len(missing)
        if total == 0:
            self.finished_map.emit(f'Offline map already cached ({fmt_num(len(tiles))} tiles across {len(self.clusters)} area(s)).')
            return

        done = 0
        last_emit = 0.0
        for idx, (z, x, y, tile_path) in enumerate(missing, 1):
            if self._cancel:
                break
            os.makedirs(os.path.dirname(tile_path), exist_ok=True)
            sub = (x + y) % 4
            url = f'https://mt{sub}.google.com/vt/lyrs=m&x={x}&y={y}&z={z}&gl=IN&hl=en'
            tmp = tile_path + '.dl'
            try:
                req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'})
                with _urlopen_safe(req, timeout=8) as resp, open(tmp, 'wb') as out:
                    shutil.copyfileobj(resp, out)
                os.replace(tmp, tile_path)
                done += 1
            except Exception:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
            now = time.monotonic()
            if idx == 1 or idx == total or (now - last_emit) >= 0.18:
                last_emit = now
                self.progress.emit(
                    'Downloading Offline Map',
                    f'{fmt_num(idx)} / {fmt_num(total)} tiles · Zoom {z} ({len(self.clusters)} photo areas)',
                    idx, total, ''
                )

        self.finished_map.emit(
            f'Offline map {"stopped" if self._cancel else "ready"}: cached {fmt_num(done)} new tile(s) for {len(self.clusters)} photo area(s).'
        )


class DuplicateWorker(QThread):
    progress = Signal(str, str, int, int, str)
    finished_dups = Signal(list)

    def __init__(self, items, roots_map):
        super().__init__()
        self.items = items
        self.roots_map = roots_map
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        by_size = {}
        for rec in self.items:
            sz = rec.get('size') or 0
            if sz > 0:
                by_size.setdefault(sz, []).append(rec)

        size_candidates = [r for grp in by_size.values() if len(grp) >= 2 for r in grp]
        if not size_candidates:
            self.finished_dups.emit([])
            return

        # Pass 1: Fast 192 KB partial fingerprint (head+mid+tail) to skip non-matching multi-GB videos
        by_partial = {}
        p_total = len(size_candidates)
        for idx, rec in enumerate(size_candidates, 1):
            if self._cancel:
                break
            sz = rec.get('size') or 0
            if rec.get('sha256') or sz <= 196608:
                by_partial.setdefault((sz, '__full__'), []).append(rec)
                continue
            rpath = self.roots_map.get(rec['rootId'], {}).get('path', '')
            full_path = os.path.normpath(os.path.join(rpath, rec['relPath'])) if rpath else ''
            if full_path and os.path.isfile(full_path):
                pf = _partial_fingerprint(full_path, sz)
                if pf:
                    by_partial.setdefault((sz, pf), []).append(rec)
            if idx == 1 or idx == p_total or idx % 20 == 0:
                tpath = thumb_path_for(rec['id'])
                self.progress.emit(
                    'Finding Duplicates (Quick Check)',
                    f'Fingerprinting {fmt_num(idx)} / {fmt_num(p_total)} · {rec["name"]}',
                    idx, p_total, tpath if os.path.exists(tpath) else ''
                )

        # Keep buckets with >= 2 matching partial fingerprints OR pre-hashed / small items sharing a size
        candidates = []
        for (sz, pf), grp in by_partial.items():
            if pf == '__full__' or len(grp) >= 2:
                candidates.extend(grp)
        total = len(candidates)
        if not total:
            self.finished_dups.emit([])
            return

        # Pass 2: Full SHA-256 (1 MB sequential buffer) only for likely duplicates
        by_hash = {}
        updates = []
        for idx, rec in enumerate(candidates, 1):
            if self._cancel:
                break
            rpath = self.roots_map.get(rec['rootId'], {}).get('path', '')
            full_path = os.path.normpath(os.path.join(rpath, rec['relPath'])) if rpath else ''
            h = rec.get('sha256')
            if not h and full_path and os.path.isfile(full_path):
                try:
                    hasher = hashlib.sha256()
                    with open(full_path, 'rb') as f:
                        while True:
                            chunk = f.read(1024 * 1024)
                            if not chunk:
                                break
                            hasher.update(chunk)
                    h = hasher.hexdigest()
                    rec['sha256'] = h
                    updates.append((h, rec['id']))
                except Exception:
                    continue
            if h:
                by_hash.setdefault(h, []).append(rec)
            if idx == 1 or idx == total or idx % 10 == 0:
                tpath = thumb_path_for(rec['id'])
                self.progress.emit(
                    'Finding Duplicates',
                    f'Hashing {fmt_num(idx)} / {fmt_num(total)} · {rec["name"]}',
                    idx, total, tpath if os.path.exists(tpath) else ''
                )

        if updates:
            with get_db() as conn:
                conn.executemany('UPDATE files SET sha256 = ? WHERE id = ?', updates)

        groups = []
        for h, lst in by_hash.items():
            if len(lst) >= 2:
                lst.sort(key=lambda r: (0 if r.get('fav') else 1, len(r.get('relPath', ''))))
                groups.append({'hash': h, 'size': lst[0]['size'], 'list': lst})
        groups.sort(key=lambda g: g['size'] * (len(g['list']) - 1), reverse=True)
        self.finished_dups.emit(groups)


# ==================== VIRTUALIZED PHOTO MODEL & MODERN EDGE-TO-EDGE DELEGATE ====================

# ==================== VIRTUALIZED GROUPED PHOTO GRID (YEAR / MONTH / DAY + SMART CLICK) ====================
class GroupedPhotoView(QAbstractScrollArea):
    open_item = Signal(int)
    selection_changed = Signal()
    context_menu_requested = Signal(object, list)
    near_bottom = Signal()
    need_months = Signal(list)

    def __init__(self, thumb_cache, roots_map, parent=None):
        super().__init__(parent)
        self.thumb_cache = thumb_cache
        self.roots_map = roots_map
        self.items = []
        self.id_to_idx = {}
        self.selected_ids = set()
        self.last_sel_idx = -1
        self.tile_size = 168
        self.group_by = 'month'
        self.dark_theme = True
        self.hovered_idx = -1

        self._rows = []
        self._row_ys = []
        self._total_h = 0
        self._cols = 4
        self._gap = 6
        self._pad = 10
        self._scrubber_stops = []
        self._scrubbing = False
        self._scrub_label = ''
        self._scrub_y = 0
        self._scrub_hover = False
        # Rubber-band drag-select (marquee) state (matches PeopleFacesView)
        self._press_pos_vp = None
        self._press_pos_doc = None
        self._drag_cur_doc = None
        self._drag_last_vp = None
        self._drag_active = False
        self._drag_mods = Qt.KeyboardModifier.NoModifier
        self._drag_base_sel = set()
        self._drag_scroll_timer = QTimer(self)
        self._drag_scroll_timer.setInterval(25)
        self._drag_scroll_timer.timeout.connect(self._on_drag_autoscroll)

        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.viewport().setMouseTracking(True)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._cached_groups = []
        self._groups_dirty = True
        self._skeleton = None
        self._skeleton_sort_asc = False
        self._pending_need_yms = set()
        self._need_months_timer = QTimer(self)
        self._need_months_timer.setSingleShot(True)
        self._need_months_timer.setInterval(45)
        self._need_months_timer.timeout.connect(self._flush_need_months)
        self._repaint_timer = QTimer(self)
        self._repaint_timer.setSingleShot(True)
        self._repaint_timer.setInterval(33)
        self._repaint_timer.timeout.connect(self.viewport().update)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(90)
        self._resize_timer.timeout.connect(self._on_debounced_resize)
        self.thumb_cache.ready.connect(self._schedule_repaint)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll_activity)

    def _schedule_repaint(self, _fid=None):
        if not self._repaint_timer.isActive():
            self._repaint_timer.start()

    def _on_debounced_resize(self):
        self._rebuild_layout()
        self.viewport().update()

    def _on_scroll_activity(self, val=0):
        pw = getattr(self.parent(), 'pregen_worker', None)
        if pw is not None and pw.isRunning():
            pw.pause_for(1.8)
        sb = self.verticalScrollBar()
        if sb.maximum() > 0 and (sb.maximum() - val) < 700:
            self.near_bottom.emit()

    def _flush_need_months(self):
        if self._pending_need_yms:
            yms = sorted(self._pending_need_yms)
            self._pending_need_yms.clear()
            self.need_months.emit(yms)

    def set_items(self, items, group_by=None, reset_scroll=False):
        prev_scroll = self.verticalScrollBar().value()
        self._skeleton = None
        self.items = list(items)
        self.id_to_idx = {r['id']: i for i, r in enumerate(self.items)}
        valid = set(self.id_to_idx.keys())
        self.selected_ids.intersection_update(valid)
        if group_by is not None:
            self.group_by = group_by
        self._groups_dirty = True
        self._rebuild_layout()
        if reset_scroll:
            self.verticalScrollBar().setValue(0)
        else:
            sb = self.verticalScrollBar()
            sb.setValue(min(prev_scroll, sb.maximum()))
        self.viewport().update()
        self.selection_changed.emit()

    def set_timeline_skeleton(self, skeleton, loaded_items, group_by='month', sort_asc=False, reset_scroll=False):
        prev_scroll = self.verticalScrollBar().value()
        self._skeleton = list(skeleton or [])
        self._skeleton_sort_asc = bool(sort_asc)
        self.items = list(loaded_items)
        self.id_to_idx = {r['id']: i for i, r in enumerate(self.items)}
        valid = set(self.id_to_idx.keys())
        self.selected_ids.intersection_update(valid)
        self.group_by = group_by
        self._groups_dirty = True
        self._rebuild_layout()
        if reset_scroll:
            self.verticalScrollBar().setValue(0)
        else:
            sb = self.verticalScrollBar()
            sb.setValue(min(prev_scroll, sb.maximum()))
        self.viewport().update()
        self.selection_changed.emit()

    def set_tile_size(self, sz):
        self.tile_size = max(100, min(260, int(sz)))
        self._rebuild_layout()
        self.viewport().update()

    def clear_selection(self):
        if self.selected_ids:
            self.selected_ids.clear()
            self.last_sel_idx = -1
            self.viewport().update()
            self.selection_changed.emit()

    def selected_records(self):
        if not self.selected_ids:
            return []
        idxs = sorted(self.id_to_idx[fid] for fid in self.selected_ids if fid in self.id_to_idx)
        return [self.items[i] for i in idxs]

    def _group_key_label(self, ts_ms):
        if not ts_ms:
            return ('0000', 'Unknown Date')
        try:
            dt = datetime.fromtimestamp(ts_ms / 1000.0)
            if self.group_by == 'year':
                return (dt.strftime('%Y'), dt.strftime('%Y'))
            if self.group_by == 'day':
                return (dt.strftime('%Y-%m-%d'), dt.strftime('%a, %d %b %Y'))
            return (dt.strftime('%Y-%m'), dt.strftime('%B %Y'))
        except Exception:
            return ('0000', 'Unknown Date')

    def _rebuild_groups(self):
        if self._skeleton is not None:
            # Build full-library virtual groups from SQLite skeleton + loaded items
            by_ym = {}
            for idx, rec in enumerate(self.items):
                y = int(rec.get('yr') or 0)
                m = int((rec.get('mmdd') or 0) // 100)
                if y == 0 and rec.get('dateTaken'):
                    ymd = ts_ms_to_ymd(rec['dateTaken'])
                    if ymd:
                        y, m = ymd[0], ymd[1]
                by_ym.setdefault((y, m), []).append(idx)

            skel_sorted = sorted(
                self._skeleton,
                key=lambda s: (s['yr'], s['mo']),
                reverse=(not self._skeleton_sort_asc)
            )
            groups = OrderedDict()
            gb = self.group_by
            for s in skel_sorted:
                y, m, cnt = s['yr'], s['mo'], s['count']
                if cnt <= 0:
                    continue
                loaded_idxs = by_ym.get((y, m), [])
                missing = max(0, cnt - len(loaded_idxs))
                if gb == 'year':
                    gk = str(y) if y else '0000'
                    glbl = str(y) if y else 'Unknown Date'
                elif gb == 'day' and loaded_idxs and missing == 0:
                    # Sub-group fully loaded months by day
                    for idx in loaded_idxs:
                        ts_ms = self.items[idx].get('dateTaken')
                        try:
                            dt = datetime.fromtimestamp(ts_ms / 1000.0)
                            dk, dlbl = dt.strftime('%Y-%m-%d'), dt.strftime('%a, %d %b %Y')
                        except Exception:
                            dk, dlbl = '0000', 'Unknown Date'
                        g = groups.get(dk)
                        if g is None:
                            g = {'label': dlbl, 'indices': [], 'ids': [], 'ym': (y, m)}
                            groups[dk] = g
                        g['indices'].append(idx)
                        g['ids'].append(self.items[idx]['id'])
                    continue
                else:
                    gk = f'{y:04d}-{m:02d}' if (y and m) else '0000'
                    try:
                        glbl = datetime(y, m, 1).strftime('%B %Y') if (y and 1 <= m <= 12) else 'Unknown Date'
                    except Exception:
                        glbl = 'Unknown Date'

                g = groups.get(gk)
                if g is None:
                    g = {'label': glbl, 'indices': [], 'ids': [], 'ym': (y, m)}
                    groups[gk] = g
                for idx in loaded_idxs:
                    g['indices'].append(idx)
                    g['ids'].append(self.items[idx]['id'])
                if missing > 0:
                    # Encode unloaded placeholder as negative tuple marker (-1, y, m)
                    g['indices'].extend([(-1, y, m)] * missing)

            self._cached_groups = list(groups.values())
            self._groups_dirty = False
            return

        groups = OrderedDict()
        gb = self.group_by
        fromtimestamp = datetime.fromtimestamp
        for idx, rec in enumerate(self.items):
            ts_ms = rec.get('dateTaken')
            if not ts_ms:
                gk, glbl = '0000', 'Unknown Date'
            else:
                try:
                    dt = fromtimestamp(ts_ms / 1000.0)
                    if gb == 'year':
                        gk = glbl = dt.strftime('%Y')
                    elif gb == 'day':
                        gk, glbl = dt.strftime('%Y-%m-%d'), dt.strftime('%a, %d %b %Y')
                    else:
                        gk, glbl = dt.strftime('%Y-%m'), dt.strftime('%B %Y')
                except Exception:
                    gk, glbl = '0000', 'Unknown Date'
            g = groups.get(gk)
            if g is None:
                g = {'label': glbl, 'indices': [], 'ids': []}
                groups[gk] = g
            g['indices'].append(idx)
            g['ids'].append(rec['id'])
        self._cached_groups = list(groups.values())
        self._groups_dirty = False

    def _rebuild_layout(self):
        if self._groups_dirty:
            self._rebuild_groups()
        vp_w = max(240, self.viewport().width())
        usable_w = vp_w - self._pad * 2
        self._cols = max(2, int((usable_w + self._gap) // (self.tile_size + self._gap)))
        self._cell = int((usable_w - self._gap * (self._cols - 1)) / self._cols)

        rows = []
        y = self._pad
        hdr_h = 34
        cols = self._cols
        cell = self._cell
        gap = self._gap
        for g in self._cached_groups:
            idxs = g['indices']
            rows.append({'type': 'header', 'y': y, 'h': hdr_h, 'label': g['label'], 'count': len(idxs), 'ids': g['ids']})
            y += hdr_h
            for i in range(0, len(idxs), cols):
                rows.append({'type': 'tiles', 'y': y, 'h': cell, 'indices': idxs[i:i + cols]})
                y += cell + gap
            y += 10

        self._rows = rows
        self._row_ys = [r['y'] for r in rows]
        self._total_h = max(0, y + 60)
        stops = []
        for row in rows:
            if row['type'] == 'header':
                lbl = row['label']
                short_lbl = lbl[:4] if lbl[:4].isdigit() else (lbl[-4:] if lbl[-4:].isdigit() else lbl[:6])
                stops.append((row['y'], lbl, short_lbl))
        self._scrubber_stops = stops
        sb = self.verticalScrollBar()
        sb.setRange(0, max(0, self._total_h - self.viewport().height()))
        sb.setPageStep(self.viewport().height())
        sb.setSingleStep(48)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_timer.start()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta != 0:
                self.set_tile_size(self.tile_size + (14 if delta > 0 else -14))
                event.accept()
                return
        super().wheelEvent(event)

    def _hit_test(self, pos):
        if not self._rows:
            return (None, None, False)
        scroll_y = self.verticalScrollBar().value()
        mx, my = pos.x(), pos.y() + scroll_y
        vp_w = self.viewport().width()
        r_idx = bisect.bisect_right(self._row_ys, my) - 1
        if 0 <= r_idx < len(self._rows):
            row = self._rows[r_idx]
            if row['y'] <= my < row['y'] + row['h']:
                if row['type'] == 'header':
                    btn_r = QRect(vp_w - self._pad - 86, row['y'] + 4, 86, 24)
                    if btn_r.contains(mx, my):
                        return ('header_sel', row, False)
                    return (None, None, False)
                col = int((mx - self._pad) // (self._cell + self._gap))
                if 0 <= col < len(row['indices']):
                    tx = self._pad + col * (self._cell + self._gap)
                    if tx <= mx <= tx + self._cell:
                        val_idx = row['indices'][col]
                        if not isinstance(val_idx, int) or val_idx < 0:
                            return (None, None, False)
                        in_cb = (mx - tx) <= 32 and (my - row['y']) <= 32
                        return ('tile', val_idx, in_cb)
        return (None, None, False)

    def paintEvent(self, event):
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        vp_w, vp_h = self.viewport().width(), self.viewport().height()
        bg = QColor('#0f1115') if self.dark_theme else QColor('#f5f6f8')
        card_bg = QColor('#1f242e') if self.dark_theme else QColor('#e5e8ee')
        text_col = QColor('#eef1f6') if self.dark_theme else QColor('#161920')
        sub_col = QColor('#98a2b3') if self.dark_theme else QColor('#586173')
        accent = QColor('#6391ff') if self.dark_theme else QColor('#2563eb')
        p.fillRect(0, 0, vp_w, vp_h, bg)

        if not self.items:
            p.setPen(sub_col)
            p.drawText(QRect(0, 0, vp_w, vp_h), Qt.AlignmentFlag.AlignCenter, 'No matching photos or videos.')
            p.end()
            return

        scroll_y = self.verticalScrollBar().value()
        vis_top = scroll_y - 40
        vis_bot = scroll_y + vp_h + 40
        sel_mode = len(self.selected_ids) > 0

        start_r = max(0, bisect.bisect_right(self._row_ys, vis_top) - 1) if self._row_ys else 0
        for row in self._rows[start_r:]:
            ry = row['y']
            if ry + row['h'] < vis_top:
                continue
            if ry > vis_bot:
                break
            sy = ry - scroll_y

            if row['type'] == 'header':
                hf = p.font()
                hf.setPointSize(11)
                hf.setBold(True)
                p.setFont(hf)
                p.setPen(text_col)
                p.drawText(QRect(self._pad, sy, vp_w - 220, row['h']), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, row['label'])

                sf = p.font()
                sf.setPointSize(9)
                sf.setBold(False)
                p.setFont(sf)
                p.setPen(sub_col)
                cnt_txt = f"{fmt_num(row['count'])} item{'s' if row['count'] != 1 else ''}"
                p.drawText(QRect(vp_w - self._pad - 210, sy, 115, row['h']), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, cnt_txt)

                all_sel = bool(self.selected_ids) and len(self.selected_ids) >= len(row['ids']) and all(fid in self.selected_ids for fid in row['ids'])
                btn_r = QRect(vp_w - self._pad - 86, sy + 5, 86, 23)
                p.setBrush(QColor(99, 145, 255, 40) if all_sel else card_bg)
                p.setPen(QPen(accent if all_sel else QColor('#2a313f'), 1))
                p.drawRoundedRect(btn_r, 11, 11)
                p.setPen(accent if all_sel else sub_col)
                p.drawText(btn_r, Qt.AlignmentFlag.AlignCenter, 'Unselect all' if all_sel else 'Select all')
                continue

            for col, idx in enumerate(row['indices']):
                tx = self._pad + col * (self._cell + self._gap)
                rect = QRect(tx, sy, self._cell, self._cell)
                if not isinstance(idx, int) or idx < 0:
                    path = QPainterPath()
                    path.addRoundedRect(rect, 6, 6)
                    p.fillPath(path, card_bg)
                    if isinstance(idx, tuple) and len(idx) == 3:
                        self._pending_need_yms.add((idx[1], idx[2]))
                        if not self._need_months_timer.isActive():
                            self._need_months_timer.start()
                    continue
                rec = self.items[idx]
                is_sel = rec['id'] in self.selected_ids
                is_hov = (idx == self.hovered_idx)

                path = QPainterPath()
                path.addRoundedRect(rect, 6, 6)
                p.fillPath(path, card_bg)

                is_hidden = HIDDEN_ALBUM_ID in (rec.get('albums') or ())
                draw_r = rect.adjusted(5, 5, -5, -5) if is_sel else rect
                if is_hidden:
                    _draw_confidential_mask(p, draw_r, dark_theme=self.dark_theme, show_hint=True)
                else:
                    rinfo = self.roots_map.get(rec['rootId'], {})
                    full_path = os.path.normpath(os.path.join(rinfo.get('path', ''), rec['relPath'])) if rinfo.get('path') else ''
                    pm = self.thumb_cache.get(rec['id'], full_path)
                    if pm and not pm.isNull():
                        p.save()
                        cp = QPainterPath()
                        cp.addRoundedRect(draw_r, 5 if is_sel else 6, 5 if is_sel else 6)
                        p.setClipPath(cp)
                        p.drawPixmap(draw_r, pm)
                        p.restore()
                    else:
                        p.setPen(sub_col)
                        ff = p.font()
                        ff.setBold(True)
                        ff.setPointSize(10)
                        p.setFont(ff)
                        lbl = f'▶ {rec["ext"].upper()}' if rec['type'] == 'video' else rec['ext'].upper()
                        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, lbl)

                bx = rect.right() - 6
                by = rect.top() + 6
                if rec['type'] == 'video':
                    br = QRect(bx - 42, by, 42, 19)
                    p.setBrush(QColor(0, 0, 0, 175))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(br, 4, 4)
                    p.setPen(QColor('#ffffff'))
                    vf = p.font()
                    vf.setPointSize(8)
                    vf.setBold(True)
                    p.setFont(vf)
                    p.drawText(br, Qt.AlignmentFlag.AlignCenter, f'▶ {rec["ext"].upper()[:3]}')
                    bx -= 46
                elif rec['type'] == 'pdf':
                    br = QRect(bx - 36, by, 36, 19)
                    p.setBrush(QColor(220, 38, 38, 220))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(br, 4, 4)
                    p.setPen(QColor('#ffffff'))
                    vf = p.font()
                    vf.setPointSize(8)
                    vf.setBold(True)
                    p.setFont(vf)
                    p.drawText(br, Qt.AlignmentFlag.AlignCenter, 'PDF')
                    bx -= 40
                if rec.get('fav'):
                    br = QRect(bx - 21, by, 21, 19)
                    p.setBrush(QColor(0, 0, 0, 175))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(br, 4, 4)
                    p.setPen(QColor('#ff6b81'))
                    p.drawText(br, Qt.AlignmentFlag.AlignCenter, '♥')

                if is_hov:
                    foot_r = QRect(rect.left(), rect.bottom() - 27, rect.width(), 28)
                    grad = QLinearGradient(foot_r.left(), foot_r.top(), foot_r.left(), foot_r.bottom())
                    grad.setColorAt(0.0, QColor(0, 0, 0, 0))
                    grad.setColorAt(1.0, QColor(0, 0, 0, 195))
                    p.save()
                    p.setClipPath(path)
                    p.fillRect(foot_r, QBrush(grad))
                    p.setPen(QColor('#ffffff'))
                    ff = p.font()
                    ff.setPointSize(8)
                    ff.setBold(False)
                    p.setFont(ff)
                    txt = f'📍 {rec["placeCity"]}' if rec.get('placeCity') else rec['name']
                    elided = QFontMetrics(ff).elidedText(txt, Qt.TextElideMode.ElideRight, rect.width() - 12)
                    p.drawText(QRect(rect.left() + 6, foot_r.top() + 8, rect.width() - 12, 18),
                               Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
                    p.restore()

                if is_sel:
                    p.setPen(QPen(accent, 2.5))
                    p.setBrush(Qt.BrushStyle.NoBrush)
                    p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)
                    cb = QRect(rect.left() + 6, rect.top() + 6, 22, 22)
                    p.setBrush(accent)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawEllipse(cb)
                    p.setPen(QColor('#0b101b' if self.dark_theme else '#ffffff'))
                    cf = p.font()
                    cf.setBold(True)
                    cf.setPointSize(10)
                    p.setFont(cf)
                    p.drawText(cb, Qt.AlignmentFlag.AlignCenter, '✓')
                elif is_hov or sel_mode:
                    if is_hov:
                        p.setPen(QPen(QColor(99, 145, 255, 160), 2))
                        p.setBrush(Qt.BrushStyle.NoBrush)
                        p.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)
                    cb = QRect(rect.left() + 6, rect.top() + 6, 20, 20)
                    p.setBrush(QColor(0, 0, 0, 100))
                    p.setPen(QPen(QColor(255, 255, 255, 220), 1.6))
                    p.drawEllipse(cb)

        # Draw sleek right-edge Year/Month scrubber when library has >= 3 date groups
        if len(self._scrubber_stops) >= 3 and self._total_h > vp_h + 200:
            rail_x = vp_w - 22
            rail_top = 18
            rail_h = max(60, vp_h - 36)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(23, 26, 33, 190 if (self._scrub_hover or self._scrubbing) else 95) if self.dark_theme else QColor(255, 255, 255, 210 if (self._scrub_hover or self._scrubbing) else 120))
            p.drawRoundedRect(QRect(rail_x, rail_top, 18, rail_h), 9, 9)
            seen_yr = set()
            max_y = max(1, self._total_h - vp_h)
            for sy_pos, full_lbl, short_lbl in self._scrubber_stops:
                frac = min(1.0, max(0.0, sy_pos / max_y))
                dy = rail_top + 8 + int(frac * max(1, rail_h - 16))
                is_yr_first = short_lbl not in seen_yr
                seen_yr.add(short_lbl)
                p.setBrush(accent if is_yr_first else sub_col)
                r_dot = 3 if is_yr_first else 1.5
                p.drawEllipse(int(rail_x + 9 - r_dot), int(dy - r_dot), int(r_dot * 2), int(r_dot * 2))
            cur_frac = min(1.0, max(0.0, scroll_y / max_y))
            cur_y = rail_top + 8 + int(cur_frac * max(1, rail_h - 16))
            p.setBrush(accent)
            p.drawRoundedRect(QRect(rail_x + 4, cur_y - 6, 10, 12), 5, 5)
            if (self._scrubbing or self._scrub_hover) and self._scrub_label:
                pf = p.font()
                pf.setPointSize(9)
                pf.setBold(True)
                p.setFont(pf)
                tw = QFontMetrics(pf).horizontalAdvance(self._scrub_label) + 22
                py_pill = max(12, min(vp_h - 38, self._scrub_y - 14))
                pill_r = QRect(rail_x - tw - 10, py_pill, tw, 28)
                p.setBrush(accent)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(pill_r, 14, 14)
                p.setPen(QColor('#0b101b' if self.dark_theme else '#ffffff'))
                p.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, self._scrub_label)

        # Draw translucent Windows-Explorer-style drag-selection box
        if self._drag_active and self._press_pos_doc is not None and self._drag_cur_doc is not None:
            p1 = QPoint(self._press_pos_doc.x(), self._press_pos_doc.y() - scroll_y)
            p2 = QPoint(self._drag_cur_doc.x(), self._drag_cur_doc.y() - scroll_y)
            rb_r = QRect(p1, p2).normalized()
            rb_fill = QColor(99, 145, 255, 48) if self.dark_theme else QColor(37, 99, 235, 38)
            p.setBrush(rb_fill)
            p.setPen(QPen(accent, 1.5))
            p.drawRect(rb_r)
        p.end()

    def _in_scrubber(self, pos):
        return (
            len(self._scrubber_stops) >= 3
            and self._total_h > self.viewport().height() + 200
            and pos.x() >= self.viewport().width() - 26
        )

    def _scrub_to_y(self, y_px, do_scroll=True):
        vp_h = max(1, self.viewport().height())
        rail_top, rail_h = 18, max(60, vp_h - 36)
        frac = min(1.0, max(0.0, (y_px - rail_top - 8) / max(1, rail_h - 16)))
        max_sb = max(1, self.verticalScrollBar().maximum())
        target_y = int(frac * max_sb)
        lbl = ''
        for sy_pos, full_lbl, _ in self._scrubber_stops:
            if sy_pos <= target_y + 80:
                lbl = full_lbl
            else:
                break
        if not lbl and self._scrubber_stops:
            lbl = self._scrubber_stops[0][1]
        self._scrub_label = lbl
        self._scrub_y = int(y_px)
        if do_scroll:
            self.verticalScrollBar().setValue(target_y)
        self.viewport().update()

    def _reset_drag_state(self):
        self._drag_scroll_timer.stop()
        self._press_pos_vp = None
        self._press_pos_doc = None
        self._drag_cur_doc = None
        self._drag_last_vp = None
        self._drag_active = False
        self._drag_base_sel = set()

    def _update_drag_selection(self, vp_pos):
        scroll_y = self.verticalScrollBar().value()
        vp_w = self.viewport().width()
        cx = max(0, min(vp_w, vp_pos.x()))
        cy = max(0, min(max(self._total_h, self.viewport().height()), vp_pos.y() + scroll_y))
        self._drag_cur_doc = QPoint(cx, cy)

        sel_doc_r = QRect(self._press_pos_doc, self._drag_cur_doc).normalized()
        hit_ids = set()
        last_hit_idx = -1
        start_r = max(0, bisect.bisect_right(self._row_ys, sel_doc_r.top()) - 1) if self._row_ys else 0
        for row in self._rows[start_r:]:
            if row['y'] > sel_doc_r.bottom():
                break
            if row['type'] != 'tiles' or row['y'] + row['h'] < sel_doc_r.top():
                continue
            for col, idx in enumerate(row['indices']):
                if not isinstance(idx, int) or idx < 0:
                    continue
                tx = self._pad + col * (self._cell + self._gap)
                tile_r = QRect(tx, row['y'], self._cell, self._cell)
                if tile_r.intersects(sel_doc_r):
                    hit_ids.add(self.items[idx]['id'])
                    last_hit_idx = idx

        ctrl = bool(self._drag_mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(self._drag_mods & Qt.KeyboardModifier.ShiftModifier)
        if ctrl:
            new_sel = self._drag_base_sel ^ hit_ids
        elif shift:
            new_sel = self._drag_base_sel | hit_ids
        else:
            new_sel = hit_ids

        if new_sel != self.selected_ids:
            self.selected_ids = new_sel
            if last_hit_idx >= 0:
                self.last_sel_idx = last_hit_idx
            elif not new_sel:
                self.last_sel_idx = -1
            self.selection_changed.emit()
        self.viewport().update()

    def _on_drag_autoscroll(self):
        if not self._drag_active or self._drag_last_vp is None:
            self._drag_scroll_timer.stop()
            return
        y = self._drag_last_vp.y()
        vp_h = self.viewport().height()
        margin = 28
        delta = 0
        if y < margin:
            delta = -max(6, int((margin - y) * 0.85))
        elif y > vp_h - margin:
            delta = max(6, int((y - (vp_h - margin)) * 0.85))
        if delta != 0:
            sb = self.verticalScrollBar()
            old_v = sb.value()
            new_v = max(sb.minimum(), min(sb.maximum(), old_v + delta))
            if new_v != old_v:
                sb.setValue(new_v)
                self._update_drag_selection(self._drag_last_vp)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self._scrubbing:
            self._scrub_to_y(pos.y(), do_scroll=True)
            return
        if self._press_pos_vp is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            if not self._drag_active:
                dist = abs(pos.x() - self._press_pos_vp.x()) + abs(pos.y() - self._press_pos_vp.y())
                if dist >= 6:
                    self._drag_active = True
                    self.hovered_idx = -1
                    self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
                    if not self._drag_scroll_timer.isActive():
                        self._drag_scroll_timer.start()
            if self._drag_active:
                self._drag_last_vp = pos
                self._update_drag_selection(pos)
                return
        if self._in_scrubber(pos):
            self._scrub_hover = True
            self.hovered_idx = -1
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
            self._scrub_to_y(pos.y(), do_scroll=False)
            return
        if self._scrub_hover:
            self._scrub_hover = False
            self.viewport().update()
        kind, val, _ = self._hit_test(pos)
        new_hov = val if kind == 'tile' else -1
        if new_hov != self.hovered_idx:
            self.hovered_idx = new_hov
            self.viewport().update()
        if kind in ('tile', 'header_sel'):
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
        else:
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._scrubbing:
            self._scrubbing = False
            self.viewport().update()
        if event.button() == Qt.MouseButton.LeftButton and self._press_pos_vp is not None:
            was_drag = self._drag_active
            self._reset_drag_state()
            if was_drag:
                self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
                self.viewport().update()
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        if not self._drag_active and (self.hovered_idx != -1 or self._scrub_hover):
            self.hovered_idx = -1
            self._scrub_hover = False
            self.viewport().update()
        super().leaveEvent(event)

    def _toggle_index(self, idx, shift=False):
        if shift and self.last_sel_idx >= 0:
            a, b = min(self.last_sel_idx, idx), max(self.last_sel_idx, idx)
            for i in range(a, b + 1):
                self.selected_ids.add(self.items[i]['id'])
        else:
            fid = self.items[idx]['id']
            if fid in self.selected_ids:
                self.selected_ids.remove(fid)
            else:
                self.selected_ids.add(fid)
        self.last_sel_idx = idx
        self.viewport().update()
        self.selection_changed.emit()

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        if event.button() == Qt.MouseButton.LeftButton and self._in_scrubber(pos):
            self._scrubbing = True
            self._scrub_to_y(pos.y(), do_scroll=True)
            return
        kind, val, in_cb = self._hit_test(pos)
        if event.button() == Qt.MouseButton.RightButton and kind == 'tile':
            sel = self.selected_records()
            if self.items[val]['id'] not in self.selected_ids:
                self.selected_ids = {self.items[val]['id']}
                self.last_sel_idx = val
                self.viewport().update()
                self.selection_changed.emit()
                sel = [self.items[val]]
            self.context_menu_requested.emit(self.viewport().mapToGlobal(pos), sel)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if kind == 'header_sel':
            ids = val['ids']
            if all(fid in self.selected_ids for fid in ids):
                for fid in ids:
                    self.selected_ids.discard(fid)
            else:
                for fid in ids:
                    self.selected_ids.add(fid)
            self.viewport().update()
            self.selection_changed.emit()
            return
        mods = event.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        scroll_y = self.verticalScrollBar().value()
        self._drag_base_sel = set(self.selected_ids)
        self._press_pos_vp = pos
        self._press_pos_doc = QPoint(pos.x(), pos.y() + scroll_y)
        self._drag_cur_doc = QPoint(pos.x(), pos.y() + scroll_y)
        self._drag_last_vp = pos
        self._drag_mods = mods
        self._drag_active = False

        if kind == 'tile':
            fid = self.items[val]['id']
            if in_cb or ctrl:
                self._toggle_index(val, shift=False)
            elif shift and self.last_sel_idx >= 0:
                self._toggle_index(val, shift=True)
            else:
                self.selected_ids = {fid}
                self.last_sel_idx = val
                self.viewport().update()
                self.selection_changed.emit()
            return
        if kind is None and self.selected_ids and not (ctrl or shift):
            self.clear_selection()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            if self._in_scrubber(pos):
                return
            kind, val, in_cb = self._hit_test(pos)
            if kind == 'tile' and not in_cb:
                self.open_item.emit(val)
                return
        super().mouseDoubleClickEvent(event)

    def _ensure_index_visible(self, target_idx):
        if not (0 <= target_idx < len(self.items)):
            return
        sb = self.verticalScrollBar()
        vp_h = self.viewport().height()
        for row in self._rows:
            if row['type'] != 'tiles':
                continue
            idxs = row['indices']
            if target_idx in idxs:
                ry, rh = row['y'], row['h']
                cur_v = sb.value()
                if ry < cur_v + 12:
                    sb.setValue(max(0, ry - 12))
                elif ry + rh > cur_v + vp_h - 12:
                    sb.setValue(min(sb.maximum(), ry + rh - vp_h + 12))
                break

    def _move_selection_by_key(self, key, shift=False):
        n = len(self.items)
        if n == 0:
            return
        cur = self.last_sel_idx
        if cur < 0 or cur >= n:
            if self.selected_ids:
                cur = next((i for i, r in enumerate(self.items) if r['id'] in self.selected_ids), 0)
            else:
                cur = 0
        cols = max(1, self._cols)
        if key == Qt.Key.Key_Left:
            nxt = max(0, cur - 1)
        elif key == Qt.Key.Key_Right:
            nxt = min(n - 1, cur + 1)
        elif key == Qt.Key.Key_Up:
            nxt = max(0, cur - cols)
        elif key == Qt.Key.Key_Down:
            nxt = min(n - 1, cur + cols)
        else:
            return
        if shift:
            anchor = getattr(self, '_shift_anchor_idx', -1)
            if anchor < 0 or anchor >= n:
                anchor = cur
            self._shift_anchor_idx = anchor
            a, b = min(anchor, nxt), max(anchor, nxt)
            self.selected_ids = {self.items[i]['id'] for i in range(a, b + 1)}
        else:
            self._shift_anchor_idx = nxt
            self.selected_ids = {self.items[nxt]['id']}
        self.last_sel_idx = nxt
        self.hovered_idx = nxt
        self._ensure_index_visible(nxt)
        self.viewport().update()
        self.selection_changed.emit()

    def keyPressEvent(self, event):
        k = event.key()
        if (event.modifiers() & Qt.KeyboardModifier.ControlModifier) and k == Qt.Key.Key_A:
            if self.items:
                self.selected_ids = {r['id'] for r in self.items}
                self.last_sel_idx = len(self.items) - 1
                self.viewport().update()
                self.selection_changed.emit()
            return
        if k in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            self._move_selection_by_key(k, shift=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            event.accept()
            return
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if 0 <= self.last_sel_idx < len(self.items) and self.items[self.last_sel_idx]['id'] in self.selected_ids:
                self.open_item.emit(self.last_sel_idx)
                return
            if self.selected_ids:
                for i, rec in enumerate(self.items):
                    if rec['id'] in self.selected_ids:
                        self.open_item.emit(i)
                        return
        if k == Qt.Key.Key_Escape:
            self.clear_selection()
            return
        super().keyPressEvent(event)


class PhotoListModel(QAbstractListModel):
    def __init__(self, thumb_cache, roots_map):
        super().__init__()
        self.items = []
        self.id_to_row = {}
        self.thumb_cache = thumb_cache
        self.roots_map = roots_map
        self.thumb_cache.ready.connect(self._on_thumb_ready)

    def set_items(self, items):
        self.beginResetModel()
        self.items = list(items)
        self.id_to_row = {r['id']: i for i, r in enumerate(self.items)}
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.items):
            return None
        rec = self.items[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return rec
        if role == Qt.ItemDataRole.DisplayRole:
            return rec['name']
        if role == Qt.ItemDataRole.ToolTipRole:
            rname = self.roots_map.get(rec['rootId'], {}).get('name', '')
            place = f"\n📍 {rec['placeCity']}" if rec.get('placeCity') else ''
            return f"{rec['name']}\n{fmt_datetime(rec['dateTaken'])}{place}\n{rname} / {rec['folder']}\n{fmt_bytes(rec['size'])}"
        return None

    @Slot(str)
    def _on_thumb_ready(self, file_id):
        row = self.id_to_row.get(file_id)
        if row is not None:
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx)

    def refresh_row(self, file_id):
        row = self.id_to_row.get(file_id)
        if row is not None:
            idx = self.index(row, 0)
            self.dataChanged.emit(idx, idx)


class PhotoTileDelegate(QStyledItemDelegate):
    def __init__(self, thumb_cache, roots_map, parent=None):
        super().__init__(parent)
        self.thumb_cache = thumb_cache
        self.roots_map = roots_map
        self.tile_size = 168
        self.dark_theme = True

    def sizeHint(self, option, index):
        return QSize(self.tile_size + 6, self.tile_size + 6)

    def paint(self, painter, option, index):
        rec = index.data(Qt.ItemDataRole.UserRole)
        if not rec:
            return

        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = option.rect.adjusted(3, 3, -3, -3)
        is_sel = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hov = bool(option.state & QStyle.StateFlag.State_MouseOver)

        card_bg = QColor('#1f242e') if self.dark_theme else QColor('#e5e8ee')
        sub_col = QColor('#98a2b3') if self.dark_theme else QColor('#586173')
        accent = QColor('#6391ff') if self.dark_theme else QColor('#2563eb')

        path = QPainterPath()
        path.addRoundedRect(rect, 6, 6)
        painter.fillPath(path, card_bg)

        rinfo = self.roots_map.get(rec['rootId'], {})
        full_path = os.path.normpath(os.path.join(rinfo.get('path', ''), rec['relPath'])) if rinfo.get('path') else ''
        pm = self.thumb_cache.get(rec['id'], full_path)

        draw_rect = rect.adjusted(5, 5, -5, -5) if is_sel else rect
        if pm and not pm.isNull():
            painter.save()
            clip_p = QPainterPath()
            clip_p.addRoundedRect(draw_rect, 5 if is_sel else 6, 5 if is_sel else 6)
            painter.setClipPath(clip_p)
            painter.drawPixmap(draw_rect, pm)
            painter.restore()
        else:
            painter.setPen(sub_col)
            f = painter.font()
            f.setBold(True)
            f.setPointSize(10)
            painter.setFont(f)
            lbl = f'▶ {rec["ext"].upper()}' if rec['type'] == 'video' else rec['ext'].upper()
            painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, lbl)

        bx = rect.right() - 6
        by = rect.top() + 6
        if rec['type'] == 'video':
            br = QRect(bx - 42, by, 42, 19)
            painter.setBrush(QColor(0, 0, 0, 175))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(br, 4, 4)
            painter.setPen(QColor('#ffffff'))
            vf = painter.font()
            vf.setPointSize(8)
            vf.setBold(True)
            painter.setFont(vf)
            painter.drawText(br, Qt.AlignmentFlag.AlignCenter, f'▶ {rec["ext"].upper()[:3]}')
            bx -= 46

        if rec.get('fav'):
            br = QRect(bx - 21, by, 21, 19)
            painter.setBrush(QColor(0, 0, 0, 175))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(br, 4, 4)
            painter.setPen(QColor('#ff6b81'))
            painter.drawText(br, Qt.AlignmentFlag.AlignCenter, '♥')

        if is_hov:
            foot_h = 28
            foot_r = QRect(rect.left(), rect.bottom() - foot_h + 1, rect.width(), foot_h)
            grad = QLinearGradient(foot_r.left(), foot_r.top(), foot_r.left(), foot_r.bottom())
            grad.setColorAt(0.0, QColor(0, 0, 0, 0))
            grad.setColorAt(1.0, QColor(0, 0, 0, 195))
            painter.save()
            painter.setClipPath(path)
            painter.fillRect(foot_r, QBrush(grad))
            painter.setPen(QColor('#ffffff'))
            ff = painter.font()
            ff.setPointSize(8)
            ff.setBold(False)
            painter.setFont(ff)
            fm = QFontMetrics(ff)
            txt = f'📍 {rec["placeCity"]}' if rec.get('placeCity') else rec['name']
            elided = fm.elidedText(txt, Qt.TextElideMode.ElideRight, rect.width() - 12)
            painter.drawText(QRect(rect.left() + 6, foot_r.top() + 8, rect.width() - 12, 18),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)
            painter.restore()

        if is_sel:
            painter.setPen(QPen(accent, 2.5))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)
            cb = QRect(rect.left() + 6, rect.top() + 6, 22, 22)
            painter.setBrush(accent)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(cb)
            painter.setPen(QColor('#0b101b' if self.dark_theme else '#ffffff'))
            cf = painter.font()
            cf.setBold(True)
            cf.setPointSize(10)
            painter.setFont(cf)
            painter.drawText(cb, Qt.AlignmentFlag.AlignCenter, '✓')
        elif is_hov:
            painter.setPen(QPen(QColor(99, 145, 255, 160), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(rect.adjusted(1, 1, -1, -1), 6, 6)
            cb = QRect(rect.left() + 6, rect.top() + 6, 20, 20)
            painter.setBrush(QColor(0, 0, 0, 95))
            painter.setPen(QPen(QColor(255, 255, 255, 210), 1.6))
            painter.drawEllipse(cb)

        painter.restore()


# ==================== REUSABLE COLLAGE & AVATAR CARDS ====================
def _draw_confidential_mask(painter, rect, dark_theme=True, show_hint=True):
    '''Draw a privacy mask over hidden/confidential thumbnails until double-clicked to open.'''
    painter.save()
    cp = QPainterPath()
    cp.addRoundedRect(rect, 6, 6)
    painter.setClipPath(cp)
    bg = QColor('#131720') if dark_theme else QColor('#262c38')
    painter.fillRect(rect, bg)
    painter.setPen(QPen(QColor(255, 255, 255, 11), 1))
    step = 14
    for x in range(rect.left() - rect.height(), rect.right() + step, step):
        painter.drawLine(x, rect.bottom(), x + rect.height(), rect.top())
    cy = rect.center().y()
    f_ico = painter.font()
    f_ico.setPointSize(16 if rect.height() >= 110 else 12)
    f_ico.setBold(False)
    painter.setFont(f_ico)
    painter.setPen(QColor('#f5b041'))
    painter.drawText(QRect(rect.left(), cy - 30, rect.width(), 24), Qt.AlignmentFlag.AlignCenter, '🔒')

    f_lbl = painter.font()
    f_lbl.setPointSize(9 if rect.width() >= 130 else 8)
    f_lbl.setBold(True)
    painter.setFont(f_lbl)
    painter.setPen(QColor('#eef1f6'))
    painter.drawText(QRect(rect.left() + 4, cy - 2, rect.width() - 8, 20), Qt.AlignmentFlag.AlignCenter, 'CONFIDENTIAL')

    if show_hint and rect.height() >= 105:
        f_sub = painter.font()
        f_sub.setPointSize(7)
        f_sub.setBold(False)
        painter.setFont(f_sub)
        painter.setPen(QColor('#98a2b3'))
        painter.drawText(QRect(rect.left() + 4, cy + 18, rect.width() - 8, 16), Qt.AlignmentFlag.AlignCenter, 'Double-click to view')
    painter.restore()


def make_confidential_cover(width=218, height=136, dark_theme=True):
    pm = QPixmap(width, height)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    _draw_confidential_mask(p, QRect(0, 0, width, height), dark_theme=dark_theme, show_hint=False)
    p.end()
    return pm


def make_collage_pixmap(file_ids, width=220, height=136):
    pm = QPixmap(width, height)
    pm.fill(QColor('#1f242e'))
    picks = [fid for fid in file_ids if os.path.exists(thumb_path_for(fid))][:4]
    if not picks:
        return pm
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    if len(picks) == 1:
        src = QPixmap(thumb_path_for(picks[0]))
        if not src.isNull():
            p.drawPixmap(0, 0, width, height, src.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
    else:
        hw, hh = width // 2 - 1, height // 2 - 1
        coords = [(0, 0), (hw + 2, 0), (0, hh + 2), (hw + 2, hh + 2)]
        for idx, fid in enumerate(picks):
            src = QPixmap(thumb_path_for(fid))
            if not src.isNull():
                x, y = coords[idx]
                sc = src.scaled(hw, hh, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                cx = max(0, (sc.width() - hw) // 2)
                cy = max(0, (sc.height() - hh) // 2)
                p.drawPixmap(x, y, sc, cx, cy, hw, hh)
    p.end()
    return pm


_AVATAR_CACHE = {}

def make_circle_avatar(img_path, size=96):
    ck = (img_path or '', size)
    cached = _AVATAR_CACHE.get(ck)
    if cached is not None:
        return cached
    out = QPixmap(size, size)
    out.fill(Qt.GlobalColor.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    clip = QPainterPath()
    clip.addEllipse(1, 1, size - 2, size - 2)
    p.setClipPath(clip)
    if img_path and os.path.exists(img_path):
        src = QPixmap(img_path)
        if not src.isNull():
            sc = src.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            cx = max(0, (sc.width() - size) // 2)
            cy = max(0, (sc.height() - size) // 2)
            p.drawPixmap(0, 0, sc, cx, cy, size, size)
    else:
        p.fillRect(0, 0, size, size, QColor('#1f242e'))
    p.setClipping(False)
    p.setPen(QPen(QColor('#2a313f'), 2))
    p.drawEllipse(1, 1, size - 2, size - 2)
    p.end()
    if len(_AVATAR_CACHE) > 2000:
        _AVATAR_CACHE.clear()
    _AVATAR_CACHE[ck] = out
    return out



# ==================== PICASA-STYLE VIRTUALIZED PEOPLE SPLIT VIEW ====================
class PeopleListModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.entries = []
        self.id_to_row = {}

    def set_entries(self, entries):
        self.beginResetModel()
        self.entries = list(entries)
        self.id_to_row = {e['person']['personId']: i for i, e in enumerate(self.entries)}
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.entries)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or index.row() >= len(self.entries):
            return None
        e = self.entries[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return e
        if role == Qt.ItemDataRole.DisplayRole:
            return e['person']['name']
        return None


class PeopleListDelegate(QStyledItemDelegate):
    '''60 FPS virtualized left-side person list row (circular avatar + name + count + ?N badge, NO checkboxes).'''
    def __init__(self, face_cache, parent=None):
        super().__init__(parent)
        self.face_cache = face_cache
        self.dark_theme = True

    def sizeHint(self, option, index):
        return QSize(230, 68)

    def paint(self, painter, option, index):
        e = index.data(Qt.ItemDataRole.UserRole)
        if not e:
            return
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = option.rect.adjusted(4, 2, -4, -2)
        is_sel = bool(option.state & QStyle.StateFlag.State_Selected)
        is_hov = bool(option.state & QStyle.StateFlag.State_MouseOver)
        accent = QColor('#6391ff') if self.dark_theme else QColor('#2563eb')
        text_col = QColor('#eef1f6') if self.dark_theme else QColor('#161920')
        sub_col = QColor('#98a2b3') if self.dark_theme else QColor('#586173')
        amber = QColor('#f5b041') if self.dark_theme else QColor('#d97706')

        if is_sel:
            painter.setBrush(QColor(99, 145, 255, 42) if self.dark_theme else QColor(37, 99, 235, 32))
            painter.setPen(QPen(accent, 1.4))
            painter.drawRoundedRect(rect, 8, 8)
        elif is_hov:
            painter.setBrush(QColor('#252b37') if self.dark_theme else QColor('#e5e8ee'))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 8, 8)

        av_r = QRect(rect.left() + 8, rect.top() + (rect.height() - 52) // 2, 52, 52)
        cov_fid = e.get('cover_face_id') or e['person']['personId']
        pm = self.face_cache.get(cov_fid, e.get('avatar') or '', size=104)
        painter.save()
        cp = QPainterPath()
        cp.addEllipse(av_r)
        painter.setClipPath(cp)
        if pm and not pm.isNull():
            painter.drawPixmap(av_r, pm)
        else:
            painter.fillRect(av_r, QColor('#1f242e') if self.dark_theme else QColor('#dce0e8'))
        painter.restore()
        painter.setPen(QPen(accent if is_sel else QColor('#2a313f'), 1.2))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(av_r)

        sug_cnt = e.get('suggested_count', 0)
        badge_w = 0
        if sug_cnt > 0 and not e.get('ignored'):
            btxt = f'?{fmt_num(sug_cnt)}'
            bf = painter.font()
            bf.setPointSize(8)
            bf.setBold(True)
            painter.setFont(bf)
            badge_w = max(26, QFontMetrics(bf).horizontalAdvance(btxt) + 12)
            br = QRect(rect.right() - badge_w - 8, rect.top() + (rect.height() - 20) // 2, badge_w, 20)
            painter.setBrush(QColor(245, 176, 65, 42))
            painter.setPen(QPen(amber, 1))
            painter.drawRoundedRect(br, 10, 10)
            painter.setPen(amber)
            painter.drawText(br, Qt.AlignmentFlag.AlignCenter, btxt)
            badge_w += 10

        tx = av_r.right() + 10
        tw = max(40, rect.right() - tx - badge_w - 8)
        nf = painter.font()
        nf.setPointSize(10)
        nf.setBold(is_sel or e.get('named', False))
        painter.setFont(nf)
        painter.setPen(accent if is_sel else text_col)
        name_el = QFontMetrics(nf).elidedText(e['person']['name'], Qt.TextElideMode.ElideRight, tw)
        painter.drawText(QRect(tx, rect.top() + 12, tw, 22), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, name_el)

        sf = painter.font()
        sf.setPointSize(8)
        sf.setBold(False)
        painter.setFont(sf)
        painter.setPen(sub_col)
        conf_cnt = e.get('confirmed_count', e['photo_count'])
        sub_txt = f'{fmt_num(conf_cnt)} face(s)' if not sug_cnt else f'{fmt_num(conf_cnt)} confirmed · {fmt_num(sug_cnt)} suggested'
        sub_el = QFontMetrics(sf).elidedText(sub_txt, Qt.TextElideMode.ElideRight, tw)
        painter.drawText(QRect(tx, rect.top() + 34, tw, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, sub_el)
        painter.restore()


class PeoplePrefetchWorker(QThread):
    '''Background predictive prefetcher for PeopleFacesView: aggressively decodes batches of 240+
    upcoming face or photo thumbnails ahead of the current scroll position so scrolling is 60 FPS.'''
    face_ready = Signal(str, QImage)
    photo_ready = Signal(str, QImage)

    def __init__(self, tasks, zoom_to_faces=True, parent=None):
        super().__init__(parent)
        self.tasks = list(tasks)  # [(key_or_fid, path, size)]
        self.zoom_to_faces = bool(zoom_to_faces)
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        for key, path, sz in self.tasks:
            if self._cancel:
                return
            if not path:
                continue
            try:
                if self.zoom_to_faces:
                    if not os.path.exists(path):
                        continue
                    img = QImage(path)
                    if img.isNull():
                        continue
                    w, h = img.width(), img.height()
                    side = min(w, h)
                    if side > 0 and w != h:
                        img = img.copy((w - side) // 2, (h - side) // 2, side, side)
                    if img.width() != sz:
                        img = img.scaled(sz, sz, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    img = auto_lighten_dark_qimage(img)
                    if not self._cancel:
                        self.face_ready.emit(key, img)
                else:
                    tpath = ensure_thumb_file(key, path)
                    if not tpath or self._cancel:
                        continue
                    img = QImage(tpath)
                    if img.isNull():
                        continue
                    w, h = img.width(), img.height()
                    side = min(w, h)
                    if side > 0 and w != h:
                        img = img.copy((w - side) // 2, (h - side) // 2, side, side)
                    if img.width() > 260:
                        img = img.scaled(260, 260, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
                    if not self._cancel:
                        self.photo_ready.emit(key, img)
            except Exception:
                continue


class PeopleFacesView(QAbstractScrollArea):
    '''60 FPS virtualized right-side Picasa face grid:
    - Shows ALL confirmed + suggested faces (never hides confirmed photos), sorted highest match -> lowest match
    - Only retains Cross (✕) on thumbnail + inline % match people dropdown (no tick mark, no checkboxes)
    - Single click selects, drag-and-select marquee multi-selects (like Explorer), double click opens inline'''
    open_face = Signal(dict)
    accept_suggestion = Signal(dict)
    reject_face = Signal(dict)
    reassign_dropdown_requested = Signal(object, dict)
    selection_changed = Signal()
    context_menu_requested = Signal(object, dict)

    def __init__(self, face_cache, thumb_cache, roots_map, parent=None):
        super().__init__(parent)
        self.face_cache = face_cache
        self.thumb_cache = thumb_cache
        self.roots_map = roots_map
        self.person_name = ''
        self.is_ignored_person = False
        self.is_unnamed_group = False
        self.suggestions_only_mode = False
        self.items = []
        self.selected_face_ids = set()
        self.last_sel_idx = -1
        self.zoom_to_faces = True
        self.tile_size = 156
        self.dark_theme = True

        self._rows = []
        self._row_ys = []
        self._total_h = 0
        self._cached_date_groups = []
        self._groups_dirty = True
        self._loading_msg = ''
        self._last_layout_vp_w = -1
        self._cols = 4
        self._cell = 156
        self._gap = 10
        self._pad = 14
        self._hover_key = None  # (idx, part)

        # Rubber-band drag-select (marquee) state
        self._press_pos_vp = None
        self._press_pos_doc = None
        self._drag_cur_doc = None
        self._drag_last_vp = None
        self._drag_active = False
        self._drag_mods = Qt.KeyboardModifier.NoModifier
        self._drag_base_sel = set()
        self._drag_scroll_timer = QTimer(self)
        self._drag_scroll_timer.setInterval(25)
        self._drag_scroll_timer.timeout.connect(self._on_drag_autoscroll)

        self.setFrameShape(QFrame.Shape.NoFrame)
        self.viewport().setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._repaint_timer = QTimer(self)
        self._repaint_timer.setSingleShot(True)
        self._repaint_timer.setInterval(33)
        self._repaint_timer.timeout.connect(self.viewport().update)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(90)
        self._resize_timer.timeout.connect(self._on_debounced_resize)
        self._prefetch_worker = None
        self._prefetch_batch_size = 240
        self._prefetch_timer = QTimer(self)
        self._prefetch_timer.setSingleShot(True)
        self._prefetch_timer.setInterval(55)
        self._prefetch_timer.timeout.connect(self._kick_prefetch)
        self.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)
        self.face_cache.ready.connect(self._schedule_repaint)
        self.thumb_cache.ready.connect(self._schedule_repaint)

    def _schedule_repaint(self, _k=None):
        if not self._repaint_timer.isActive():
            self._repaint_timer.start()

    def _on_debounced_resize(self):
        self._rebuild_layout()
        self.viewport().update()

    def _reset_drag_state(self):
        self._drag_scroll_timer.stop()
        self._press_pos_vp = None
        self._press_pos_doc = None
        self._drag_cur_doc = None
        self._drag_last_vp = None
        self._drag_active = False
        self._drag_base_sel = set()

    def stop_prefetch(self):
        self._prefetch_timer.stop()
        if self._prefetch_worker is not None and self._prefetch_worker.isRunning():
            self._prefetch_worker.cancel()

    def _on_scroll_changed(self, _val=0):
        if self.items:
            self._prefetch_timer.start()

    def _first_visible_item_idx(self):
        if not self._rows or not self.items:
            return 0
        scroll_y = self.verticalScrollBar().value()
        r_idx = max(0, bisect.bisect_right(self._row_ys, scroll_y) - 1)
        for row in self._rows[r_idx:]:
            if row['type'] == 'tiles':
                return row['start']
        return max(0, len(self.items) - 1)

    def _kick_prefetch(self):
        if not self.items:
            return
        if self._prefetch_worker is not None and self._prefetch_worker.isRunning():
            self._prefetch_worker.cancel()
        anchor = self._first_visible_item_idx()
        # Anticipate scroll-down: preload next 240 items ahead + 24 items just above viewport
        lo = max(0, anchor - 24)
        hi = min(len(self.items), anchor + self._prefetch_batch_size)
        order_idxs = list(range(anchor, hi)) + list(range(anchor - 1, lo - 1, -1))
        tasks = []
        if self.zoom_to_faces:
            for i in order_idxs:
                it = self.items[i]
                fid = it['faceId']
                if not self.face_cache.has(fid, 180):
                    tp = it.get('faceThumb') or ''
                    if tp:
                        tasks.append((f'{fid}:180', tp, 180))
        else:
            for i in order_idxs:
                rec = self.items[i]['file']
                file_id = rec['id']
                if not self.thumb_cache.has(file_id):
                    rinfo = self.roots_map.get(rec['rootId'], {})
                    fp = os.path.normpath(os.path.join(rinfo.get('path', ''), rec['relPath'])) if rinfo.get('path') else ''
                    if fp:
                        tasks.append((file_id, fp, 260))
        if not tasks:
            return
        w = PeoplePrefetchWorker(tasks, zoom_to_faces=self.zoom_to_faces, parent=self)
        w.face_ready.connect(self.face_cache.put_preloaded)
        w.photo_ready.connect(self.thumb_cache.put_preloaded)
        self._prefetch_worker = w
        w.start()

    def set_loading(self, person_name):
        self.stop_prefetch()
        self._reset_drag_state()
        self.person_name = person_name or ''
        self._loading_msg = f'Loading photos for {self.person_name}...' if self.person_name else 'Loading...'
        self.items = []
        self._cached_date_groups = []
        self._groups_dirty = False
        self._rows = []
        self._row_ys = []
        self._total_h = 0
        self.verticalScrollBar().setRange(0, 0)
        self.viewport().update()

    def set_data(self, person_name, all_items, is_ignored=False, reset_scroll=True, suggestions_only=False, is_unnamed_group=False):
        prev = self.verticalScrollBar().value()
        self._reset_drag_state()
        self._loading_msg = ''
        self.person_name = person_name or ''
        self.is_ignored_person = bool(is_ignored)
        self.is_unnamed_group = bool(is_unnamed_group)
        self.suggestions_only_mode = bool(suggestions_only) and (not self.is_ignored_person)
        self.items = list(all_items or [])
        valid = {it['faceId'] for it in self.items}
        self.selected_face_ids.intersection_update(valid)
        if not self.selected_face_ids:
            self.last_sel_idx = -1
        self._hover_key = None
        self._groups_dirty = True
        self._rebuild_layout()
        sb = self.verticalScrollBar()
        sb.setValue(0 if reset_scroll else min(prev, sb.maximum()))
        self.viewport().update()
        if self.items:
            self._prefetch_timer.start()
        else:
            self.stop_prefetch()

    def clear_selection(self):
        if self.selected_face_ids:
            self.selected_face_ids.clear()
            self.last_sel_idx = -1
            self.viewport().update()
            self.selection_changed.emit()

    def selected_items(self):
        return [it for it in self.items if it['faceId'] in self.selected_face_ids]

    def set_zoom_to_faces(self, enabled):
        changed = (self.zoom_to_faces != bool(enabled))
        self.zoom_to_faces = bool(enabled)
        self.viewport().update()
        if changed and self.items:
            self._prefetch_timer.start()

    def set_tile_size(self, sz):
        self.tile_size = max(110, min(250, int(sz)))
        self._rebuild_layout()
        self.viewport().update()

    def _rebuild_layout(self):
        vp_w = max(240, self.viewport().width())
        usable_w = vp_w - self._pad * 2
        self._cols = max(2, int((usable_w + self._gap) // (self.tile_size + self._gap)))
        self._cell = int((usable_w - self._gap * (self._cols - 1)) / self._cols)
        tile_h = self._cell + 32

        rows = []
        y = self._pad
        if self.items:
            sug_cnt = sum(1 for it in self.items if not it.get('confirmed', True))
            hdr_amber = False
            if self.is_ignored_person:
                hdr_lbl = f'Faces ({fmt_num(len(self.items))}) · Grouped by date (newest first)'
            elif self.is_unnamed_group:
                psug_cnt = sum(1 for it in self.items if it.get('suggestedPid'))
                hdr_lbl = f'Unnamed People ({fmt_num(len(self.items))}) · {fmt_num(psug_cnt)} suggested match(es) · Timeline (newest first)' if psug_cnt else f'Unnamed People ({fmt_num(len(self.items))}) · Timeline (newest first)'
            elif self.suggestions_only_mode:
                hdr_lbl = f'Suggestions Only — ? ({fmt_num(len(self.items))}) · Review before Confirm All / Reject All · Grouped by date (newest first)'
                hdr_amber = True
            elif sug_cnt:
                hdr_lbl = f'All Faces ({fmt_num(len(self.items))}) · {fmt_num(sug_cnt)} to review (?) · Grouped by date (newest first)'
            else:
                hdr_lbl = f'All Faces ({fmt_num(len(self.items))}) · Grouped by date (newest first)'
            rows.append({'type': 'header', 'y': y, 'h': 28, 'label': hdr_lbl, 'amber': hdr_amber})
            y += 32

            if self._groups_dirty:
                # Compute date groups once per set_data (never re-computed on resize/show)
                date_groups = []
                cur_key = None
                cur_lbl = None
                cur_start = 0
                fromtimestamp = datetime.fromtimestamp
                for idx, it in enumerate(self.items):
                    ts_ms = (it.get('file') or {}).get('dateTaken')
                    if ts_ms:
                        try:
                            dt = fromtimestamp(ts_ms / 1000.0)
                            dk = dt.strftime('%Y-%m-%d')
                            dlbl = dt.strftime('%a, %d %b %Y')
                        except Exception:
                            dk, dlbl = '0000-00-00', 'Unknown Date'
                    else:
                        dk, dlbl = '0000-00-00', 'Unknown Date'
                    if dk != cur_key:
                        if cur_key is not None:
                            date_groups.append((cur_lbl, cur_start, idx))
                        cur_key = dk
                        cur_lbl = dlbl
                        cur_start = idx
                if cur_key is not None:
                    date_groups.append((cur_lbl, cur_start, len(self.items)))
                self._cached_date_groups = date_groups
                self._groups_dirty = False

            for dlbl, g_start, g_end in self._cached_date_groups:
                cnt = g_end - g_start
                rows.append({
                    'type': 'header', 'y': y, 'h': 28,
                    'label': f'{dlbl}  ({fmt_num(cnt)})', 'amber': False
                })
                y += 30
                for i in range(g_start, g_end, self._cols):
                    chunk_end = min(i + self._cols, g_end)
                    rows.append({
                        'type': 'tiles', 'y': y, 'h': tile_h,
                        'start': i, 'items': self.items[i:chunk_end]
                    })
                    y += tile_h + self._gap
                y += 8

        self._rows = rows
        self._row_ys = [r['y'] for r in rows]
        self._total_h = max(0, y + 40)
        sb = self.verticalScrollBar()
        sb.setRange(0, max(0, self._total_h - self.viewport().height()))
        sb.setPageStep(self.viewport().height())
        sb.setSingleStep(48)

    def showEvent(self, event):
        super().showEvent(event)
        vp_w = self.viewport().width()
        if self.items and (not self._rows or vp_w != self._last_layout_vp_w):
            self._last_layout_vp_w = vp_w
            self._rebuild_layout()
            self.viewport().update()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._resize_timer.start()

    def wheelEvent(self, event):
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            delta = event.angleDelta().y()
            if delta != 0:
                self.set_tile_size(self.tile_size + (14 if delta > 0 else -14))
                event.accept()
                return
        super().wheelEvent(event)

    def _tile_rects(self, tx, sy, has_tick=False):
        card_r = QRect(tx, sy, self._cell, self._cell + 32)
        img_r = QRect(tx + 4, sy + 4, self._cell - 8, self._cell - 8)
        bar_y = sy + self._cell
        if has_tick:
            tick_r = QRect(tx + self._cell - 62, bar_y + 1, 26, 24)
            cross_r = QRect(tx + self._cell - 32, bar_y + 1, 28, 24)
            combo_r = QRect(tx + 4, bar_y + 1, max(44, self._cell - 70), 24)
        else:
            tick_r = QRect()
            combo_r = QRect(tx + 4, bar_y + 1, max(54, self._cell - 42), 24)
            cross_r = QRect(tx + self._cell - 34, bar_y + 1, 30, 24)
        return card_r, img_r, combo_r, cross_r, tick_r

    def _item_dropdown_global_pos(self, target_idx):
        scroll_y = self.verticalScrollBar().value()
        for row in self._rows:
            if row['type'] != 'tiles':
                continue
            start = row['start']
            if start <= target_idx < start + len(row['items']):
                col = target_idx - start
                tx = self._pad + col * (self._cell + self._gap)
                sy = row['y'] - scroll_y
                _, _, combo_r, _, _ = self._tile_rects(tx, sy)
                return self.viewport().mapToGlobal(QPoint(combo_r.left(), combo_r.bottom() + 2))
        return self.viewport().mapToGlobal(QPoint(0, 0))

    def _hit_test(self, pos):
        if not self._rows:
            return (-1, None, None)
        scroll_y = self.verticalScrollBar().value()
        mx, my = pos.x(), pos.y() + scroll_y
        r_idx = bisect.bisect_right(self._row_ys, my) - 1
        if 0 <= r_idx < len(self._rows):
            row = self._rows[r_idx]
            if row['type'] == 'tiles' and row['y'] <= my < row['y'] + row['h']:
                col = int((mx - self._pad) // (self._cell + self._gap))
                if 0 <= col < len(row['items']):
                    tx = self._pad + col * (self._cell + self._gap)
                    if tx <= mx <= tx + self._cell:
                        item = row['items'][col]
                        idx = row['start'] + col
                        has_tick = bool(self.is_unnamed_group and item.get('suggestedPid'))
                        _, img_r, combo_r, cross_r, tick_r = self._tile_rects(tx, row['y'], has_tick=has_tick)
                        if not self.is_ignored_person:
                            if has_tick and tick_r.contains(mx, my):
                                return (idx, 'tick', item)
                            if cross_r.contains(mx, my):
                                return (idx, 'cross', item)
                            if combo_r.contains(mx, my):
                                return (idx, 'dropdown', item)
                        if img_r.contains(mx, my):
                            return (idx, 'img', item)
                        return (idx, 'card', item)
        return (-1, None, None)

    def paintEvent(self, event):
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        vp_w, vp_h = self.viewport().width(), self.viewport().height()
        bg = QColor('#0f1115') if self.dark_theme else QColor('#f5f6f8')
        card_bg = QColor('#171a21') if self.dark_theme else QColor('#ffffff')
        img_bg = QColor('#1f242e') if self.dark_theme else QColor('#e5e8ee')
        border_col = QColor('#2a313f') if self.dark_theme else QColor('#dce0e8')
        sub_col = QColor('#98a2b3') if self.dark_theme else QColor('#586173')
        accent = QColor('#6391ff') if self.dark_theme else QColor('#2563eb')
        red = QColor('#f06565') if self.dark_theme else QColor('#dc2626')
        amber = QColor('#f5b041') if self.dark_theme else QColor('#d97706')

        p.fillRect(0, 0, vp_w, vp_h, bg)

        if not self.items:
            p.setPen(sub_col)
            if self._loading_msg:
                msg = self._loading_msg
            else:
                msg = 'Select a person on the left to review their face thumbnails.' if not self.person_name else 'No face thumbnails for this person.'
            p.drawText(QRect(0, 0, vp_w, vp_h), Qt.AlignmentFlag.AlignCenter, msg)
            p.end()
            return

        scroll_y = self.verticalScrollBar().value()
        vis_top = scroll_y - 40
        vis_bot = scroll_y + vp_h + 40

        start_r = max(0, bisect.bisect_right(self._row_ys, vis_top) - 1) if self._row_ys else 0
        for row in self._rows[start_r:]:
            ry = row['y']
            if ry + row['h'] < vis_top:
                continue
            if ry > vis_bot:
                break
            sy = ry - scroll_y

            if row['type'] == 'header':
                hf = p.font()
                hf.setPointSize(10)
                hf.setBold(True)
                p.setFont(hf)
                p.setPen(amber if row.get('amber') else sub_col)
                p.drawText(QRect(self._pad, sy, vp_w - self._pad * 2, row['h']), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, row['label'])
                continue

            for col, item in enumerate(row['items']):
                idx = row['start'] + col
                tx = self._pad + col * (self._cell + self._gap)
                has_tick = bool(self.is_unnamed_group and item.get('suggestedPid'))
                card_r, img_r, score_r, cross_r, tick_r = self._tile_rects(tx, sy, has_tick=has_tick)
                hov_part = self._hover_key[1] if (self._hover_key and self._hover_key[0] == idx) else None
                is_sel = item['faceId'] in self.selected_face_ids
                is_sug = (not self.is_ignored_person) and ((not item.get('confirmed', True)) or has_tick)
                is_hidden_face = HIDDEN_ALBUM_ID in ((item.get('file') or {}).get('albums') or ())

                p.setBrush(QColor(99, 145, 255, 28) if (is_sel and self.dark_theme) else (QColor(37, 99, 235, 20) if is_sel else card_bg))
                if is_sel:
                    p.setPen(QPen(accent, 2.4))
                elif is_sug:
                    p.setPen(QPen(amber, 1.4))
                elif hov_part:
                    p.setPen(QPen(accent, 1.4))
                else:
                    p.setPen(QPen(border_col, 1.0))
                p.drawRoundedRect(card_r, 8, 8)

                if is_hidden_face:
                    _draw_confidential_mask(p, img_r, dark_theme=self.dark_theme, show_hint=False)
                else:
                    pm = None
                    if self.zoom_to_faces:
                        pm = self.face_cache.get(item['faceId'], item['faceThumb'], size=180)
                    else:
                        rec = item['file']
                        rinfo = self.roots_map.get(rec['rootId'], {})
                        full_path = os.path.normpath(os.path.join(rinfo.get('path', ''), rec['relPath'])) if rinfo.get('path') else ''
                        pm = self.thumb_cache.get(rec['id'], full_path)

                    p.save()
                    clip = QPainterPath()
                    clip.addRoundedRect(img_r, 6, 6)
                    p.setClipPath(clip)
                    p.fillRect(img_r, img_bg)
                    if pm and not pm.isNull():
                        p.drawPixmap(img_r, pm)
                    p.restore()

                if is_sug:
                    qr = QRect(img_r.right() - 22, img_r.top() + 5, 18, 18)
                    p.setBrush(amber)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawEllipse(qr)
                    p.setPen(QColor('#0b101b'))
                    qf = p.font()
                    qf.setPointSize(9)
                    qf.setBold(True)
                    p.setFont(qf)
                    p.drawText(qr, Qt.AlignmentFlag.AlignCenter, '?')

                # Bottom bar: Match % dropdown on left (reassign to person) + ONLY Cross (✕) on right
                pct = int(round(max(0.0, min(1.0, float(item.get('matchScore', 1.0)))) * 100))
                sf = p.font()
                sf.setPointSize(8)
                sf.setBold(is_sel or hov_part == 'dropdown')
                p.setFont(sf)

                if not self.is_ignored_person:
                    dd_bg = (
                        QColor('#252b37') if (hov_part == 'dropdown' and self.dark_theme)
                        else (QColor('#1f242e') if self.dark_theme
                              else (QColor('#e2e6ef') if hov_part == 'dropdown' else QColor('#eef0f4')))
                    )
                    dd_bdr = accent if hov_part == 'dropdown' else (amber if is_sug else border_col)
                    p.setBrush(dd_bg)
                    p.setPen(QPen(dd_bdr, 1.1 if hov_part == 'dropdown' else 0.9))
                    p.drawRoundedRect(score_r, 6, 6)

                    p.setPen(amber if is_sug else (accent if (hov_part == 'dropdown' or is_sel) else sub_col))
                    if self.is_unnamed_group:
                        if has_tick:
                            lbl_left = f'{item.get("suggestedName", "")}? {pct}%'
                        else:
                            lbl_left = 'Add Name'
                    else:
                        lbl_left = f'{pct}% match' if (not is_sug and score_r.width() >= 96) else (f'{pct}% ?' if is_sug else f'{pct}%')
                    text_r = score_r.adjusted(6, 0, -16, 0)
                    el_lbl = QFontMetrics(sf).elidedText(lbl_left, Qt.TextElideMode.ElideRight, max(10, text_r.width()))
                    p.drawText(text_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, el_lbl)

                    caret_r = QRect(score_r.right() - 16, score_r.top(), 14, score_r.height())
                    p.setPen(accent if hov_part == 'dropdown' else sub_col)
                    p.drawText(caret_r, Qt.AlignmentFlag.AlignCenter, '▾')

                    if has_tick:
                        green = QColor('#3ecf8e') if self.dark_theme else QColor('#16a34a')
                        p.setBrush(QColor(62, 207, 142, 85 if hov_part == 'tick' else 28))
                        p.setPen(QPen(green if hov_part == 'tick' else QColor(62, 207, 142, 145), 1.1))
                        p.drawRoundedRect(tick_r, 6, 6)
                        tf = p.font()
                        tf.setPointSize(10)
                        tf.setBold(True)
                        p.setFont(tf)
                        p.setPen(green)
                        p.drawText(tick_r, Qt.AlignmentFlag.AlignCenter, '✓')

                    p.setBrush(QColor(240, 101, 101, 80 if hov_part == 'cross' else 24))
                    p.setPen(QPen(red if hov_part == 'cross' else QColor(240, 101, 101, 130), 1.1))
                    p.drawRoundedRect(cross_r, 6, 6)
                    bf = p.font()
                    bf.setPointSize(10)
                    bf.setBold(True)
                    p.setFont(bf)
                    p.setPen(red)
                    p.drawText(cross_r, Qt.AlignmentFlag.AlignCenter, '✕')
                else:
                    p.setPen(sub_col)
                    p.drawText(score_r, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, f'{pct}% match')

        # Draw translucent Windows-Explorer-style drag-selection box
        if self._drag_active and self._press_pos_doc is not None and self._drag_cur_doc is not None:
            p1 = QPoint(self._press_pos_doc.x(), self._press_pos_doc.y() - scroll_y)
            p2 = QPoint(self._drag_cur_doc.x(), self._drag_cur_doc.y() - scroll_y)
            rb_r = QRect(p1, p2).normalized()
            rb_fill = QColor(99, 145, 255, 48) if self.dark_theme else QColor(37, 99, 235, 38)
            p.setBrush(rb_fill)
            p.setPen(QPen(accent, 1.5))
            p.drawRect(rb_r)
        p.end()

    def _update_drag_selection(self, vp_pos):
        scroll_y = self.verticalScrollBar().value()
        vp_w = self.viewport().width()
        cx = max(0, min(vp_w, vp_pos.x()))
        cy = max(0, min(max(self._total_h, self.viewport().height()), vp_pos.y() + scroll_y))
        self._drag_cur_doc = QPoint(cx, cy)

        sel_doc_r = QRect(self._press_pos_doc, self._drag_cur_doc).normalized()
        hit_ids = set()
        last_hit_idx = -1
        for row in self._rows:
            if row['type'] != 'tiles':
                continue
            if row['y'] + row['h'] < sel_doc_r.top():
                continue
            if row['y'] > sel_doc_r.bottom():
                break
            for col, item in enumerate(row['items']):
                tx = self._pad + col * (self._cell + self._gap)
                card_r, _, _, _, _ = self._tile_rects(tx, row['y'])
                if card_r.intersects(sel_doc_r):
                    hit_ids.add(item['faceId'])
                    last_hit_idx = row['start'] + col

        ctrl = bool(self._drag_mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(self._drag_mods & Qt.KeyboardModifier.ShiftModifier)
        if ctrl:
            new_sel = self._drag_base_sel ^ hit_ids
        elif shift:
            new_sel = self._drag_base_sel | hit_ids
        else:
            new_sel = hit_ids

        changed = (new_sel != self.selected_face_ids)
        if changed:
            self.selected_face_ids = new_sel
            if last_hit_idx >= 0:
                self.last_sel_idx = last_hit_idx
            elif not new_sel:
                self.last_sel_idx = -1
            self.selection_changed.emit()
        self.viewport().update()

    def _on_drag_autoscroll(self):
        if not self._drag_active or self._drag_last_vp is None:
            self._drag_scroll_timer.stop()
            return
        y = self._drag_last_vp.y()
        vp_h = self.viewport().height()
        margin = 28
        delta = 0
        if y < margin:
            delta = -max(6, int((margin - y) * 0.85))
        elif y > vp_h - margin:
            delta = max(6, int((y - (vp_h - margin)) * 0.85))
        if delta != 0:
            sb = self.verticalScrollBar()
            old_v = sb.value()
            new_v = max(sb.minimum(), min(sb.maximum(), old_v + delta))
            if new_v != old_v:
                sb.setValue(new_v)
                self._update_drag_selection(self._drag_last_vp)

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if self._press_pos_vp is not None and (event.buttons() & Qt.MouseButton.LeftButton):
            if not self._drag_active:
                dist = abs(pos.x() - self._press_pos_vp.x()) + abs(pos.y() - self._press_pos_vp.y())
                if dist >= 6:
                    self._drag_active = True
                    self._hover_key = None
                    self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
                    self.viewport().setToolTip('')
                    if not self._drag_scroll_timer.isActive():
                        self._drag_scroll_timer.start()
            if self._drag_active:
                self._drag_last_vp = pos
                self._update_drag_selection(pos)
                return

        idx, part, item = self._hit_test(pos)
        new_k = (idx, part) if part else None
        if new_k != self._hover_key:
            self._hover_key = new_k
            self.viewport().update()
        if part in ('tick', 'cross', 'dropdown', 'img', 'card'):
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor)
            if part == 'tick':
                snm = item.get('suggestedName', 'this person') if item else 'this person'
                self.viewport().setToolTip(f'Confirm as {snm} (✓)')
            elif part == 'cross':
                self.viewport().setToolTip('Ignore face (✕)' if self.is_unnamed_group else 'Not this person — remove (✕)')
            elif part == 'dropdown':
                self.viewport().setToolTip('Assign to an existing person or create a new person')
            elif item:
                pct = int(round(max(0.0, min(1.0, float(item.get('matchScore', 1.0)))) * 100))
                self.viewport().setToolTip(f"{item['file']['name']} ({pct}% match)\n{fmt_datetime(item['file'].get('dateTaken'))}\nClick or drag to select · Double-click to open")
        else:
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            self.viewport().setToolTip('')
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._press_pos_vp is not None:
            was_drag = self._drag_active
            self._reset_drag_state()
            if was_drag:
                self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
                self.viewport().update()
        super().mouseReleaseEvent(event)

    def leaveEvent(self, event):
        if not self._drag_active and self._hover_key is not None:
            self._hover_key = None
            self.viewport().update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        pos = event.position().toPoint()
        idx, part, item = self._hit_test(pos)
        if event.button() == Qt.MouseButton.RightButton and item:
            self._reset_drag_state()
            if item['faceId'] not in self.selected_face_ids:
                self.selected_face_ids = {item['faceId']}
                self.last_sel_idx = idx
                self.viewport().update()
                self.selection_changed.emit()
            self.context_menu_requested.emit(self.viewport().mapToGlobal(pos), item)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if part == 'tick':
            self._reset_drag_state()
            self.accept_suggestion.emit(item)
            return
        if part == 'cross':
            self._reset_drag_state()
            self.reject_face.emit(item)
            return
        if part == 'dropdown':
            self._reset_drag_state()
            gpos = self._item_dropdown_global_pos(idx)
            self.reassign_dropdown_requested.emit(gpos, item)
            return

        # Prepare potential drag-select marquee (works starting from empty space OR any tile)
        mods = event.modifiers()
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        scroll_y = self.verticalScrollBar().value()
        self._drag_base_sel = set(self.selected_face_ids)
        self._press_pos_vp = pos
        self._press_pos_doc = QPoint(pos.x(), pos.y() + scroll_y)
        self._drag_cur_doc = QPoint(pos.x(), pos.y() + scroll_y)
        self._drag_last_vp = pos
        self._drag_mods = mods
        self._drag_active = False

        if not item:
            if not (ctrl or shift):
                self.clear_selection()
            return

        # Instant single-click selection (Ctrl toggles, Shift range-selects)
        fid = item['faceId']
        if shift and self.last_sel_idx >= 0:
            a, b = min(self.last_sel_idx, idx), max(self.last_sel_idx, idx)
            for i in range(a, b + 1):
                self.selected_face_ids.add(self.items[i]['faceId'])
        elif ctrl:
            if fid in self.selected_face_ids:
                self.selected_face_ids.remove(fid)
            else:
                self.selected_face_ids.add(fid)
        else:
            self.selected_face_ids = {fid}
        self.last_sel_idx = idx
        if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self._shift_anchor_idx = idx
        self.viewport().update()
        self.selection_changed.emit()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._reset_drag_state()
            idx, part, item = self._hit_test(event.position().toPoint())
            if item and part in ('img', 'card'):
                self.open_face.emit(item)
                return
        super().mouseDoubleClickEvent(event)

    def _ensure_index_visible(self, target_idx):
        if not (0 <= target_idx < len(self.items)):
            return
        sb = self.verticalScrollBar()
        vp_h = self.viewport().height()
        for row in self._rows:
            if row['type'] != 'tiles':
                continue
            start = row['start']
            if start <= target_idx < start + len(row['items']):
                ry, rh = row['y'], row['h']
                cur_v = sb.value()
                if ry < cur_v + 12:
                    sb.setValue(max(0, ry - 12))
                elif ry + rh > cur_v + vp_h - 12:
                    sb.setValue(min(sb.maximum(), ry + rh - vp_h + 12))
                break

    def _move_selection_by_key(self, key, shift=False):
        n = len(self.items)
        if n == 0:
            return
        cur = self.last_sel_idx
        if cur < 0 or cur >= n:
            if self.selected_face_ids:
                cur = next((i for i, it in enumerate(self.items) if it['faceId'] in self.selected_face_ids), 0)
            else:
                cur = 0
        cols = max(1, self._cols)
        if key == Qt.Key.Key_Left:
            nxt = max(0, cur - 1)
        elif key == Qt.Key.Key_Right:
            nxt = min(n - 1, cur + 1)
        elif key == Qt.Key.Key_Up:
            nxt = max(0, cur - cols)
        elif key == Qt.Key.Key_Down:
            nxt = min(n - 1, cur + cols)
        else:
            return
        if shift:
            anchor = getattr(self, '_shift_anchor_idx', -1)
            if anchor < 0 or anchor >= n:
                anchor = cur
            self._shift_anchor_idx = anchor
            a, b = min(anchor, nxt), max(anchor, nxt)
            self.selected_face_ids = {self.items[i]['faceId'] for i in range(a, b + 1)}
        else:
            self._shift_anchor_idx = nxt
            self.selected_face_ids = {self.items[nxt]['faceId']}
        self.last_sel_idx = nxt
        self._hover_key = (nxt, 'card')
        self._ensure_index_visible(nxt)
        self.viewport().update()
        self.selection_changed.emit()

    def keyPressEvent(self, event):
        k = event.key()
        if (event.modifiers() & Qt.KeyboardModifier.ControlModifier) and k == Qt.Key.Key_A:
            if self.items:
                self.selected_face_ids = {it['faceId'] for it in self.items}
                self.last_sel_idx = len(self.items) - 1
                self.viewport().update()
                self.selection_changed.emit()
            return
        if k in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            self._move_selection_by_key(k, shift=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            event.accept()
            return
        if k == Qt.Key.Key_Escape:
            if self._drag_active:
                self._reset_drag_state()
                self.viewport().update()
            else:
                self.clear_selection()
            return
        if k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if 0 <= self.last_sel_idx < len(self.items) and self.items[self.last_sel_idx]['faceId'] in self.selected_face_ids:
                self.open_face.emit(self.items[self.last_sel_idx])
                return
            sel = self.selected_items()
            if sel:
                self.open_face.emit(sel[0])
                return
        super().keyPressEvent(event)


# ==================== INTERACTIVE SLIPPY MAP WIDGET (OSM + OFFLINE CACHE) ====================
class MapTileSignals(QObject):
    loaded = Signal(int, int, int, QImage)


class MapTileTask(QRunnable):
    def __init__(self, z, x, y, dark_tiles, signals):
        super().__init__()
        self.z, self.x, self.y, self.dark_tiles = z, x, y, dark_tiles
        self.signals = signals

    def run(self):
        style = 'dark' if self.dark_tiles else 'light'
        tile_dir = os.path.join(MAP_TILE_DIR, style, str(self.z), str(self.x))
        os.makedirs(tile_dir, exist_ok=True)
        tile_path = os.path.join(tile_dir, f'{self.y}.png')
        if not os.path.exists(tile_path) or os.path.getsize(tile_path) < 200:
            # Google Maps tiles with gl=IN (official India political boundaries + fast CDN)
            sub = (self.x + self.y) % 4
            url = f'https://mt{sub}.google.com/vt/lyrs=m&x={self.x}&y={self.y}&z={self.z}&gl=IN&hl=en'
            tmp = tile_path + f'.{threading.get_ident()}.tmp'
            try:
                req = urllib.request.Request(
                    url,
                    headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
                )
                with _urlopen_safe(req, timeout=8) as resp, open(tmp, 'wb') as out:
                    shutil.copyfileobj(resp, out)
                os.replace(tmp, tile_path)
            except Exception:
                if os.path.exists(tmp):
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                return
        img = QImage(tile_path)
        if not img.isNull():
            if self.dark_tiles:
                img = img.convertToFormat(QImage.Format.Format_ARGB32)
                img.invertPixels(QImage.InvertMode.InvertRgb)
            self.signals.loaded.emit(self.z, self.x, self.y, img)


class PlacesMapWidget(QWidget):
    cluster_clicked = Signal(dict)

    def __init__(self, clusters, dark_mode=True, parent=None):
        super().__init__(parent)
        self.clusters = clusters  # [{key, label, lat, lon, photos}]
        self.dark_tiles = dark_mode
        self.zoom = 4
        self.center_lat = 20.5937
        self.center_lon = 78.9629
        self._dragging = False
        self._drag_moved = False
        self._last_pos = None
        self._pin_rects = []  # [(QRect, cluster)]

        self._tile_cache = OrderedDict()
        self._pending_tiles = set()
        self._tile_pool = QThreadPool()
        self._tile_pool.setMaxThreadCount(12)
        self._tile_signals = MapTileSignals()
        self._tile_signals.loaded.connect(self._on_tile_loaded)
        self._pin_avatars = {}

        self.setMinimumHeight(460)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

        # Floating overlay controls (top-right)
        tb = QFrame(self)
        tb.setObjectName('card')
        tb.move(12, 12)
        hl = QHBoxLayout(tb)
        hl.setContentsMargins(6, 5, 6, 5)
        hl.setSpacing(6)
        b_zin = QPushButton('+')
        b_zin.setFixedSize(28, 26)
        b_zin.clicked.connect(lambda: self.set_zoom(self.zoom + 1))
        b_zout = QPushButton('−')
        b_zout.setFixedSize(28, 26)
        b_zout.clicked.connect(lambda: self.set_zoom(self.zoom - 1))
        b_fit = QPushButton('Fit All')
        b_fit.setFixedHeight(26)
        b_fit.clicked.connect(self.fit_all)
        self.b_dark = QPushButton('Dark Map' if self.dark_tiles else 'Light Map')
        self.b_dark.setFixedHeight(26)
        self.b_dark.clicked.connect(self._toggle_dark_tiles)
        for w in (b_zin, b_zout, b_fit, self.b_dark):
            hl.addWidget(w)
        tb.adjustSize()

        self.fit_all()

    def _toggle_dark_tiles(self):
        self.dark_tiles = not self.dark_tiles
        self.b_dark.setText('Dark Map' if self.dark_tiles else 'Light Map')
        self._tile_cache.clear()
        self.update()

    def set_zoom(self, z):
        self.zoom = max(2, min(17, int(z)))
        self.update()

    def fit_all(self):
        if not self.clusters:
            self.center_lat, self.center_lon, self.zoom = 20.5937, 78.9629, 4
            self.update()
            return
        lats = [c['lat'] for c in self.clusters]
        lons = [c['lon'] for c in self.clusters]
        self.center_lat = (min(lats) + max(lats)) / 2.0
        self.center_lon = (min(lons) + max(lons)) / 2.0
        span = max(max(lats) - min(lats), max(lons) - min(lons))
        if span < 0.05:
            self.zoom = 12
        elif span < 0.5:
            self.zoom = 10
        elif span < 2.5:
            self.zoom = 8
        elif span < 10:
            self.zoom = 6
        elif span < 35:
            self.zoom = 4
        else:
            self.zoom = 3
        self.update()

    @staticmethod
    def _latlon_to_world_px(lat, lon, z):
        lat = max(-85.0511, min(85.0511, lat))
        n = 256.0 * (2 ** z)
        x = (lon + 180.0) / 360.0 * n
        lat_rad = math.radians(lat)
        y = (1.0 - math.log(math.tan(lat_rad) + 1.0 / math.cos(lat_rad)) / math.pi) / 2.0 * n
        return x, y

    @staticmethod
    def _world_px_to_latlon(wx, wy, z):
        n = 256.0 * (2 ** z)
        lon = wx / n * 360.0 - 180.0
        lat_rad = math.atan(math.sinh(math.pi * (1.0 - 2.0 * wy / n)))
        lat = math.degrees(lat_rad)
        return max(-85.0511, min(85.0511, lat)), ((lon + 180.0) % 360.0) - 180.0

    def _get_tile(self, z, x, y):
        key = (z, x, y, self.dark_tiles)
        pm = self._tile_cache.get(key)
        if pm is not None:
            self._tile_cache.move_to_end(key)
            return pm
        raw_key = (z, x, y)
        if raw_key not in self._pending_tiles:
            self._pending_tiles.add(raw_key)
            self._tile_pool.start(MapTileTask(z, x, y, self.dark_tiles, self._tile_signals))
        return None

    @Slot(int, int, int, QImage)
    def _on_tile_loaded(self, z, x, y, img):
        self._pending_tiles.discard((z, x, y))
        pm = QPixmap.fromImage(img)
        if not pm.isNull():
            key = (z, x, y, self.dark_tiles)
            self._tile_cache[key] = pm
            while len(self._tile_cache) > 220:
                self._tile_cache.popitem(last=False)
            if z == self.zoom:
                self.update()

    def _pin_avatar(self, cluster):
        key = cluster['key']
        pm = self._pin_avatars.get(key)
        if pm is not None:
            return pm
        tpath = ''
        for rec in cluster['photos']:
            tp = thumb_path_for(rec['id'])
            if os.path.exists(tp):
                tpath = tp
                break
        pm = make_circle_avatar(tpath, 44)
        self._pin_avatars[key] = pm
        return pm

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w, h = self.width(), self.height()
        p.fillRect(0, 0, w, h, QColor('#12161f' if self.dark_tiles else '#e5e8ee'))

        cx, cy = self._latlon_to_world_px(self.center_lat, self.center_lon, self.zoom)
        top_left_x = cx - w / 2.0
        top_left_y = cy - h / 2.0

        max_tile = 2 ** self.zoom
        tx0 = int(math.floor(top_left_x / 256.0))
        ty0 = int(math.floor(top_left_y / 256.0))
        tx1 = int(math.floor((top_left_x + w) / 256.0))
        ty1 = int(math.floor((top_left_y + h) / 256.0))

        for tx in range(tx0, tx1 + 1):
            wx = tx % max_tile
            for ty in range(ty0, ty1 + 1):
                if ty < 0 or ty >= max_tile:
                    continue
                sx = int(tx * 256 - top_left_x)
                sy = int(ty * 256 - top_left_y)
                pm = self._get_tile(self.zoom, wx, ty)
                if pm:
                    p.drawPixmap(sx, sy, 256, 256, pm)
                else:
                    p.setPen(QColor('#2a313f' if self.dark_tiles else '#cfd5df'))
                    p.drawRect(sx, sy, 256, 256)

        # Draw circular photo pins
        self._pin_rects = []
        for cl in self.clusters:
            px, py = self._latlon_to_world_px(cl['lat'], cl['lon'], self.zoom)
            sx = int(px - top_left_x)
            sy = int(py - top_left_y)
            if sx < -40 or sx > w + 40 or sy < -40 or sy > h + 40:
                continue
            pin_r = QRect(sx - 22, sy - 22, 44, 44)
            # Shadow + white ring
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 110))
            p.drawEllipse(pin_r.translated(0, 2))
            p.drawPixmap(pin_r, self._pin_avatar(cl))
            p.setPen(QPen(QColor('#ffffff'), 2.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pin_r)

            # Count pill badge
            cnt_txt = fmt_num(len(cl['photos']))
            f = p.font()
            f.setPointSize(8)
            f.setBold(True)
            p.setFont(f)
            bw = max(20, QFontMetrics(f).horizontalAdvance(cnt_txt) + 10)
            br = QRect(pin_r.right() - bw // 2, pin_r.top() - 6, bw, 18)
            p.setBrush(QColor('#6391ff'))
            p.setPen(QPen(QColor('#ffffff'), 1.5))
            p.drawRoundedRect(br, 9, 9)
            p.setPen(QColor('#0b101b'))
            p.drawText(br, Qt.AlignmentFlag.AlignCenter, cnt_txt)

            self._pin_rects.append((pin_r.adjusted(-4, -8, 12, 4), cl))

        # OSM attribution (required by OSM Tile Usage Policy)
        attr = 'Map data © Google (IN)'
        af = p.font()
        af.setPointSize(8)
        af.setBold(False)
        p.setFont(af)
        aw = QFontMetrics(af).horizontalAdvance(attr) + 14
        ar = QRect(w - aw - 8, h - 24, aw, 18)
        p.setBrush(QColor(15, 17, 21, 185))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(ar, 4, 4)
        p.setPen(QColor('#eef1f6'))
        p.drawText(ar, Qt.AlignmentFlag.AlignCenter, attr)
        p.end()

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if delta == 0:
            return
        old_z = self.zoom
        new_z = max(2, min(17, old_z + (1 if delta > 0 else -1)))
        if new_z == old_z:
            return
        pos = event.position()
        cx, cy = self._latlon_to_world_px(self.center_lat, self.center_lon, old_z)
        mx = cx - self.width() / 2.0 + pos.x()
        my = cy - self.height() / 2.0 + pos.y()
        mlat, mlon = self._world_px_to_latlon(mx, my, old_z)
        self.zoom = new_z
        nmx, nmy = self._latlon_to_world_px(mlat, mlon, new_z)
        ncx = nmx - pos.x() + self.width() / 2.0
        ncy = nmy - pos.y() + self.height() / 2.0
        self.center_lat, self.center_lon = self._world_px_to_latlon(ncx, ncy, new_z)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._drag_moved = False
            self._last_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self._dragging and self._last_pos is not None:
            dx = pos.x() - self._last_pos.x()
            dy = pos.y() - self._last_pos.y()
            if abs(dx) > 2 or abs(dy) > 2:
                self._drag_moved = True
            self._last_pos = pos
            cx, cy = self._latlon_to_world_px(self.center_lat, self.center_lon, self.zoom)
            self.center_lat, self.center_lon = self._world_px_to_latlon(cx - dx, cy - dy, self.zoom)
            self.update()
        else:
            pt = pos.toPoint()
            hovered = None
            for rect, cl in reversed(self._pin_rects):
                if rect.contains(pt):
                    hovered = cl
                    break
            if hovered:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
                self.setToolTip(f"{hovered['label']}\n{fmt_num(len(hovered['photos']))} photo(s) — click to view")
            else:
                self.setCursor(Qt.CursorShape.OpenHandCursor)
                self.setToolTip('')
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            was_drag = self._drag_moved
            self._dragging = False
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            if not was_drag:
                pt = event.position().toPoint()
                for rect, cl in reversed(self._pin_rects):
                    if rect.contains(pt):
                        self.cluster_clicked.emit(cl)
                        break
        super().mouseReleaseEvent(event)


class ClickableCard(QFrame):
    clicked = Signal()
    hover_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('colCard')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMouseTracking(True)

    def enterEvent(self, event):
        self.hover_changed.emit(True)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self.hover_changed.emit(False)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


# ==================== DIALOGS ====================
class CheckListWidget(QListWidget):
    '''QListWidget where clicking either the checkbox or anywhere on a row toggles the checkbox cleanly once.'''
    def __init__(self, parent=None):
        super().__init__(parent)
        self._press_item = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_item = self.itemAt(event.position().toPoint())
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        item = self.itemAt(event.position().toPoint()) if event.button() == Qt.MouseButton.LeftButton else None
        same = (item is not None and item is self._press_item and bool(item.flags() & Qt.ItemFlag.ItemIsUserCheckable))
        self._press_item = None
        if same:
            before = item.checkState()
            super().mouseReleaseEvent(event)
            if item.checkState() == before:
                nxt = Qt.CheckState.Unchecked if before == Qt.CheckState.Checked else Qt.CheckState.Checked
                item.setCheckState(nxt)
            return
        super().mouseReleaseEvent(event)


class FolderLoadDialog(QDialog):
    '''Popup listing all first-level subfolders inside a selected folder with checkboxes (none selected by default).'''
    def __init__(self, root_path, subfolders, direct_media_count=0, loaded_subfolders=None, loaded_counts=None, is_new_root=False, parent=None):
        super().__init__(parent)
        self.root_path = os.path.normpath(root_path)
        self.root_name = os.path.basename(self.root_path) or self.root_path
        self.loaded_set = set(loaded_subfolders or [])
        self.loaded_counts = dict(loaded_counts or {})
        self.checked_keys = set()
        self.selected_keys = []
        self.action = None
        self._building = False

        # Build entries: optional direct root files row + all first-level subfolders
        self.entries = []
        if direct_media_count > 0 or not subfolders:
            lbl = f'(Files directly in {self.root_name})'
            self.entries.append({
                'key': ROOT_FILES_TOKEN,
                'label': lbl,
                'is_root_files': True,
                'direct_count': direct_media_count,
                'loaded': (ROOT_FILES_TOKEN in self.loaded_set) or (self.loaded_counts.get(ROOT_FILES_TOKEN, 0) > 0),
                'indexed_count': self.loaded_counts.get(ROOT_FILES_TOKEN, 0),
            })
        for sf in subfolders:
            icnt = self.loaded_counts.get(sf, 0)
            self.entries.append({
                'key': sf,
                'label': sf,
                'is_root_files': False,
                'direct_count': 0,
                'loaded': (sf in self.loaded_set) or (icnt > 0),
                'indexed_count': icnt,
            })

        self.setWindowTitle(f'Load Folders — {self.root_name}')
        self.resize(560, 560)
        self.setModal(True)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        lbl_head = QLabel(f'<b style="font-size:15px;">📁 {self.root_name}</b>')
        lay.addWidget(lbl_head)

        loaded_total = sum(1 for e in self.entries if e['loaded'])
        sub_txt = f'{self.root_path}<br>{fmt_num(len(subfolders))} first-level folder(s)'
        if direct_media_count > 0:
            sub_txt += f' · {fmt_num(direct_media_count)} direct file(s)'
        if loaded_total:
            sub_txt += f' · {fmt_num(loaded_total)} already loaded'
        lbl_path = QLabel(f'<span style="color:#98a2b3;font-size:12px;">{sub_txt}</span>')
        lbl_path.setWordWrap(True)
        lay.addWidget(lbl_path)

        lbl_hint = QLabel('<span style="color:#98a2b3;font-size:12px;">Select one folder or multiple folders to load and start scanning. None are selected by default.</span>')
        lbl_hint.setWordWrap(True)
        lay.addWidget(lbl_hint)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.search_inp = QLineEdit()
        self.search_inp.setPlaceholderText('Filter folders...')
        self.search_inp.setClearButtonEnabled(True)
        self.search_inp.textChanged.connect(self._rebuild_list)
        bar.addWidget(self.search_inp, 1)

        b_all = QPushButton('Select All')
        b_all.clicked.connect(lambda: self._bulk_select('all'))
        bar.addWidget(b_all)

        if loaded_total and loaded_total < len(self.entries):
            b_unloaded = QPushButton('Select Unloaded')
            b_unloaded.setObjectName('tonalBtn')
            b_unloaded.clicked.connect(lambda: self._bulk_select('unloaded'))
            bar.addWidget(b_unloaded)

        b_none = QPushButton('Clear')
        b_none.clicked.connect(lambda: self._bulk_select('none'))
        bar.addWidget(b_none)
        lay.addLayout(bar)

        self.list_w = CheckListWidget()
        self.list_w.setSpacing(2)
        self.list_w.itemChanged.connect(self._on_item_changed)
        lay.addWidget(self.list_w, 1)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.lbl_sel = QLabel('0 folder(s) selected')
        self.lbl_sel.setStyleSheet('font-weight: 600; color: #98a2b3;')
        foot.addWidget(self.lbl_sel, 1)

        if is_new_root:
            b_save_only = QPushButton('Add Without Scanning')
            b_save_only.setToolTip('Save this parent folder in Folders so you can load subfolders later')
            b_save_only.clicked.connect(self._save_only)
            foot.addWidget(b_save_only)

        b_cancel = QPushButton('Cancel')
        b_cancel.clicked.connect(self.reject)
        foot.addWidget(b_cancel)

        self.b_load = QPushButton('Load & Scan Selected')
        self.b_load.setObjectName('primaryBtn')
        self.b_load.setEnabled(False)
        self.b_load.clicked.connect(self._accept_scan)
        foot.addWidget(self.b_load)
        lay.addLayout(foot)

        self._rebuild_list()
        self._sync_footer()

    def _rebuild_list(self):
        self._building = True
        self.list_w.clear()
        q = self.search_inp.text().strip().lower()
        for e in self.entries:
            if q and q not in e['label'].lower():
                continue
            icon = '📄' if e['is_root_files'] else '📁'
            if e['loaded']:
                status = f'Loaded ({fmt_num(e["indexed_count"])} items)' if e['indexed_count'] else 'Loaded'
            elif e['is_root_files']:
                status = f'{fmt_num(e["direct_count"])} file(s) · Not loaded' if e['direct_count'] else 'No direct media files'
            else:
                status = 'Not loaded'
            item = QListWidgetItem(f'{icon}  {e["label"]}   —   {status}')
            item.setData(Qt.ItemDataRole.UserRole, e['key'])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setSizeHint(QSize(0, 34))
            item.setCheckState(Qt.CheckState.Checked if e['key'] in self.checked_keys else Qt.CheckState.Unchecked)
            self.list_w.addItem(item)
        self._building = False

    def _on_item_changed(self, item):
        if self._building:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            self.checked_keys.add(key)
        else:
            self.checked_keys.discard(key)
        self._sync_footer()

    def _bulk_select(self, mode):
        self._building = True
        if mode == 'none':
            self.checked_keys.clear()
            for i in range(self.list_w.count()):
                self.list_w.item(i).setCheckState(Qt.CheckState.Unchecked)
        else:
            loaded_keys = {e['key'] for e in self.entries if e['loaded']}
            for i in range(self.list_w.count()):
                it = self.list_w.item(i)
                k = it.data(Qt.ItemDataRole.UserRole)
                want = (mode == 'all') or (mode == 'unloaded' and k not in loaded_keys)
                if want:
                    self.checked_keys.add(k)
                    it.setCheckState(Qt.CheckState.Checked)
                elif mode == 'unloaded':
                    self.checked_keys.discard(k)
                    it.setCheckState(Qt.CheckState.Unchecked)
        self._building = False
        self._sync_footer()

    def _sync_footer(self):
        n = len(self.checked_keys)
        self.lbl_sel.setText(f'{fmt_num(n)} folder(s) selected')
        self.b_load.setEnabled(n > 0)
        self.b_load.setText(f'Load & Scan Selected ({fmt_num(n)})' if n > 0 else 'Load & Scan Selected')

    def _save_only(self):
        self.selected_keys = []
        self.action = 'save_only'
        self.accept()

    def _accept_scan(self):
        if not self.checked_keys:
            return
        order = [e['key'] for e in self.entries]
        self.selected_keys = [k for k in order if k in self.checked_keys]
        self.action = 'scan'
        self.accept()


class TagAlbumDialog(QDialog):
    def __init__(self, title, all_items, applied_counts, total_selected, placeholder, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(430, 460)
        self.all_items = list(all_items)
        self.applied_counts = dict(applied_counts)
        self.total_selected = total_selected
        self.changes = {}
        self.created = []

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        top_row = QHBoxLayout()
        self.search_inp = QLineEdit()
        self.search_inp.setPlaceholderText(placeholder)
        self.search_inp.textChanged.connect(self._rebuild_list)
        self.btn_create = QPushButton('+ Create')
        self.btn_create.setObjectName('primaryBtn')
        self.btn_create.clicked.connect(self._create_new)
        top_row.addWidget(self.search_inp, 1)
        top_row.addWidget(self.btn_create)
        lay.addLayout(top_row)

        self.list_w = QListWidget()
        self.list_w.setIconSize(QSize(42, 42))
        self.list_w.setSpacing(3)
        self.list_w.itemChanged.connect(self._on_item_changed)
        self.list_w.itemClicked.connect(self._on_row_clicked)
        lay.addWidget(self.list_w, 1)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

        self._building = False
        self._rebuild_list()

    def _create_new(self):
        name = self.search_inp.text().strip()
        if not name:
            return
        for it in self.all_items:
            key, lbl = it[0], it[1]
            if lbl.lstrip('#').lower() == name.lstrip('#').lower():
                self.changes[key] = True
                self.search_inp.clear()
                self._rebuild_list()
                return
        self.created.append(name)
        self.all_items.insert(0, (f'__new__:{name}', name, 0, ''))
        self.changes[f'__new__:{name}'] = True
        self.search_inp.clear()
        self._rebuild_list()

    def _rebuild_list(self):
        self._building = True
        self.list_w.clear()
        q = self.search_inp.text().strip().lower()

        def sort_key(it):
            k, lbl, cnt = it[0], it[1], it[2]
            in_sel = 1 if (self.changes.get(k) is True or self.applied_counts.get(k, 0) > 0) else 0
            return (-in_sel, -cnt, lbl.lower())

        for it in sorted(self.all_items, key=sort_key):
            key, lbl, cnt = it[0], it[1], it[2]
            tpath = it[3] if len(it) > 3 else ''
            if q and q not in lbl.lower():
                continue
            item = QListWidgetItem(f'{lbl}\n{fmt_num(cnt)} item(s)')
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setSizeHint(QSize(0, 52))
            if tpath and os.path.exists(tpath):
                pm = QPixmap(tpath)
                if not pm.isNull():
                    item.setIcon(pm.scaled(42, 42, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
            if key in self.changes:
                item.setCheckState(Qt.CheckState.Checked if self.changes[key] else Qt.CheckState.Unchecked)
            else:
                ac = self.applied_counts.get(key, 0)
                if ac == self.total_selected and ac > 0:
                    item.setCheckState(Qt.CheckState.Checked)
                elif ac > 0:
                    item.setCheckState(Qt.CheckState.PartiallyChecked)
                else:
                    item.setCheckState(Qt.CheckState.Unchecked)
            self.list_w.addItem(item)
        self._building = False

    def _on_row_clicked(self, item):
        if self._building:
            return
        nxt = Qt.CheckState.Unchecked if item.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked
        item.setCheckState(nxt)

    def _on_item_changed(self, item):
        if self._building:
            return
        key = item.data(Qt.ItemDataRole.UserRole)
        st = item.checkState()
        if st == Qt.CheckState.Checked:
            self.changes[key] = True
        elif st == Qt.CheckState.Unchecked:
            self.changes[key] = False



class PersonPickerDialog(QDialog):
    """Visual searchable picker for Reassign / Merge Into with circular avatars, Named/All filter & count/similarity sort."""
    def __init__(self, title, subtitle, entries, exclude_ids=None, source_vec=None, confirm_label='Merge Into Selected', sort_by='count', parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(470, 540)
        excl = set(exclude_ids or [])
        self.selected_pid = None

        # Compute similarity if source_vec and numpy are available
        prepared = []
        for e in entries:
            pid = e['person']['personId']
            if pid in excl:
                continue
            sim = None
            if source_vec is not None and e.get('centroid') is not None and np is not None:
                try:
                    sim = float(np.dot(source_vec, e['centroid']))
                except Exception:
                    sim = None
            prepared.append({**e, 'sim': sim})

        if sort_by == 'count':
            prepared.sort(key=lambda x: (
                -x['photo_count'],
                0 if x['named'] else 1,
                x['person']['name'].lower()
            ))
        else:
            prepared.sort(key=lambda x: (
                0 if x['named'] else 1,
                -(x['sim'] if x['sim'] is not None else -1.0),
                -x['photo_count'],
                x['person']['name'].lower()
            ))
        self.all_entries = prepared
        self.named_only = any(e['named'] for e in prepared)

        lay = QVBoxLayout(self)
        lay.setSpacing(10)
        if subtitle:
            lbl = QLabel(subtitle)
            lbl.setStyleSheet('color: #98a2b3; font-size: 12px;')
            lbl.setWordWrap(True)
            lay.addWidget(lbl)

        top = QHBoxLayout()
        self.search_inp = QLineEdit()
        self.search_inp.setPlaceholderText('Search person name or category...')
        self.search_inp.setClearButtonEnabled(True)
        self.search_inp.textChanged.connect(self._rebuild)
        self.btn_named = QPushButton('Named')
        self.btn_named.setObjectName('chipBtn')
        self.btn_named.clicked.connect(lambda: self._set_mode(True))
        self.btn_all = QPushButton('All')
        self.btn_all.setObjectName('chipBtn')
        self.btn_all.clicked.connect(lambda: self._set_mode(False))
        top.addWidget(self.search_inp, 1)
        top.addWidget(self.btn_named)
        top.addWidget(self.btn_all)
        lay.addLayout(top)

        self.list_w = QListWidget()
        self.list_w.setIconSize(QSize(44, 44))
        self.list_w.setSpacing(3)
        self.list_w.itemSelectionChanged.connect(self._on_sel)
        self.list_w.itemDoubleClicked.connect(lambda _it: self._accept_if_sel())
        lay.addWidget(self.list_w, 1)

        row_b = QHBoxLayout()
        row_b.addStretch(1)
        b_cancel = QPushButton('Cancel')
        b_cancel.clicked.connect(self.reject)
        self.b_ok = QPushButton(confirm_label)
        self.b_ok.setObjectName('primaryBtn')
        self.b_ok.setEnabled(False)
        self.b_ok.clicked.connect(self._accept_if_sel)
        row_b.addWidget(b_cancel)
        row_b.addWidget(self.b_ok)
        lay.addLayout(row_b)

        self._set_mode(self.named_only)

    def _set_mode(self, named_only):
        self.named_only = named_only
        self.btn_named.setProperty('active', 'true' if named_only else 'false')
        self.btn_all.setProperty('active', 'false' if named_only else 'true')
        for b in (self.btn_named, self.btn_all):
            b.style().unpolish(b)
            b.style().polish(b)
        self._rebuild()

    def _rebuild(self):
        self.list_w.clear()
        q = self.search_inp.text().strip().lower()
        for e in self.all_entries:
            if self.named_only and not e['named']:
                continue
            nm = e['person']['name']
            cats = ', '.join(e['person'].get('categories', []))
            if q and q not in nm.lower() and q not in cats.lower():
                continue
            sim_txt = f"  ·  {int(round(e['sim'] * 100))}% match" if e['sim'] is not None else ''
            cat_txt = f"  ·  {cats}" if cats else ''
            txt = f"{nm}\n{fmt_num(e['photo_count'])} photo(s){sim_txt}{cat_txt}"
            it = QListWidgetItem(txt)
            it.setData(Qt.ItemDataRole.UserRole, e['person']['personId'])
            it.setIcon(make_circle_avatar(e['avatar'], 44))
            it.setSizeHint(QSize(0, 56))
            self.list_w.addItem(it)
        if self.list_w.count() > 0:
            self.list_w.setCurrentRow(0)
        self._on_sel()

    def _on_sel(self):
        items = self.list_w.selectedItems()
        self.selected_pid = items[0].data(Qt.ItemDataRole.UserRole) if items else None
        self.b_ok.setEnabled(self.selected_pid is not None)

    def _accept_if_sel(self):
        if self.selected_pid:
            self.accept()



class PeopleQuickAssignPopup(QFrame):
    '''Compact inline dropdown popup on face thumbnails: people sorted by most photos on top; clicking reassigns immediately or creates a new person.'''
    person_selected = Signal(str)
    new_person_requested = Signal(str)

    def __init__(self, entries, exclude_pid=None, parent=None):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName('quickAssignPopup')
        self.setFixedWidth(258)

        filtered = [e for e in entries if e['person']['personId'] != exclude_pid]
        filtered.sort(key=lambda x: (-x['photo_count'], 0 if x['named'] else 1, x['person']['name'].lower()))
        self.all_entries = filtered
        self.named_only = any(e['named'] for e in filtered)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(5)
        self.search_inp = QLineEdit()
        self.search_inp.setPlaceholderText('Reassign to...')
        self.search_inp.setClearButtonEnabled(True)
        self.search_inp.textChanged.connect(self._rebuild)
        self.search_inp.returnPressed.connect(self._pick_current)
        top.addWidget(self.search_inp, 1)

        self.btn_mode = QPushButton('Named' if self.named_only else 'All')
        self.btn_mode.setObjectName('chipBtn')
        self.btn_mode.setProperty('active', 'true' if self.named_only else 'false')
        self.btn_mode.setToolTip('Toggle between Named people and All clusters')
        self.btn_mode.clicked.connect(self._toggle_mode)
        top.addWidget(self.btn_mode)
        lay.addLayout(top)

        self.list_w = QListWidget()
        self.list_w.setIconSize(QSize(26, 26))
        self.list_w.setSpacing(1)
        self.list_w.setFixedHeight(236)
        self.list_w.itemClicked.connect(self._on_clicked)
        lay.addWidget(self.list_w)

        self.btn_new_person = QPushButton('+ Create New Person...')
        self.btn_new_person.setObjectName('tonalBtn')
        self.btn_new_person.clicked.connect(self._on_create_new)
        lay.addWidget(self.btn_new_person)

        self._rebuild()

    def _toggle_mode(self):
        self.named_only = not self.named_only
        self.btn_mode.setText('Named' if self.named_only else 'All')
        self.btn_mode.setProperty('active', 'true' if self.named_only else 'false')
        self.btn_mode.style().unpolish(self.btn_mode)
        self.btn_mode.style().polish(self.btn_mode)
        self._rebuild()

    def _rebuild(self):
        self.list_w.clear()
        q = self.search_inp.text().strip().lower()
        for e in self.all_entries:
            if self.named_only and not e['named']:
                continue
            nm = e['person']['name']
            cats = ' '.join(e['person'].get('categories', []))
            if q and q not in nm.lower() and q not in cats.lower():
                continue
            it = QListWidgetItem(f"{nm}  ({fmt_num(e['photo_count'])})")
            it.setData(Qt.ItemDataRole.UserRole, e['person']['personId'])
            it.setIcon(make_circle_avatar(e['avatar'], 26))
            it.setSizeHint(QSize(0, 34))
            self.list_w.addItem(it)
        if self.list_w.count() > 0:
            self.list_w.setCurrentRow(0)

    def _on_clicked(self, item):
        pid = item.data(Qt.ItemDataRole.UserRole)
        if pid:
            self.close()
            self.person_selected.emit(pid)

    def _on_create_new(self):
        typed = self.search_inp.text().strip()
        self.close()
        self.new_person_requested.emit(typed)

    def _pick_current(self):
        it = self.list_w.currentItem()
        if it:
            self._on_clicked(it)
        elif self.search_inp.text().strip():
            self._on_create_new()

    def show_at(self, global_pos):
        self.adjustSize()
        scr = QApplication.screenAt(global_pos) or QApplication.primaryScreen()
        x, y = global_pos.x(), global_pos.y()
        if scr is not None:
            geo = scr.availableGeometry()
            if x + self.width() > geo.right() - 8:
                x = max(geo.left() + 8, geo.right() - self.width() - 8)
            if y + self.height() > geo.bottom() - 8:
                y = max(geo.top() + 8, global_pos.y() - self.height() - 28)
        self.move(x, y)
        self.show()
        self.search_inp.setFocus()


class FaceSuggestionsDialog(QDialog):
    '''Popup for "? Suggest More" showing suggested faces with instant Tick (✓) and Cross (✕) buttons.'''
    def __init__(self, title, subtitle, avatar_path, items, on_confirm, on_reject, on_open=None, on_confirm_all=None, on_reject_all=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(820, 600)
        self.setModal(True)
        self._items = list(items or [])
        self._on_confirm = on_confirm
        self._on_reject = on_reject
        self._on_open = on_open
        self._on_confirm_all = on_confirm_all
        self._on_reject_all = on_reject_all
        self._cards = {}

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(12)

        hdr = QHBoxLayout()
        hdr.setSpacing(12)
        if avatar_path:
            av = QLabel()
            av.setPixmap(make_circle_avatar(avatar_path, 52))
            av.setFixedSize(52, 52)
            hdr.addWidget(av)
        meta_col = QVBoxLayout()
        meta_col.setSpacing(2)
        self.lbl_title = QLabel(f'<b style="font-size:15px;">{title}</b>')
        self.lbl_sub = QLabel(subtitle)
        self.lbl_sub.setStyleSheet('color: #98a2b3; font-size: 12px;')
        meta_col.addWidget(self.lbl_title)
        meta_col.addWidget(self.lbl_sub)
        hdr.addLayout(meta_col, 1)

        self.btn_confirm_all = QPushButton(f'✓ Confirm All ({fmt_num(len(self._items))})')
        self.btn_confirm_all.setObjectName('successBtn')
        self.btn_confirm_all.clicked.connect(self._do_confirm_all)
        hdr.addWidget(self.btn_confirm_all)

        self.btn_reject_all = QPushButton('✕ Reject All')
        self.btn_reject_all.setObjectName('dangerBtn')
        self.btn_reject_all.clicked.connect(self._do_reject_all)
        hdr.addWidget(self.btn_reject_all)

        b_close = QPushButton('Close')
        b_close.clicked.connect(self.accept)
        hdr.addWidget(b_close)
        lay.addLayout(hdr)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.grid_host = QWidget()
        self.grid_lay = QGridLayout(self.grid_host)
        self.grid_lay.setContentsMargins(2, 2, 2, 2)
        self.grid_lay.setSpacing(12)
        self.scroll.setWidget(self.grid_host)
        lay.addWidget(self.scroll, 1)

        self._rebuild_cards()

    def _rebuild_cards(self):
        while self.grid_lay.count():
            it = self.grid_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        self._cards.clear()

        n = len(self._items)
        self.btn_confirm_all.setEnabled(n > 0)
        self.btn_reject_all.setEnabled(n > 0)
        self.btn_confirm_all.setText(f'✓ Confirm All ({fmt_num(n)})')
        if n == 0:
            lbl = QLabel('All suggestions reviewed!')
            lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl.setStyleSheet('color: #3ecf8e; font-size: 14px; font-weight: 600; padding: 48px;')
            self.grid_lay.addWidget(lbl, 0, 0)
            return

        cols = 4
        for idx, item in enumerate(self._items):
            fid = item['faceId']
            card = QFrame()
            card.setObjectName('colCard')
            card.setFixedWidth(182)
            vl = QVBoxLayout(card)
            vl.setContentsMargins(8, 8, 8, 8)
            vl.setSpacing(6)

            img_lbl = QLabel()
            img_lbl.setFixedSize(164, 164)
            img_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            img_lbl.setCursor(Qt.CursorShape.PointingHandCursor)
            img_lbl.setStyleSheet('background: #1f242e; border-radius: 6px;')
            is_hid = HIDDEN_ALBUM_ID in ((item.get('file') or {}).get('albums') or ())
            if is_hid:
                img_lbl.setPixmap(make_confidential_cover(164, 164, dark_theme=True))
            else:
                tp = item.get('faceThumb') or ''
                if tp and os.path.exists(tp):
                    qimg = QImage(tp)
                    if not qimg.isNull():
                        qimg = auto_lighten_dark_qimage(qimg)
                        pm = QPixmap.fromImage(qimg).scaled(164, 164, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                        cx = max(0, (pm.width() - 164) // 2)
                        cy = max(0, (pm.height() - 164) // 2)
                        img_lbl.setPixmap(pm.copy(cx, cy, 164, 164))
            if self._on_open:
                img_lbl.mouseDoubleClickEvent = lambda _e, it=item: self._open_item(it)
            vl.addWidget(img_lbl)

            pct = int(round(max(0.0, min(1.0, float(item.get('matchScore', 0.5)))) * 100))
            dt_txt = fmt_date((item.get('file') or {}).get('dateTaken'))
            snm = item.get('suggestedName') or ''
            info_txt = f'<b>{snm}?</b> · {pct}%<br><span style="color:#98a2b3;">{dt_txt}</span>' if snm else f'<b>{pct}% match</b> · <span style="color:#98a2b3;">{dt_txt}</span>'
            l_meta = QLabel(info_txt)
            l_meta.setStyleSheet('font-size: 11px;')
            l_meta.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vl.addWidget(l_meta)

            btn_row = QHBoxLayout()
            btn_row.setSpacing(6)
            b_ok = QPushButton('✓')
            b_ok.setObjectName('successBtn')
            b_ok.setFixedHeight(28)
            b_ok.setToolTip('Confirm match (✓)')
            b_ok.clicked.connect(lambda _=False, it=item: self._handle_one(it, True))
            b_no = QPushButton('✕')
            b_no.setObjectName('dangerBtn')
            b_no.setFixedHeight(28)
            b_no.setToolTip('Not this person (✕)')
            b_no.clicked.connect(lambda _=False, it=item: self._handle_one(it, False))
            btn_row.addWidget(b_ok, 1)
            btn_row.addWidget(b_no, 1)
            vl.addLayout(btn_row)

            self._cards[fid] = card
            self.grid_lay.addWidget(card, idx // cols, idx % cols, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.grid_lay.setRowStretch((len(self._items) // cols) + 1, 1)

    def _open_item(self, item):
        if self._on_open:
            self.accept()
            self._on_open(item)

    def _handle_one(self, item, confirmed):
        if confirmed:
            self._on_confirm(item)
        else:
            self._on_reject(item)
        self._items = [x for x in self._items if x['faceId'] != item['faceId']]
        self._rebuild_cards()
        if not self._items:
            QTimer.singleShot(350, self.accept)

    def _do_confirm_all(self):
        if not self._items:
            return
        if self._on_confirm_all:
            self._on_confirm_all(list(self._items))
        else:
            for it in list(self._items):
                self._on_confirm(it)
        self._items = []
        self._rebuild_cards()
        QTimer.singleShot(250, self.accept)

    def _do_reject_all(self):
        if not self._items:
            return
        if self._on_reject_all:
            self._on_reject_all(list(self._items))
        else:
            for it in list(self._items):
                self._on_reject(it)
        self._items = []
        self._rebuild_cards()
        QTimer.singleShot(250, self.accept)


class RenamePersonDialog(QDialog):
    '''Rename Person popup with Categories checklist right below and optional Date of Birth (used to skip pre-DOB photos when tagging).'''
    def __init__(self, current_name, all_categories, category_counts, current_categories, current_dob='', parent=None):
        super().__init__(parent)
        self.setWindowTitle('Rename Person')
        self.resize(440, 495)
        self._building = False
        self._cats = list(dict.fromkeys(list(all_categories or []) + list(current_categories or [])))
        self._cat_counts = dict(category_counts or {})
        self._checked = set(current_categories or [])
        self._dob_iso = (current_dob or '').strip()

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        # 1. Name field
        lbl_nm = QLabel('<b>Person Name:</b>')
        lay.addWidget(lbl_nm)
        self.name_inp = QLineEdit(current_name or '')
        self.name_inp.setPlaceholderText('Enter person name...')
        self.name_inp.selectAll()
        self.name_inp.textChanged.connect(self._validate)
        self.name_inp.returnPressed.connect(self._try_accept)
        lay.addWidget(self.name_inp)

        # 2. Categories listed directly below
        cat_hdr = QHBoxLayout()
        cat_hdr.setSpacing(8)
        cat_hdr.addWidget(QLabel('<b>Categories:</b>'))
        cat_hdr.addStretch(1)
        self.lbl_cat_sel = QLabel('')
        self.lbl_cat_sel.setStyleSheet('color: #98a2b3; font-size: 11.5px;')
        cat_hdr.addWidget(self.lbl_cat_sel)
        lay.addLayout(cat_hdr)

        add_cat_row = QHBoxLayout()
        add_cat_row.setSpacing(6)
        self.new_cat_inp = QLineEdit()
        self.new_cat_inp.setPlaceholderText('Add new category (e.g. Relatives, School)...')
        self.new_cat_inp.returnPressed.connect(self._add_new_category)
        b_add_cat = QPushButton('+ Add')
        b_add_cat.setObjectName('tonalBtn')
        b_add_cat.clicked.connect(self._add_new_category)
        add_cat_row.addWidget(self.new_cat_inp, 1)
        add_cat_row.addWidget(b_add_cat)
        lay.addLayout(add_cat_row)

        self.cat_list = CheckListWidget()
        self.cat_list.setSpacing(2)
        self.cat_list.setMinimumHeight(155)
        self.cat_list.itemChanged.connect(self._on_cat_changed)
        lay.addWidget(self.cat_list, 1)

        # 3. Optional Date of Birth
        lbl_dob = QLabel('<b>Date of Birth (optional):</b>')
        lay.addWidget(lbl_dob)
        dob_row = QHBoxLayout()
        dob_row.setSpacing(6)
        self.dob_inp = QLineEdit(self._dob_iso)
        self.dob_inp.setPlaceholderText('YYYY-MM-DD, DD/MM/YYYY, or YYYY (leave blank if unknown)')
        self.dob_inp.setClearButtonEnabled(True)
        self.dob_inp.textChanged.connect(self._validate)
        self.dob_inp.returnPressed.connect(self._try_accept)
        self.btn_pick_dob = QPushButton('📅 Pick')
        self.btn_pick_dob.setToolTip('Pick Date of Birth from calendar')
        self.btn_pick_dob.clicked.connect(self._open_calendar_picker)
        dob_row.addWidget(self.dob_inp, 1)
        dob_row.addWidget(self.btn_pick_dob)
        lay.addLayout(dob_row)

        self.lbl_dob_hint = QLabel('')
        self.lbl_dob_hint.setWordWrap(True)
        self.lbl_dob_hint.setStyleSheet('color: #98a2b3; font-size: 11.5px;')
        lay.addWidget(self.lbl_dob_hint)

        # 4. Action buttons
        btn_row = QHBoxLayout()
        btn_row.addStretch(1)
        b_cancel = QPushButton('Cancel')
        b_cancel.clicked.connect(self.reject)
        self.b_ok = QPushButton('Save')
        self.b_ok.setObjectName('primaryBtn')
        self.b_ok.setDefault(True)
        self.b_ok.clicked.connect(self._try_accept)
        btn_row.addWidget(b_cancel)
        btn_row.addWidget(self.b_ok)
        lay.addLayout(btn_row)

        self._rebuild_cat_list()
        self._validate()
        QTimer.singleShot(0, lambda: (self.name_inp.setFocus(), self.name_inp.selectAll()))

    def _rebuild_cat_list(self):
        self._building = True
        self.cat_list.clear()
        ordered = sorted(self._cats, key=lambda c: (0 if c in self._checked else 1, c.lower()))
        for cat in ordered:
            cnt = self._cat_counts.get(cat, 0)
            txt = f'{cat}  ({fmt_num(cnt)})' if cnt else cat
            it = QListWidgetItem(txt)
            it.setData(Qt.ItemDataRole.UserRole, cat)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setSizeHint(QSize(0, 32))
            it.setCheckState(Qt.CheckState.Checked if cat in self._checked else Qt.CheckState.Unchecked)
            self.cat_list.addItem(it)
        self._building = False
        self._sync_cat_label()

    def _sync_cat_label(self):
        n = len(self._checked)
        self.lbl_cat_sel.setText(f'{n} selected' if n else 'None selected')

    def _on_cat_changed(self, item):
        if self._building:
            return
        cat = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            self._checked.add(cat)
        else:
            self._checked.discard(cat)
        self._sync_cat_label()

    def _add_new_category(self):
        val = self.new_cat_inp.text().strip()
        if not val:
            return
        match = next((c for c in self._cats if c.lower() == val.lower()), None)
        if match:
            self._checked.add(match)
        else:
            self._cats.append(val)
            self._checked.add(val)
        self.new_cat_inp.clear()
        self._rebuild_cat_list()

    def _open_calendar_picker(self):
        cal_dlg = QDialog(self)
        cal_dlg.setWindowTitle('Select Date of Birth')
        vl = QVBoxLayout(cal_dlg)
        vl.setSpacing(8)
        cal = QCalendarWidget()
        cal.setGridVisible(True)
        cal.setMinimumDate(QDate(1900, 1, 1))
        cal.setMaximumDate(QDate.currentDate())
        iso, _ = parse_dob_input(self.dob_inp.text())
        ymd = dob_to_ymd(iso) if iso else None
        if ymd:
            cal.setSelectedDate(QDate(ymd[0], ymd[1], ymd[2]))
        else:
            cal.setSelectedDate(QDate(2000, 1, 1))
        cal.activated.connect(lambda _d: cal_dlg.accept())
        vl.addWidget(cal)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(cal_dlg.accept)
        bb.rejected.connect(cal_dlg.reject)
        vl.addWidget(bb)
        if cal_dlg.exec() == QDialog.DialogCode.Accepted:
            qd = cal.selectedDate()
            self.dob_inp.setText(f'{qd.year():04d}-{qd.month():02d}-{qd.day():02d}')

    def _validate(self):
        name_ok = bool(self.name_inp.text().strip())
        iso, msg = parse_dob_input(self.dob_inp.text())
        if iso is None:
            self._dob_iso = None
            self.lbl_dob_hint.setStyleSheet('color: #f06565; font-size: 11.5px;')
            self.lbl_dob_hint.setText(msg)
            self.b_ok.setEnabled(False)
            return False
        self._dob_iso = iso
        if iso:
            self.lbl_dob_hint.setStyleSheet('color: #3ecf8e; font-size: 11.5px;')
            self.lbl_dob_hint.setText(f'✓ Born {msg} — photos taken before this date will be ignored during face tagging & suggestions.')
        else:
            self.lbl_dob_hint.setStyleSheet('color: #98a2b3; font-size: 11.5px;')
            self.lbl_dob_hint.setText('Optional — if set, photos taken before this date will be ignored when tagging or suggesting this person.')
        self.b_ok.setEnabled(name_ok)
        return name_ok

    def _try_accept(self):
        if self._validate():
            self.accept()

    def result_values(self):
        return self.name_inp.text().strip(), sorted(self._checked), (self._dob_iso or '')


MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec']


class EditLocationDialog(QDialog):
    '''Edit photo location metadata (city, state, country, optional GPS) in SQLite without touching file create/modified dates.'''
    def __init__(self, records, parent=None):
        super().__init__(parent)
        self.records = list(records or [])
        first = self.records[0] if self.records else {}
        n = len(self.records)
        self.setWindowTitle(f'Edit Location ({fmt_num(n)} item(s))' if n > 1 else f'Edit Location — {first.get("name", "")}')
        self.resize(450, 330)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        info_lbl = QLabel(
            f'<span style="color:#98a2b3;font-size:12px;">'
            f'Updates PhotoShelf location metadata only — <b>original file created/modified timestamps are never modified</b>.</span>'
        )
        info_lbl.setWordWrap(True)
        lay.addWidget(info_lbl)

        # Smart lookup (works with full Google Maps addresses, postal codes, or city names)
        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        self.lookup_inp = QLineEdit()
        self.lookup_inp.setPlaceholderText('Paste address or type city/place (e.g. George Town, Penang, Malaysia)...')
        self.lookup_inp.setClearButtonEnabled(True)
        self.lookup_inp.returnPressed.connect(self._lookup_city)
        b_lookup = QPushButton('Lookup')
        b_lookup.setObjectName('tonalBtn')
        b_lookup.clicked.connect(self._lookup_city)
        quick_row.addWidget(self.lookup_inp, 1)
        quick_row.addWidget(b_lookup)
        lay.addLayout(quick_row)

        self.results_list = QListWidget()
        self.results_list.setMaximumHeight(120)
        self.results_list.setVisible(False)
        self.results_list.itemClicked.connect(self._on_result_picked)
        lay.addWidget(self.results_list)

        same_city = all((r.get('placeCity') or '') == (first.get('placeCity') or '') for r in self.records)
        same_state = all((r.get('placeState') or '') == (first.get('placeState') or '') for r in self.records)
        same_country = all((r.get('placeCountry') or '') == (first.get('placeCountry') or '') for r in self.records)

        grid = QGridLayout()
        grid.setSpacing(8)
        grid.addWidget(QLabel('City:'), 0, 0)
        self.inp_city = QLineEdit(first.get('placeCity') or '' if same_city else '')
        self.inp_city.setPlaceholderText('Multiple values' if not same_city else 'City name')
        grid.addWidget(self.inp_city, 0, 1)

        grid.addWidget(QLabel('State / Region:'), 1, 0)
        self.inp_state = QLineEdit(first.get('placeState') or '' if same_state else '')
        self.inp_state.setPlaceholderText('Multiple values' if not same_state else 'State or region')
        grid.addWidget(self.inp_state, 1, 1)

        grid.addWidget(QLabel('Country:'), 2, 0)
        self.inp_country = QLineEdit(country_full_name(first.get('placeCountry') or '') if same_country else '')
        self.inp_country.setPlaceholderText('Multiple values' if not same_country else 'Country name')
        grid.addWidget(self.inp_country, 2, 1)

        grid.addWidget(QLabel('Lat, Lon (opt):'), 3, 0)
        lat_val = first.get('lat') if n == 1 else None
        lon_val = first.get('lon') if n == 1 else None
        gps_txt = f'{lat_val:.5f}, {lon_val:.5f}' if (lat_val is not None and lon_val is not None) else ''
        self.inp_gps = QLineEdit(gps_txt)
        self.inp_gps.setPlaceholderText('e.g. 12.9716, 77.5946 (blank keeps existing)')
        grid.addWidget(self.inp_gps, 3, 1)
        lay.addLayout(grid)

        self.lbl_status = QLabel('')
        self.lbl_status.setStyleSheet('color: #98a2b3; font-size: 11.5px;')
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(8)
        b_clear = QPushButton('Clear Location')
        b_clear.setObjectName('dangerBtn')
        b_clear.clicked.connect(self._clear_fields)
        btn_row.addWidget(b_clear)
        btn_row.addStretch(1)
        b_cancel = QPushButton('Cancel')
        b_cancel.clicked.connect(self.reject)
        b_save = QPushButton('Save Location')
        b_save.setObjectName('primaryBtn')
        b_save.clicked.connect(self._accept_validated)
        btn_row.addWidget(b_cancel)
        btn_row.addWidget(b_save)
        lay.addLayout(btn_row)

    def _apply_candidate(self, cand):
        self.inp_city.setText(cand.get('city') or '')
        self.inp_state.setText(cand.get('state') or '')
        self.inp_country.setText(cand.get('country') or '')
        if cand.get('lat') is not None and cand.get('lon') is not None:
            self.inp_gps.setText(f"{cand['lat']:.5f}, {cand['lon']:.5f}")
        disp = ', '.join(x for x in (cand.get('city'), cand.get('state'), cand.get('country')) if x)
        self.lbl_status.setStyleSheet('color: #3ecf8e; font-size: 11.5px;')
        self.lbl_status.setText(f"✓ Selected ({cand.get('src', 'match')}): {disp}")

    def _on_result_picked(self, item):
        cand = item.data(Qt.ItemDataRole.UserRole)
        if cand:
            self._apply_candidate(cand)

    def _lookup_city(self):
        import re, urllib.parse
        raw_q = self.lookup_inp.text().strip()
        if not raw_q:
            return
        self.results_list.clear()
        self.results_list.setVisible(False)
        self.lbl_status.setStyleSheet('color: #98a2b3; font-size: 11.5px;')
        self.lbl_status.setText(f'Searching for "{raw_q}"...')
        QApplication.processEvents()

        # Build progressive query variants (full address -> strip postal codes -> drop leading street parts)
        parts = [re.sub(r'\b\d{4,6}\b', '', p).strip() for p in raw_q.split(',')]
        parts = [p for p in parts if p]
        queries = [raw_q]
        if parts:
            cleaned_full = ', '.join(parts)
            if cleaned_full != raw_q:
                queries.append(cleaned_full)
            for start_i in range(1, min(len(parts), 4)):
                sub_q = ', '.join(parts[start_i:])
                if sub_q and sub_q not in queries:
                    queries.append(sub_q)

        candidates = []
        seen_keys = set()

        def _add_cand(city, state, country, lat, lon, src_lbl):
            key = (city.lower(), state.lower(), country.lower())
            if not city or key in seen_keys:
                return
            seen_keys.add(key)
            candidates.append({
                'city': city, 'state': state, 'country': country,
                'lat': lat, 'lon': lon, 'src': src_lbl
            })

        # 1. Try Photon (Komoot) — fast, handles full street addresses & postal codes well
        for q_try in queries[:3]:
            try:
                url = f'https://photon.komoot.io/api/?q={urllib.parse.quote(q_try)}&limit=5&lang=en'
                req = urllib.request.Request(url, headers={'User-Agent': 'PhotoShelfDesktop/3.7'})
                with _urlopen_safe(req, timeout=6) as resp:
                    data = json.loads(resp.read().decode('utf-8'))
                for feat in (data.get('features') or []):
                    props = feat.get('properties') or {}
                    coords = (feat.get('geometry') or {}).get('coordinates') or []
                    city = props.get('city') or props.get('town') or props.get('village') or props.get('county') or props.get('name') or ''
                    state = props.get('state') or props.get('district') or ''
                    country = props.get('country') or ''
                    lon = float(coords[0]) if len(coords) >= 2 else None
                    lat = float(coords[1]) if len(coords) >= 2 else None
                    _add_cand(city, state, country, lat, lon, 'Online')
                if candidates:
                    break
            except Exception:
                continue

        # 2. Try OpenStreetMap Nominatim if Photon returned nothing
        if not candidates:
            for q_try in queries[:3]:
                try:
                    url = f'https://nominatim.openstreetmap.org/search?q={urllib.parse.quote(q_try)}&format=json&addressdetails=1&limit=5&accept-language=en'
                    req = urllib.request.Request(url, headers={'User-Agent': 'PhotoShelfDesktop/3.7 (personal photo organizer)'})
                    with _urlopen_safe(req, timeout=7) as resp:
                        data = json.loads(resp.read().decode('utf-8'))
                    if isinstance(data, list):
                        for hit in data:
                            addr = hit.get('address') or {}
                            city = (
                                addr.get('city') or addr.get('town') or addr.get('village') or
                                addr.get('municipality') or addr.get('hamlet') or addr.get('suburb') or
                                addr.get('county') or addr.get('state_district') or hit.get('name') or ''
                            )
                            state = addr.get('state') or addr.get('province') or addr.get('region') or ''
                            country = addr.get('country') or ''
                            _add_cand(city, state, country, float(hit.get('lat')), float(hit.get('lon')), 'OSM')
                    if candidates:
                        break
                except Exception:
                    continue

        # 3. Offline GeoNames fallback — check EVERY comma-separated segment (so "10350 George Town" matches!)
        if not candidates and GEO_INDEX.is_loaded():
            seg_lows = [p.lower() for p in parts if len(p) >= 2]
            if seg_lows:
                off_hits = []
                for entries in GEO_INDEX.grid.values():
                    for name, lat, lon, cc, a1_code in entries:
                        nl = name.lower()
                        for seg in seg_lows:
                            if nl == seg or (len(seg) >= 4 and nl.startswith(seg)):
                                st_nm = GEO_INDEX.admin1.get(a1_code, '')
                                c_nm = country_full_name(cc)
                                rank = 0 if nl == seg else 1
                                # Boost if country/state also appears in the pasted address
                                if c_nm and c_nm.lower() in raw_q.lower():
                                    rank -= 1
                                off_hits.append((rank, name, st_nm, c_nm, lat, lon))
                                break
                off_hits.sort(key=lambda x: (x[0], x[1].lower()))
                for _, name, st_nm, c_nm, lat, lon in off_hits[:8]:
                    _add_cand(name, st_nm, c_nm, lat, lon, 'Offline DB')

        if not candidates:
            self.lbl_status.setStyleSheet('color: #f06565; font-size: 11.5px;')
            self.lbl_status.setText(f'No match found for "{raw_q}". Try entering just "City, Country" or fill fields below.')
            return

        # Auto-fill top match and show selectable list if multiple matches exist
        self._apply_candidate(candidates[0])
        if len(candidates) > 1:
            for c in candidates:
                disp = ', '.join(x for x in (c['city'], c['state'], c['country']) if x)
                it = QListWidgetItem(f"📍 {disp}  ({c['src']})")
                it.setData(Qt.ItemDataRole.UserRole, c)
                self.results_list.addItem(it)
            self.results_list.setCurrentRow(0)
            self.results_list.setVisible(True)

    def _clear_fields(self):
        self.inp_city.clear()
        self.inp_state.clear()
        self.inp_country.clear()
        self.inp_gps.clear()
        self.lbl_status.setText('Location cleared — click Save Location to apply.')

    def _accept_validated(self):
        gps_raw = self.inp_gps.text().strip()
        if gps_raw:
            parts = [p.strip() for p in gps_raw.replace(';', ',').split(',')]
            if len(parts) != 2:
                self.lbl_status.setStyleSheet('color: #f06565; font-size: 11.5px;')
                self.lbl_status.setText('Enter GPS coordinates as "lat, lon" (e.g. 12.9716, 77.5946).')
                return
            try:
                lat, lon = float(parts[0]), float(parts[1])
                if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                    raise ValueError()
            except ValueError:
                self.lbl_status.setStyleSheet('color: #f06565; font-size: 11.5px;')
                self.lbl_status.setText('Latitude must be -90..90 and longitude -180..180.')
                return
        self.accept()

    def result_values(self):
        city = self.inp_city.text().strip()
        state = self.inp_state.text().strip()
        country = self.inp_country.text().strip()
        gps_raw = self.inp_gps.text().strip()
        has_gps = False
        lat = lon = None
        if gps_raw:
            parts = [p.strip() for p in gps_raw.replace(';', ',').split(',')]
            if len(parts) == 2:
                try:
                    lat, lon = float(parts[0]), float(parts[1])
                    has_gps = True
                except ValueError:
                    pass
        return {
            'city': city,
            'state': state,
            'country': country,
            'has_gps': has_gps,
            'lat': lat,
            'lon': lon,
        }

class DateAlbumDialog(QDialog):
    '''Create or edit a Date / Date-Range Auto-Album (single day or range, across all years or specific years).'''
    def __init__(self, existing=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('Edit Date Auto-Album' if existing else 'New Date Auto-Album')
        self.resize(520, 220)
        ex = existing or {}

        lay = QVBoxLayout(self)
        lay.setSpacing(10)

        lay.addWidget(QLabel('Album Name (e.g. "Dec 17 Memories", "Christmas Week"):'))
        self.inp_name = QLineEdit(ex.get('name') or '')
        self.inp_name.setPlaceholderText('Leave blank to auto-name from date')
        lay.addWidget(self.inp_name)

        self.every_year = bool(ex.get('everyYear', True))

        row1 = QHBoxLayout()
        row1.setSpacing(6)
        row1.addWidget(QLabel('From:'))
        self.cmb_sm = QComboBox()
        self.cmb_sm.addItems(MONTH_NAMES)
        self.cmb_sm.setCurrentIndex(max(0, min(11, (ex.get('startMonth') or datetime.now().month) - 1)))
        self.cmb_sd = QComboBox()
        self.cmb_sd.addItems([str(d) for d in range(1, 32)])
        self.cmb_sd.setCurrentIndex(max(0, min(30, (ex.get('startDay') or datetime.now().day) - 1)))
        self.inp_yf = QLineEdit(str(ex.get('yearFrom') or datetime.now().year))
        self.inp_yf.setFixedWidth(62)
        self.inp_yf.setPlaceholderText('Year')
        self.inp_yf.setVisible(not self.every_year)
        row1.addWidget(self.cmb_sm)
        row1.addWidget(self.cmb_sd)
        row1.addWidget(self.inp_yf)

        row1.addSpacing(12)
        row1.addWidget(QLabel('To:'))
        self.cmb_em = QComboBox()
        self.cmb_em.addItems(MONTH_NAMES)
        self.cmb_em.setCurrentIndex(max(0, min(11, (ex.get('endMonth') or (ex.get('startMonth') or datetime.now().month)) - 1)))
        self.cmb_ed = QComboBox()
        self.cmb_ed.addItems([str(d) for d in range(1, 32)])
        self.cmb_ed.setCurrentIndex(max(0, min(30, (ex.get('endDay') or (ex.get('startDay') or datetime.now().day)) - 1)))
        self.inp_yt = QLineEdit(str(ex.get('yearTo') or datetime.now().year))
        self.inp_yt.setFixedWidth(62)
        self.inp_yt.setPlaceholderText('Year')
        self.inp_yt.setVisible(not self.every_year)
        row1.addWidget(self.cmb_em)
        row1.addWidget(self.cmb_ed)
        row1.addWidget(self.inp_yt)
        row1.addStretch(1)
        lay.addLayout(row1)

        self.btn_every = QPushButton('Repeat Every Year (Across All Years): ON' if self.every_year else 'Repeat Every Year (Across All Years): OFF')
        self.btn_every.setObjectName('tonalBtn' if self.every_year else '')
        self.btn_every.clicked.connect(self._toggle_every)
        lay.addWidget(self.btn_every)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)

    def _toggle_every(self):
        self.every_year = not self.every_year
        self.btn_every.setText('Repeat Every Year (Across All Years): ON' if self.every_year else 'Repeat Every Year (Across All Years): OFF')
        self.btn_every.setObjectName('tonalBtn' if self.every_year else '')
        self.btn_every.style().unpolish(self.btn_every)
        self.btn_every.style().polish(self.btn_every)
        self.inp_yf.setVisible(not self.every_year)
        self.inp_yt.setVisible(not self.every_year)

    def result_dict(self):
        sm = self.cmb_sm.currentIndex() + 1
        sd = self.cmb_sd.currentIndex() + 1
        em = self.cmb_em.currentIndex() + 1
        ed = self.cmb_ed.currentIndex() + 1
        name = self.inp_name.text().strip()
        if not name:
            if sm == em and sd == ed:
                name = f'{sd} {MONTH_NAMES[sm - 1]}'
            else:
                name = f'{sd} {MONTH_NAMES[sm - 1]} – {ed} {MONTH_NAMES[em - 1]}'
        yf, yt = 0, 0
        if not self.every_year:
            try:
                yf = int(self.inp_yf.text().strip())
                yt = int(self.inp_yt.text().strip())
                if yt < yf:
                    yf, yt = yt, yf
            except Exception:
                yf = yt = datetime.now().year
        return {
            'name': name, 'startMonth': sm, 'startDay': sd,
            'endMonth': em, 'endDay': ed,
            'everyYear': 1 if self.every_year else 0,
            'yearFrom': yf, 'yearTo': yt
        }


class _LightboxDecodeSignals(QObject):
    ready = Signal(str, QImage)


class _LightboxDecodeTask(QRunnable):
    def __init__(self, file_id, full_path, signals):
        super().__init__()
        self.file_id = file_id
        self.full_path = full_path
        self.signals = signals

    def run(self):
        if not self.full_path or not os.path.isfile(self.full_path):
            return
        try:
            im = _open_pil_scaled(self.full_path, 2800)
            if im.mode != 'RGB':
                im = im.convert('RGB')
                data = im.tobytes('raw', 'RGB')
                qimg = QImage(data, im.width, im.height, im.width * 3, QImage.Format.Format_RGB888).copy()
                if not qimg.isNull():
                    self.signals.ready.emit(self.file_id, qimg)
                    return
        except Exception:
            pass
        qimg = QImage(self.full_path)
        if not qimg.isNull():
            self.signals.ready.emit(self.file_id, qimg)


class _SinglePhotoFaceSignals(QObject):
    done = Signal(str, list, list)  # file_id, new_people_dicts, new_face_dicts


class _SinglePhotoFaceTask(QRunnable):
    '''Asynchronous single-photo face scan on open: detects faces & auto-assigns names from existing people.'''
    def __init__(self, rec, full_path, threshold, signals):
        super().__init__()
        self.rec = dict(rec)
        self.full_path = full_path
        self.threshold = float(threshold)
        self.signals = signals

    def run(self):
        if not HAS_CV2 or np is None:
            return
        if not (os.path.exists(YUNET_PATH) and os.path.exists(SFACE_PATH)):
            return
        fid = self.rec['id']
        decode_src = self.full_path if (self.full_path and os.path.isfile(self.full_path)) else thumb_path_for(fid)
        if not decode_src or not os.path.isfile(decode_src):
            return
        try:
            with Image.open(decode_src) as pil_im:
                pil_im = ImageOps.exif_transpose(pil_im)
                if pil_im.mode != 'RGB':
                    pil_im = pil_im.convert('RGB')
                pil_im.thumbnail((960, 960))
                bgr = cv2.cvtColor(np.array(pil_im), cv2.COLOR_RGB2BGR)
        except Exception:
            return

        h_img, w_img = bgr.shape[:2]
        if w_img < 32 or h_img < 32:
            return

        try:
            detector = cv2.FaceDetectorYN.create(YUNET_PATH, '', (w_img, h_img), 0.78, 0.3, 25)
            recognizer = cv2.FaceRecognizerSF.create(SFACE_PATH, '')
            _, dets = detector.detect(bgr)
        except Exception:
            return

        new_people_dicts = []
        new_face_dicts = []
        now_ms = int(time.time() * 1000)

        with get_db() as conn:
            # Skip if already scanned by another worker
            chk = conn.execute('SELECT COALESCE(faceScanned, 0) FROM files WHERE id = ?', (fid,)).fetchone()
            if chk and int(chk[0] or 0) == 1:
                return

            if dets is not None and len(dets) > 0:
                existing_people = conn.execute('SELECT personId, name, COALESCE(dob, "") AS dob FROM people WHERE ignored = 0').fetchall()
                existing_faces = conn.execute(
                    'SELECT personId, embedding FROM faces WHERE ignored = 0 AND COALESCE(confirmed, 1) = 1 AND personId IS NOT NULL AND embedding IS NOT NULL'
                ).fetchall()

                by_pid = {}
                for ef in existing_faces:
                    try:
                        v = np.array(json.loads(ef['embedding']), dtype=np.float32)
                        nrm = float(np.linalg.norm(v))
                        if nrm > 0:
                            by_pid.setdefault(ef['personId'], []).append(v / nrm)
                    except Exception:
                        pass

                centroids = []
                max_num = 0
                for p in existing_people:
                    nm = p['name'] or ''
                    if nm.startswith('Person ') and nm[7:].isdigit():
                        max_num = max(max_num, int(nm[7:]))
                    dob_ymd = dob_to_ymd(p['dob'])
                    vecs = by_pid.get(p['personId'], [])
                    if vecs:
                        c = np.mean(vecs, axis=0)
                        cn = float(np.linalg.norm(c))
                        if cn > 0:
                            c = c / cn
                        exemplars = [vecs[0]]
                        for v in vecs[1:]:
                            if len(exemplars) >= 12:
                                break
                            if max(float(np.dot(v, ex)) for ex in exemplars) < 0.82:
                                exemplars.append(v)
                        centroids.append([p['personId'], c, exemplars, dob_ymd])

                confirm_thr = max(self.threshold + 0.07, 0.45)
                suggest_thr = max(self.threshold - 0.04, 0.31)
                photo_ymd = ts_ms_to_ymd(self.rec.get('dateTaken'))

                photo_faces = []
                for det in dets:
                    bx, by, bw, bh = int(det[0]), int(det[1]), int(det[2]), int(det[3])
                    score = float(det[-1])
                    if bw < 28 or bh < 28 or score < 0.78:
                        continue
                    try:
                        aligned = recognizer.alignCrop(bgr, det)
                        feat = recognizer.feature(aligned).flatten().astype(np.float32)
                        nrm = float(np.linalg.norm(feat))
                        if nrm <= 0:
                            continue
                        feat = feat / nrm
                    except Exception:
                        continue
                    photo_faces.append((bx, by, bw, bh, score, feat))

                all_pairs = []
                face_top2 = {}
                for fi, (_bx, _by, _bw, _bh, _sc, feat) in enumerate(photo_faces):
                    sims_here = []
                    for ei, (pid, cent, ex_list, dob_ymd) in enumerate(centroids):
                        if photo_ymd is not None and dob_ymd is not None and photo_ymd < dob_ymd:
                            continue
                        sim_c = float(np.dot(feat, cent))
                        sim_ex = max((float(np.dot(feat, ex)) for ex in ex_list), default=0.0) if ex_list else 0.0
                        sim = max(sim_c, sim_ex * 0.96)
                        if sim >= suggest_thr:
                            all_pairs.append((sim, fi, ei))
                            sims_here.append(sim)
                    sims_here.sort(reverse=True)
                    face_top2[fi] = (sims_here[0] if len(sims_here) > 0 else 0.0, sims_here[1] if len(sims_here) > 1 else 0.0)

                all_pairs.sort(key=lambda x: x[0], reverse=True)
                assigned_face = {}
                used_entry_idxs = set()
                for sim, fi, ei in all_pairs:
                    if fi in assigned_face or ei in used_entry_idxs:
                        continue
                    assigned_face[fi] = (ei, sim)
                    used_entry_idxs.add(ei)

                for fi, (bx, by, bw, bh, score, feat) in enumerate(photo_faces):
                    fid_key = f'{fid}_{bx}_{by}_{now_ms}'
                    face_id = 'face_' + hashlib.md5(fid_key.encode('utf-8')).hexdigest()[:12]
                    pad = int(max(bw, bh) * 0.28)
                    x1, y1 = max(0, bx - pad), max(0, by - pad)
                    x2, y2 = min(w_img, bx + bw + pad), min(h_img, by + bh + pad)
                    crop = bgr[y1:y2, x1:x2]
                    fthumb = os.path.join(FACE_DIR, f'{face_id}.jpg')
                    if crop.size > 0:
                        crop_rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
                        c_pil = Image.fromarray(crop_rgb)
                        c_pil.thumbnail((160, 160))
                        c_pil.save(fthumb, 'JPEG', quality=84)

                    match_info = assigned_face.get(fi)
                    if match_info is None:
                        max_num += 1
                        pid = 'person_' + hashlib.md5(face_id.encode('utf-8')).hexdigest()[:10]
                        pname = f'Person {max_num}'
                        conn.execute(
                            'INSERT OR IGNORE INTO people (personId, name, coverFaceId, ignored, createdAt) VALUES (?, ?, ?, 0, ?)',
                            (pid, pname, face_id, now_ms)
                        )
                        new_people_dicts.append({
                            'personId': pid, 'name': pname, 'coverFaceId': face_id,
                            'categories': [], 'dob': '', 'ignored': False, 'createdAt': now_ms
                        })
                        centroids.append([pid, feat.copy(), [feat.copy()], None])
                        is_conf = 1
                    else:
                        ei, best_sim = match_info
                        pid = centroids[ei][0]
                        top1, top2 = face_top2.get(fi, (best_sim, 0.0))
                        ambiguous = (top2 > 0.0) and ((best_sim - top2) < 0.05)
                        is_conf = 1 if (best_sim >= confirm_thr and not ambiguous) else 0

                    bbox_str = f'{bx / w_img:.5f},{by / h_img:.5f},{bw / w_img:.5f},{bh / h_img:.5f}'
                    conn.execute(
                        'INSERT OR IGNORE INTO faces (faceId, fileId, personId, embedding, thumbPath, score, ignored, confirmed, rejectedPids, bbox, createdAt) '
                        'VALUES (?, ?, ?, ?, ?, ?, 0, ?, "[]", ?, ?)',
                        (face_id, fid, pid, json.dumps(feat.tolist()), f'{face_id}.jpg', score, is_conf, bbox_str, now_ms)
                    )
                    new_face_dicts.append({
                        'faceId': face_id, 'fileId': fid, 'personId': pid,
                        'thumbPath': f'{face_id}.jpg', 'score': score, 'ignored': False,
                        'confirmed': bool(is_conf), 'rejectedPids': [], 'bbox': bbox_str, 'createdAt': now_ms
                    })

            conn.execute('UPDATE files SET faceScanned = 1 WHERE id = ?', (fid,))

        self.signals.done.emit(fid, new_people_dicts, new_face_dicts)


class _LocateFaceBboxSignals(QObject):
    done = Signal(str, dict)  # file_id, {faceId: bbox_str}


class _LocateFaceBboxTask(QRunnable):
    '''Fast on-demand background task to locate exact face bounding boxes for legacy faces missing bbox.'''
    def __init__(self, file_id, full_path, signals):
        super().__init__()
        self.file_id = file_id
        self.full_path = full_path
        self.signals = signals

    def run(self):
        if not HAS_CV2 or np is None:
            return
        if not (os.path.exists(YUNET_PATH) and os.path.exists(SFACE_PATH)):
            return
        src_path = self.full_path if (self.full_path and os.path.isfile(self.full_path)) else thumb_path_for(self.file_id)
        if not src_path or not os.path.isfile(src_path):
            return
        with get_db() as conn:
            frows = conn.execute(
                'SELECT faceId, embedding FROM faces WHERE fileId = ? AND (bbox IS NULL OR bbox = "")',
                (self.file_id,)
            ).fetchall()
        if not frows:
            return

        db_vecs = []
        for fr in frows:
            try:
                if fr['embedding']:
                    v = np.array(json.loads(fr['embedding']), dtype=np.float32)
                    nrm = float(np.linalg.norm(v))
                    if nrm > 0:
                        db_vecs.append((fr['faceId'], v / nrm))
            except Exception:
                pass
        if not db_vecs:
            return

        try:
            with Image.open(src_path) as pil_im:
                pil_im = ImageOps.exif_transpose(pil_im)
                if pil_im.mode != 'RGB':
                    pil_im = pil_im.convert('RGB')
                pil_im.thumbnail((960, 960))
                bgr = cv2.cvtColor(np.array(pil_im), cv2.COLOR_RGB2BGR)
            h_img, w_img = bgr.shape[:2]
            if w_img < 32 or h_img < 32:
                return
            detector = cv2.FaceDetectorYN.create(YUNET_PATH, '', (w_img, h_img), 0.72, 0.3, 25)
            recognizer = cv2.FaceRecognizerSF.create(SFACE_PATH, '')
            _, dets = detector.detect(bgr)
        except Exception:
            return

        if dets is None or len(dets) == 0:
            return

        det_items = []
        for det in dets:
            bx, by, bw, bh = int(det[0]), int(det[1]), int(det[2]), int(det[3])
            if bw < 20 or bh < 20:
                continue
            try:
                aligned = recognizer.alignCrop(bgr, det)
                feat = recognizer.feature(aligned).flatten().astype(np.float32)
                nrm = float(np.linalg.norm(feat))
                if nrm <= 0:
                    continue
                feat = feat / nrm
                bbox_str = f'{bx / w_img:.5f},{by / h_img:.5f},{bw / w_img:.5f},{bh / h_img:.5f}'
                det_items.append((bbox_str, feat))
            except Exception:
                continue

        if not det_items:
            return

        # Greedy best-match pairing between detected boxes and DB faces for this photo
        pairs = []
        for di, (bbox_str, dvec) in enumerate(det_items):
            for fi, (face_id, fvec) in enumerate(db_vecs):
                pairs.append((float(np.dot(dvec, fvec)), di, fi))
        pairs.sort(key=lambda x: x[0], reverse=True)
        used_d, used_f = set(), set()
        found_map = {}
        for sim, di, fi in pairs:
            if di in used_d or fi in used_f:
                continue
            used_d.add(di)
            used_f.add(fi)
            found_map[db_vecs[fi][0]] = det_items[di][0]

        if found_map:
            with get_db() as conn:
                conn.executemany(
                    'UPDATE faces SET bbox = ? WHERE faceId = ?',
                    [(b, fid) for fid, b in found_map.items()]
                )
            self.signals.done.emit(self.file_id, found_map)


class InlinePhotoViewer(QWidget):
    '''Picasa-style inline photo viewer embedded directly inside the main window with a Back button to the previous view.'''
    back_requested = Signal()

    def __init__(self, main_win):
        super().__init__(main_win)
        self.main_win = main_win
        self.items = []
        self.idx = 0
        self.zoom = 1.0
        self.orig_pm = None
        self.edit_recipe = dict(DEFAULT_EDIT_RECIPE)
        self.dirty = False
        self._hover_face_fid = None
        self._last_img_draw_rect = QRect()
        self._last_src_px_size = QSize(0, 0)
        self._full_cache = OrderedDict()
        self._pending_decode = set()
        self._decode_pool = QThreadPool()
        self._decode_pool.setMaxThreadCount(2)
        self._decode_signals = _LightboxDecodeSignals()
        self._decode_signals.ready.connect(self._on_full_decoded)
        self._face_scan_pool = QThreadPool()
        self._face_scan_pool.setMaxThreadCount(1)
        self._face_scan_pending = set()
        self._face_scan_signals = _SinglePhotoFaceSignals()
        self._face_scan_signals.done.connect(self._on_single_photo_face_scanned)
        self._bbox_locate_pending = set()
        self._bbox_locate_signals = _LocateFaceBboxSignals()
        self._bbox_locate_signals.done.connect(self._on_face_bboxes_located)

        self.setObjectName('pageBg')
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        bar = QFrame()
        bar.setObjectName('lbTopbar')
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(14, 8, 14, 8)
        bar_lay.setSpacing(8)

        self.btn_back = QPushButton('← Back')
        self.btn_back.setObjectName('primaryBtn')
        self.btn_back.setToolTip('Return to previous view (Esc)')
        self.btn_back.clicked.connect(self.back_requested.emit)
        bar_lay.addWidget(self.btn_back)

        self.lbl_title = QLabel()
        self.lbl_title.setStyleSheet('font-weight: 600; font-size: 13.5px; margin-left: 6px;')
        bar_lay.addWidget(self.lbl_title, 1)

        self.btn_fav = QPushButton('♡')
        self.btn_fav.setToolTip('Toggle Favourite (F)')
        self.btn_fav.setFixedWidth(36)
        self.btn_fav.clicked.connect(self._toggle_fav)

        self.btn_edit = QPushButton('🎛 Edit')
        self.btn_edit.setCheckable(True)
        self.btn_edit.setToolTip('Non-destructive edits (Brightness, Contrast, Saturation, Warmth, Rotate)')
        self.btn_edit.toggled.connect(self._on_edit_panel_toggled)

        self.btn_zout = QPushButton('−')
        self.btn_zout.setFixedWidth(28)
        self.btn_zout.setToolTip('Zoom Out')
        self.btn_zout.clicked.connect(lambda: self._set_zoom(self.zoom - 0.25))
        self.btn_zreset = QPushButton('Fit')
        self.btn_zreset.setFixedWidth(44)
        self.btn_zreset.setToolTip('Fit to Window')
        self.btn_zreset.clicked.connect(lambda: self._set_zoom(1.0))
        self.btn_zin = QPushButton('+')
        self.btn_zin.setFixedWidth(28)
        self.btn_zin.setToolTip('Zoom In')
        self.btn_zin.clicked.connect(lambda: self._set_zoom(self.zoom + 0.25))

        self.btn_more = QPushButton('⋯ More')
        self.btn_more.setToolTip('Tags, Albums, Location, Hide, Copy Path, Explorer')
        self._more_menu = QMenu(self)
        self._more_menu.addAction('🏷 Edit Tags', self._edit_tags)
        self._more_menu.addAction('◫ Edit Albums', self._edit_albums)
        self._more_menu.addAction('📍 Edit Location', self._edit_location)
        self._act_hide = self._more_menu.addAction('🙈 Hide Photo', self._toggle_hide)
        self._more_menu.addSeparator()
        self._more_menu.addAction('📋 Copy Full Path', self._copy_path)
        self._more_menu.addAction('📂 Show in Explorer', self._open_explorer)
        self.btn_more.setMenu(self._more_menu)

        self.btn_info = QPushButton('ⓘ Info')
        self.btn_info.setCheckable(True)
        self.btn_info.setChecked(True)
        self.btn_info.setToolTip('Toggle Info Panel (I)')
        self.btn_info.toggled.connect(lambda on: self.info_panel.setVisible(on))

        self.btn_trash = QPushButton('🗑')
        self.btn_trash.setObjectName('dangerBtn')
        self.btn_trash.setFixedWidth(36)
        self.btn_trash.setToolTip('Move to Trash (Del)')
        self.btn_trash.clicked.connect(self._trash_current)

        for w in (self.btn_fav, self.btn_edit, self.btn_zout, self.btn_zreset, self.btn_zin, self.btn_more, self.btn_info, self.btn_trash):
            bar_lay.addWidget(w)
        root_lay.addWidget(bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        stage_wrap = QWidget()
        stage_wrap.setStyleSheet('background: #07080b;')
        stage_lay = QHBoxLayout(stage_wrap)
        stage_lay.setContentsMargins(10, 10, 10, 10)

        self.btn_prev = QPushButton('‹')
        self.btn_prev.setFixedSize(42, 64)
        self.btn_prev.setStyleSheet('font-size: 26px; border-radius: 21px; background: rgba(255,255,255,0.09); color: #fff; border: none;')
        self.btn_prev.clicked.connect(lambda: self._step(-1))

        self.scroll_img = QScrollArea()
        self.scroll_img.setWidgetResizable(True)
        self.scroll_img.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_img.setStyleSheet('background: #07080b;')
        self.lbl_img = QLabel()
        self.lbl_img.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll_img.setWidget(self.lbl_img)

        self.btn_next = QPushButton('›')
        self.btn_next.setFixedSize(42, 64)
        self.btn_next.setStyleSheet('font-size: 26px; border-radius: 21px; background: rgba(255,255,255,0.09); color: #fff; border: none;')
        self.btn_next.clicked.connect(lambda: self._step(1))

        stage_lay.addWidget(self.btn_prev)
        stage_lay.addWidget(self.scroll_img, 1)
        stage_lay.addWidget(self.btn_next)
        body.addWidget(stage_wrap, 1)

        self.info_panel = QFrame()
        self.info_panel.setObjectName('lbInfoPanel')
        self.info_panel.setFixedWidth(330)
        info_lay = QVBoxLayout(self.info_panel)
        info_lay.setContentsMargins(14, 14, 14, 14)
        info_lay.setSpacing(10)

        self.lbl_meta = QLabel()
        self.lbl_meta.setWordWrap(True)
        self.lbl_meta.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        info_lay.addWidget(self.lbl_meta)

        self.btn_open_ext = QPushButton('Open in Default App')
        self.btn_open_ext.clicked.connect(self._open_default_app)
        info_lay.addWidget(self.btn_open_ext)

        info_lay.addWidget(QLabel('<b>People:</b>'))
        self.people_box = QWidget()
        self.people_box_lay = QVBoxLayout(self.people_box)
        self.people_box_lay.setContentsMargins(0, 0, 0, 0)
        self.people_box_lay.setSpacing(5)
        info_lay.addWidget(self.people_box)

        info_lay.addWidget(QLabel('Notes / Description:'))
        self.notes_edit = QTextEdit()
        self.notes_edit.setFixedHeight(76)
        info_lay.addWidget(self.notes_edit)
        self.btn_save_notes = QPushButton('Save Notes')
        self.btn_save_notes.clicked.connect(self._save_notes)
        info_lay.addWidget(self.btn_save_notes)

        self.lbl_tags_info = QLabel()
        self.lbl_tags_info.setWordWrap(True)
        info_lay.addWidget(self.lbl_tags_info)

        self.lbl_albums_info = QLabel()
        self.lbl_albums_info.setWordWrap(True)
        info_lay.addWidget(self.lbl_albums_info)
        self.lbl_ocr_info = QLabel()
        self.lbl_ocr_info.setWordWrap(True)
        self.lbl_ocr_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.lbl_ocr_info.setStyleSheet('color: #98a2b3; font-size: 11.5px;')
        info_lay.addWidget(self.lbl_ocr_info)

        info_lay.addStretch(1)
        body.addWidget(self.info_panel)

        # Non-destructive Picasa-style Edit Panel (right edge, hidden until toggled)
        self.edit_panel = QFrame()
        self.edit_panel.setObjectName('lbInfoPanel')
        self.edit_panel.setFixedWidth(300)
        self.edit_panel.setVisible(False)
        el = QVBoxLayout(self.edit_panel)
        el.setContentsMargins(14, 14, 14, 14)
        el.setSpacing(10)
        el.addWidget(QLabel('<b style="font-size:14px;">🎛 Non-Destructive Edits</b>'))
        el.addWidget(QLabel('<span style="color:#98a2b3;font-size:11.5px;">Saved as a recipe in SQLite — original file & dates stay untouched.</span>'))

        self._edit_sliders = {}
        self._edit_val_labels = {}
        for key, lbl_txt in [
            ('brightness', 'Brightness'),
            ('contrast', 'Contrast'),
            ('saturation', 'Saturation'),
            ('warmth', 'Warmth'),
        ]:
            top_r = QHBoxLayout()
            top_r.addWidget(QLabel(lbl_txt), 1)
            vlbl = QLabel('0')
            vlbl.setStyleSheet('color:#98a2b3;font-size:11.5px;')
            top_r.addWidget(vlbl)
            el.addLayout(top_r)
            sl = QSlider(Qt.Orientation.Horizontal)
            sl.setRange(-100, 100)
            sl.setValue(0)
            sl.valueChanged.connect(lambda val, k=key: self._on_edit_slider_changed(k, val))
            el.addWidget(sl)
            self._edit_sliders[key] = sl
            self._edit_val_labels[key] = vlbl

        rot_row = QHBoxLayout()
        rot_row.setSpacing(6)
        b_rot_l = QPushButton('↺ -90°')
        b_rot_l.clicked.connect(lambda: self._rotate_recipe(-90))
        b_rot_r = QPushButton('↻ +90°')
        b_rot_r.clicked.connect(lambda: self._rotate_recipe(90))
        b_flip = QPushButton('⇄ Flip H')
        b_flip.clicked.connect(self._toggle_flip_h)
        rot_row.addWidget(b_rot_l)
        rot_row.addWidget(b_rot_r)
        rot_row.addWidget(b_flip)
        el.addLayout(rot_row)

        act_row = QHBoxLayout()
        act_row.setSpacing(6)
        b_reset = QPushButton('Reset')
        b_reset.clicked.connect(self._reset_edit_recipe)
        b_save_ed = QPushButton('Save Recipe')
        b_save_ed.setObjectName('primaryBtn')
        b_save_ed.clicked.connect(self._save_edit_recipe)
        act_row.addWidget(b_reset)
        act_row.addWidget(b_save_ed, 1)
        el.addLayout(act_row)
        el.addStretch(1)
        body.addWidget(self.edit_panel)
        root_lay.addLayout(body, 1)

        # Scoped shortcuts so they only trigger while the inline photo viewer is active
        for key_seq, fn in [
            (QKeySequence(Qt.Key.Key_Left), lambda: self._step(-1)),
            (QKeySequence(Qt.Key.Key_Right), lambda: self._step(1)),
            (QKeySequence(Qt.Key.Key_Escape), self.back_requested.emit),
            (QKeySequence('F'), self._toggle_fav),
            (QKeySequence('I'), lambda: self.btn_info.toggle()),
            (QKeySequence(Qt.Key.Key_Delete), self._trash_current),
        ]:
            sc = QShortcut(key_seq, self, fn)
            sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.notes_edit.installEventFilter(self)

    def open_items(self, items, start_idx=0, back_label='Library'):
        self.items = list(items or [])
        self.idx = max(0, min(start_idx, len(self.items) - 1)) if self.items else 0
        self.zoom = 1.0
        self.dirty = False
        self.btn_back.setText('← Back')
        self.btn_back.setToolTip(f'Back to {back_label} (Esc)')
        self.btn_zreset.setText('Fit')
        self._load_current()
        self.setFocus(Qt.FocusReason.OtherFocusReason)

    def clear_pending(self):
        self._decode_pool.clear()
        self._pending_decode.clear()

    def eventFilter(self, obj, event):
        if obj is getattr(self, 'notes_edit', None) and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.back_requested.emit()
                return True
        return super().eventFilter(obj, event)

    def _current(self):
        return self.items[self.idx] if 0 <= self.idx < len(self.items) else None

    def _full_path(self, rec):
        return self.main_win.full_path_for(rec)

    def _step(self, delta):
        if not self.items:
            return
        self.idx = (self.idx + delta) % len(self.items)
        self.zoom = 1.0
        self.btn_zreset.setText('Fit')
        self._load_current()

    def _set_zoom(self, z):
        self.zoom = max(0.25, min(4.0, z))
        self.btn_zreset.setText('Fit' if abs(self.zoom - 1.0) < 0.01 else f'{int(self.zoom * 100)}%')
        self._render_pixmap()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if abs(self.zoom - 1.0) < 0.01:
            self._render_pixmap()

    def wheelEvent(self, event):
        if self.scroll_img.geometry().contains(self.scroll_img.parentWidget().mapFrom(self, event.position().toPoint())):
            delta = event.angleDelta().y()
            if delta != 0:
                self._set_zoom(self.zoom + (0.2 if delta > 0 else -0.2))
                event.accept()
                return
        super().wheelEvent(event)

    def _render_pixmap(self):
        if not self.orig_pm or self.orig_pm.isNull():
            return
        vp = self.scroll_img.viewport().size()
        if vp.width() < 20 or vp.height() < 20:
            QTimer.singleShot(20, self._render_pixmap)
            return
        base_qimg = self.orig_pm.toImage()
        edited_qimg = apply_edit_recipe_to_qimage(base_qimg, self.edit_recipe)
        pm = QPixmap.fromImage(edited_qimg)
        self._last_src_px_size = pm.size()
        if abs(self.zoom - 1.0) < 0.01:
            scaled = pm.scaled(vp - QSize(16, 16), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        else:
            target = QSize(int(pm.width() * self.zoom), int(pm.height() * self.zoom))
            scaled = pm.scaled(target, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)

        if self._hover_face_fid and not scaled.isNull():
            rec = self._current()
            fc = self.main_win.faces_by_id.get(self._hover_face_fid) if hasattr(self.main_win, 'faces_by_id') else None
            bbox_rect = None
            if fc and fc.get('bbox'):
                try:
                    parts = [float(x) for x in str(fc['bbox']).split(',')]
                    if len(parts) == 4:
                        x0, y0, bw, bh = parts
                        if max(x0, y0, bw, bh) <= 1.05:
                            bx = int(round(x0 * drawn.width())) if False else int(round(x0 * scaled.width()))
                            by = int(round(y0 * scaled.height()))
                            box_w = max(24, int(round(bw * scaled.width())))
                            box_h = max(24, int(round(bh * scaled.height())))
                        else:
                            sx = scaled.width() / max(1.0, float(rec.get('width') or scaled.width()))
                            sy = scaled.height() / max(1.0, float(rec.get('height') or scaled.height()))
                            bx, by, box_w, box_h = int(x0 * sx), int(y0 * sy), max(24, int(bw * sx)), max(24, int(bh * sy))
                        # Make it a clean square centered on the detected face
                        side = max(box_w, box_h)
                        cx, cy = bx + box_w // 2, by + box_h // 2
                        sq_x = max(2, min(scaled.width() - side - 2, cx - side // 2))
                        sq_y = max(2, min(scaled.height() - side - 2, cy - side // 2))
                        bbox_rect = QRect(sq_x, sq_y, min(side, scaled.width() - 4), min(side, scaled.height() - 4))
                except Exception:
                    bbox_rect = None

            if bbox_rect is not None:
                drawn = scaled.copy()
                painter = QPainter(drawn)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                # Subtle dark halo behind dotted square for readability on bright & dark photos
                painter.setPen(QPen(QColor(0, 0, 0, 170), 4.5, Qt.PenStyle.DotLine))
                painter.drawRect(bbox_rect)
                painter.setPen(QPen(QColor('#f5b041'), 2.8, Qt.PenStyle.DotLine))
                painter.drawRect(bbox_rect)
                # Name pill directly above (or below) the dotted square
                pid = fc.get('personId') if fc else None
                p_nm = (self.main_win.people_by_id.get(pid) or {}).get('name', '') if pid else ''
                if p_nm:
                    nf = painter.font()
                    nf.setPointSize(9)
                    nf.setBold(True)
                    painter.setFont(nf)
                    tw = QFontMetrics(nf).horizontalAdvance(p_nm) + 14
                    th = 20
                    lx = max(4, min(drawn.width() - tw - 4, bbox_rect.center().x() - tw // 2))
                    ly = bbox_rect.top() - th - 4 if bbox_rect.top() >= th + 6 else min(drawn.height() - th - 4, bbox_rect.bottom() + 4)
                    pill_r = QRect(lx, ly, tw, th)
                    painter.setBrush(QColor(15, 17, 21, 215))
                    painter.setPen(QPen(QColor('#f5b041'), 1.2))
                    painter.drawRoundedRect(pill_r, 6, 6)
                    painter.setPen(QColor('#eef1f6'))
                    painter.drawText(pill_r, Qt.AlignmentFlag.AlignCenter, p_nm)
                painter.end()
                scaled = drawn

        self.lbl_img.setPixmap(scaled)

    def _sync_edit_controls(self):
        for k, sl in self._edit_sliders.items():
            val = int(self.edit_recipe.get(k) or 0)
            sl.blockSignals(True)
            sl.setValue(val)
            sl.blockSignals(False)
            self._edit_val_labels[k].setText(f'{val:+d}' if val else '0')
        self.btn_edit.setText('🎛 Edit*' if has_edit_recipe(self.edit_recipe) else '🎛 Edit')

    def _on_edit_panel_toggled(self, on):
        self.edit_panel.setVisible(on)
        if on:
            self.info_panel.setVisible(False)
            self.btn_info.setChecked(False)

    def _on_edit_slider_changed(self, key, val):
        self.edit_recipe[key] = int(val)
        self._edit_val_labels[key].setText(f'{val:+d}' if val else '0')
        self.btn_edit.setText('🎛 Edit*' if has_edit_recipe(self.edit_recipe) else '🎛 Edit')
        self._render_pixmap()

    def _rotate_recipe(self, delta_deg):
        cur = int(self.edit_recipe.get('rotate') or 0)
        self.edit_recipe['rotate'] = (cur + delta_deg) % 360
        self.btn_edit.setText('🎛 Edit*' if has_edit_recipe(self.edit_recipe) else '🎛 Edit')
        self._render_pixmap()

    def _toggle_flip_h(self):
        self.edit_recipe['flipH'] = not bool(self.edit_recipe.get('flipH'))
        self.btn_edit.setText('🎛 Edit*' if has_edit_recipe(self.edit_recipe) else '🎛 Edit')
        self._render_pixmap()

    def _reset_edit_recipe(self):
        self.edit_recipe = dict(DEFAULT_EDIT_RECIPE)
        self._sync_edit_controls()
        self._render_pixmap()

    def _save_edit_recipe(self):
        rec = self._current()
        if not rec:
            return
        recipe_json = json.dumps(self.edit_recipe)
        rec['editRecipe'] = recipe_json
        with get_db() as conn:
            conn.execute('UPDATE files SET editRecipe = ? WHERE id = ?', (recipe_json, rec['id']))
        self.dirty = True
        self.main_win.statusBar().showMessage('Saved non-destructive edit recipe (original file untouched).', 3500)

    def _load_current(self):
        rec = self._current()
        if not rec:
            self.back_requested.emit()
            return
        self.lbl_title.setText(f'{rec["name"]}  ({self.idx + 1} / {fmt_num(len(self.items))})')
        self.btn_fav.setText('♥' if rec.get('fav') else '♡')
        self._act_hide.setText('👁 Unhide Photo' if HIDDEN_ALBUM_ID in (rec.get('albums') or []) else '🙈 Hide Photo')
        full_path = self._full_path(rec)

        self.orig_pm = None
        if rec['type'] == 'image' and full_path and os.path.isfile(full_path):
            cached_pm = self._full_cache.get(rec['id'])
            if cached_pm is not None:
                self._full_cache.move_to_end(rec['id'])
                self.orig_pm = cached_pm
                self._render_pixmap()
            else:
                tpath = thumb_path_for(rec['id'])
                if os.path.exists(tpath):
                    tp = QPixmap(tpath)
                    if not tp.isNull():
                        self.orig_pm = tp
                        self._render_pixmap()
                else:
                    self.lbl_img.setPixmap(QPixmap())
                    self.lbl_img.setText('Loading...')
                self._request_decode(rec['id'], full_path)
            self._preload_neighbors()
        elif rec['type'] == 'video':
            tpath = thumb_path_for(rec['id'])
            if os.path.exists(tpath):
                self.orig_pm = QPixmap(tpath)
                self._render_pixmap()
            else:
                self.lbl_img.setPixmap(QPixmap())
                self.lbl_img.setText(f'🎬 Video File: {rec["name"]}\n\nClick "Open in Default App" to play.')
        elif rec['type'] == 'pdf':
            tpath = thumb_path_for(rec['id'])
            if os.path.exists(tpath):
                self.orig_pm = QPixmap(tpath)
                self._render_pixmap()
            else:
                self.lbl_img.setPixmap(QPixmap())
                self.lbl_img.setText(f'📄 PDF Document: {rec["name"]}\n\nClick "Open in Default App" to view.')
        else:
            tpath = thumb_path_for(rec['id'])
            if os.path.exists(tpath):
                self.orig_pm = QPixmap(tpath)
                self._render_pixmap()
            else:
                self.lbl_img.setPixmap(QPixmap())
                self.lbl_img.setText('Original drive is offline.')

        self.edit_recipe = parse_edit_recipe(rec.get('editRecipe'))
        self._sync_edit_controls()
        if self.orig_pm is not None and not self.orig_pm.isNull():
            self._render_pixmap()
        self._refresh_info(rec)
        if rec['type'] == 'image' and not rec.get('faceScanned') and HAS_CV2:
            if rec['id'] not in self._face_scan_pending and os.path.exists(YUNET_PATH) and os.path.exists(SFACE_PATH):
                self._face_scan_pending.add(rec['id'])
                self._face_scan_pool.start(
                    _SinglePhotoFaceTask(rec, full_path, self.main_win.face_threshold, self._face_scan_signals)
                )
        elif rec['type'] == 'image' and HAS_CV2 and rec['id'] not in self._bbox_locate_pending:
            fids_here = self.main_win.faces_by_file.get(rec['id'], ())
            missing_bbox = any(
                not (self.main_win.faces_by_id.get(fid) or {}).get('bbox')
                for fid in fids_here
            )
            if missing_bbox and os.path.exists(YUNET_PATH) and os.path.exists(SFACE_PATH):
                self._bbox_locate_pending.add(rec['id'])
                self._face_scan_pool.start(
                    _LocateFaceBboxTask(rec['id'], full_path, self._bbox_locate_signals)
                )

    @Slot(str, list, list)
    def _on_single_photo_face_scanned(self, file_id, new_people, new_faces):
        self._face_scan_pending.discard(file_id)
        rec_ref = self.main_win.files_by_id.get(file_id)
        if rec_ref is not None:
            rec_ref['faceScanned'] = 1
        for p in new_people:
            self.main_win.people_by_id[p['personId']] = p
        for fc in new_faces:
            self.main_win.faces_by_id[fc['faceId']] = fc
            self.main_win.faces_by_file.setdefault(fc['fileId'], []).append(fc['faceId'])
            if fc.get('personId'):
                self.main_win.faces_by_person.setdefault(fc['personId'], []).append(fc['faceId'])
        if new_faces:
            self.dirty = True
            names = self.main_win.people_names_for_file(file_id)
            self.main_win.statusBar().showMessage(
                f'Auto-tagged {len(new_faces)} face(s): {", ".join(names)}' if names else f'Auto-tagged {len(new_faces)} face(s).',
                4000
            )
        cur = self._current()
        if cur and cur['id'] == file_id:
            cur['faceScanned'] = 1
            self._refresh_info(cur)

    @Slot(str, dict)
    def _on_face_bboxes_located(self, file_id, bbox_map):
        self._bbox_locate_pending.discard(file_id)
        for fid, bstr in (bbox_map or {}).items():
            fc = self.main_win.faces_by_id.get(fid)
            if fc is not None:
                fc['bbox'] = bstr
        cur = self._current()
        if cur and cur['id'] == file_id and self._hover_face_fid in (bbox_map or {}):
            self._render_pixmap()

    def _request_decode(self, file_id, full_path):
        if file_id in self._full_cache or file_id in self._pending_decode:
            return
        self._pending_decode.add(file_id)
        self._decode_pool.start(_LightboxDecodeTask(file_id, full_path, self._decode_signals))

    def _preload_neighbors(self):
        n = len(self.items)
        if n <= 1:
            return
        for delta in (1, -1):
            ni = (self.idx + delta) % n
            nrec = self.items[ni]
            if nrec['type'] == 'image':
                nfp = self._full_path(nrec)
                if nfp and os.path.isfile(nfp):
                    self._request_decode(nrec['id'], nfp)

    @Slot(str, QImage)
    def _on_full_decoded(self, file_id, qimg):
        self._pending_decode.discard(file_id)
        pm = QPixmap.fromImage(qimg)
        if pm.isNull():
            return
        self._full_cache[file_id] = pm
        self._full_cache.move_to_end(file_id)
        while len(self._full_cache) > 7:
            self._full_cache.popitem(last=False)
        cur = self._current()
        if cur and cur['id'] == file_id:
            self.orig_pm = pm
            self._render_pixmap()

    def _refresh_info(self, rec):
        rname = self.main_win.roots_by_id.get(rec['rootId'], {}).get('name', '')
        dims = f'{rec["width"]} × {rec["height"]}' if rec.get('width') else '—'
        cam = rec.get('camera') or '—'
        place = ', '.join(x for x in (rec.get('placeCity'), rec.get('placeState'), rec.get('placeCountry')) if x) or '—'
        self.lbl_meta.setText(
            f'<b>File:</b> {rec["name"]}<br>'
            f'<b>Source:</b> {rname}<br>'
            f'<b>Folder:</b> {rec["folder"]}<br>'
            f'<b>Date:</b> {fmt_datetime(rec["dateTaken"])} ({rec.get("dateSource", "mtime")})<br>'
            f'<b>Place:</b> {place}<br>'
            f'<b>Size:</b> {fmt_bytes(rec["size"])}<br>'
            f'<b>Dimensions:</b> {dims}<br>'
            f'<b>Camera:</b> {cam}'
        )
        while self.people_box_lay.count():
            it = self.people_box_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        pids = []
        seen_p = set()
        for fid in self.main_win.faces_by_file.get(rec['id'], []):
            fc = self.main_win.faces_by_id.get(fid)
            if fc and fc.get('personId') in self.main_win.people_by_id and fc['personId'] not in seen_p:
                seen_p.add(fc['personId'])
                pids.append(fc['personId'])
        if not pids:
            lbl_none = QLabel('<span style="color:#98a2b3;">None</span>')
            self.people_box_lay.addWidget(lbl_none)
        else:
            fids_by_pid = {}
            for fid in self.main_win.faces_by_file.get(rec['id'], []):
                fc = self.main_win.faces_by_id.get(fid)
                if fc and fc.get('personId') in pids:
                    fids_by_pid.setdefault(fc['personId'], []).append(fid)

            for pid in pids:
                p_nm = self.main_win.people_by_id[pid]['name']
                face_ids_here = fids_by_pid.get(pid, [])
                row_w = QWidget()
                row_w.setMouseTracking(True)
                rl = QHBoxLayout(row_w)
                rl.setContentsMargins(0, 0, 0, 0)
                rl.setSpacing(6)

                btn_dd = QPushButton(f'{p_nm}  ▾')
                btn_dd.setObjectName('chipBtn')
                btn_dd.setStyleSheet('text-align: left; padding: 4px 10px; font-weight: 500;')
                btn_dd.setToolTip(f'Reassign "{p_nm}" to another person (same dropdown as People page)')
                btn_dd.clicked.connect(lambda _=False, p=pid, fids=face_ids_here, b=btn_dd: self._open_inline_reassign_popup(rec, p, fids, b))

                def _enter_person(_ev, fids=face_ids_here):
                    self._hover_face_fid = fids[0] if fids else None
                    self._render_pixmap()

                def _leave_person(_ev):
                    if self._hover_face_fid is not None:
                        self._hover_face_fid = None
                        self._render_pixmap()

                btn_dd.enterEvent = _enter_person
                btn_dd.leaveEvent = _leave_person
                rl.addWidget(btn_dd, 1)

                b_not = QPushButton('✕')
                b_not.setObjectName('iconDangerBtn')
                b_not.setFixedSize(26, 24)
                b_not.setToolTip(f'Mark "{p_nm}" incorrect (remove & choose replacement)')
                b_not.enterEvent = _enter_person
                b_not.leaveEvent = _leave_person
                b_not.clicked.connect(lambda _=False, p=pid, fids=face_ids_here, b=b_not: self._mark_incorrect_and_correct(rec, p, fids, b))
                rl.addWidget(b_not)
                self.people_box_lay.addWidget(row_w)
        self.notes_edit.setPlainText(rec.get('notes') or '')
        tags = rec.get('tags') or []
        self.lbl_tags_info.setText('<b>Tags:</b> ' + (', '.join(f'#{t}' for t in tags) if tags else 'None'))
        albs = [self.main_win.albums_by_id[a]['name'] for a in (rec.get('albums') or []) if a in self.main_win.albums_by_id]
        self.lbl_albums_info.setText('<b>Albums:</b> ' + (', '.join(albs) if albs else 'None'))
        ocr = (rec.get('ocrText') or '').strip()
        if ocr:
            snip = ocr[:260] + ('…' if len(ocr) > 260 else '')
            self.lbl_ocr_info.setText(f'<b>Detected Text (OCR):</b><br>{snip}')
            self.lbl_ocr_info.setVisible(True)
        else:
            self.lbl_ocr_info.setVisible(False)

    def _open_inline_reassign_popup(self, rec, pid, face_ids_here, anchor_btn):
        entries = self.main_win._active_people_entries(with_centroids=False)
        popup = PeopleQuickAssignPopup(entries, exclude_pid=pid, parent=self.main_win)
        def _on_picked(new_pid):
            items = [
                {'faceId': fid, 'personId': pid, 'file': rec}
                for fid in face_ids_here if fid in self.main_win.faces_by_id
            ]
            if items:
                self.main_win._reassign_faces_to_target(items, new_pid)
            else:
                self.main_win.remove_person_from_files(pid, [rec], direct_action='reassign')
            self.dirty = True
            self._refresh_info(rec)
        popup.person_selected.connect(_on_picked)
        gpos = anchor_btn.mapToGlobal(QPoint(0, anchor_btn.height() + 2))
        popup.show_at(gpos)

    def _mark_incorrect_and_correct(self, rec, pid, face_ids_here, anchor_btn):
        items = [
            {'faceId': fid, 'personId': pid, 'file': rec}
            for fid in face_ids_here if fid in self.main_win.faces_by_id
        ]
        for it in items:
            self.main_win._on_people_face_reject(it, refresh=False, record_undo=True)
        self.dirty = True
        self._refresh_info(rec)
        entries = self.main_win._active_people_entries(with_centroids=False)
        popup = PeopleQuickAssignPopup(entries, exclude_pid=pid, parent=self.main_win)
        def _on_correct(new_pid):
            new_items = [
                {'faceId': fid, 'personId': self.main_win.faces_by_id[fid].get('personId'), 'file': rec}
                for fid in face_ids_here if fid in self.main_win.faces_by_id
            ]
            if new_items:
                self.main_win._reassign_faces_to_target(new_items, new_pid)
            self.dirty = True
            self._refresh_info(rec)
        popup.person_selected.connect(_on_correct)
        gpos = anchor_btn.mapToGlobal(QPoint(0, anchor_btn.height() + 2))
        popup.show_at(gpos)

    def _fix_specific_person(self, pid):
        rec = self._current()
        if rec:
            self.dirty = True
            self.main_win.remove_person_from_files(pid, [rec], direct_action='reassign')
            self._refresh_info(rec)

    def _not_specific_person(self, pid):
        rec = self._current()
        if rec:
            self.dirty = True
            self.main_win.remove_person_from_files(pid, [rec])
            self._refresh_info(rec)

    def _toggle_hide(self):
        rec = self._current()
        if rec:
            self.dirty = True
            self.main_win.toggle_hide_photos([rec], refresh=False)
            self._act_hide.setText('👁 Unhide Photo' if HIDDEN_ALBUM_ID in (rec.get('albums') or []) else '🙈 Hide Photo')
            self._refresh_info(rec)

    def _toggle_fav(self):
        rec = self._current()
        if rec:
            self.dirty = True
            self.main_win.toggle_favourite([rec])
            self.btn_fav.setText('♥' if rec.get('fav') else '♡')

    def _edit_tags(self):
        rec = self._current()
        if rec:
            self.dirty = True
            self.main_win.open_tags_dialog([rec])
            self._refresh_info(rec)

    def _edit_albums(self):
        rec = self._current()
        if rec:
            self.dirty = True
            self.main_win.open_albums_dialog([rec])
            self._refresh_info(rec)

    def _edit_location(self):
        rec = self._current()
        if rec:
            if self.main_win.edit_photo_location([rec], refresh=False):
                self.dirty = True
                self._refresh_info(rec)

    def _save_notes(self):
        rec = self._current()
        if rec:
            rec['notes'] = self.notes_edit.toPlainText().strip()
            with get_db() as conn:
                conn.execute('UPDATE files SET notes = ? WHERE id = ?', (rec['notes'], rec['id']))
                sync_fts_for_ids(conn, [rec['id']])
            self.main_win.statusBar().showMessage('Notes saved.', 2500)

    def _copy_path(self):
        rec = self._current()
        if rec:
            self.main_win.copy_paths_to_clipboard([rec])

    def _open_explorer(self):
        rec = self._current()
        if rec:
            open_in_explorer(self._full_path(rec))

    def _open_default_app(self):
        rec = self._current()
        if rec:
            fp = self._full_path(rec)
            if fp and os.path.isfile(fp):
                os.startfile(fp)
            else:
                QMessageBox.warning(self, 'Offline', 'Original file is not currently accessible on disk.')

    def _trash_current(self):
        rec = self._current()
        if rec and self.main_win.move_to_trash([rec], refresh=False):
            self.dirty = True
            self.items.pop(self.idx)
            if not self.items:
                self.back_requested.emit()
                return
            self.idx = min(self.idx, len(self.items) - 1)
            self._load_current()


# ==================== EXACT HTML-MATCHING STYLESHEETS ====================
DARK_QSS = '''
QMainWindow, QDialog, QStackedWidget, QWidget#pageBg { background: #0f1115; color: #eef1f6; }
QWidget { color: #eef1f6; font-family: "Segoe UI", Inter, sans-serif; font-size: 13px; }
QFrame#topbar, QFrame#lbTopbar { background: #171a21; border-bottom: 1px solid #2a313f; }
QFrame#sidebar { background: #171a21; border-right: 1px solid #2a313f; }
QFrame#viewHeader { background: #0f1115; border-bottom: 1px solid #2a313f; }
QFrame#lbInfoPanel { background: #171a21; border-left: 1px solid #2a313f; }
QFrame#taskDock, QFrame#bulkBar, QFrame#card { background: #171a21; border: 1px solid #2a313f; border-radius: 10px; }
QFrame#peopleLeftPanel { background: #171a21; border-right: 1px solid #2a313f; }
QFrame#peopleRightHeader { background: #171a21; border-bottom: 1px solid #2a313f; }
QPushButton#successBtn { background: rgba(62,207,142,0.16); color: #3ecf8e; border: 1px solid #3ecf8e; font-weight: 600; }
QPushButton#successBtn:hover { background: rgba(62,207,142,0.28); }
QFrame#bulkBar { border-color: #6391ff; background: #171a21; border-radius: 14px; }
QFrame#undoToast { background: #1c2230; border: 1.5px solid #6391ff; border-radius: 20px; }
QFrame#quickAssignPopup { background: #171a21; border: 1.5px solid #6391ff; border-radius: 10px; }
QFrame#colCard { background: #171a21; border: 1px solid #2a313f; border-radius: 10px; }
QFrame#colCard:hover { border-color: #6391ff; background: #1c212b; }
QFrame#colCard[selected="true"] { border: 2px solid #6391ff; background: rgba(99,145,255,0.14); }
QFrame#colCard[ignored="true"] { border: 1px dashed rgba(245,176,65,0.45); }
QFrame#colCard[ignored="true"][selected="true"] { border: 2px solid #f5b041; background: rgba(245,176,65,0.14); }
QLabel#personName { font-weight: 600; font-size: 13px; }
QLabel#personSub { color: #98a2b3; font-size: 11px; }
QLineEdit#searchInput { background: #1f242e; border: 1px solid #2a313f; border-radius: 17px; padding: 6px 14px; color: #eef1f6; }
QLineEdit#searchInput:focus { border-color: #6391ff; background: #0f1115; }
QLineEdit, QTextEdit { background: #0f1115; border: 1px solid #2a313f; border-radius: 8px; padding: 6px 10px; color: #eef1f6; }
QLineEdit:focus, QTextEdit:focus { border-color: #6391ff; }
QComboBox { background: #1f242e; border: 1px solid #2a313f; border-radius: 15px; padding: 4px 12px; color: #eef1f6; font-size: 12px; }
QComboBox:hover { border-color: #6391ff; }
QComboBox::drop-down { border: none; width: 18px; }
QPushButton { background: #171a21; border: 1px solid #2a313f; border-radius: 8px; padding: 5px 12px; color: #eef1f6; font-weight: 500; }
QPushButton:hover { background: #252b37; }
QPushButton#primaryBtn { background: #6391ff; color: #0b101b; border: none; font-weight: 600; }
QPushButton#primaryBtn:hover { background: #7ea5ff; }
QPushButton#tonalBtn { background: rgba(99,145,255,0.16); color: #6391ff; border: none; font-weight: 600; }
QPushButton#tonalBtn:hover { background: rgba(99,145,255,0.24); }
QPushButton#dangerBtn { background: rgba(240,101,101,0.14); color: #f06565; border: 1px solid #f06565; }
QPushButton#dangerBtn:hover { background: rgba(240,101,101,0.25); }
QPushButton#iconBtn { background: #1f242e; border: 1px solid #2a313f; border-radius: 6px; padding: 0px; font-size: 13px; color: #eef1f6; }
QPushButton#iconBtn:hover { background: #2a3242; border-color: #6391ff; color: #6391ff; }
QPushButton#iconDangerBtn { background: rgba(240,101,101,0.12); border: 1px solid rgba(240,101,101,0.45); border-radius: 6px; padding: 0px; font-size: 13px; color: #f06565; }
QPushButton#iconDangerBtn:hover { background: rgba(240,101,101,0.25); border-color: #f06565; }
QPushButton#chipBtn { background: #171a21; border: 1px solid #2a313f; border-radius: 14px; padding: 4px 12px; font-size: 12px; color: #98a2b3; }
QPushButton#chipBtn[active="true"] { background: rgba(99,145,255,0.16); border-color: #6391ff; color: #6391ff; font-weight: 600; }
QPushButton#chipBtn[kind="ignored"] { color: #f5b041; border-color: rgba(245,176,65,0.4); }
QPushButton#chipBtn[kind="ignored"][active="true"] { background: rgba(245,176,65,0.18); border-color: #f5b041; color: #f5b041; font-weight: 600; }
QFrame#navRow { border-radius: 9px; background: transparent; }
QFrame#navRow:hover { background: #252b37; }
QFrame#navRow[active="true"] { background: rgba(99,145,255,0.16); }
QLabel#navBadge { background: #1f242e; color: #98a2b3; border-radius: 9px; padding: 1px 7px; font-size: 11px; font-weight: 600; }
QLabel#navBadge[active="true"] { background: rgba(99,145,255,0.25); color: #6391ff; }
QListView, QListWidget, QTableWidget { background: #0f1115; alternate-background-color: #141820; border: none; outline: none; }
QTableCornerButton::section { background: #1f242e; border: none; }
QScrollArea, QScrollArea > QWidget > QWidget { background: #0f1115; border: none; }
QHeaderView::section { background: #1f242e; color: #98a2b3; padding: 7px 10px; border: none; border-bottom: 1px solid #2a313f; font-weight: 600; font-size: 11px; }
QProgressBar { background: #2a313f; border: none; border-radius: 3px; height: 6px; }
QProgressBar::chunk { background: #6391ff; border-radius: 3px; }
QStatusBar { background: #171a21; border-top: 1px solid #2a313f; color: #98a2b3; font-size: 12px; }
QScrollBar:vertical { background: #0f1115; width: 10px; }
QScrollBar::handle:vertical { background: #2a313f; border-radius: 5px; min-height: 28px; }
QScrollBar::handle:vertical:hover { background: #3d485e; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
'''

LIGHT_QSS = '''
QMainWindow, QDialog, QStackedWidget, QWidget#pageBg { background: #f5f6f8; color: #161920; }
QWidget { color: #161920; font-family: "Segoe UI", Inter, sans-serif; font-size: 13px; }
QFrame#topbar, QFrame#lbTopbar { background: #ffffff; border-bottom: 1px solid #dce0e8; }
QFrame#sidebar { background: #ffffff; border-right: 1px solid #dce0e8; }
QFrame#viewHeader { background: #f5f6f8; border-bottom: 1px solid #dce0e8; }
QFrame#lbInfoPanel { background: #ffffff; border-left: 1px solid #dce0e8; }
QFrame#taskDock, QFrame#bulkBar, QFrame#card, QFrame#colCard { background: #ffffff; border: 1px solid #dce0e8; border-radius: 10px; }
QFrame#peopleLeftPanel { background: #ffffff; border-right: 1px solid #dce0e8; }
QFrame#peopleRightHeader { background: #ffffff; border-bottom: 1px solid #dce0e8; }
QPushButton#successBtn { background: rgba(22,163,74,0.12); color: #15803d; border: 1px solid #16a34a; font-weight: 600; }
QPushButton#successBtn:hover { background: rgba(22,163,74,0.22); }
QFrame#bulkBar { border-color: #2563eb; border-radius: 14px; }
QFrame#undoToast { background: #ffffff; border: 1.5px solid #2563eb; border-radius: 20px; }
QFrame#quickAssignPopup { background: #ffffff; border: 1.5px solid #2563eb; border-radius: 10px; }
QFrame#colCard:hover { border-color: #2563eb; }
QFrame#colCard[selected="true"] { border: 2px solid #2563eb; background: rgba(37,99,235,0.12); }
QFrame#colCard[ignored="true"] { border: 1px dashed rgba(217,119,6,0.5); }
QFrame#colCard[ignored="true"][selected="true"] { border: 2px solid #d97706; background: rgba(217,119,6,0.12); }
QLabel#personName { font-weight: 600; font-size: 13px; }
QLabel#personSub { color: #586173; font-size: 11px; }
QLineEdit#searchInput { background: #eef0f4; border: 1px solid #dce0e8; border-radius: 17px; padding: 6px 14px; color: #161920; }
QLineEdit#searchInput:focus { border-color: #2563eb; background: #ffffff; }
QLineEdit, QTextEdit { background: #ffffff; border: 1px solid #dce0e8; border-radius: 8px; padding: 6px 10px; color: #161920; }
QComboBox { background: #eef0f4; border: 1px solid #dce0e8; border-radius: 15px; padding: 4px 12px; color: #161920; font-size: 12px; }
QPushButton { background: #ffffff; border: 1px solid #dce0e8; border-radius: 8px; padding: 5px 12px; color: #161920; font-weight: 500; }
QPushButton:hover { background: #e5e8ee; }
QPushButton#primaryBtn { background: #2563eb; color: #ffffff; border: none; font-weight: 600; }
QPushButton#primaryBtn:hover { background: #1d4ed8; }
QPushButton#tonalBtn { background: rgba(37,99,235,0.12); color: #2563eb; border: none; font-weight: 600; }
QPushButton#dangerBtn { background: rgba(220,38,38,0.10); color: #dc2626; border: 1px solid #dc2626; }
QPushButton#iconBtn { background: #eef0f4; border: 1px solid #dce0e8; border-radius: 6px; padding: 0px; font-size: 13px; color: #161920; }
QPushButton#iconBtn:hover { background: #e2e6ef; border-color: #2563eb; color: #2563eb; }
QPushButton#iconDangerBtn { background: rgba(220,38,38,0.08); border: 1px solid rgba(220,38,38,0.4); border-radius: 6px; padding: 0px; font-size: 13px; color: #dc2626; }
QPushButton#iconDangerBtn:hover { background: rgba(220,38,38,0.18); border-color: #dc2626; }
QPushButton#chipBtn { background: #ffffff; border: 1px solid #dce0e8; border-radius: 14px; padding: 4px 12px; font-size: 12px; color: #586173; }
QPushButton#chipBtn[active="true"] { background: rgba(37,99,235,0.12); border-color: #2563eb; color: #2563eb; font-weight: 600; }
QPushButton#chipBtn[kind="ignored"] { color: #b45309; border-color: rgba(217,119,6,0.45); }
QPushButton#chipBtn[kind="ignored"][active="true"] { background: rgba(217,119,6,0.14); border-color: #d97706; color: #b45309; font-weight: 600; }
QFrame#navRow { border-radius: 9px; background: transparent; }
QFrame#navRow:hover { background: #e5e8ee; }
QFrame#navRow[active="true"] { background: rgba(37,99,235,0.12); }
QLabel#navBadge { background: #eef0f4; color: #586173; border-radius: 9px; padding: 1px 7px; font-size: 11px; font-weight: 600; }
QLabel#navBadge[active="true"] { background: rgba(37,99,235,0.18); color: #2563eb; }
QListView, QListWidget, QTableWidget, QScrollArea, QScrollArea > QWidget > QWidget { background: #f5f6f8; border: none; outline: none; }
QHeaderView::section { background: #eef0f4; color: #586173; padding: 7px 10px; border: none; border-bottom: 1px solid #dce0e8; font-weight: 600; font-size: 11px; }
QProgressBar { background: #dce0e8; border: none; border-radius: 3px; height: 6px; }
QProgressBar::chunk { background: #2563eb; border-radius: 3px; }
QStatusBar { background: #ffffff; border-top: 1px solid #dce0e8; color: #586173; font-size: 12px; }
'''


# ==================== SIDEBAR NAV ITEM WITH PILL COUNT ====================
class NavItemWidget(QFrame):
    clicked = Signal(str)

    def __init__(self, key, icon_txt, label_txt, parent=None):
        super().__init__(parent)
        self.key = key
        self.setObjectName('navRow')
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        hl = QHBoxLayout(self)
        hl.setContentsMargins(11, 7, 10, 7)
        hl.setSpacing(10)
        self.lbl_icon = QLabel(icon_txt)
        self.lbl_icon.setFixedWidth(18)
        self.lbl_text = QLabel(label_txt)
        self.lbl_text.setStyleSheet('font-weight: 500;')
        self.lbl_badge = QLabel('0')
        self.lbl_badge.setObjectName('navBadge')
        hl.addWidget(self.lbl_icon)
        hl.addWidget(self.lbl_text, 1)
        hl.addWidget(self.lbl_badge)

    def set_count(self, text):
        self.lbl_badge.setText(str(text))

    def set_collapsed(self, collapsed):
        self.lbl_text.setVisible(not collapsed)
        self.lbl_badge.setVisible((not collapsed) and (self.lbl_badge.text() != ''))
        lay = self.layout()
        if lay is not None:
            lay.setContentsMargins(0 if collapsed else 11, 7, 0 if collapsed else 10, 7)
            lay.setSpacing(0 if collapsed else 10)
        self.lbl_icon.setAlignment(Qt.AlignmentFlag.AlignCenter if collapsed else (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter))
        self.setToolTip(self.lbl_text.text() if collapsed else '')

    def set_active(self, active, dark=True):
        val = 'true' if active else 'false'
        self.setProperty('active', val)
        self.lbl_badge.setProperty('active', val)
        color = ('#6391ff' if dark else '#2563eb') if active else ('#98a2b3' if dark else '#586173')
        weight = '600' if active else '500'
        self.lbl_text.setStyleSheet(f'color: {color}; font-weight: {weight};')
        self.lbl_icon.setStyleSheet(f'color: {color};')
        for w in (self, self.lbl_badge):
            w.style().unpolish(w)
            w.style().polish(w)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.key)
        super().mousePressEvent(event)


# ==================== MAIN WINDOW ====================
class PhotoShelfWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f'PhotoShelf {APP_VERSION} — Offline Local Photo Organizer')
        self.resize(1360, 860)
        self.setMinimumSize(960, 620)

        self.dark_theme = True
        self.roots_by_id = {}
        self.files_by_id = {}
        self.albums_by_id = {}
        self.date_albums_by_id = {}
        self.people_by_id = {}
        self.ignored_people_by_id = {}
        self.faces_by_id = {}
        self.faces_by_file = {}
        self.faces_by_person = {}
        self.ignored_faces_by_id = {}
        self.ignored_faces_by_person = {}
        self.dup_groups = None

        self.current_view = 'timeline'
        self.active_album_id = None
        self.active_date_album_id = None
        self.active_tag = None
        self.active_person_id = None
        self.active_place_key = None
        self.place_group_by = 'city'
        self.timeline_group_by = 'month'
        self.timeline_sort_asc = False
        self.album_sort_asc = False
        self.db_counts = None
        self._loaded_cutoff_ts = 0
        self._older_remaining = 0
        self._history_loading = False
        self._history_worker = None
        self.timeline_skeleton = []
        self.db_facets = None
        self._loaded_yms = set()
        self._loading_yms = set()
        self._window_worker = None
        self._person_load_worker = None
        self._trashed_ids_cache = None
        self.active_category = None
        self.cat_match_mode = 'any'
        self.people_filter = 'all'
        self.people_sort_by = 'count'
        self.people_right_filter = 'all'
        self._people_right_all_items = []
        self.doc_filter = 'all'
        self.selected_people_ids = set()
        self.selected_people_pid = None
        self._people_face_lock = None
        self._suggest_popup_pid = None
        self._unnamed_load_worker = None
        self._people_undo_stack = []
        self._quick_assign_popup = None
        self.people_zoom_to_faces = True
        self.face_threshold = 0.38
        self.auto_bg_ai = False
        self.hdd_mode = False
        self.ai_scope_root = 'all'
        self.ai_scope_subfolder = ''
        self.ai_max_files = 0
        self.ocr_docs_only = True
        self.max_ai_file_mb = 50
        self._task_started_at = 0.0
        self.tasks_state = OrderedDict()
        self._progress_widgets = {}
        self._people_cards = {}
        self._people_chips = {}
        self._people_grid = None
        self._people_grid_wrap = None
        self._people_grid_cols = 4
        self._people_order = []
        self._people_unscanned = 0

        self.source_filter = 'all'
        self.place_filter = 'all'
        self.camera_filter = 'all'

        self.scan_worker = None
        self.pregen_worker = None
        self.face_worker = None
        self.suggest_worker = None
        self.things_worker = None
        self.doc_worker = None
        self.ocr_worker = None
        self.place_worker = None
        self.map_worker = None
        self.dup_worker = None

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(160)
        self._search_timer.timeout.connect(self._on_filter_changed)

        self._live_scan_refresh_timer = QTimer(self)
        self._live_scan_refresh_timer.setSingleShot(True)
        self._live_scan_refresh_timer.timeout.connect(self._flush_live_scan_refresh)
        self._live_scan_pending = False

        self.db_writer = AsyncDbWriter()
        self.thumb_cache = ThumbCache(max_items=2000)
        self.face_thumb_cache = FaceThumbCache(max_items=3000)
        self.collage_cache = CollageCache(max_items=400)
        self.model = PhotoListModel(self.thumb_cache, self.roots_by_id)

        self._build_ui()
        self._apply_theme(True)
        self.view_header.setVisible(False)
        self.stack.setCurrentIndex(4)
        self._startup_worker = None
        threading.Thread(target=GEO_INDEX.load_from_disk, daemon=True).start()
        QTimer.singleShot(20, self._start_async_startup_load)

    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        topbar = QFrame()
        topbar.setObjectName('topbar')
        topbar.setFixedHeight(58)
        tb = QHBoxLayout(topbar)
        tb.setContentsMargins(16, 6, 16, 6)
        tb.setSpacing(10)

        brand_wrap = QWidget()
        brand_wrap.setFixedWidth(220)
        bl = QHBoxLayout(brand_wrap)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(9)
        mark = QPushButton('🖼')
        mark.setFixedSize(28, 28)
        mark.setCursor(Qt.CursorShape.PointingHandCursor)
        mark.setToolTip('Click to collapse / expand sidebar')
        mark.setStyleSheet('QPushButton { border: none; border-radius: 8px; padding: 0px; background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #6391ff, stop:1 #8b5cf6); color: #fff; font-size: 14px; } QPushButton:hover { background: qlineargradient(x1:0,y1:0,x2:1,y2:1, stop:0 #7ea5ff, stop:1 #9f7aea); }')
        mark.clicked.connect(self._toggle_sidebar_collapsed)
        b_txt = QLabel('PhotoShelf')
        b_txt.setStyleSheet('font-weight: 700; font-size: 16px;')
        b_ver = QLabel(APP_VERSION)
        b_ver.setStyleSheet('font-size: 10px; font-weight: 700; padding: 2px 7px; border-radius: 9px; background: rgba(99,145,255,0.16); color: #6391ff; border: 1px solid rgba(99,145,255,0.35);')
        bl.addWidget(mark)
        bl.addWidget(b_txt)
        bl.addWidget(b_ver)
        bl.addStretch(1)
        tb.addWidget(brand_wrap)

        self.search_inp = QLineEdit()
        self.search_inp.setObjectName('searchInput')
        self.search_inp.setPlaceholderText('Search name, photo text (OCR), PDF text, tag, person, city...')
        self.search_inp.setClearButtonEnabled(True)
        self.search_inp.setMaximumWidth(440)
        self.search_inp.textChanged.connect(lambda: self._search_timer.start())
        tb.addWidget(self.search_inp, 1)

        self.cmb_type = QComboBox()
        self.cmb_type.addItems(['All media', 'Photos', 'Videos', 'PDFs'])
        self.cmb_type.currentIndexChanged.connect(self._on_filter_changed)
        tb.addWidget(self.cmb_type)

        self.cmb_source = QComboBox()
        self.cmb_source.setMaximumWidth(145)
        self.cmb_source.currentIndexChanged.connect(self._on_source_combo_changed)
        tb.addWidget(self.cmb_source)

        self.cmb_place = QComboBox()
        self.cmb_place.setMaximumWidth(145)
        self.cmb_place.currentIndexChanged.connect(self._on_place_combo_changed)
        tb.addWidget(self.cmb_place)

        self.cmb_camera = QComboBox()
        self.cmb_camera.setMaximumWidth(145)
        self.cmb_camera.currentIndexChanged.connect(self._on_camera_combo_changed)
        tb.addWidget(self.cmb_camera)

        self.btn_clear_filters = QPushButton('Clear')
        self.btn_clear_filters.setObjectName('tonalBtn')
        self.btn_clear_filters.setVisible(False)
        self.btn_clear_filters.clicked.connect(self._clear_all_filters)
        tb.addWidget(self.btn_clear_filters)


        self.btn_scan = QPushButton('Scan')
        self.btn_scan.setObjectName('primaryBtn')
        self.btn_scan.clicked.connect(self.scan_all_connected)
        tb.addWidget(self.btn_scan)

        btn_theme = QPushButton('☀')
        btn_theme.setFixedWidth(34)
        btn_theme.setToolTip('Toggle light / dark theme')
        btn_theme.clicked.connect(lambda: self._apply_theme(not self.dark_theme, save=True))
        tb.addWidget(btn_theme)

        outer.addWidget(topbar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)

        self.sidebar_collapsed = False
        self.sidebar = QFrame()
        sidebar = self.sidebar
        sidebar.setObjectName('sidebar')
        sidebar.setFixedWidth(244)
        sb = QVBoxLayout(sidebar)
        sb.setContentsMargins(8, 8, 8, 10)
        sb.setSpacing(2)


        self.nav_items = {}
        top_nav = [
            ('timeline', '▦', 'Timeline'),
            ('favourites', '♡', 'Favourites'),
            ('albums', '◫', 'Albums'),
            ('tags', '🏷', 'Tags & Things'),
            ('people', '👥', 'People'),
            ('documents', '📄', 'Docs & PDFs'),
            ('places', '📍', 'Places'),
        ]
        bot_nav = [
            ('progress', '⏳', 'In Progress'),
            ('folders', '📁', 'Folders'),
            ('duplicates', '⧉', 'Duplicates'),
            ('trash', '🗑', 'Trash'),
            ('settings', '⚙', 'Settings & Backup'),
        ]
        for key, ico, lbl in top_nav:
            ni = NavItemWidget(key, ico, lbl)
            ni.clicked.connect(self.set_view)
            sb.addWidget(ni)
            self.nav_items[key] = ni

        sep1 = QFrame()
        sep1.setFrameShape(QFrame.Shape.HLine)
        sep1.setStyleSheet('color: #2a313f; margin: 6px 6px;')
        sb.addWidget(sep1)

        for key, ico, lbl in bot_nav:
            ni = NavItemWidget(key, ico, lbl)
            ni.clicked.connect(self.set_view)
            sb.addWidget(ni)
            self.nav_items[key] = ni

        sep2 = QFrame()
        sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setStyleSheet('color: #2a313f; margin: 6px 6px;')
        sb.addWidget(sep2)

        self.src_hdr_wrap = QWidget()
        self.src_hdr_wrap.setStyleSheet('background: transparent;')
        src_hdr = QHBoxLayout(self.src_hdr_wrap)
        src_hdr.setContentsMargins(10, 2, 6, 2)
        l_src = QLabel('SOURCES')
        l_src.setStyleSheet('font-size: 11px; font-weight: 700; color: #6f7a8c;')
        b_src_add = QPushButton('+')
        b_src_add.setFixedSize(22, 22)
        b_src_add.setStyleSheet('border: none; color: #6391ff; font-weight: 700; font-size: 15px; background: transparent;')
        b_src_add.clicked.connect(self.add_folder)
        src_hdr.addWidget(l_src)
        src_hdr.addStretch(1)
        src_hdr.addWidget(b_src_add)
        sb.addWidget(self.src_hdr_wrap)

        self.sources_list = QListWidget()
        self.sources_list.setMaximumHeight(165)
        self.sources_list.setStyleSheet('background: transparent; border: none;')
        self.sources_list.itemClicked.connect(self._on_sidebar_source_clicked)
        self.sources_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.sources_list.customContextMenuRequested.connect(self._on_sidebar_source_menu)
        sb.addWidget(self.sources_list)

        sb.addStretch(1)

        self.task_dock = QFrame()
        self.task_dock.setObjectName('taskDock')
        self.task_dock.setVisible(False)
        td = QVBoxLayout(self.task_dock)
        td.setContentsMargins(10, 10, 10, 10)
        td.setSpacing(6)

        td_hdr = QHBoxLayout()
        self.lbl_overall_title = QLabel('Overall Progress')
        self.lbl_overall_title.setStyleSheet('font-weight: 700; font-size: 11.5px; color: #6391ff;')
        self.lbl_overall_eta = QLabel('')
        self.lbl_overall_eta.setStyleSheet('font-size: 11px; color: #98a2b3;')
        td_hdr.addWidget(self.lbl_overall_title, 1)
        td_hdr.addWidget(self.lbl_overall_eta)
        td.addLayout(td_hdr)

        self.task_prog = QProgressBar()
        self.task_prog.setTextVisible(False)
        td.addWidget(self.task_prog)

        td_top = QHBoxLayout()
        self.lbl_task_thumb = QLabel()
        self.lbl_task_thumb.setFixedSize(36, 36)
        self.lbl_task_thumb.setScaledContents(True)
        self.lbl_task_thumb.setStyleSheet('border-radius: 6px; background: #0f1115;')
        self.lbl_task_thumb.setVisible(False)
        td_top.addWidget(self.lbl_task_thumb)

        td_info = QVBoxLayout()
        td_info.setSpacing(1)
        self.lbl_task_title = QLabel('Working...')
        self.lbl_task_title.setStyleSheet('font-weight: 600; font-size: 11.5px;')
        self.lbl_task_detail = QLabel('')
        self.lbl_task_detail.setStyleSheet('font-size: 10.5px; color: #98a2b3;')
        self.lbl_task_detail.setWordWrap(True)
        td_info.addWidget(self.lbl_task_title)
        td_info.addWidget(self.lbl_task_detail)
        td_top.addLayout(td_info, 1)
        td.addLayout(td_top)

        td_btns = QHBoxLayout()
        td_btns.setSpacing(6)
        b_open_prog = QPushButton('Details')
        b_open_prog.setObjectName('tonalBtn')
        b_open_prog.setFixedHeight(22)
        b_open_prog.setStyleSheet('font-size: 11px; padding: 0 8px;')
        b_open_prog.clicked.connect(lambda: self.set_view('progress'))
        self.btn_stop_task = QPushButton('Stop')
        self.btn_stop_task.setFixedHeight(22)
        self.btn_stop_task.setStyleSheet('font-size: 11px; padding: 0 8px;')
        self.btn_stop_task.clicked.connect(self.cancel_active_tasks)
        td_btns.addWidget(b_open_prog, 1)
        td_btns.addWidget(self.btn_stop_task)
        td.addLayout(td_btns)
        sb.addWidget(self.task_dock)

        body.addWidget(sidebar)

        main_wrap = QWidget()
        ml = QVBoxLayout(main_wrap)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)

        self.view_header = QFrame()
        self.view_header.setObjectName('viewHeader')
        vhl = QHBoxLayout(self.view_header)
        vhl.setContentsMargins(20, 12, 20, 12)
        vhl.setSpacing(10)

        self.lbl_view_title = QLabel('Timeline')
        self.lbl_view_title.setStyleSheet('font-size: 19px; font-weight: 700;')
        self.lbl_view_sub = QLabel('')
        self.lbl_view_sub.setStyleSheet('color: #98a2b3; font-size: 12px;')
        vhl.addWidget(self.lbl_view_title)
        vhl.addWidget(self.lbl_view_sub)
        vhl.addStretch(1)

        self.hdr_actions = QHBoxLayout()
        self.hdr_actions.setSpacing(8)
        vhl.addLayout(self.hdr_actions)

        self.zoom_wrap = QWidget()
        zl = QHBoxLayout(self.zoom_wrap)
        zl.setContentsMargins(0, 0, 0, 0)
        zl.setSpacing(6)
        self.slider_zoom = QSlider(Qt.Orientation.Horizontal)
        self.slider_zoom.setRange(100, 260)
        self.slider_zoom.setValue(168)
        self.slider_zoom.setFixedWidth(92)
        self.slider_zoom.valueChanged.connect(self._on_zoom_changed)
        self.lbl_zoom = QLabel('168px')
        self.lbl_zoom.setStyleSheet('color: #98a2b3; font-size: 11px;')
        zl.addWidget(self.slider_zoom)
        zl.addWidget(self.lbl_zoom)
        vhl.addWidget(self.zoom_wrap)

        ml.addWidget(self.view_header)



        self.stack = QStackedWidget()
        ml.addWidget(self.stack, 1)

        grid_page = QWidget()
        grid_page.setObjectName('pageBg')
        gpl = QVBoxLayout(grid_page)
        gpl.setContentsMargins(16, 12, 16, 12)
        gpl.setSpacing(8)

        self.grid_view = GroupedPhotoView(self.thumb_cache, self.roots_by_id, self)
        self.grid_view.open_item.connect(self._on_grid_open_idx)
        self.grid_view.selection_changed.connect(self._sync_bulk_bar)
        self.grid_view.context_menu_requested.connect(self._on_grid_context_menu_at)
        self.grid_view.need_months.connect(self._on_need_timeline_months)
        gpl.addWidget(self.grid_view, 1)

        self.bulk_bar = QFrame()
        self.bulk_bar.setObjectName('bulkBar')
        self.bulk_bar.setVisible(False)
        bb = QHBoxLayout(self.bulk_bar)
        bb.setContentsMargins(14, 8, 14, 8)
        bb.setSpacing(8)
        self.lbl_sel_cnt = QLabel('0 selected')
        self.lbl_sel_cnt.setStyleSheet('font-weight: 700;')
        bb.addWidget(self.lbl_sel_cnt)
        bb.addStretch(1)
        self.btn_bulk_not_person = QPushButton('Not This Person')
        self.btn_bulk_not_person.setObjectName('dangerBtn')
        self.btn_bulk_not_person.setVisible(False)
        self.btn_bulk_not_person.clicked.connect(self._bulk_not_this_person)
        bb.addWidget(self.btn_bulk_not_person)
        self.btn_bulk_excl_date = QPushButton('Exclude from Date Album')
        self.btn_bulk_excl_date.setObjectName('dangerBtn')
        self.btn_bulk_excl_date.setVisible(False)
        self.btn_bulk_excl_date.clicked.connect(self._bulk_exclude_from_date_album)
        bb.addWidget(self.btn_bulk_excl_date)
        for lbl, fn, obj in [
            ('Albums', self._bulk_albums, 'primaryBtn'),
            ('Tags', self._bulk_tags, 'tonalBtn'),
            ('📍 Location', self._bulk_location, 'tonalBtn'),
            ('♥ Fav', self._bulk_fav, ''),
            ('Hide', self._bulk_hide, ''),
            ('Export', self._bulk_export, ''),
            ('📋 Copy Path', self._bulk_copy_path, ''),
            ('Explorer', self._bulk_explorer, ''),
            ('🗑 Trash', self._bulk_trash, 'dangerBtn'),
            ('Clear', lambda: self.grid_view.clear_selection(), ''),
        ]:
            b = QPushButton(lbl)
            if obj:
                b.setObjectName(obj)
            b.clicked.connect(fn)
            bb.addWidget(b)
        gpl.addWidget(self.bulk_bar)
        self.stack.addWidget(grid_page)

        self.scroll_page = QScrollArea()
        self.scroll_page.setWidgetResizable(True)
        self.scroll_page.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_page.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.page_container = QWidget()
        self.page_container.setObjectName('pageBg')
        self.page_layout = QVBoxLayout(self.page_container)
        self.page_layout.setContentsMargins(20, 16, 20, 32)
        self.page_layout.setSpacing(14)
        self.scroll_page.setWidget(self.page_container)
        self.stack.addWidget(self.scroll_page)

        # Stack Index 2: Picasa-style Split People Page (Left scrollable person list + Right face thumbnails & header buttons, NO checkboxes)
        self.people_page = QWidget()
        self.people_page.setObjectName('pageBg')
        ppl_root = QVBoxLayout(self.people_page)
        ppl_root.setContentsMargins(0, 0, 0, 0)
        ppl_root.setSpacing(0)

        self.people_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.people_splitter.setChildrenCollapsible(False)

        # Left Panel: Search + compact filter chips + 60 FPS scrollable people list
        left_panel = QFrame()
        left_panel.setObjectName('peopleLeftPanel')
        left_panel.setMinimumWidth(230)
        left_panel.setMaximumWidth(420)
        lp_lay = QVBoxLayout(left_panel)
        lp_lay.setContentsMargins(10, 10, 10, 10)
        lp_lay.setSpacing(8)

        lp_top = QHBoxLayout()
        lp_top.setSpacing(6)
        self.people_search_inp = QLineEdit()
        self.people_search_inp.setPlaceholderText('Filter people...')
        self.people_search_inp.setClearButtonEnabled(True)
        self.people_search_inp.textChanged.connect(lambda: self._refresh_people_split_list())
        lp_top.addWidget(self.people_search_inp, 1)

        self.cmb_people_sort = QComboBox()
        self.cmb_people_sort.addItem('Most Photos', 'count')
        self.cmb_people_sort.addItem('A–Z Name', 'name')
        self.cmb_people_sort.setToolTip('Sort people sidebar by photo count or alphabetical name')
        self.cmb_people_sort.currentIndexChanged.connect(self._on_people_sort_changed)
        lp_top.addWidget(self.cmb_people_sort)
        lp_lay.addLayout(lp_top)

        self.cmb_people_filter = QComboBox()
        self.cmb_people_filter.setToolTip('Filter people by status or category')
        self.cmb_people_filter.currentIndexChanged.connect(self._on_people_filter_combo_changed)
        lp_lay.addWidget(self.cmb_people_filter)

        self.people_list_model = PeopleListModel(self)
        self.people_list_delegate = PeopleListDelegate(self.face_thumb_cache, self)
        self.people_list_view = QListView()
        self.people_list_view.setModel(self.people_list_model)
        self.people_list_view.setItemDelegate(self.people_list_delegate)
        self.people_list_view.setUniformItemSizes(True)
        self.people_list_view.setMouseTracking(True)
        self.people_list_view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.people_list_view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.people_list_view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.people_list_view.clicked.connect(self._on_people_list_clicked)
        self.people_list_view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.people_list_view.customContextMenuRequested.connect(self._on_people_list_context_menu)
        self._people_list_repaint_timer = QTimer(self)
        self._people_list_repaint_timer.setSingleShot(True)
        self._people_list_repaint_timer.setInterval(33)
        self._people_list_repaint_timer.timeout.connect(self.people_list_view.viewport().update)
        self.face_thumb_cache.ready.connect(lambda _k: self._people_list_repaint_timer.start() if not self._people_list_repaint_timer.isActive() else None)
        lp_lay.addWidget(self.people_list_view, 1)

        # Right Panel: Right-side header with Person info & ALL action buttons + 60 FPS face thumbnails view
        self.people_right_panel = QWidget()
        right_panel = self.people_right_panel
        right_panel.setObjectName('pageBg')
        right_panel.installEventFilter(self)
        rp_lay = QVBoxLayout(right_panel)
        rp_lay.setContentsMargins(0, 0, 0, 0)
        rp_lay.setSpacing(0)

        self.people_right_header = QFrame()
        self.people_right_header.setObjectName('peopleRightHeader')
        prh = QVBoxLayout(self.people_right_header)
        prh.setContentsMargins(16, 12, 16, 12)
        prh.setSpacing(10)

        prh_top = QHBoxLayout()
        prh_top.setSpacing(16)
        self.lbl_pr_avatar = QLabel()
        self.lbl_pr_avatar.setFixedSize(78, 78)
        self.lbl_pr_avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        prh_top.addWidget(self.lbl_pr_avatar)

        prh_meta = QVBoxLayout()
        prh_meta.setSpacing(3)
        self.lbl_pr_name = QLabel('Select a person')
        self.lbl_pr_name.setStyleSheet('font-size: 19px; font-weight: 700;')
        self.lbl_pr_sub = QLabel('Click a person name on the left to view their face thumbnails')
        self.lbl_pr_sub.setStyleSheet('color: #98a2b3; font-size: 12.5px;')
        prh_meta.addWidget(self.lbl_pr_name)
        prh_meta.addWidget(self.lbl_pr_sub)
        prh_top.addLayout(prh_meta, 1)

        self.people_sug_toggle_wrap = QWidget()
        self.people_sug_toggle_wrap.setStyleSheet('background: transparent;')
        pst_lay = QHBoxLayout(self.people_sug_toggle_wrap)
        pst_lay.setContentsMargins(0, 0, 0, 0)
        pst_lay.setSpacing(6)
        self.btn_pr_all_faces = QPushButton('All Faces')
        self.btn_pr_all_faces.setObjectName('chipBtn')
        self.btn_pr_all_faces.setToolTip('Show all confirmed and suggested faces for this person')
        self.btn_pr_all_faces.clicked.connect(lambda: self._set_people_right_filter('all'))
        self.btn_pr_sug_only = QPushButton('? Suggestions Only')
        self.btn_pr_sug_only.setObjectName('chipBtn')
        self.btn_pr_sug_only.setProperty('kind', 'ignored')
        self.btn_pr_sug_only.setToolTip('Show only suggested (?) faces to review before Confirm All / Reject All')
        self.btn_pr_sug_only.clicked.connect(lambda: self._set_people_right_filter('suggested'))
        pst_lay.addWidget(self.btn_pr_all_faces)
        pst_lay.addWidget(self.btn_pr_sug_only)
        self.people_sug_toggle_wrap.setVisible(False)
        prh_top.addWidget(self.people_sug_toggle_wrap, 0, Qt.AlignmentFlag.AlignVCenter)
        prh.addLayout(prh_top)

        self.people_right_actions = QHBoxLayout()
        self.people_right_actions.setSpacing(7)
        prh.addLayout(self.people_right_actions)
        rp_lay.addWidget(self.people_right_header)

        self.people_faces_view = PeopleFacesView(self.face_thumb_cache, self.thumb_cache, self.roots_by_id, self)
        self.people_faces_view.open_face.connect(self._on_people_face_open)
        self.people_faces_view.accept_suggestion.connect(self._on_unnamed_suggestion_accept)
        self.people_faces_view.reject_face.connect(self._on_people_face_reject)
        self.people_faces_view.reassign_dropdown_requested.connect(self._on_people_face_dropdown_requested)
        self.people_faces_view.selection_changed.connect(self._on_people_face_selection_changed)
        self.people_faces_view.context_menu_requested.connect(self._on_people_face_context_menu)
        rp_lay.addWidget(self.people_faces_view, 1)

        # Floating Undo button pill overlaid at bottom-center of People right panel after each action
        self.undo_toast = QFrame(right_panel)
        self.undo_toast.setObjectName('undoToast')
        self.undo_toast.setVisible(False)
        ut_lay = QHBoxLayout(self.undo_toast)
        ut_lay.setContentsMargins(14, 7, 10, 7)
        ut_lay.setSpacing(10)
        self.lbl_undo_msg = QLabel('')
        self.lbl_undo_msg.setStyleSheet('font-weight: 500; font-size: 12.5px;')
        self.btn_undo_action = QPushButton('↶ Undo')
        self.btn_undo_action.setObjectName('primaryBtn')
        self.btn_undo_action.setToolTip('Undo last People action (Ctrl+Z)')
        self.btn_undo_action.clicked.connect(self._undo_last_people_action)
        self.btn_undo_dismiss = QPushButton('✕')
        self.btn_undo_dismiss.setFixedSize(24, 24)
        self.btn_undo_dismiss.setStyleSheet('border: none; background: transparent; color: #98a2b3; font-weight: 700;')
        self.btn_undo_dismiss.setToolTip('Hide Undo button')
        self.btn_undo_dismiss.clicked.connect(lambda: self.undo_toast.setVisible(False))
        ut_lay.addWidget(self.lbl_undo_msg)
        ut_lay.addWidget(self.btn_undo_action)
        ut_lay.addWidget(self.btn_undo_dismiss)

        sc_undo = QShortcut(QKeySequence.StandardKey.Undo, self.people_page, self._undo_last_people_action)
        sc_undo.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

        self.people_splitter.addWidget(left_panel)
        self.people_splitter.addWidget(right_panel)
        self.people_splitter.setStretchFactor(0, 0)
        self.people_splitter.setStretchFactor(1, 1)
        self.people_splitter.setSizes([275, 840])
        ppl_root.addWidget(self.people_splitter, 1)
        self.stack.addWidget(self.people_page)

        # Stack Index 3: Inline Picasa-style Photo Viewer (no popup window!)
        self._viewer_prev_stack_idx = 0
        self.inline_viewer = InlinePhotoViewer(self)
        self.inline_viewer.back_requested.connect(self.close_inline_viewer)
        self.stack.addWidget(self.inline_viewer)

        # Stack Index 4: Startup Progress Screen (shown immediately while DB loads in background)
        self.startup_page = QWidget()
        self.startup_page.setObjectName('pageBg')
        sp_lay = QVBoxLayout(self.startup_page)
        sp_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sp_card = QFrame()
        sp_card.setObjectName('card')
        sp_card.setFixedWidth(420)
        sc_lay = QVBoxLayout(sp_card)
        sc_lay.setContentsMargins(28, 26, 28, 26)
        sc_lay.setSpacing(12)
        lbl_sp_ico = QLabel('🖼  PhotoShelf ' + APP_VERSION)
        lbl_sp_ico.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lbl_sp_ico.setStyleSheet('font-size: 20px; font-weight: 700;')
        self.lbl_startup_msg = QLabel('Starting PhotoShelf...')
        self.lbl_startup_msg.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl_startup_msg.setStyleSheet('color: #98a2b3; font-size: 13px;')
        self.startup_prog = QProgressBar()
        self.startup_prog.setRange(0, 100)
        self.startup_prog.setValue(5)
        self.startup_prog.setTextVisible(False)
        self.startup_prog.setFixedHeight(8)
        sc_lay.addWidget(lbl_sp_ico)
        sc_lay.addWidget(self.lbl_startup_msg)
        sc_lay.addWidget(self.startup_prog)
        sp_lay.addWidget(sp_card)
        self.stack.addWidget(self.startup_page)

        body.addWidget(main_wrap, 1)
        outer.addLayout(body, 1)

        hint = 'OpenCV active (Video Thumbs + Face AI + Things AI ready)' if HAS_CV2 else 'Install opencv-python-headless for Video Thumbs, Face AI & Things AI'
        self.statusBar().showMessage(f'Data: {DATA_DIR}  ·  {hint}')

    def _toggle_sidebar_collapsed(self):
        self.sidebar_collapsed = not self.sidebar_collapsed
        col = self.sidebar_collapsed
        self.sidebar.setFixedWidth(56 if col else 244)
        for ni in self.nav_items.values():
            ni.set_collapsed(col)
        self.src_hdr_wrap.setVisible(not col)
        self.sources_list.setVisible(not col)
        if col:
            self.task_dock.setVisible(False)
        elif any(t.get('status') == 'running' for t in self.tasks_state.values()):
            self.task_dock.setVisible(True)

    def _apply_theme(self, dark, save=False):
        self.dark_theme = bool(dark)
        self.grid_view.dark_theme = self.dark_theme
        self.people_list_delegate.dark_theme = self.dark_theme
        self.people_faces_view.dark_theme = self.dark_theme
        self.setStyleSheet(DARK_QSS if self.dark_theme else LIGHT_QSS)
        if save:
            try:
                with get_db() as conn:
                    conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('darkTheme', ?)", ('1' if self.dark_theme else '0',))
            except Exception:
                pass
        self._refresh_nav_badges()
        self.grid_view.viewport().update()
        self.people_list_view.viewport().update()
        self.people_faces_view.viewport().update()

    def eventFilter(self, obj, event):
        if obj is getattr(self, 'people_right_panel', None) and event.type() == QEvent.Type.Resize:
            self._position_undo_toast()
        return super().eventFilter(obj, event)

    def _position_undo_toast(self):
        if not hasattr(self, 'undo_toast') or not self.undo_toast.isVisible():
            return
        parent = self.people_right_panel
        self.undo_toast.adjustSize()
        pw, ph = parent.width(), parent.height()
        tw, th = min(self.undo_toast.sizeHint().width(), max(220, pw - 32)), self.undo_toast.sizeHint().height()
        self.undo_toast.setFixedSize(tw, th)
        self.undo_toast.move(max(12, (pw - tw) // 2), max(12, ph - th - 18))
        self.undo_toast.raise_()

    def _clone_people_face_lock(self):
        lk = self._people_face_lock
        if not lk:
            return None
        return {
            'pid': lk['pid'],
            'is_ignored': lk['is_ignored'],
            'order': list(lk['order']),
            'scores': dict(lk['scores']),
        }

    def _snapshot_face(self, fc):
        return (
            fc['faceId'],
            fc.get('personId'),
            1 if fc.get('confirmed', True) else 0,
            1 if fc.get('ignored', False) else 0,
            list(fc.get('rejectedPids') or []),
        )

    def _snapshot_person(self, p):
        return {
            'personId': p['personId'],
            'name': p['name'],
            'coverFaceId': p.get('coverFaceId'),
            'categories': list(p.get('categories') or []),
            'dob': (p.get('dob') or '').strip(),
            'ignored': 1 if p.get('ignored', False) else 0,
            'createdAt': p.get('createdAt') or int(time.time() * 1000),
        }

    def _push_people_undo(self, label, faces_before=None, people_before=None, created_pids=None, lock_before=None):
        self._people_undo_stack.append({
            'label': label,
            'faces_before': list(faces_before or []),
            'people_before': list(people_before or []),
            'created_pids': list(created_pids or []),
            'selected_pid': self.selected_people_pid,
            'people_filter': self.people_filter,
            'people_sort_by': self.people_sort_by,
            'people_right_filter': self.people_right_filter,
            'lock_before': lock_before,
        })
        if len(self._people_undo_stack) > 40:
            self._people_undo_stack.pop(0)
        self._sync_undo_toast(show=True)

    def _sync_undo_toast(self, show=False):
        if not hasattr(self, 'undo_toast'):
            return
        if not self._people_undo_stack:
            self.undo_toast.setVisible(False)
            return
        top = self._people_undo_stack[-1]
        depth = len(self._people_undo_stack)
        self.lbl_undo_msg.setText(top['label'])
        self.btn_undo_action.setText(f'↶ Undo ({depth})' if depth > 1 else '↶ Undo')
        if show:
            self.undo_toast.setVisible(True)
        if self.undo_toast.isVisible():
            self._position_undo_toast()

    def _reload_people_from_db(self):
        with get_db() as conn:
            people = conn.execute('SELECT * FROM people ORDER BY name ASC').fetchall()
            faces = conn.execute(
                'SELECT faceId, fileId, personId, thumbPath, score, ignored, '
                'COALESCE(confirmed, 1) AS confirmed, COALESCE(rejectedPids, "[]") AS rejectedPids, '
                'COALESCE(bbox, "") AS bbox, createdAt '
                'FROM faces WHERE personId IS NOT NULL'
            ).fetchall()

        self.people_by_id = {}
        self.ignored_people_by_id = {}
        for p in people:
            dp = dict(p)
            dp['categories'] = parse_json_list(dp.get('categories'))
            dp['dob'] = (dp.get('dob') or '').strip()
            dp['ignored'] = bool(dp.get('ignored'))
            if dp['ignored']:
                self.ignored_people_by_id[dp['personId']] = dp
            else:
                self.people_by_id[dp['personId']] = dp

        self.faces_by_id = {}
        self.faces_by_file = {}
        self.faces_by_person = {}
        self.ignored_faces_by_id = {}
        self.ignored_faces_by_person = {}
        for fc in faces:
            d = dict(fc)
            d['ignored'] = bool(d.get('ignored'))
            d['confirmed'] = bool(d.get('confirmed', 1))
            d['rejectedPids'] = parse_json_list(d.get('rejectedPids'))
            pid = d.get('personId')
            if d['ignored'] or (pid in self.ignored_people_by_id):
                self.ignored_faces_by_id[d['faceId']] = d
                if pid:
                    self.ignored_faces_by_person.setdefault(pid, []).append(d['faceId'])
            else:
                self.faces_by_id[d['faceId']] = d
                self.faces_by_file.setdefault(d['fileId'], []).append(d['faceId'])
                if pid:
                    self.faces_by_person.setdefault(pid, []).append(d['faceId'])

    def _undo_last_people_action(self):
        if not self._people_undo_stack:
            return
        self.db_writer.flush()
        entry = self._people_undo_stack.pop()
        with get_db() as conn:
            if entry['people_before']:
                conn.executemany(
                    '''INSERT INTO people (personId, name, coverFaceId, categories, dob, ignored, createdAt)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(personId) DO UPDATE SET
                           name=excluded.name,
                           coverFaceId=excluded.coverFaceId,
                           categories=excluded.categories,
                           dob=excluded.dob,
                           ignored=excluded.ignored''',
                    [
                        (p['personId'], p['name'], p.get('coverFaceId'), json.dumps(p.get('categories') or []), p.get('dob') or '', p['ignored'], p['createdAt'])
                        for p in entry['people_before']
                    ]
                )
            if entry['faces_before']:
                conn.executemany(
                    'UPDATE faces SET personId = ?, confirmed = ?, ignored = ?, rejectedPids = ? WHERE faceId = ?',
                    [
                        (pid, conf, ign, json.dumps(rej), fid)
                        for (fid, pid, conf, ign, rej) in entry['faces_before']
                    ]
                )
            if entry['created_pids']:
                conn.executemany('DELETE FROM people WHERE personId = ?', [(pid,) for pid in entry['created_pids']])

        left_sb = self.people_list_view.verticalScrollBar()
        prev_left_scroll = left_sb.value()
        self._reload_people_from_db()
        self._people_act_cache = None
        self._people_ign_cache = None
        self.people_filter = entry['people_filter']
        self.people_sort_by = entry.get('people_sort_by', 'count')
        self.people_right_filter = entry.get('people_right_filter', 'all')
        self.selected_people_pid = entry['selected_pid']
        self._people_face_lock = entry['lock_before']
        self.people_faces_view.clear_selection()
        self._refresh_nav_badges()
        if self.current_view == 'people':
            self._refresh_people_split_list(reset_right_scroll=False)
            left_sb.setValue(min(prev_left_scroll, left_sb.maximum()))
        else:
            self.refresh_view(reset_scroll=False)
        self._sync_undo_toast(show=bool(self._people_undo_stack))
        self.statusBar().showMessage(f'Undid: {entry["label"]}', 4000)

    def _start_async_startup_load(self):
        self._startup_worker = StartupLoadWorker()
        self._startup_worker.progress.connect(self._on_startup_progress)
        self._startup_worker.loaded.connect(self._on_startup_loaded)
        self._startup_worker.start()

    @Slot(str, int)
    def _on_startup_progress(self, msg, pct):
        if hasattr(self, 'lbl_startup_msg'):
            self.lbl_startup_msg.setText(msg)
        if hasattr(self, 'startup_prog'):
            self.startup_prog.setValue(max(0, min(100, int(pct))))

    @Slot(dict)
    def _on_startup_loaded(self, data):
        self._people_face_lock = None
        self.roots_by_id.clear()
        self.roots_by_id.update(data['roots_by_id'])
        self.files_by_id.clear()
        self.files_by_id.update(data['files_by_id'])
        self.albums_by_id = data['albums_by_id']
        self.date_albums_by_id = data['date_albums_by_id']
        self.people_by_id = data['people_by_id']
        self.ignored_people_by_id = data['ignored_people_by_id']
        self.faces_by_id = data['faces_by_id']
        self.faces_by_file = data['faces_by_file']
        self.faces_by_person = data['faces_by_person']
        self.ignored_faces_by_id = data['ignored_faces_by_id']
        self.ignored_faces_by_person = data['ignored_faces_by_person']

        smap = data['smap']
        if 'faceThreshold' in smap:
            try:
                self.face_threshold = float(smap['faceThreshold'])
            except Exception:
                pass
        if 'autoBgAi' in smap:
            self.auto_bg_ai = smap['autoBgAi'] != '0'
        if 'hddMode' in smap:
            self.hdd_mode = smap['hddMode'] == '1'
            set_hdd_mode(self.hdd_mode)
            self.thumb_cache.set_hdd_mode(self.hdd_mode)
        if 'aiScopeRoot' in smap:
            self.ai_scope_root = smap['aiScopeRoot'] or 'all'
        if 'aiScopeSubfolder' in smap:
            self.ai_scope_subfolder = smap['aiScopeSubfolder'] or ''
        if 'aiMaxFiles' in smap:
            try:
                self.ai_max_files = max(0, int(smap['aiMaxFiles']))
            except Exception:
                self.ai_max_files = 0
        if 'ocrDocsOnly' in smap:
            self.ocr_docs_only = smap['ocrDocsOnly'] != '0'
        if 'maxAiFileMb' in smap:
            try:
                self.max_ai_file_mb = max(0, int(smap['maxAiFileMb']))
            except Exception:
                self.max_ai_file_mb = 50
        if 'tileSize' in smap:
            try:
                ts = max(100, min(260, int(smap['tileSize'])))
                self.slider_zoom.blockSignals(True)
                self.slider_zoom.setValue(ts)
                self.slider_zoom.blockSignals(False)
                self.grid_view.set_tile_size(ts)
                self.lbl_zoom.setText(f'{ts}px')
            except Exception:
                pass

        if 'darkTheme' in smap:
            want_dark = smap['darkTheme'] != '0'
            if want_dark != self.dark_theme:
                self._apply_theme(want_dark, save=False)

        self.db_counts = data.get('db_counts')
        self.timeline_skeleton = list(data.get('timeline_skeleton') or [])
        self.db_facets = data.get('db_facets')
        self._loaded_cutoff_ts = int(data.get('cutoff_ts') or 0)
        self._older_remaining = int(data.get('older_cnt') or 0)
        self._history_loading = False
        self._loaded_yms = set()
        self._loading_yms = set()
        # Mark months that are already fully loaded in the initial 6-month window
        if self._older_remaining == 0:
            self._loaded_yms = {(s['yr'], s['mo']) for s in self.timeline_skeleton}
        else:
            cutoff_ymd = ts_ms_to_ymd(self._loaded_cutoff_ts)
            if cutoff_ymd:
                cy, cm = cutoff_ymd[0], cutoff_ymd[1]
                for s in self.timeline_skeleton:
                    if (s['yr'], s['mo']) > (cy, cm):
                        self._loaded_yms.add((s['yr'], s['mo']))

        self.view_header.setVisible(True)
        self._refresh_combos_and_sidebar()
        self.refresh_view(reset_scroll=True)
        if self._older_remaining > 0:
            self.statusBar().showMessage(
                f'Timeline ready ({fmt_num(self.db_counts["active"])} items) · Scroll or scrub to any year to load on demand.',
                5000
            )
        QTimer.singleShot(400, self._sweep_dot_trash_files)

    @Slot(list)
    def _on_need_timeline_months(self, ym_list):
        if self.current_view != 'timeline' or not ym_list:
            return
        # Prefetch +-1 adjacent month from skeleton for butter-smooth scrolling
        skel_yms = [(s['yr'], s['mo']) for s in self.timeline_skeleton]
        ym_to_pos = {ym: i for i, ym in enumerate(skel_yms)}
        want = set()
        for ym in ym_list:
            pos = ym_to_pos.get(ym)
            if pos is not None:
                for dp in (-1, 0, 1):
                    np_i = pos + dp
                    if 0 <= np_i < len(skel_yms):
                        want.add(skel_yms[np_i])
            else:
                want.add(ym)
        to_fetch = [ym for ym in sorted(want, reverse=True) if ym not in self._loaded_yms and ym not in self._loading_yms]
        if not to_fetch:
            return
        if self._window_worker is not None and self._window_worker.isRunning():
            return
        self._loading_yms.update(to_fetch)
        self._window_worker = TimelineWindowWorker(to_fetch)
        self._window_worker.loaded_window.connect(self._on_timeline_window_loaded)
        self._window_worker.start()

    @Slot(dict, list)
    def _on_timeline_window_loaded(self, fetched_files, ym_pairs):
        for ym in ym_pairs:
            self._loading_yms.discard(ym)
            self._loaded_yms.add(ym)
        if fetched_files:
            for fid, rec in fetched_files.items():
                if fid not in self.files_by_id:
                    self.files_by_id[fid] = rec
            if self.current_view == 'timeline' and self.stack.currentIndex() == 0:
                base = [f for f in self.active_files() if HIDDEN_ALBUM_ID not in f['albums']]
                base.sort(key=lambda x: x.get('dateTaken') or 0, reverse=(not self.timeline_sort_asc))
                self.grid_view.set_timeline_skeleton(
                    self.timeline_skeleton, base,
                    group_by=self.timeline_group_by,
                    sort_asc=self.timeline_sort_asc,
                    reset_scroll=False
                )

    def _on_timeline_near_bottom(self):
        if self.current_view == 'timeline' and self._older_remaining > 0 and not self._history_loading:
            self._load_more_history(load_all=False)

    def _load_more_history(self, load_all=False):
        if self._older_remaining <= 0 or self._history_loading:
            return
        self._history_loading = True
        self.statusBar().showMessage(
            'Loading all remaining older media...' if load_all else 'Loading next 6 months of older media...',
            4000
        )
        self._history_worker = HistoryLoadWorker(self._loaded_cutoff_ts, load_all=load_all)
        self._history_worker.loaded_chunk.connect(self._on_history_loaded)
        self._history_worker.start()

    @Slot(dict, int, int)
    def _on_history_loaded(self, older_files, new_cutoff, rem_cnt):
        self._history_loading = False
        self._loaded_cutoff_ts = int(new_cutoff or 0)
        self._older_remaining = int(rem_cnt or 0)
        if older_files:
            for fid, rec in older_files.items():
                if fid not in self.files_by_id:
                    self.files_by_id[fid] = rec
            if self.stack.currentIndex() != 3:
                self.refresh_view(reset_scroll=False)
        if self._older_remaining > 0:
            self.statusBar().showMessage(
                f'Loaded {fmt_num(len(self.files_by_id))} items ({fmt_num(self._older_remaining)} older remaining — scroll down for more).',
                4000
            )
        else:
            self.statusBar().showMessage(f'All {fmt_num(len(self.files_by_id))} library items loaded.', 4000)

    def load_from_db(self, preserve_people_lock=False):
        if not preserve_people_lock:
            self._people_face_lock = None
        with get_db() as conn:
            roots = conn.execute('SELECT * FROM roots ORDER BY addedAt ASC').fetchall()
            files = conn.execute('SELECT * FROM files ORDER BY dateTaken DESC').fetchall()
            albums = conn.execute('SELECT * FROM albums ORDER BY name ASC').fetchall()
            date_albums = conn.execute('SELECT * FROM date_albums ORDER BY createdAt DESC').fetchall()
            people = conn.execute('SELECT * FROM people ORDER BY name ASC').fetchall()
            faces = conn.execute('SELECT faceId, fileId, personId, thumbPath, score, ignored, COALESCE(confirmed, 1) AS confirmed, COALESCE(rejectedPids, "[]") AS rejectedPids, COALESCE(bbox, "") AS bbox, createdAt FROM faces WHERE personId IS NOT NULL').fetchall()

        self.roots_by_id.clear()
        for r in roots:
            d = dict(r)
            d['status'] = 'connected' if os.path.isdir(d['path']) else 'missing'
            d['selectedSubfolders'] = parse_selected_subfolders(d.get('selectedSubfolders'))
            self.roots_by_id[d['rootId']] = d

        self.files_by_id.clear()
        for f in files:
            d = dict(f)
            d['fav'] = bool(d.get('fav'))
            d['trashed'] = bool(d.get('trashed'))
            d['tags'] = parse_json_list(d.get('tags'))
            d['albums'] = parse_json_list(d.get('albums'))
            self.files_by_id[d['id']] = d

        self.albums_by_id = {dict(a)['albumId']: dict(a) for a in albums}
        self.date_albums_by_id = {}
        for da in date_albums:
            dd = dict(da)
            dd['excludedIds'] = set(parse_json_list(dd.get('excludedIds')))
            self.date_albums_by_id[dd['id']] = dd
        self.people_by_id = {}
        self.ignored_people_by_id = {}
        for p in people:
            dp = dict(p)
            dp['categories'] = parse_json_list(dp.get('categories'))
            dp['dob'] = (dp.get('dob') or '').strip()
            dp['ignored'] = bool(dp.get('ignored'))
            if dp['ignored']:
                self.ignored_people_by_id[dp['personId']] = dp
            else:
                self.people_by_id[dp['personId']] = dp
        self.faces_by_id = {}
        self.faces_by_file = {}
        self.faces_by_person = {}
        self.ignored_faces_by_id = {}
        self.ignored_faces_by_person = {}
        for fc in faces:
            d = dict(fc)
            d['ignored'] = bool(d.get('ignored'))
            d['confirmed'] = bool(d.get('confirmed', 1))
            d['rejectedPids'] = parse_json_list(d.get('rejectedPids'))
            pid = d.get('personId')
            if d['ignored'] or (pid in self.ignored_people_by_id):
                self.ignored_faces_by_id[d['faceId']] = d
                if pid:
                    self.ignored_faces_by_person.setdefault(pid, []).append(d['faceId'])
            else:
                self.faces_by_id[d['faceId']] = d
                self.faces_by_file.setdefault(d['fileId'], []).append(d['faceId'])
                if pid:
                    self.faces_by_person.setdefault(pid, []).append(d['faceId'])

        with get_db() as conn:
            srows = conn.execute('SELECT key, value FROM settings').fetchall()
        smap = {r['key']: r['value'] for r in srows}
        if 'faceThreshold' in smap:
            try:
                self.face_threshold = float(smap['faceThreshold'])
            except Exception:
                pass
        if 'autoBgAi' in smap:
            self.auto_bg_ai = smap['autoBgAi'] != '0'
        if 'hddMode' in smap:
            self.hdd_mode = smap['hddMode'] == '1'
            set_hdd_mode(self.hdd_mode)
            self.thumb_cache.set_hdd_mode(self.hdd_mode)
        if 'aiScopeRoot' in smap:
            self.ai_scope_root = smap['aiScopeRoot'] or 'all'
        if 'aiScopeSubfolder' in smap:
            self.ai_scope_subfolder = smap['aiScopeSubfolder'] or ''
        if 'aiMaxFiles' in smap:
            try:
                self.ai_max_files = max(0, int(smap['aiMaxFiles']))
            except Exception:
                self.ai_max_files = 0
        if 'ocrDocsOnly' in smap:
            self.ocr_docs_only = smap['ocrDocsOnly'] != '0'
        if 'maxAiFileMb' in smap:
            try:
                self.max_ai_file_mb = max(0, int(smap['maxAiFileMb']))
            except Exception:
                self.max_ai_file_mb = 50
        if 'tileSize' in smap:
            try:
                ts = max(100, min(260, int(smap['tileSize'])))
                self.slider_zoom.blockSignals(True)
                self.slider_zoom.setValue(ts)
                self.slider_zoom.blockSignals(False)
                self.grid_view.set_tile_size(ts)
                self.lbl_zoom.setText(f'{ts}px')
            except Exception:
                pass
        self._refresh_combos_and_sidebar()
        if self.stack.currentIndex() != 3:
            self.refresh_view()

    def full_path_for(self, rec):
        r = self.roots_by_id.get(rec['rootId'])
        if not r:
            return ''
        rel = rec['trashPath'] if (rec.get('trashed') and rec.get('trashPath')) else rec['relPath']
        return os.path.normpath(os.path.join(r['path'], rel))

    def active_files(self):
        return [f for f in self.files_by_id.values() if not f['trashed']]

    def _query_files_sql(self, where_sql, params=(), order_sql='dateTaken DESC'):
        '''Phase 1: Direct SQLite query for any view (Albums, Tags, Places, Favourites, Docs, Trash)
        so older items outside the 6-month RAM window load instantly on demand.'''
        with get_db() as conn:
            conn.row_factory = None
            cur = conn.execute(f'SELECT * FROM files WHERE {where_sql} ORDER BY {order_sql}', tuple(params))
            col_names = [d[0] for d in cur.description]
            col_idx = {c: i for i, c in enumerate(col_names)}
            idx_id = col_idx['id']
            idx_fav = col_idx.get('fav')
            idx_tr = col_idx.get('trashed')
            idx_tags = col_idx.get('tags')
            idx_albs = col_idx.get('albums')
            n_cols = len(col_names)
            rows = cur.fetchall()
        out = []
        for row in rows:
            fid = row[idx_id]
            existing = self.files_by_id.get(fid)
            if existing is not None:
                out.append(existing)
                continue
            d = {col_names[j]: row[j] for j in range(n_cols)}
            if idx_fav is not None:
                d['fav'] = bool(row[idx_fav])
            if idx_tr is not None:
                d['trashed'] = bool(row[idx_tr])
            if idx_tags is not None:
                tv = row[idx_tags]
                d['tags'] = [] if (not tv or tv == '[]') else parse_json_list(tv)
            if idx_albs is not None:
                av = row[idx_albs]
                d['albums'] = [] if (not av or av == '[]') else parse_json_list(av)
            self.files_by_id[fid] = d
            out.append(d)
        return out

    def _search_timeline_sql(self):
        '''Phase 3: Instant global search & filter across the entire SQLite library using FTS5 + indexes.'''
        q = self.search_inp.text().strip()
        t_idx = self.cmb_type.currentIndex()
        tf = 'image' if t_idx == 1 else ('video' if t_idx == 2 else ('pdf' if t_idx == 3 else 'all'))
        sf, pf, cf = self.source_filter, self.place_filter, self.camera_filter
        self.btn_clear_filters.setVisible(self._has_active_filters())

        clauses = ['trashed = 0', 'id NOT IN (SELECT fileId FROM file_albums WHERE albumId = ?)']
        params = [HIDDEN_ALBUM_ID]
        if tf != 'all':
            clauses.append('type = ?')
            params.append(tf)
        if sf != 'all':
            clauses.append('rootId = ?')
            params.append(sf)
        if pf != 'all':
            clauses.append('placeCity = ?')
            params.append(pf)
        if cf != 'all':
            clauses.append('camera = ?')
            params.append(cf)

        if q:
            tokens = [tok.replace('"', ' ').strip() for tok in q.split() if tok.strip()]
            fts_q = ' '.join(f'"{t}"*' for t in tokens if t)
            like_q = f'%{q.lower()}%'
            or_sub = []
            sub_params = []
            if fts_q:
                or_sub.append('id IN (SELECT fileId FROM files_fts WHERE files_fts MATCH ?)')
                sub_params.append(fts_q)
            or_sub.append('id IN (SELECT fa.fileId FROM file_albums fa JOIN albums a ON a.albumId = fa.albumId WHERE LOWER(a.name) LIKE ?)')
            sub_params.append(like_q)
            or_sub.append('id IN (SELECT fc.fileId FROM faces fc JOIN people p ON p.personId = fc.personId WHERE fc.ignored = 0 AND p.ignored = 0 AND LOWER(p.name) LIKE ?)')
            sub_params.append(like_q)
            clauses.append('(' + ' OR '.join(or_sub) + ')')
            params.extend(sub_params)

        order_sql = 'dateTaken ASC' if self.timeline_sort_asc else 'dateTaken DESC'
        try:
            return self._query_files_sql(' AND '.join(clauses), params, order_sql=order_sql)
        except Exception:
            # Graceful fallback if FTS5 query syntax fails
            return self._apply_filters([f for f in self.active_files() if HIDDEN_ALBUM_ID not in f['albums']])

    def people_names_for_file(self, file_id):
        names = []
        seen = set()
        for fid in self.faces_by_file.get(file_id, []):
            fc = self.faces_by_id.get(fid)
            if fc and fc.get('personId') in self.people_by_id and fc['personId'] not in seen:
                seen.add(fc['personId'])
                names.append(self.people_by_id[fc['personId']]['name'])
        return names

    def _trashed_file_ids_sql(self):
        if self._trashed_ids_cache is None:
            with get_db() as conn:
                self._trashed_ids_cache = {r[0] for r in conn.execute('SELECT id FROM files WHERE trashed = 1').fetchall()}
        return self._trashed_ids_cache

    def _count_people_with_media(self, ignored=False):
        pmap = self.ignored_people_by_id if ignored else self.people_by_id
        fby_p = self.ignored_faces_by_person if ignored else self.faces_by_person
        fmap = self.ignored_faces_by_id if ignored else self.faces_by_id
        trashed_ids = self._trashed_file_ids_sql()
        cnt = 0
        for pid in pmap:
            fids = fby_p.get(pid)
            if not fids:
                continue
            for fid in fids:
                fc = fmap.get(fid)
                if fc and fc['fileId'] not in trashed_ids:
                    cnt += 1
                    break
        return cnt

    def _build_people_entries(self, ignored=False, with_centroids=False):
        pmap = self.ignored_people_by_id if ignored else self.people_by_id
        fby_p = self.ignored_faces_by_person if ignored else self.faces_by_person
        fmap = self.ignored_faces_by_id if ignored else self.faces_by_id
        trashed_ids = self._trashed_file_ids_sql()

        entries = []
        for pid, p in pmap.items():
            face_ids = fby_p.get(pid)
            if not face_ids:
                continue
            flist = []
            seen_files = set()
            cov = None
            cov_id = p.get('coverFaceId')
            for fid in face_ids:
                fc = fmap.get(fid)
                if not fc:
                    continue
                file_id = fc['fileId']
                if file_id in trashed_ids:
                    continue
                flist.append(fc)
                seen_files.add(file_id)
                if fid == cov_id:
                    cov = fc
            if not flist:
                continue
            if cov is None:
                cov = flist[0]
            nm = p['name']
            named = not (nm.startswith('Person ') and nm[7:].isdigit())
            centroid = None
            if with_centroids and np is not None and not ignored:
                vecs = []
                with get_db() as _emb_conn:
                    erows = _emb_conn.execute(
                        'SELECT embedding FROM faces WHERE personId = ? AND ignored = 0 AND embedding IS NOT NULL LIMIT 40',
                        (pid,)
                    ).fetchall()
                for er in erows:
                    try:
                        vecs.append(np.array(json.loads(er['embedding']), dtype=np.float32))
                    except Exception:
                        pass
                if vecs:
                    c = np.mean(vecs, axis=0)
                    nrm = float(np.linalg.norm(c))
                    if nrm > 0:
                        centroid = c / nrm
            conf_cnt = sum(1 for fc in flist if fc.get('confirmed', True))
            sug_cnt = len(flist) - conf_cnt
            entries.append({
                'person': p, 'faces': flist, 'file_ids': list(seen_files),
                'photo_count': len(seen_files), 'confirmed_count': conf_cnt, 'suggested_count': sug_cnt,
                'cover_face_id': cov.get('faceId') or '',
                'named': named,
                'avatar': face_thumb_path_for(cov.get('faceId'), cov.get('thumbPath') or ''), 'centroid': centroid,
                'ignored': ignored
            })
        if getattr(self, 'people_sort_by', 'count') == 'name':
            entries.sort(key=lambda e: (0 if e['named'] else 1, e['person']['name'].lower(), -e['photo_count']))
        else:
            entries.sort(key=lambda e: (0 if e['named'] else 1, -e['photo_count'], e['person']['name'].lower()))
        return entries

    def _active_people_entries(self, with_centroids=False):
        return self._build_people_entries(ignored=False, with_centroids=with_centroids)

    def _ignored_people_entries(self):
        return self._build_people_entries(ignored=True, with_centroids=False)

    def _refresh_nav_badges(self):
        active_cnt = 0
        trashed_cnt = 0
        fav_cnt = 0
        doc_cnt = 0
        tag_set = set()
        place_set = set()
        doc_tags = {'document', 'id_document', 'screenshot', 'pdf'}
        for f in self.files_by_id.values():
            if f['trashed']:
                trashed_cnt += 1
                continue
            active_cnt += 1
            if f['fav']:
                fav_cnt += 1
            ftags = f['tags']
            if ftags:
                tag_set.update(ftags)
                if f['type'] == 'pdf' or not doc_tags.isdisjoint(ftags):
                    doc_cnt += 1
            elif f['type'] == 'pdf':
                doc_cnt += 1
            pc = f.get('placeCity')
            if pc:
                place_set.add(pc)
        people_cnt = self._count_people_with_media(ignored=False)

        if self.db_counts and self._older_remaining > 0:
            active_cnt = max(active_cnt, self.db_counts.get('active', active_cnt))
            trashed_cnt = max(trashed_cnt, self.db_counts.get('trashed', trashed_cnt))
            fav_cnt = max(fav_cnt, self.db_counts.get('fav', fav_cnt))
            doc_cnt = max(doc_cnt, self.db_counts.get('documents', doc_cnt))
            place_cnt = max(len(place_set), self.db_counts.get('places', len(place_set)))
        else:
            place_cnt = len(place_set)

        counts = {
            'timeline': fmt_num(active_cnt),
            'favourites': fmt_num(fav_cnt),
            'albums': fmt_num(len(self.albums_by_id) + len(self.date_albums_by_id)),
            'tags': fmt_num(len(tag_set)),
            'people': fmt_num(people_cnt),
            'documents': fmt_num(doc_cnt),
            'places': fmt_num(place_cnt),
            'progress': fmt_num(sum(1 for t in self.tasks_state.values() if t.get('status') == 'running')) if any(t.get('status') == 'running' for t in self.tasks_state.values()) else '',
            'folders': fmt_num(len(self.roots_by_id)),
            'duplicates': fmt_num(len(self.dup_groups)) if self.dup_groups is not None else '–',
            'trash': fmt_num(trashed_cnt),
            'settings': '',
        }
        for k, ni in self.nav_items.items():
            ni.set_count(counts[k])
            ni.lbl_badge.setVisible((not self.sidebar_collapsed) and (counts[k] != ''))
            is_act = (
                k == self.current_view or
                (k == 'albums' and self.current_view in ('albumDetail', 'dateAlbumDetail', 'catDetail')) or
                (k == 'tags' and self.current_view == 'tagDetail') or
                (k == 'people' and self.current_view == 'personDetail') or
                (k == 'places' and self.current_view == 'placeDetail')
            )
            ni.set_active(is_act, self.dark_theme)

    def _refresh_combos_and_sidebar(self):
        self._refresh_nav_badges()
        active = self.active_files()

        self.cmb_source.blockSignals(True)
        self.cmb_source.clear()
        self.cmb_source.addItem('All folders', 'all')
        for r in self.roots_by_id.values():
            self.cmb_source.addItem(r['name'], r['rootId'])
        self.cmb_source.setCurrentIndex(max(0, self.cmb_source.findData(self.source_filter)))
        self.cmb_source.blockSignals(False)

        if self.db_facets and self._older_remaining > 0:
            place_items = self.db_facets.get('places', [])
            cam_items = self.db_facets.get('cameras', [])
        else:
            place_cnts = {}
            cam_cnts = {}
            for f in active:
                if f.get('placeCity'):
                    place_cnts[f['placeCity']] = place_cnts.get(f['placeCity'], 0) + 1
                if f.get('camera'):
                    cam_cnts[f['camera']] = cam_cnts.get(f['camera'], 0) + 1
            place_items = sorted(place_cnts.items(), key=lambda x: (-x[1], x[0]))
            cam_items = sorted(cam_cnts.items(), key=lambda x: (-x[1], x[0]))

        self.cmb_place.blockSignals(True)
        self.cmb_place.clear()
        self.cmb_place.addItem('All places', 'all')
        for city, c in place_items:
            self.cmb_place.addItem(f'{city} ({fmt_num(c)})', city)
        self.cmb_place.setCurrentIndex(max(0, self.cmb_place.findData(self.place_filter)))
        self.cmb_place.blockSignals(False)

        self.cmb_camera.blockSignals(True)
        self.cmb_camera.clear()
        self.cmb_camera.addItem('All cameras', 'all')
        for cam, c in cam_items:
            self.cmb_camera.addItem(f'{cam} ({fmt_num(c)})', cam)
        self.cmb_camera.setCurrentIndex(max(0, self.cmb_camera.findData(self.camera_filter)))
        self.cmb_camera.blockSignals(False)

        self.sources_list.clear()
        for r in self.roots_by_id.values():
            cnt = self.db_counts['by_root'].get(r['rootId'], 0) if (self.db_counts and self._older_remaining > 0) else sum(1 for f in active if f['rootId'] == r['rootId'])
            dot = '🟢' if r['status'] == 'connected' else '🔴'
            it = QListWidgetItem(f'{dot}  {r["name"]} ({fmt_num(cnt)})')
            it.setData(Qt.ItemDataRole.UserRole, r['rootId'])
            it.setToolTip(r['path'])
            self.sources_list.addItem(it)

    def _has_active_filters(self):
        return bool(
            self.search_inp.text().strip() or self.cmb_type.currentIndex() != 0 or
            self.source_filter != 'all' or self.place_filter != 'all' or self.camera_filter != 'all'
        )

    def _clear_all_filters(self):
        self.search_inp.clear()
        self.cmb_type.setCurrentIndex(0)
        self.source_filter = 'all'
        self.place_filter = 'all'
        self.camera_filter = 'all'
        self._refresh_combos_and_sidebar()
        self.refresh_view()

    def _apply_filters(self, items):
        q = self.search_inp.text().strip().lower()
        t_idx = self.cmb_type.currentIndex()
        tf = 'image' if t_idx == 1 else ('video' if t_idx == 2 else ('pdf' if t_idx == 3 else 'all'))
        sf, pf, cf = self.source_filter, self.place_filter, self.camera_filter
        self.btn_clear_filters.setVisible(self._has_active_filters())

        if not q and tf == 'all' and sf == 'all' and pf == 'all' and cf == 'all':
            # Fast path for unfiltered 300K+ timeline (already ordered by dateTaken DESC from SQLite)
            return list(items)

        out = []
        albs_map = self.albums_by_id
        for f in items:
            if tf != 'all' and f['type'] != tf:
                continue
            if sf != 'all' and f['rootId'] != sf:
                continue
            if pf != 'all' and f.get('placeCity') != pf:
                continue
            if cf != 'all' and (f.get('camera') or '') != cf:
                continue
            if q:
                # Short-circuit on cheap fields before joining albums/people
                if (
                    q not in f['name'].lower()
                    and q not in f['folder'].lower()
                    and q not in (f.get('placeCity') or '').lower()
                    and q not in (f.get('camera') or '').lower()
                    and q not in (f.get('notes') or '').lower()
                    and q not in (f.get('ocrText') or '').lower()
                    and not any(q in t.lower() for t in f['tags'])
                ):
                    alb_names = ' '.join(albs_map[a]['name'] for a in f['albums'] if a in albs_map).lower()
                    if q not in alb_names:
                        p_names = ' '.join(self.people_names_for_file(f['id'])).lower()
                        if q not in p_names:
                            continue
            out.append(f)
        return out

    def _clear_header_actions(self):
        while self.hdr_actions.count():
            item = self.hdr_actions.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

    def _clear_page_layout(self):
        while self.page_layout.count():
            item = self.page_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                self._clear_sublayout(item.layout())

    def _clear_sublayout(self, lay):
        while lay.count():
            it = lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
            elif it.layout():
                self._clear_sublayout(it.layout())

    def open_inline_viewer(self, items, start_idx=0, back_label=None):
        if not items:
            return
        if self.stack.currentIndex() != 3:
            self._viewer_prev_stack_idx = self.stack.currentIndex()
        if not back_label:
            lbl_map = {
                'timeline': 'Timeline', 'favourites': 'Favourites', 'documents': 'Docs & PDFs',
                'albums': 'Albums', 'albumDetail': self.lbl_view_title.text() or 'Album',
                'dateAlbumDetail': self.lbl_view_title.text() or 'Date Album',
                'catDetail': self.lbl_view_title.text() or 'Category',
                'tags': 'Tags', 'tagDetail': self.lbl_view_title.text() or 'Tag',
                'people': 'People', 'personDetail': self.lbl_view_title.text() or 'Person',
                'places': 'Places', 'placeDetail': self.lbl_view_title.text() or 'Place',
                'trash': 'Trash',
            }
            back_label = lbl_map.get(self.current_view, 'Previous View')
        self.view_header.setVisible(False)
        self.stack.setCurrentIndex(3)
        self.inline_viewer.open_items(items, start_idx=start_idx, back_label=back_label)

    def close_inline_viewer(self):
        if self.stack.currentIndex() != 3:
            return
        was_dirty = self.inline_viewer.dirty
        self.inline_viewer.clear_pending()
        self.view_header.setVisible(True)
        self.stack.setCurrentIndex(self._viewer_prev_stack_idx)
        if was_dirty:
            self._refresh_combos_and_sidebar()
            self.refresh_view(reset_scroll=False)

    def set_view(self, view_name, **kwargs):
        self.thumb_cache.clear_pending()
        self.face_thumb_cache.clear_pending()
        if view_name != 'people' and hasattr(self, 'people_faces_view'):
            self.people_faces_view.stop_prefetch()
        if self.stack.currentIndex() == 3:
            self.inline_viewer.clear_pending()
            self.view_header.setVisible(True)
        if view_name != 'people':
            self._people_face_lock = None
        self.current_view = view_name
        self.active_album_id = kwargs.get('album_id')
        self.active_date_album_id = kwargs.get('date_album_id')
        self.active_tag = kwargs.get('tag')
        self.active_person_id = kwargs.get('person_id')
        self.active_place_key = kwargs.get('place_key')
        self.active_category = kwargs.get('category')
        self.grid_view.clear_selection()
        self._refresh_nav_badges()
        self.refresh_view(reset_scroll=True)

    def refresh_view(self, reset_scroll=False):
        self._clear_header_actions()
        v = self.current_view
        is_grid = v in ('timeline', 'favourites', 'documents', 'albumDetail', 'dateAlbumDetail', 'catDetail', 'tagDetail', 'personDetail', 'placeDetail')
        self.zoom_wrap.setVisible(is_grid or v == 'people')

        if is_grid:
            self.stack.setCurrentIndex(0)
            if v == 'timeline':
                if self._has_active_filters():
                    base = self._search_timeline_sql()
                else:
                    base = [f for f in self.active_files() if HIDDEN_ALBUM_ID not in f['albums']]
                self.lbl_view_title.setText('Timeline')
            elif v == 'catDetail':
                cat = self.active_category
                base = self._photos_for_category(cat, self.cat_match_mode)
                self.lbl_view_title.setText(f'👥 {cat}')
                b_back = QPushButton('← Albums')
                b_back.clicked.connect(lambda: self.set_view('albums'))
                self.hdr_actions.addWidget(b_back)
                for mk, mlbl in [('any', 'Any (OR)'), ('two', '2+ Together'), ('all', 'All (AND)')]:
                    bm = QPushButton(mlbl)
                    bm.setObjectName('chipBtn')
                    bm.setProperty('active', 'true' if self.cat_match_mode == mk else 'false')
                    bm.clicked.connect(lambda _=False, m=mk: self._set_cat_match_mode(m))
                    self.hdr_actions.addWidget(bm)
            elif v == 'favourites':
                base = self._query_files_sql('trashed = 0 AND fav = 1')
                self.lbl_view_title.setText('Favourites')
            elif v == 'documents':
                self.lbl_view_title.setText('Docs & PDFs')
                if self.doc_filter == 'pdf':
                    base = self._query_files_sql("trashed = 0 AND type = 'pdf'")
                elif self.doc_filter == 'id':
                    base = self._query_files_sql("trashed = 0 AND id IN (SELECT fileId FROM file_tags WHERE tag = 'id_document')")
                elif self.doc_filter == 'screenshot':
                    base = self._query_files_sql("trashed = 0 AND id IN (SELECT fileId FROM file_tags WHERE tag = 'screenshot')")
                elif self.doc_filter == 'ocr':
                    base = self._query_files_sql("trashed = 0 AND COALESCE(ocrText, '') != ''")
                elif self.doc_filter == 'doc':
                    base = self._query_files_sql("trashed = 0 AND type != 'pdf' AND id IN (SELECT fileId FROM file_tags WHERE tag = 'document')")
                else:
                    base = self._query_files_sql(
                        "trashed = 0 AND (type = 'pdf' OR COALESCE(ocrText, '') != '' "
                        "OR id IN (SELECT fileId FROM file_tags WHERE tag IN ('document', 'id_document', 'screenshot', 'pdf')))"
                    )
                for dk, dlbl in [('all', 'All'), ('pdf', 'PDFs'), ('doc', 'Docs'), ('id', 'ID Docs'), ('screenshot', 'Screenshots'), ('ocr', 'Has Text')]:
                    bd = QPushButton(dlbl)
                    bd.setObjectName('chipBtn')
                    bd.setProperty('active', 'true' if self.doc_filter == dk else 'false')
                    bd.clicked.connect(lambda _=False, k=dk: self._set_doc_filter(k))
                    self.hdr_actions.addWidget(bd)
                b_ocr = QPushButton('Scan Text (OCR)')
                b_ocr.setObjectName('primaryBtn')
                b_ocr.setToolTip(f'Scope: {self._ai_scope_label()} · {"Docs/PDFs only" if self.ocr_docs_only else "All photos"}')
                b_ocr.clicked.connect(lambda: self.start_ocr_scan(rescan=False))
                self.hdr_actions.addWidget(b_ocr)
                b_ds = QPushButton('Scan Docs & IDs')
                b_ds.setObjectName('tonalBtn')
                b_ds.clicked.connect(lambda: self.start_doc_scan(rescan=True))
                self.hdr_actions.addWidget(b_ds)
            elif v == 'dateAlbumDetail':
                da = self.date_albums_by_id.get(self.active_date_album_id)
                if not da:
                    return self.set_view('albums')
                base = self._photos_for_date_album(da)
                self.lbl_view_title.setText(f'📅 {da["name"]}')
                excl_cnt = len(da.get('excludedIds') or ())
                hdr_btns = [
                    ('← Albums', lambda: self.set_view('albums'), ''),
                    ('Edit Dates', lambda: self._edit_date_album(da['id']), 'tonalBtn'),
                    ('Export Folder', lambda: self.export_files(self.grid_view.items, da['name']), ''),
                ]
                if excl_cnt:
                    hdr_btns.append((f'Restore Excluded ({excl_cnt})', lambda: self._restore_date_album_excluded(da['id']), ''))
                hdr_btns.append(('Delete', lambda: self._delete_date_album(da['id']), 'dangerBtn'))
                for lbl, fn, obj in hdr_btns:
                    b = QPushButton(lbl)
                    if obj:
                        b.setObjectName(obj)
                    b.clicked.connect(fn)
                    self.hdr_actions.addWidget(b)
            elif v == 'albumDetail':
                alb = self.albums_by_id.get(self.active_album_id)
                if not alb:
                    return self.set_view('albums')
                base = self._query_files_sql(
                    'trashed = 0 AND id IN (SELECT fileId FROM file_albums WHERE albumId = ?)',
                    (self.active_album_id,)
                )
                self.lbl_view_title.setText(alb['name'])
                for lbl, fn, obj in [
                    ('← Albums', lambda: self.set_view('albums'), ''),
                    ('Export Folder', lambda: self.export_files(self.grid_view.items, alb['name']), 'tonalBtn'),
                    ('Rename', lambda: self._rename_album(alb['albumId']), ''),
                    ('Delete', lambda: self._delete_album(alb['albumId']), 'dangerBtn'),
                ]:
                    b = QPushButton(lbl)
                    if obj:
                        b.setObjectName(obj)
                    b.clicked.connect(fn)
                    self.hdr_actions.addWidget(b)
            elif v == 'tagDetail':
                base = self._query_files_sql(
                    'trashed = 0 AND id IN (SELECT fileId FROM file_tags WHERE tag = ?)',
                    (self.active_tag,)
                )
                self.lbl_view_title.setText(f'#{self.active_tag}')
                b_back = QPushButton('← Tags')
                b_back.clicked.connect(lambda: self.set_view('tags'))
                b_exp = QPushButton('Export')
                b_exp.setObjectName('tonalBtn')
                b_exp.clicked.connect(lambda: self.export_files(self.grid_view.items, f'Tag_{self.active_tag}'))
                self.hdr_actions.addWidget(b_back)
                self.hdr_actions.addWidget(b_exp)
            elif v == 'personDetail':
                pid = self.active_person_id
                if pid == UNNAMED_GROUP_PID:
                    self.lbl_view_title.setText('Unnamed People')
                    p_btns = [('← People', lambda: self.set_view('people'), '')]
                    upids = self._unnamed_active_pids()
                    if upids:
                        qm = ','.join('?' for _ in upids)
                        base = self._query_files_sql(
                            f'trashed = 0 AND id IN (SELECT DISTINCT fileId FROM faces WHERE ignored = 0 AND personId IN ({qm}))',
                            tuple(upids)
                        )
                    else:
                        base = []
                else:
                    is_ignored_p = pid in self.ignored_people_by_id
                    p = self.ignored_people_by_id.get(pid) if is_ignored_p else self.people_by_id.get(pid)
                    if not p:
                        return self.set_view('people')
                    if is_ignored_p:
                        self.lbl_view_title.setText(f'{p["name"]} (Ignored)')
                        p_btns = [
                            ('← Ignored People', lambda: self._back_to_people('ignored'), ''),
                            ('Restore Person', lambda: self._restore_people([pid]), 'primaryBtn'),
                            ('Rename', lambda: self._rename_person(pid), ''),
                        ]
                        base = self._query_files_sql(
                            'trashed = 0 AND id IN (SELECT DISTINCT fileId FROM faces WHERE personId = ?)',
                            (pid,)
                        )
                    else:
                        self.lbl_view_title.setText(p['name'])
                        p_btns = [
                            ('← People', lambda: self.set_view('people'), ''),
                            ('Rename', lambda: self._rename_person(pid), ''),
                            ('Categories', lambda: self._open_people_categories_dialog([pid]), ''),
                            ('Merge Into...', lambda: self._open_merge_into_dialog([pid]), 'tonalBtn'),
                            ('Ignore Cluster', lambda: self._ignore_people([pid]), 'dangerBtn'),
                        ]
                        base = self._query_files_sql(
                            'trashed = 0 AND id IN (SELECT DISTINCT fileId FROM faces WHERE personId = ? AND ignored = 0)',
                            (pid,)
                        )
                for lbl, fn, obj in p_btns:
                    b = QPushButton(lbl)
                    if obj:
                        b.setObjectName(obj)
                    b.clicked.connect(fn)
                    self.hdr_actions.addWidget(b)
            elif v == 'placeDetail':
                k = self.active_place_key
                if self.place_group_by == 'country':
                    base = [
                        f for f in self._query_files_sql("trashed = 0 AND COALESCE(placeCountry, '') != ''")
                        if (country_full_name(f.get('placeCountry') or '') or 'Unknown') == k
                    ]
                elif self.place_group_by == 'state':
                    def _st_key(f):
                        st_nm = f.get('placeState') or ''
                        cn = country_full_name(f.get('placeCountry') or '')
                        return f'{st_nm}, {cn}' if (st_nm and cn) else (st_nm or cn or 'Unknown')
                    base = [
                        f for f in self._query_files_sql("trashed = 0 AND (COALESCE(placeState, '') != '' OR COALESCE(placeCountry, '') != '')")
                        if _st_key(f) == k
                    ]
                else:
                    base = self._query_files_sql('trashed = 0 AND placeCity = ?', (k,))
                self.lbl_view_title.setText(f'📍 {k}')
                b_back = QPushButton('← Places')
                b_back.clicked.connect(lambda: self.set_view('places'))
                self.hdr_actions.addWidget(b_back)
                if self.place_group_by == 'city':
                    b_ren = QPushButton('Rename / Merge City')
                    b_ren.setObjectName('tonalBtn')
                    b_ren.clicked.connect(lambda: self._rename_city(k))
                    self.hdr_actions.addWidget(b_ren)

            if v in ('timeline', 'albumDetail', 'dateAlbumDetail', 'catDetail'):
                is_asc = self.timeline_sort_asc if v == 'timeline' else self.album_sort_asc
                b_sort = QPushButton('↑ Oldest First' if is_asc else '↓ Newest First')
                b_sort.setObjectName('chipBtn')
                b_sort.setProperty('active', 'true')
                b_sort.setToolTip('Toggle descending (newest first) / ascending (oldest first) date order')
                b_sort.clicked.connect(self._toggle_timeline_sort if v == 'timeline' else self._toggle_album_sort)
                self.hdr_actions.addWidget(b_sort)
            for gk, glbl in [('year', 'Year'), ('month', 'Month'), ('day', 'Day')]:
                bg = QPushButton(glbl)
                bg.setObjectName('chipBtn')
                bg.setProperty('active', 'true' if self.timeline_group_by == gk else 'false')
                bg.clicked.connect(lambda _=False, k=gk: self._set_timeline_group(k))
                self.hdr_actions.addWidget(bg)
            filtered = self._apply_filters(base)
            if v in ('albumDetail', 'dateAlbumDetail', 'catDetail'):
                filtered.sort(key=lambda x: x.get('dateTaken') or 0, reverse=(not self.album_sort_asc))
            else:
                filtered.sort(key=lambda x: x.get('dateTaken') or 0, reverse=(not self.timeline_sort_asc))
            if v == 'timeline' and self.timeline_skeleton and not self._has_active_filters():
                self.grid_view.set_timeline_skeleton(
                    self.timeline_skeleton, filtered,
                    group_by=self.timeline_group_by,
                    sort_asc=self.timeline_sort_asc,
                    reset_scroll=reset_scroll
                )
                tot_cnt = self.db_counts['active'] if self.db_counts else len(filtered)
                self.lbl_view_sub.setText(f'{fmt_num(tot_cnt)} items across {len(self.roots_by_id)} folder(s)')
            else:
                self.grid_view.set_items(filtered, group_by=self.timeline_group_by, reset_scroll=reset_scroll)
                self.lbl_view_sub.setText(f'{fmt_num(len(filtered))} items across {len(self.roots_by_id)} folder(s)')
            self._sync_bulk_bar()
            return

        if v == 'people':
            self.stack.setCurrentIndex(2)
            self._render_people_page(reset_scroll=reset_scroll)
            return

        prev_page_scroll = 0 if reset_scroll else self.scroll_page.verticalScrollBar().value()
        self.stack.setCurrentIndex(1)
        self._clear_page_layout()
        if v == 'albums':
            self._render_albums_page()
        elif v == 'tags':
            self._render_tags_page()
        elif v == 'places':
            self._render_places_page()
        elif v == 'progress':
            self._render_progress_page()
        elif v == 'folders':
            self._render_folders_page()
        elif v == 'duplicates':
            self._render_duplicates_page()
        elif v == 'trash':
            self._render_trash_page()
        elif v == 'settings':
            self._render_settings_page()
        if not reset_scroll and prev_page_scroll > 0:
            QTimer.singleShot(0, lambda val=prev_page_scroll: self.scroll_page.verticalScrollBar().setValue(
                min(val, self.scroll_page.verticalScrollBar().maximum())
            ))

    def _add_collage_card_grid(self, cards_spec, max_cards=240):
        total_cards = len(cards_spec)
        shown = cards_spec[:max_cards]
        wrap = QWidget()
        grid = QGridLayout(wrap)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(14)
        cols = max(2, (self.width() - 310) // 236)
        for idx, (title, sub, fids, on_click) in enumerate(shown):
            card = ClickableCard()
            card.setFixedWidth(220)
            card.clicked.connect(on_click)
            vl = QVBoxLayout(card)
            vl.setContentsMargins(0, 0, 0, 10)
            vl.setSpacing(6)
            cov = QLabel()
            cov.setFixedSize(218, 136)
            if fids == ['__confidential__']:
                cov.setPixmap(make_confidential_cover(218, 136, dark_theme=self.dark_theme))
            else:
                self.collage_cache.bind(cov, fids, 218, 136)
            cov.setStyleSheet('border-top-left-radius: 9px; border-top-right-radius: 9px;')
            vl.addWidget(cov)
            l_t = QLabel(title)
            l_t.setStyleSheet('font-weight: 600; font-size: 13.5px; padding: 2px 10px 0 10px;')
            l_s = QLabel(sub)
            l_s.setStyleSheet('color: #98a2b3; font-size: 11.5px; padding: 0 10px;')
            vl.addWidget(l_t)
            vl.addWidget(l_s)
            grid.addWidget(card, idx // cols, idx % cols, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        grid.setColumnStretch(cols, 1)
        self.page_layout.addWidget(wrap)
        if total_cards > len(shown):
            lbl_more = QLabel(f'Showing top {fmt_num(len(shown))} of {fmt_num(total_cards)} groups — use the top search bar to filter.')
            lbl_more.setStyleSheet('color: #98a2b3; font-size: 12px; padding: 4px 0;')
            self.page_layout.addWidget(lbl_more)

    def _all_people_categories(self):
        cats = set(DEFAULT_CATEGORIES)
        for p in self.people_by_id.values():
            for c in p.get('categories', []):
                if c:
                    cats.add(c)
        return sorted(cats)

    def _photos_for_category(self, cat, match_mode='any'):
        pids = [pid for pid, p in self.people_by_id.items() if cat in p.get('categories', [])]
        if not pids:
            return []
        qm = ','.join('?' for _ in pids)
        min_cnt = len(pids) if match_mode == 'all' else (2 if match_mode == 'two' else 1)
        return self._query_files_sql(
            f'trashed = 0 AND id IN (SELECT fileId FROM faces WHERE ignored = 0 AND personId IN ({qm}) GROUP BY fileId HAVING COUNT(DISTINCT personId) >= ?)',
            tuple(pids) + (min_cnt,)
        )

    def _render_albums_page(self):
        self.lbl_view_title.setText('Albums')
        self.lbl_view_sub.setText('Date Auto-Albums, People Categories & Virtual Albums')
        b_date = QPushButton('+ Date Album')
        b_date.setObjectName('tonalBtn')
        b_date.clicked.connect(self._create_date_album_prompt)
        self.hdr_actions.addWidget(b_date)

        b_new = QPushButton('+ New Album')
        b_new.setObjectName('primaryBtn')
        b_new.clicked.connect(self._create_album_prompt)
        self.hdr_actions.addWidget(b_new)

        da_specs = []
        for da in self.date_albums_by_id.values():
            photos = self._photos_for_date_album(da)
            sm, sd, em, ed = da['startMonth'], da['startDay'], da['endMonth'], da['endDay']
            rng = f'{sd} {MONTH_NAMES[sm - 1]}' if (sm == em and sd == ed) else f'{sd} {MONTH_NAMES[sm - 1]} – {ed} {MONTH_NAMES[em - 1]}'
            yr_lbl = 'Every year' if da.get('everyYear', 1) else f"{da.get('yearFrom')}–{da.get('yearTo')}"
            da_specs.append((
                f'📅 {da["name"]}',
                f'{rng} ({yr_lbl}) · {fmt_num(len(photos))} item(s)',
                [f['id'] for f in photos[:4]],
                lambda did=da['id']: self.set_view('dateAlbumDetail', date_album_id=did)
            ))
        lbl_da = QLabel(f'DATE AUTO-ALBUMS ({len(da_specs)})')
        lbl_da.setStyleSheet('font-size: 12px; font-weight: 700; color: #98a2b3;')
        self.page_layout.addWidget(lbl_da)
        if da_specs:
            self._add_collage_card_grid(da_specs)
        else:
            self.page_layout.addWidget(QLabel("Click '+ Date Album' to auto-collect photos & documents for a specific date (e.g. 17 Dec across all years) or date range."))

        cat_specs = []
        for cat in self._all_people_categories():
            p_cnt = sum(1 for p in self.people_by_id.values() if cat in p.get('categories', []))
            if p_cnt == 0:
                continue
            photos = self._photos_for_category(cat, 'any')
            cat_specs.append((
                cat,
                f'{p_cnt} people · {fmt_num(len(photos))} photo(s)',
                [f['id'] for f in photos[:4]],
                lambda c=cat: self.set_view('catDetail', category=c)
            ))

        lbl_auto = QLabel(f'PEOPLE CATEGORIES (AUTO-ALBUMS · {len(cat_specs)})')
        lbl_auto.setStyleSheet('font-size: 12px; font-weight: 700; color: #98a2b3;')
        self.page_layout.addWidget(lbl_auto)
        if cat_specs:
            self._add_collage_card_grid(cat_specs)
        else:
            self.page_layout.addWidget(QLabel('Assign categories (Family, Friends, Work, Travel) to people in the People tab to create Auto-Albums.'))

        lbl_my = QLabel(f'MY ALBUMS ({len(self.albums_by_id)})')
        lbl_my.setStyleSheet('font-size: 12px; font-weight: 700; color: #98a2b3; margin-top: 8px;')
        self.page_layout.addWidget(lbl_my)
        if not self.albums_by_id:
            self.page_layout.addWidget(QLabel("No custom albums yet. Click '+ New Album' or select photos in Timeline and click Albums."))
            self.page_layout.addStretch(1)
            return

        alb_fids = {}
        with get_db() as conn:
            for r in conn.execute('''
                SELECT fa.albumId, fa.fileId
                FROM file_albums fa
                JOIN files f ON f.id = fa.fileId AND f.trashed = 0
                ORDER BY f.dateTaken DESC
            ''').fetchall():
                alb_fids.setdefault(r['albumId'], []).append(r['fileId'])
        specs = []
        for alb in sorted(self.albums_by_id.values(), key=lambda a: (1 if a['albumId'] == HIDDEN_ALBUM_ID else 0, a['name'].lower())):
            fids = alb_fids.get(alb['albumId'], [])
            is_hid_alb = (alb['albumId'] == HIDDEN_ALBUM_ID)
            title = f'🔒 {alb["name"]}' if is_hid_alb else alb['name']
            specs.append((
                title,
                f'{fmt_num(len(fids))} photo(s) · Confidential' if is_hid_alb else f'{fmt_num(len(fids))} photo(s)',
                ['__confidential__'] if is_hid_alb else fids[:4],
                lambda aid=alb['albumId']: self.set_view('albumDetail', album_id=aid)
            ))
        self._add_collage_card_grid(specs)
        self.page_layout.addStretch(1)

    def _render_tags_page(self):
        self.lbl_view_title.setText('Tags & Things')
        b_scan_docs = QPushButton('Scan Docs & IDs')
        b_scan_docs.setObjectName('tonalBtn')
        b_scan_docs.clicked.connect(lambda: self.start_doc_scan(rescan=True))
        self.hdr_actions.addWidget(b_scan_docs)

        b_scan_things = QPushButton('Scan Things (AI)')
        b_scan_things.setObjectName('primaryBtn')
        b_scan_things.clicked.connect(self.start_things_scan)
        self.hdr_actions.addWidget(b_scan_things)

        by_tag = {}
        with get_db() as conn:
            for r in conn.execute('''
                SELECT ft.tag, ft.fileId
                FROM file_tags ft
                JOIN files f ON f.id = ft.fileId AND f.trashed = 0
                ORDER BY f.dateTaken DESC
            ''').fetchall():
                by_tag.setdefault(r['tag'], []).append(r['fileId'])
        self.lbl_view_sub.setText(f'{fmt_num(len(by_tag))} tag(s) · Manual + Auto-detected Things')

        if not by_tag:
            self.page_layout.addWidget(QLabel("No tags yet. Click 'Scan Things (AI)' to auto-tag vehicles, animals, plants, screenshots & documents, or add manual tags in Timeline."))
            self.page_layout.addStretch(1)
            return

        manual = [(t, fids) for t, fids in by_tag.items() if t.lower() not in AUTO_TAG_SET]
        auto = [(t, fids) for t, fids in by_tag.items() if t.lower() in AUTO_TAG_SET]
        manual.sort(key=lambda x: (-len(x[1]), x[0].lower()))
        auto.sort(key=lambda x: (-len(x[1]), x[0].lower()))

        if manual:
            lbl1 = QLabel(f'MY TAGS ({len(manual)})')
            lbl1.setStyleSheet('font-size: 12px; font-weight: 700; color: #98a2b3;')
            self.page_layout.addWidget(lbl1)
            self._add_collage_card_grid([
                (f'#{t}', f'{fmt_num(len(fids))} photo(s)', fids[:4], lambda tag=t: self.set_view('tagDetail', tag=tag))
                for t, fids in manual
            ])

        if auto:
            lbl2 = QLabel(f'AUTOMATIC THINGS TAGS ({len(auto)})')
            lbl2.setStyleSheet('font-size: 12px; font-weight: 700; color: #98a2b3; margin-top: 8px;')
            self.page_layout.addWidget(lbl2)
            self._add_collage_card_grid([
                (f'#{t}', f'{fmt_num(len(fids))} photo(s) · Auto', fids[:4], lambda tag=t: self.set_view('tagDetail', tag=tag))
                for t, fids in auto
            ])
        self.page_layout.addStretch(1)

    def _back_to_people(self, filter_key='all'):
        self.people_filter = filter_key
        self.set_view('people')

    def _compute_people_chip_counts(self):
        files = self.files_by_id
        total_act = 0
        named_cnt = 0
        cat_cnts = {cat: 0 for cat in self._all_people_categories()}
        for pid, p in self.people_by_id.items():
            fids = self.faces_by_person.get(pid)
            if not fids:
                continue
            has_media = False
            for fid in fids:
                fc = self.faces_by_id.get(fid)
                if fc:
                    rec = files.get(fc['fileId'])
                    if rec and not rec['trashed']:
                        has_media = True
                        break
            if not has_media:
                continue
            total_act += 1
            nm = p['name']
            if not (nm.startswith('Person ') and nm[7:].isdigit()):
                named_cnt += 1
            for cat in p.get('categories', ()):
                if cat in cat_cnts:
                    cat_cnts[cat] += 1
        ign_cnt = self._count_people_with_media(ignored=True)
        return total_act, named_cnt, total_act - named_cnt, cat_cnts, ign_cnt

    def _refresh_people_badges_and_chips(self):
        if self.current_view == 'people':
            self._render_people_page(reset_scroll=False)
        else:
            self._refresh_nav_badges()

    def _clear_people_right_actions(self):
        while self.people_right_actions.count():
            it = self.people_right_actions.takeAt(0)
            if it.widget():
                it.widget().deleteLater()

    def _rebuild_people_top_header(self, act_entries, ign_cnt):
        self._clear_header_actions()
        viewing_ignored = (self.people_filter == 'ignored')
        unscanned = sum(1 for f in self.active_files() if f['type'] == 'image' and not f.get('faceScanned'))
        total_sug = sum(e.get('suggested_count', 0) for e in act_entries)

        self.lbl_view_title.setText('Ignored People' if viewing_ignored else 'People')
        sub = f'{fmt_num(len(act_entries))} people · {fmt_num(len(self.faces_by_id))} faces'
        if total_sug:
            sub += f' · {fmt_num(total_sug)} suggested (?)'
        if ign_cnt:
            sub += f' · {fmt_num(ign_cnt)} ignored'
        self.lbl_view_sub.setText(sub)

        if not viewing_ignored and any(e['named'] for e in act_entries):
            b_sug = QPushButton('Find Suggestions')
            b_sug.setObjectName('tonalBtn')
            b_sug.setToolTip('Compare unnamed faces against all named people and propose matches')
            b_sug.clicked.connect(lambda: self.start_face_suggest(target_pid=None))
            self.hdr_actions.addWidget(b_sug)

        b_scan = QPushButton(f'Scan Faces ({fmt_num(unscanned)})' if unscanned else 'Rescan Faces')
        b_scan.setObjectName('primaryBtn')
        b_scan.clicked.connect(lambda: self.start_face_scan(rescan=(unscanned == 0)))
        self.hdr_actions.addWidget(b_scan)

    def _render_people_page(self, reset_scroll=False):
        viewing_ignored = (self.people_filter == 'ignored')
        act_entries = self._active_people_entries()
        ign_entries = self._ignored_people_entries() if viewing_ignored else None
        ign_cnt = len(ign_entries) if ign_entries is not None else self._count_people_with_media(ignored=True)

        self._people_act_cache = act_entries
        self._people_ign_cache = ign_entries
        self._rebuild_people_top_header(act_entries, ign_cnt)

        named_cnt = sum(1 for e in act_entries if e['named'])
        unnamed_cnt = len(act_entries) - named_cnt
        sug_people_cnt = sum(1 for e in act_entries if e.get('suggested_count', 0) > 0)
        chips = [
            ('all', f'All People ({fmt_num(len(act_entries))})'),
            ('named', f'Named ({fmt_num(named_cnt)})'),
            ('unnamed', f'Unnamed ({fmt_num(unnamed_cnt)})'),
        ]
        if sug_people_cnt:
            chips.append(('suggested', f'? Review Suggestions ({fmt_num(sug_people_cnt)})'))
        for cat in self._all_people_categories():
            ccnt = sum(1 for e in act_entries if cat in e['person'].get('categories', []))
            if ccnt:
                chips.append((f'cat:{cat}', f'Category: {cat} ({fmt_num(ccnt)})'))
        chips.append(('ignored', f'Ignored ({fmt_num(ign_cnt)})'))

        self.cmb_people_filter.blockSignals(True)
        self.cmb_people_filter.clear()
        sel_idx = 0
        for idx, (fk, flbl) in enumerate(chips):
            self.cmb_people_filter.addItem(flbl, fk)
            if self.people_filter == fk:
                sel_idx = idx
        self.cmb_people_filter.setCurrentIndex(sel_idx)
        self.cmb_people_filter.blockSignals(False)

        self._refresh_people_split_list(reset_right_scroll=reset_scroll)

    def _on_people_filter_combo_changed(self):
        fk = self.cmb_people_filter.currentData()
        if fk and fk != self.people_filter:
            self._set_people_filter(fk)

    def _on_people_sort_changed(self):
        val = self.cmb_people_sort.currentData() or 'count'
        if val == self.people_sort_by:
            return
        self.people_sort_by = val
        self._people_act_cache = None
        self._people_ign_cache = None
        self._refresh_people_split_list(reset_right_scroll=False)

    def _compute_entry_for_pid(self, pid, is_ign=False):
        pmap = self.ignored_people_by_id if is_ign else self.people_by_id
        fby_p = self.ignored_faces_by_person if is_ign else self.faces_by_person
        fmap = self.ignored_faces_by_id if is_ign else self.faces_by_id
        p = pmap.get(pid)
        if not p:
            return None
        flist = []
        seen_files = set()
        cov = None
        cov_id = p.get('coverFaceId')
        for fid in fby_p.get(pid, ()):
            fc = fmap.get(fid)
            if not fc:
                continue
            rec = self.files_by_id.get(fc['fileId'])
            if not rec or rec['trashed']:
                continue
            flist.append(fc)
            seen_files.add(file_id if (file_id := fc['fileId']) else '')
            if fid == cov_id:
                cov = fc
        if not flist:
            return None
        if cov is None:
            cov = flist[0]
        nm = p['name']
        named = not (nm.startswith('Person ') and nm[7:].isdigit())
        conf_cnt = sum(1 for fc in flist if fc.get('confirmed', True))
        sug_cnt = len(flist) - conf_cnt
        return {
            'person': p, 'faces': flist, 'file_ids': list(seen_files),
            'photo_count': len(seen_files), 'confirmed_count': conf_cnt, 'suggested_count': sug_cnt,
            'cover_face_id': cov.get('faceId') or '',
            'named': named,
            'avatar': face_thumb_path_for(cov.get('faceId'), cov.get('thumbPath') or ''),
            'centroid': None,
            'ignored': is_ign,
        }

    def _refresh_people_after_face_action(self, pid):
        '''Update the sidebar row & right panel in-place WITHOUT resetting the left sidebar scroll position.'''
        if pid == UNNAMED_GROUP_PID or self.selected_people_pid == UNNAMED_GROUP_PID:
            self._refresh_nav_badges()
            self._render_unnamed_group_right_panel(reset_scroll=False)
            return
        is_ign = pid in self.ignored_people_by_id
        left_sb = self.people_list_view.verticalScrollBar()
        prev_left_scroll = left_sb.value()
        row = self.people_list_model.id_to_row.get(pid)
        if row is not None and 0 <= row < len(self.people_list_model.entries):
            new_entry = self._compute_entry_for_pid(pid, is_ign=is_ign)
            if new_entry is not None:
                self.people_list_model.entries[row] = new_entry
                if hasattr(self, '_people_act_cache') and self._people_act_cache is not None:
                    for i, ce in enumerate(self._people_act_cache):
                        if ce['person']['personId'] == pid:
                            self._people_act_cache[i] = new_entry
                            break
                m_idx = self.people_list_model.index(row, 0)
                self.people_list_model.dataChanged.emit(m_idx, m_idx)
                self.people_list_view.setCurrentIndex(m_idx)
            else:
                self._people_act_cache = None
                self._people_ign_cache = None
                self._refresh_people_split_list(reset_right_scroll=False)
                return
        self._refresh_nav_badges()
        self._render_people_right_panel(pid, reset_scroll=False)
        left_sb.setValue(min(prev_left_scroll, left_sb.maximum()))

    def _refresh_people_split_list(self, reset_right_scroll=False):
        if hasattr(self, 'cmb_people_sort'):
            want_idx = self.cmb_people_sort.findData(self.people_sort_by)
            if want_idx >= 0 and self.cmb_people_sort.currentIndex() != want_idx:
                self.cmb_people_sort.blockSignals(True)
                self.cmb_people_sort.setCurrentIndex(want_idx)
                self.cmb_people_sort.blockSignals(False)

        viewing_ignored = (self.people_filter == 'ignored')
        base_entries = (self._ignored_people_entries() if self._people_ign_cache is None else self._people_ign_cache) if viewing_ignored else getattr(self, '_people_act_cache', None)
        if base_entries is None:
            base_entries = self._ignored_people_entries() if viewing_ignored else self._active_people_entries()
            if viewing_ignored:
                self._people_ign_cache = base_entries
            else:
                self._people_act_cache = base_entries
        q = self.people_search_inp.text().strip().lower()

        vis = []
        unnamed_entries = []
        for e in base_entries:
            if not viewing_ignored and not e['named']:
                unnamed_entries.append(e)
                continue
            if not viewing_ignored:
                if self.people_filter == 'unnamed':
                    continue
                if self.people_filter == 'suggested' and e.get('suggested_count', 0) <= 0:
                    continue
                if self.people_filter.startswith('cat:') and self.people_filter[4:] not in e['person'].get('categories', []):
                    continue
            if q:
                cats = ' '.join(e['person'].get('categories', []))
                if q not in e['person']['name'].lower() and q not in cats.lower():
                    continue
            vis.append(e)

        if not viewing_ignored and unnamed_entries and self.people_filter in ('all', 'unnamed'):
            if not q or ('unnamed' in q) or ('other' in q):
                total_u_faces = sum(len(e.get('faces', ())) for e in unnamed_entries)
                total_u_photos = len({fid for e in unnamed_entries for fid in e.get('file_ids', ())})
                first_u = unnamed_entries[0]
                u_entry = {
                    'person': {
                        'personId': UNNAMED_GROUP_PID,
                        'name': 'Unnamed People',
                        'categories': [],
                        'dob': '',
                        'ignored': False,
                    },
                    'faces': [],
                    'file_ids': [],
                    'photo_count': total_u_photos,
                    'confirmed_count': total_u_faces,
                    'suggested_count': 0,
                    'cover_face_id': first_u.get('cover_face_id') or UNNAMED_GROUP_PID,
                    'named': False,
                    'avatar': first_u.get('avatar') or '',
                    'centroid': None,
                    'ignored': False,
                    'unnamed_pids': [e['person']['personId'] for e in unnamed_entries],
                }
                vis.append(u_entry)

        left_sb = self.people_list_view.verticalScrollBar()
        prev_left_scroll = left_sb.value()

        self.people_list_model.set_entries(vis)
        self._people_order = [e['person']['personId'] for e in vis]

        if not vis:
            self.selected_people_pid = None
            self._people_face_lock = None
            self._render_people_right_panel(None, reset_scroll=True)
            return

        if self.selected_people_pid not in self.people_list_model.id_to_row:
            self.selected_people_pid = vis[0]['person']['personId']
            self._people_face_lock = None
            self.people_right_filter = 'suggested' if self.people_filter == 'suggested' else 'all'
            reset_right_scroll = True

        row = self.people_list_model.id_to_row[self.selected_people_pid]
        idx = self.people_list_model.index(row, 0)
        self.people_list_view.setCurrentIndex(idx)
        left_sb.setValue(min(prev_left_scroll, left_sb.maximum()))
        self._render_people_right_panel(self.selected_people_pid, reset_scroll=reset_right_scroll)

    def _on_people_list_clicked(self, index):
        e = index.data(Qt.ItemDataRole.UserRole)
        if not e:
            return
        pid = e['person']['personId']
        changed = (pid != self.selected_people_pid)
        if changed:
            self._people_face_lock = None
            self.people_right_filter = 'suggested' if self.people_filter == 'suggested' else 'all'
        self.selected_people_pid = pid
        self._render_people_right_panel(pid, reset_scroll=changed)

    def _on_people_list_context_menu(self, pos):
        index = self.people_list_view.indexAt(pos)
        if not index.isValid():
            return
        e = index.data(Qt.ItemDataRole.UserRole)
        if not e:
            return
        pid = e['person']['personId']
        changed = (pid != self.selected_people_pid)
        if changed:
            self._people_face_lock = None
            self.people_right_filter = 'suggested' if self.people_filter == 'suggested' else 'all'
        self.selected_people_pid = pid
        self.people_list_view.setCurrentIndex(index)
        self._render_people_right_panel(pid, reset_scroll=changed)
        if pid != UNNAMED_GROUP_PID:
            self._on_person_card_menu(self.people_list_view.viewport().mapToGlobal(pos), pid)

    def _build_right_face_items(self, pid, is_ignored=False, preserve_order=True):
        '''Build ALL face items for pid (both confirmed & suggested — never hiding confirmed),
        scored by cosine match similarity and sorted highest match first -> lowest at bottom.
        While staying on the same person, preserves the locked deterministic order and scores so
        unticking/removing a face never reorganizes the remaining stack.'''
        fby_p = self.ignored_faces_by_person if is_ignored else self.faces_by_person
        fmap = self.ignored_faces_by_id if is_ignored else self.faces_by_id
        lock = self._people_face_lock
        if not (preserve_order and lock and lock['pid'] == pid and lock['is_ignored'] == is_ignored):
            if is_ignored:
                self._query_files_sql(
                    'trashed = 0 AND id IN (SELECT DISTINCT fileId FROM faces WHERE personId = ?)',
                    (pid,)
                )
            else:
                self._query_files_sql(
                    'trashed = 0 AND id IN (SELECT DISTINCT fileId FROM faces WHERE personId = ? AND ignored = 0)',
                    (pid,)
                )
        by_fid = {}
        for fid in fby_p.get(pid, ()):
            fc = fmap.get(fid)
            if not fc:
                continue
            rec = self.files_by_id.get(fc['fileId'])
            if not rec or rec['trashed']:
                continue
            by_fid[fid] = {
                'faceId': fid,
                'personId': pid,
                'face': fc,
                'file': rec,
                'faceThumb': face_thumb_path_for(fid, fc.get('thumbPath') or ''),
                'confirmed': bool(fc.get('confirmed', True)),
                'matchScore': float(fc.get('score') or 0.5),
            }

        lock = self._people_face_lock
        if preserve_order and lock and lock['pid'] == pid and lock['is_ignored'] == is_ignored:
            ordered = []
            seen = set()
            for fid in lock['order']:
                it = by_fid.get(fid)
                if it is not None:
                    it['matchScore'] = lock['scores'].get(fid, it['matchScore'])
                    ordered.append(it)
                    seen.add(fid)
            extras = [it for fid, it in by_fid.items() if fid not in seen]
            if extras:
                extras.sort(key=lambda x: (-(x['file'].get('dateTaken') or 0), -round(x['matchScore'], 6), x['faceId']))
                ordered.extend(extras)
                for it in extras:
                    lock['scores'][it['faceId']] = it['matchScore']
            lock['order'] = [it['faceId'] for it in ordered]
            return ordered

        raw_items = list(by_fid.values())
        if raw_items and np is not None:
            vecs = {}
            try:
                with get_db() as conn:
                    erows = conn.execute(
                        'SELECT faceId, embedding FROM faces WHERE personId = ? AND embedding IS NOT NULL',
                        (pid,)
                    ).fetchall()
                for er in erows:
                    try:
                        v = np.array(json.loads(er['embedding']), dtype=np.float32)
                        nrm = float(np.linalg.norm(v))
                        if nrm > 0:
                            vecs[er['faceId']] = v / nrm
                    except Exception:
                        pass
            except Exception:
                vecs = {}

            conf_vecs = [vecs[it['faceId']] for it in raw_items if it['confirmed'] and it['faceId'] in vecs]
            ref_vecs = conf_vecs if conf_vecs else [vecs[it['faceId']] for it in raw_items if it['faceId'] in vecs]
            if ref_vecs:
                cent = np.mean(ref_vecs, axis=0)
                cn = float(np.linalg.norm(cent))
                if cn > 0:
                    cent = cent / cn
                for it in raw_items:
                    v = vecs.get(it['faceId'])
                    if v is not None:
                        sim = float(np.dot(v, cent))
                        it['matchScore'] = max(0.0, min(1.0, sim))

        # Fully deterministic sort: newest date first (descending), tie-broken by highest match then faceId
        raw_items.sort(key=lambda x: (-(x['file'].get('dateTaken') or 0), -round(x['matchScore'], 6), x['faceId']))
        self._people_face_lock = {
            'pid': pid,
            'is_ignored': is_ignored,
            'order': [it['faceId'] for it in raw_items],
            'scores': {it['faceId']: it['matchScore'] for it in raw_items},
        }
        return raw_items

    def _rebuild_people_right_header_buttons(self, pid, is_ign, all_items):
        self._clear_people_right_actions()
        sug_cnt = sum(1 for it in all_items if not it.get('confirmed', True))
        sel_items = self.people_faces_view.selected_items()

        if is_ign:
            btns = [
                ('↺ Restore Person', lambda _=False, x=pid: self._restore_people([x]), 'primaryBtn'),
                ('✎ Rename', lambda _=False, x=pid: self._rename_person(x), ''),
                ('Zoom: Faces' if self.people_zoom_to_faces else 'Zoom: Photos', self._toggle_people_zoom_mode, 'tonalBtn'),
            ]
        else:
            btns = []
            if sel_items:
                btns.append(('Open Photo', lambda: self._on_people_face_open(sel_items[0]), 'primaryBtn'))
                sel_sug = [it for it in sel_items if not it.get('confirmed', True)]
                if sel_sug:
                    btns.append((f'Confirm Selected ({len(sel_sug)})', lambda: self._confirm_selected_faces(sel_sug), 'successBtn'))
                btns.append((f'✕ Remove ({len(sel_items)})', lambda: self._reject_selected_faces(sel_items), 'dangerBtn'))
                r_lbl = f'⇄ Reassign ({len(sel_items)})' if len(sel_items) > 1 else '⇄ Reassign'
                btns.append((r_lbl, lambda: self._reassign_faces(sel_items), 'tonalBtn'))
                btns.append(('+ New Person', lambda: self._create_new_person_for_faces(sel_items, ''), 'tonalBtn'))
                btns.append(('Clear', self.people_faces_view.clear_selection, ''))
            else:
                if sug_cnt:
                    btns.append((f'Confirm All ({fmt_num(sug_cnt)})', lambda _=False, x=pid: self._confirm_all_for_person(x), 'successBtn'))
                    btns.append(('✕ Reject All', lambda _=False, x=pid: self._reject_all_for_person(x), 'dangerBtn'))
                btns.extend([
                    ('✎ Rename', lambda _=False, x=pid: self._rename_person(x), 'primaryBtn' if not sug_cnt else ''),
                    ('⇄ Merge Into...', lambda _=False, x=pid: self._open_merge_into_dialog([x]), 'tonalBtn'),
                    ('Categories', lambda _=False, x=pid: self._open_people_categories_dialog([x]), ''),
                    ('Zoom: Faces' if self.people_zoom_to_faces else 'Zoom: Photos', self._toggle_people_zoom_mode, 'tonalBtn'),
                    ('? Suggest More', lambda _=False, x=pid: self.start_face_suggest(target_pid=x), ''),
                    ('Timeline View', lambda _=False, x=pid: self.set_view('personDetail', person_id=x), ''),
                    ('✕ Ignore', lambda _=False, x=pid: self._ignore_people([x]), 'dangerBtn'),
                ])

        for lbl, fn, obj in btns:
            b = QPushButton(lbl)
            if obj:
                b.setObjectName(obj)
            b.clicked.connect(fn)
            self.people_right_actions.addWidget(b)
        self.people_right_actions.addStretch(1)

    def _on_people_face_selection_changed(self):
        pid = self.selected_people_pid
        if not pid:
            return
        if pid == UNNAMED_GROUP_PID:
            self._rebuild_unnamed_right_header_buttons(self._people_right_all_items or self.people_faces_view.items)
            return
        is_ign = pid in self.ignored_people_by_id
        self._rebuild_people_right_header_buttons(pid, is_ign, self._people_right_all_items or self.people_faces_view.items)

    def _confirm_selected_faces(self, items):
        fids = [it['faceId'] for it in items if it['faceId'] in self.faces_by_id]
        if not fids:
            return
        lock_before = self._clone_people_face_lock()
        faces_before = [self._snapshot_face(self.faces_by_id[fid]) for fid in fids]
        for fid in fids:
            self.faces_by_id[fid]['confirmed'] = True
        self.db_writer.enqueue([
            ('UPDATE faces SET confirmed = 1 WHERE faceId = ?', [(f,) for f in fids], True)
        ])
        lbl = f'Confirmed {fmt_num(len(fids))} face(s)'
        self._push_people_undo(lbl, faces_before=faces_before, lock_before=lock_before)
        self.people_faces_view.clear_selection()
        if self.selected_people_pid:
            self._refresh_people_after_face_action(self.selected_people_pid)
        else:
            self._render_people_page(reset_scroll=False)
        self.statusBar().showMessage(f'{lbl}.', 3000)

    def _reject_selected_faces(self, items):
        lst = [it for it in items if it['faceId'] in self.faces_by_id]
        if not lst:
            return
        lock_before = self._clone_people_face_lock()
        faces_before = [self._snapshot_face(self.faces_by_id[it['faceId']]) for it in lst]
        created_pids = []
        for it in lst:
            new_pid = self._on_people_face_reject(it, refresh=False, record_undo=False)
            if new_pid:
                created_pids.append(new_pid)
        lbl = f'Removed {fmt_num(len(lst))} face(s)'
        self._push_people_undo(lbl, faces_before=faces_before, created_pids=created_pids, lock_before=lock_before)
        self.people_faces_view.clear_selection()
        if self.selected_people_pid:
            self._refresh_people_after_face_action(self.selected_people_pid)
        else:
            self._refresh_nav_badges()
            self._render_people_page(reset_scroll=False)
        self.statusBar().showMessage(f'{lbl}.', 3500)

    def _set_people_right_filter(self, mode):
        mode = 'suggested' if mode == 'suggested' else 'all'
        if self.people_right_filter == mode:
            return
        self.people_right_filter = mode
        self.people_faces_view.clear_selection()
        if self.selected_people_pid:
            self._render_people_right_panel(self.selected_people_pid, reset_scroll=True)

    def _render_people_right_panel(self, pid, reset_scroll=True):
        self._clear_people_right_actions()
        if not pid:
            self._people_right_all_items = []
            self.people_sug_toggle_wrap.setVisible(False)
            self.lbl_pr_avatar.setPixmap(QPixmap())
            self.lbl_pr_name.setText('No people to display')
            self.lbl_pr_sub.setText('Click "Scan Faces" to detect people or adjust your filter on the left.')
            self.people_faces_view.set_data('', [], is_ignored=False, reset_scroll=True, suggestions_only=False)
            return

        if pid == UNNAMED_GROUP_PID:
            self._render_unnamed_group_right_panel(reset_scroll=reset_scroll)
            return

        is_ign = pid in self.ignored_people_by_id
        p = self.ignored_people_by_id.get(pid) if is_ign else self.people_by_id.get(pid)
        if not p:
            self._people_right_all_items = []
            self.people_sug_toggle_wrap.setVisible(False)
            self.people_faces_view.set_data('', [], is_ignored=False, reset_scroll=True, suggestions_only=False)
            return

        lock = self._people_face_lock
        has_warm_lock = bool(lock and lock['pid'] == pid and lock['is_ignored'] == is_ign)
        if not has_warm_lock:
            # Show person header immediately & load SQLite files + embeddings on a background thread
            fby_p = self.ignored_faces_by_person if is_ign else self.faces_by_person
            fmap = self.ignored_faces_by_id if is_ign else self.faces_by_id
            cov_id = p.get('coverFaceId')
            cov_path = ''
            if cov_id and cov_id in fmap:
                cov_path = face_thumb_path_for(cov_id, fmap[cov_id].get('thumbPath') or '')
            elif fby_p.get(pid):
                first_fid = fby_p[pid][0]
                if first_fid in fmap:
                    cov_path = face_thumb_path_for(first_fid, fmap[first_fid].get('thumbPath') or '')
            self.lbl_pr_avatar.setPixmap(make_circle_avatar(cov_path, 78))
            self.lbl_pr_name.setText(f'{p["name"]} (Ignored)' if is_ign else p['name'])
            self.lbl_pr_sub.setText('Loading photos & date groups...')
            self.people_sug_toggle_wrap.setVisible(False)
            self.face_thumb_cache.clear_pending()
            self.thumb_cache.clear_pending()
            self.people_faces_view.set_loading(p['name'])

            if self._person_load_worker is not None and self._person_load_worker.isRunning():
                self._person_load_worker.cancel()
            self._person_load_worker = PersonFacesLoadWorker(
                pid, is_ign, self.files_by_id.keys(), reset_scroll=reset_scroll
            )
            self._person_load_worker.loaded.connect(self._on_person_faces_loaded_async)
            self._person_load_worker.start()
            return

        all_items = self._build_right_face_items(pid, is_ignored=is_ign)
        self._people_right_all_items = all_items
        sug_items = [it for it in all_items if not it.get('confirmed', True)]
        sug_cnt = len(sug_items)
        conf_cnt = len(all_items) - sug_cnt

        if is_ign or sug_cnt == 0:
            self.people_right_filter = 'all'
            self.people_sug_toggle_wrap.setVisible(False)
        else:
            self.people_sug_toggle_wrap.setVisible(True)
            self.btn_pr_all_faces.setText(f'All Faces ({fmt_num(len(all_items))})')
            self.btn_pr_sug_only.setText(f'? Suggestions Only ({fmt_num(sug_cnt)})')
            is_sug_mode = (self.people_right_filter == 'suggested')
            self.btn_pr_all_faces.setProperty('active', 'false' if is_sug_mode else 'true')
            self.btn_pr_sug_only.setProperty('active', 'true' if is_sug_mode else 'false')
            for b in (self.btn_pr_all_faces, self.btn_pr_sug_only):
                b.style().unpolish(b)
                b.style().polish(b)

        show_sug_only = (not is_ign) and (self.people_right_filter == 'suggested') and (sug_cnt > 0)
        display_items = sug_items if show_sug_only else all_items

        cov_path = ''
        cov_id = p.get('coverFaceId')
        for it in all_items:
            if it['faceId'] == cov_id:
                cov_path = it['faceThumb']
                break
        if not cov_path and all_items:
            cov_path = all_items[0]['faceThumb']

        self.lbl_pr_avatar.setPixmap(make_circle_avatar(cov_path, 78))
        self.lbl_pr_name.setText(f'{p["name"]} (Ignored)' if is_ign else p['name'])
        cats = ', '.join(p.get('categories', []))
        parts = [f'{fmt_num(len(all_items))} face(s)', f'{fmt_num(conf_cnt)} confirmed']
        if sug_cnt and not is_ign:
            parts.append(f'{fmt_num(sug_cnt)} to review (?)')
        if cats:
            parts.append(cats)
        if p.get('dob'):
            parts.append(f'🎂 {fmt_dob(p["dob"])}')
        self.lbl_pr_sub.setText(' · '.join(parts))

        self.people_faces_view.set_zoom_to_faces(self.people_zoom_to_faces)
        self.people_faces_view.set_data(
            p['name'], display_items, is_ignored=is_ign, reset_scroll=reset_scroll, suggestions_only=show_sug_only
        )
        self._rebuild_people_right_header_buttons(pid, is_ign, all_items)

    @Slot(str, bool, dict, dict, list, bool)
    def _on_person_faces_loaded_async(self, pid, is_ign, new_files, scores_map, ordered_fids, reset_scroll):
        if new_files:
            for fid, rec in new_files.items():
                if fid not in self.files_by_id:
                    self.files_by_id[fid] = rec
        # Ignore stale background results if user already clicked a different person
        if self.current_view != 'people' or self.selected_people_pid != pid:
            return
        self._people_face_lock = {
            'pid': pid,
            'is_ignored': is_ign,
            'order': list(ordered_fids),
            'scores': dict(scores_map),
        }
        self._render_people_right_panel(pid, reset_scroll=reset_scroll)

    def _unnamed_active_pids(self):
        out = []
        for pid, p in self.people_by_id.items():
            nm = p.get('name') or ''
            if nm.startswith('Person ') and nm[7:].isdigit():
                out.append(pid)
        return out

    def _build_unnamed_face_items(self):
        lock = self._people_face_lock
        if not (lock and lock.get('pid') == UNNAMED_GROUP_PID):
            return []
        unnamed_set = set(self._unnamed_active_pids())
        by_fid = {}
        for upid in unnamed_set:
            for fid in self.faces_by_person.get(upid, ()):
                fc = self.faces_by_id.get(fid)
                if not fc or fc.get('ignored'):
                    continue
                rec = self.files_by_id.get(fc['fileId'])
                if not rec or rec['trashed']:
                    continue
                sug = (lock.get('suggests') or {}).get(fid)
                by_fid[fid] = {
                    'faceId': fid,
                    'personId': upid,
                    'face': fc,
                    'file': rec,
                    'faceThumb': face_thumb_path_for(fid, fc.get('thumbPath') or ''),
                    'confirmed': True,
                    'matchScore': (lock.get('scores') or {}).get(fid, float(fc.get('score') or 0.5)),
                    'suggestedPid': sug[0] if sug else None,
                    'suggestedName': sug[1] if sug else '',
                }
        ordered = []
        seen = set()
        for fid in lock.get('order', ()):
            it = by_fid.get(fid)
            if it is not None:
                ordered.append(it)
                seen.add(fid)
        extras = [it for fid, it in by_fid.items() if fid not in seen]
        if extras:
            extras.sort(key=lambda x: (-(x['file'].get('dateTaken') or 0), x['faceId']))
            ordered.extend(extras)
        lock['order'] = [it['faceId'] for it in ordered]
        return ordered

    def _rebuild_unnamed_right_header_buttons(self, all_items):
        self._clear_people_right_actions()
        sel_items = self.people_faces_view.selected_items()
        psug_items = [it for it in all_items if it.get('suggestedPid')]
        btns = []
        if sel_items:
            btns.append(('Open Photo', lambda: self._on_people_face_open(sel_items[0]), 'primaryBtn'))
            btns.append((f'⇄ Assign ({len(sel_items)})', lambda: self._reassign_faces(sel_items), 'tonalBtn'))
            btns.append(('+ New Person', lambda: self._create_new_person_for_faces(sel_items, ''), 'tonalBtn'))
            btns.append((f'✕ Ignore ({len(sel_items)})', lambda: self._ignore_faces(sel_items), 'dangerBtn'))
            btns.append(('Clear', self.people_faces_view.clear_selection, ''))
        else:
            if psug_items:
                btns.append((
                    f'? Review Suggestions ({fmt_num(len(psug_items))})',
                    lambda: self._open_unnamed_suggestions_popup(psug_items),
                    'primaryBtn'
                ))
            btns.extend([
                ('Zoom: Faces' if self.people_zoom_to_faces else 'Zoom: Photos', self._toggle_people_zoom_mode, 'tonalBtn'),
                ('Timeline View', lambda: self.set_view('personDetail', person_id=UNNAMED_GROUP_PID), ''),
            ])
        for lbl, fn, obj in btns:
            b = QPushButton(lbl)
            if obj:
                b.setObjectName(obj)
            b.clicked.connect(fn)
            self.people_right_actions.addWidget(b)
        self.people_right_actions.addStretch(1)

    def _render_unnamed_group_right_panel(self, reset_scroll=True):
        unnamed_pids = self._unnamed_active_pids()
        lock = self._people_face_lock
        has_warm = bool(lock and lock.get('pid') == UNNAMED_GROUP_PID)
        if not has_warm:
            self.lbl_pr_avatar.setPixmap(make_circle_avatar('', 78))
            self.lbl_pr_name.setText('Unnamed People')
            self.lbl_pr_sub.setText('Loading unnamed faces & Picasa suggestions on timeline...')
            self.people_sug_toggle_wrap.setVisible(False)
            self.face_thumb_cache.clear_pending()
            self.thumb_cache.clear_pending()
            self.people_faces_view.set_loading('Unnamed People')
            if self._unnamed_load_worker is not None and self._unnamed_load_worker.isRunning():
                self._unnamed_load_worker.cancel()
            self._unnamed_load_worker = UnnamedFacesLoadWorker(
                unnamed_pids, self.face_threshold, self.files_by_id.keys(), reset_scroll=reset_scroll
            )
            self._unnamed_load_worker.loaded.connect(self._on_unnamed_faces_loaded_async)
            self._unnamed_load_worker.start()
            return

        all_items = self._build_unnamed_face_items()
        self._people_right_all_items = all_items
        psug_cnt = sum(1 for it in all_items if it.get('suggestedPid'))
        self.people_sug_toggle_wrap.setVisible(False)
        cov_path = all_items[0]['faceThumb'] if all_items else ''
        self.lbl_pr_avatar.setPixmap(make_circle_avatar(cov_path, 78))
        self.lbl_pr_name.setText('Unnamed People')
        sub_parts = [f'{fmt_num(len(all_items))} face(s)', f'{fmt_num(len(unnamed_pids))} cluster(s)']
        if psug_cnt:
            sub_parts.append(f'{fmt_num(psug_cnt)} Picasa suggestion(s)')
        self.lbl_pr_sub.setText(' · '.join(sub_parts))
        self.people_faces_view.set_zoom_to_faces(self.people_zoom_to_faces)
        self.people_faces_view.set_data(
            'Unnamed People', all_items, is_ignored=False, reset_scroll=reset_scroll,
            suggestions_only=False, is_unnamed_group=True
        )
        self._rebuild_unnamed_right_header_buttons(all_items)

    @Slot(dict, dict, dict, list, bool)
    def _on_unnamed_faces_loaded_async(self, new_files, scores_map, suggest_map, ordered_fids, reset_scroll):
        if new_files:
            for fid, rec in new_files.items():
                if fid not in self.files_by_id:
                    self.files_by_id[fid] = rec
        if self.current_view != 'people' or self.selected_people_pid != UNNAMED_GROUP_PID:
            return
        self._people_face_lock = {
            'pid': UNNAMED_GROUP_PID,
            'is_ignored': False,
            'order': list(ordered_fids),
            'scores': dict(scores_map),
            'suggests': dict(suggest_map),
        }
        self._render_unnamed_group_right_panel(reset_scroll=reset_scroll)

    def _on_unnamed_suggestion_accept(self, item):
        target_pid = item.get('suggestedPid')
        if not target_pid or target_pid not in self.people_by_id:
            return
        self._reassign_faces_to_target([item], target_pid)

    def _open_unnamed_suggestions_popup(self, sug_items):
        if not sug_items:
            QMessageBox.information(self, 'No Suggestions', 'No matching named-person suggestions found for Unnamed People.')
            return
        ordered = sorted(sug_items, key=lambda x: -float(x.get('matchScore', 0.0)))

        def _confirm_one(it):
            tpid = it.get('suggestedPid')
            if tpid and tpid in self.people_by_id:
                self._reassign_faces_to_target([it], tpid)

        def _reject_one(it):
            fid = it['faceId']
            tpid = it.get('suggestedPid')
            fc = self.faces_by_id.get(fid)
            if fc and tpid:
                rej = list(fc.get('rejectedPids') or [])
                if tpid not in rej:
                    rej.append(tpid)
                fc['rejectedPids'] = rej
                self.db_writer.enqueue([('UPDATE faces SET rejectedPids = ? WHERE faceId = ?', (json.dumps(rej), fid), False)])
            if self._people_face_lock and self._people_face_lock.get('pid') == UNNAMED_GROUP_PID:
                (self._people_face_lock.get('suggests') or {}).pop(fid, None)

        dlg = FaceSuggestionsDialog(
            title='Unnamed People — Suggested Matches',
            subtitle=f'{fmt_num(len(ordered))} Picasa-style match(es) against your Named People · Click ✓ to assign or ✕ to dismiss',
            avatar_path=ordered[0]['faceThumb'] if ordered else '',
            items=ordered,
            on_confirm=_confirm_one,
            on_reject=_reject_one,
            on_open=self._on_people_face_open,
            parent=self,
        )
        dlg.exec()
        if self.selected_people_pid == UNNAMED_GROUP_PID:
            self._render_unnamed_group_right_panel(reset_scroll=False)

    def _open_person_suggestions_popup(self, pid):
        if not pid or pid not in self.people_by_id:
            return
        p = self.people_by_id[pid]
        all_items = self._build_right_face_items(pid, is_ignored=False, preserve_order=False)
        sug_items = [it for it in all_items if not it.get('confirmed', True)]
        if not sug_items:
            QMessageBox.information(self, f'Suggestions — {p["name"]}', f'No new unconfirmed face suggestions found for {p["name"]}.')
            return
        sug_items.sort(key=lambda x: -float(x.get('matchScore', 0.0)))
        cov_path = ''
        cov_id = p.get('coverFaceId')
        for it in all_items:
            if it['faceId'] == cov_id:
                cov_path = it['faceThumb']
                break
        if not cov_path and all_items:
            cov_path = all_items[0]['faceThumb']

        dlg = FaceSuggestionsDialog(
            title=f'Suggestions for {p["name"]}',
            subtitle=f'{fmt_num(len(sug_items))} suggested face(s) · Click ✓ to confirm or ✕ to reject',
            avatar_path=cov_path,
            items=sug_items,
            on_confirm=self._on_people_face_confirm,
            on_reject=lambda it: self._on_people_face_reject(it, refresh=True, record_undo=True),
            on_open=self._on_people_face_open,
            on_confirm_all=lambda lst: self._confirm_selected_faces(lst),
            on_reject_all=lambda lst: self._reject_selected_faces(lst),
            parent=self,
        )
        dlg.exec()
        self._refresh_people_after_face_action(pid)

    def _toggle_people_zoom_mode(self):
        self.people_zoom_to_faces = not self.people_zoom_to_faces
        self.people_faces_view.set_zoom_to_faces(self.people_zoom_to_faces)
        if self.selected_people_pid:
            self._render_people_right_panel(self.selected_people_pid, reset_scroll=False)

    def _on_people_face_open(self, item):
        ordered_files = []
        seen = set()
        start_idx = 0
        for it in self.people_faces_view.items:
            fid = it['file']['id']
            if fid not in seen:
                if fid == item['file']['id']:
                    start_idx = len(ordered_files)
                seen.add(fid)
                ordered_files.append(it['file'])
        if ordered_files:
            p_nm = self.people_by_id.get(item['personId'], self.ignored_people_by_id.get(item['personId'], {})).get('name', 'People')
            self.open_inline_viewer(ordered_files, start_idx, back_label=f'People ({p_nm})')

    def _on_people_face_confirm(self, item):
        '''Confirm a suggested face in-place (<5ms, zero reload).'''
        fid = item['faceId']
        pid = item['personId']
        fc = self.faces_by_id.get(fid)
        if not fc:
            return
        lock_before = self._clone_people_face_lock()
        faces_before = [self._snapshot_face(fc)]
        fc['confirmed'] = True
        self.db_writer.enqueue([
            ('UPDATE faces SET confirmed = 1 WHERE faceId = ?', (fid,), False)
        ])
        p_nm = self.people_by_id.get(pid, {}).get('name', 'Person')
        self._push_people_undo(f'Confirmed face for "{p_nm}"', faces_before=faces_before, lock_before=lock_before)
        self._refresh_people_after_face_action(pid)
        self.statusBar().showMessage(f'Confirmed face for "{p_nm}".', 2500)

    def _on_people_face_reject(self, item, refresh=True, record_undo=True):
        '''Picasa Untick (✕): reject/remove a face from this person and record rejection so it is never re-suggested.'''
        if self.selected_people_pid == UNNAMED_GROUP_PID:
            self._ignore_faces([item])
            return None
        fid = item['faceId']
        pid = item['personId']
        fc = self.faces_by_id.get(fid)
        if not fc:
            return None
        lock_before = self._clone_people_face_lock() if record_undo else None
        faces_before = [self._snapshot_face(fc)] if record_undo else None

        rej = set(fc.get('rejectedPids') or [])
        rej.add(pid)
        fc['rejectedPids'] = sorted(rej)

        max_num = 0
        for p in self.people_by_id.values():
            nm = p['name'] or ''
            if nm.startswith('Person ') and nm[7:].isdigit():
                max_num = max(max_num, int(nm[7:]))
        new_pid = 'person_' + hashlib.md5(f'{fid}_{time.time()}'.encode('utf-8')).hexdigest()[:10]
        new_name = f'Person {max_num + 1}'
        now_ms = int(time.time() * 1000)

        self.db_writer.enqueue([
            (
                'INSERT INTO people (personId, name, coverFaceId, categories, ignored, createdAt) VALUES (?, ?, ?, "[]", 0, ?)',
                (new_pid, new_name, fid, now_ms),
                False
            ),
            (
                'UPDATE faces SET personId = ?, confirmed = 1, rejectedPids = ? WHERE faceId = ?',
                (new_pid, json.dumps(fc['rejectedPids']), fid),
                False
            ),
        ])

        old_list = self.faces_by_person.get(pid)
        if old_list and fid in old_list:
            old_list.remove(fid)
        fc['personId'] = new_pid
        fc['confirmed'] = True
        self.people_by_id[new_pid] = {
            'personId': new_pid, 'name': new_name, 'coverFaceId': fid,
            'categories': [], 'ignored': False, 'createdAt': now_ms
        }
        self.faces_by_person[new_pid] = [fid]

        old_nm = self.people_by_id.get(pid, {}).get('name', 'Person')
        if record_undo:
            self._push_people_undo(
                f'Removed face from "{old_nm}"',
                faces_before=faces_before,
                created_pids=[new_pid],
                lock_before=lock_before
            )
        if refresh:
            self._refresh_people_after_face_action(pid)
            self.statusBar().showMessage(f'Removed face from "{old_nm}" (moved to "{new_name}").', 3500)
        return new_pid

    def _confirm_all_for_person(self, pid):
        fids = [
            fid for fid in self.faces_by_person.get(pid, ())
            if fid in self.faces_by_id and not self.faces_by_id[fid].get('confirmed', True)
        ]
        if not fids:
            return
        lock_before = self._clone_people_face_lock()
        faces_before = [self._snapshot_face(self.faces_by_id[fid]) for fid in fids]
        with get_db() as conn:
            conn.executemany('UPDATE faces SET confirmed = 1 WHERE faceId = ?', [(f,) for f in fids])
        for fid in fids:
            self.faces_by_id[fid]['confirmed'] = True
        p_nm = self.people_by_id.get(pid, {}).get('name', 'Person')
        self._push_people_undo(f'Confirmed {fmt_num(len(fids))} face(s) for "{p_nm}"', faces_before=faces_before, lock_before=lock_before)
        self._refresh_people_after_face_action(pid)
        self.statusBar().showMessage(f'Confirmed {fmt_num(len(fids))} face(s) for "{p_nm}".', 4000)

    def _reject_all_for_person(self, pid):
        fids = [
            fid for fid in self.faces_by_person.get(pid, ())
            if fid in self.faces_by_id and not self.faces_by_id[fid].get('confirmed', True)
        ]
        if not fids:
            return
        p_nm = self.people_by_id.get(pid, {}).get('name', 'Person')
        lock_before = self._clone_people_face_lock()
        faces_before = [self._snapshot_face(self.faces_by_id[fid]) for fid in fids]
        max_num = 0
        for p in self.people_by_id.values():
            nm = p['name'] or ''
            if nm.startswith('Person ') and nm[7:].isdigit():
                max_num = max(max_num, int(nm[7:]))
        now_ms = int(time.time() * 1000)
        new_people_rows = []
        upd_face_rows = []
        created_pids = []
        old_list = self.faces_by_person.get(pid, [])
        for fid in fids:
            fc = self.faces_by_id[fid]
            rej = sorted(set(fc.get('rejectedPids') or []) | {pid})
            fc['rejectedPids'] = rej
            max_num += 1
            new_pid = 'person_' + hashlib.md5(f'{fid}_{now_ms}_{max_num}'.encode('utf-8')).hexdigest()[:10]
            new_name = f'Person {max_num}'
            created_pids.append(new_pid)
            new_people_rows.append((new_pid, new_name, fid, now_ms))
            upd_face_rows.append((new_pid, json.dumps(rej), fid))
            if fid in old_list:
                old_list.remove(fid)
            fc['personId'] = new_pid
            fc['confirmed'] = True
            self.people_by_id[new_pid] = {
                'personId': new_pid, 'name': new_name, 'coverFaceId': fid,
                'categories': [], 'ignored': False, 'createdAt': now_ms
            }
            self.faces_by_person[new_pid] = [fid]

        with get_db() as conn:
            conn.executemany(
                'INSERT INTO people (personId, name, coverFaceId, categories, ignored, createdAt) VALUES (?, ?, ?, "[]", 0, ?)',
                new_people_rows
            )
            conn.executemany('UPDATE faces SET personId = ?, confirmed = 1, rejectedPids = ? WHERE faceId = ?', upd_face_rows)

        self._push_people_undo(
            f'Rejected {fmt_num(len(fids))} suggestion(s) from "{p_nm}"',
            faces_before=faces_before,
            created_pids=created_pids,
            lock_before=lock_before
        )
        self._refresh_people_after_face_action(pid)
        self.statusBar().showMessage(f'Rejected {fmt_num(len(fids))} suggestion(s) from "{p_nm}".', 4000)

    def _on_people_face_dropdown_requested(self, global_pos, item):
        '''Open compact inline people dropdown (sorted by most photos on top); selecting reassigns immediately.'''
        pid = item['personId']
        entries = self._active_people_entries(with_centroids=False)
        if self._quick_assign_popup is not None:
            try:
                self._quick_assign_popup.close()
            except Exception:
                pass
        popup = PeopleQuickAssignPopup(entries, exclude_pid=pid, parent=self)
        popup.person_selected.connect(lambda target_pid, it=item: self._reassign_faces_to_target([it], target_pid))
        popup.new_person_requested.connect(lambda typed_name, it=item: self._create_new_person_for_faces([it], typed_name))
        self._quick_assign_popup = popup
        popup.show_at(global_pos)

    def _on_people_face_context_menu(self, global_pos, item):
        pid = item['personId']
        is_ign = pid in self.ignored_people_by_id
        sel_items = self.people_faces_view.selected_items()
        multi = len(sel_items) > 1 and any(it['faceId'] == item['faceId'] for it in sel_items)
        target_items = sel_items if multi else [item]
        suf = f' ({len(target_items)} selected)' if multi else ''

        menu = QMenu(self)
        menu.addAction('Open Full Photo', lambda: self._on_people_face_open(item))
        menu.addAction('Show in Explorer', lambda: open_in_explorer(self.full_path_for(item['file'])))
        if not is_ign:
            menu.addSeparator()
            sug_targets = [it for it in target_items if not it.get('confirmed', True)]
            if sug_targets:
                menu.addAction(f'Confirm Face{suf}', lambda: self._confirm_selected_faces(sug_targets))
            menu.addAction(
                f'✕ Untick / Remove{suf} from Person',
                lambda: (self._reject_selected_faces(target_items) if multi else self._on_people_face_reject(item))
            )
            menu.addAction(f'⇄ Reassign{suf} to Another Person...', lambda: self._reassign_faces(target_items))
            menu.addAction(f'Ignore Face{suf}', lambda: self._ignore_faces(target_items))
        menu.exec(global_pos)

    def _reassign_single_face(self, item):
        self._reassign_faces([item])

    def _reassign_faces(self, items):
        '''Reassign one or ALL multi-selected faces to another person (picker sorted by most photos on top).'''
        valid_items = [it for it in (items or []) if it['faceId'] in self.faces_by_id]
        if not valid_items:
            return
        excl_pids = list({it['personId'] for it in valid_items if it.get('personId')})
        entries = self._active_people_entries(with_centroids=False)
        n = len(valid_items)
        title = f'Reassign {fmt_num(n)} Selected Face(s) To...' if n > 1 else 'Reassign Face To...'
        sub = (
            f'Choose the correct person for all {fmt_num(n)} selected faces. Sorted by most photos on top.'
            if n > 1 else
            'Choose the correct person for this face. Sorted by most photos on top.'
        )
        pdlg = PersonPickerDialog(
            title, sub, entries,
            exclude_ids=excl_pids,
            source_vec=None,
            confirm_label=f'Assign {fmt_num(n)} Face(s) To Selected' if n > 1 else 'Assign To Selected',
            sort_by='count',
            parent=self
        )
        if pdlg.exec() != QDialog.DialogCode.Accepted or not pdlg.selected_pid:
            return
        self._reassign_faces_to_target(valid_items, pdlg.selected_pid)

    def _create_new_person_for_faces(self, items, initial_name=''):
        valid_items = [it for it in (items or []) if it['faceId'] in self.faces_by_id]
        if not valid_items:
            return
        nm = (initial_name or '').strip()
        if not nm:
            nm, ok = QInputDialog.getText(self, 'Create New Person', 'Enter name for the new person:')
            if not ok or not nm.strip():
                return
            nm = nm.strip()
        # If a person with the exact same name already exists, reassign directly to them
        for existing_pid, p in self.people_by_id.items():
            if (p.get('name') or '').strip().lower() == nm.lower():
                self._reassign_faces_to_target(valid_items, existing_pid)
                return
        now_ms = int(time.time() * 1000)
        cover_fid = valid_items[0]['faceId']
        new_pid = 'person_' + hashlib.md5(f'{cover_fid}_{nm}_{now_ms}'.encode('utf-8')).hexdigest()[:10]
        with get_db() as conn:
            conn.execute(
                'INSERT INTO people (personId, name, coverFaceId, categories, dob, ignored, createdAt) VALUES (?, ?, ?, "[]", "", 0, ?)',
                (new_pid, nm, cover_fid, now_ms)
            )
        self.people_by_id[new_pid] = {
            'personId': new_pid, 'name': nm, 'coverFaceId': cover_fid,
            'categories': [], 'dob': '', 'ignored': False, 'createdAt': now_ms
        }
        self.faces_by_person[new_pid] = []
        self._people_act_cache = None
        self._reassign_faces_to_target(valid_items, new_pid)

    def _reassign_faces_to_target(self, items, new_pid):
        if new_pid not in self.people_by_id:
            return
        seen = set()
        targets = []
        for it in (items or []):
            fid = it['faceId']
            if fid in seen:
                continue
            fc = self.faces_by_id.get(fid)
            if not fc or fc.get('personId') == new_pid:
                continue
            seen.add(fid)
            targets.append((fid, fc))
        if not targets:
            return

        lock_before = self._clone_people_face_lock()
        faces_before = [self._snapshot_face(fc) for _, fc in targets]
        db_rows = []
        for fid, fc in targets:
            old_pid = fc.get('personId')
            rej = sorted(set(fc.get('rejectedPids') or []) | ({old_pid} if old_pid else set()))
            fc['rejectedPids'] = rej
            db_rows.append((new_pid, json.dumps(rej), fid))
            old_list = self.faces_by_person.get(old_pid)
            if old_list and fid in old_list:
                old_list.remove(fid)
            fc['personId'] = new_pid
            fc['confirmed'] = True
            self.faces_by_person.setdefault(new_pid, []).append(fid)

        self.db_writer.enqueue([
            ('UPDATE faces SET personId = ?, confirmed = 1, rejectedPids = ? WHERE faceId = ?', db_rows, True)
        ])

        target_name = self.people_by_id[new_pid]['name']
        lbl = f'Reassigned {fmt_num(len(targets))} face(s) to "{target_name}"'
        self._push_people_undo(lbl, faces_before=faces_before, lock_before=lock_before)
        self.people_faces_view.clear_selection()
        if self.selected_people_pid:
            self._refresh_people_after_face_action(self.selected_people_pid)
        else:
            self._refresh_nav_badges()
            self._render_people_page(reset_scroll=False)
        self.statusBar().showMessage(f'{lbl}.', 4000)

    def _ignore_single_face(self, item):
        self._ignore_faces([item])

    def _ignore_faces(self, items):
        targets = []
        seen = set()
        for it in (items or []):
            fid = it['faceId']
            if fid in seen or fid not in self.faces_by_id:
                continue
            seen.add(fid)
            targets.append((fid, self.faces_by_id[fid]))
        if not targets:
            return
        lock_before = self._clone_people_face_lock()
        faces_before = [self._snapshot_face(fc) for _, fc in targets]
        with get_db() as conn:
            conn.executemany('UPDATE faces SET ignored = 1, personId = NULL WHERE faceId = ?', [(fid,) for fid, _ in targets])
        for fid, _ in targets:
            fc = self.faces_by_id.pop(fid, None)
            if fc:
                fl = self.faces_by_file.get(fc['fileId'])
                if fl and fid in fl:
                    fl.remove(fid)
                    if not fl:
                        self.faces_by_file.pop(fc['fileId'], None)
                old_list = self.faces_by_person.get(fc.get('personId'))
                if old_list and fid in old_list:
                    old_list.remove(fid)
        lbl = f'Ignored {fmt_num(len(targets))} face(s)'
        self._push_people_undo(lbl, faces_before=faces_before, lock_before=lock_before)
        self.people_faces_view.clear_selection()
        if self.selected_people_pid:
            self._refresh_people_after_face_action(self.selected_people_pid)
        else:
            self._refresh_nav_badges()
            self._render_people_page(reset_scroll=False)
        self.statusBar().showMessage(f'{lbl}.', 3000)

    def _set_people_filter(self, k):
        self.people_filter = k
        self.people_right_filter = 'suggested' if k == 'suggested' else 'all'
        self.refresh_view(reset_scroll=True)

    def _rename_person(self, pid):
        is_ign = pid in self.ignored_people_by_id
        p = self.ignored_people_by_id.get(pid) if is_ign else self.people_by_id.get(pid)
        if not p:
            return
        was_unnamed = p['name'].startswith('Person ') and p['name'][7:].isdigit()
        all_cats = self._all_people_categories()
        cat_counts = {
            c: sum(1 for pr in self.people_by_id.values() if c in pr.get('categories', []))
            for c in all_cats
        }
        dlg = RenamePersonDialog(
            p['name'], all_cats, cat_counts, p.get('categories', []), p.get('dob', ''), parent=self
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_nm, new_cats, new_dob = dlg.result_values()
        if not new_nm:
            return

        old_nm = p['name']
        old_cats = list(p.get('categories') or [])
        old_dob = (p.get('dob') or '').strip()
        if new_nm == old_nm and new_cats == old_cats and new_dob == old_dob:
            return

        people_before = [self._snapshot_person(p)]
        lock_before = self._clone_people_face_lock()
        p['name'] = new_nm
        p['categories'] = new_cats
        p['dob'] = new_dob
        is_now_named = not (p['name'].startswith('Person ') and p['name'][7:].isdigit())

        with get_db() as conn:
            conn.execute(
                'UPDATE people SET name = ?, categories = ?, dob = ? WHERE personId = ?',
                (p['name'], json.dumps(new_cats), new_dob, pid)
            )

        # If a DOB was set/changed on an active person, offer to remove any existing faces taken before that DOB
        faces_before = []
        created_pids = []
        removed_pre_dob = 0
        if new_dob and not is_ign and new_dob != old_dob:
            pre_fids = []
            for fid in list(self.faces_by_person.get(pid, ())):
                fc = self.faces_by_id.get(fid)
                if not fc:
                    continue
                rec = self.files_by_id.get(fc['fileId'])
                if rec and not rec['trashed'] and is_photo_before_dob(rec.get('dateTaken'), new_dob):
                    pre_fids.append(fid)
            if pre_fids:
                conf_pre = sum(1 for f in pre_fids if self.faces_by_id[f].get('confirmed', True))
                sug_pre = len(pre_fids) - conf_pre
                ans = QMessageBox.question(
                    self, 'Remove Pre-DOB Faces?',
                    f'Found {fmt_num(len(pre_fids))} existing face(s) for "{p["name"]}" in photos taken before {fmt_dob(new_dob)} '
                    f'({fmt_num(conf_pre)} confirmed, {fmt_num(sug_pre)} suggested).\n\n'
                    f'Remove those pre-DOB face(s) from "{p["name"]}" now? (You can Undo anytime.)',
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes
                )
                if ans == QMessageBox.StandardButton.Yes:
                    faces_before = [self._snapshot_face(self.faces_by_id[fid]) for fid in pre_fids]
                    max_num = 0
                    for pr in self.people_by_id.values():
                        nm_i = pr['name'] or ''
                        if nm_i.startswith('Person ') and nm_i[7:].isdigit():
                            max_num = max(max_num, int(nm_i[7:]))
                    now_ms = int(time.time() * 1000)
                    new_people_rows = []
                    upd_face_rows = []
                    old_list = self.faces_by_person.get(pid, [])
                    for fid in pre_fids:
                        fc = self.faces_by_id[fid]
                        rej = sorted(set(fc.get('rejectedPids') or []) | {pid})
                        fc['rejectedPids'] = rej
                        max_num += 1
                        new_pid = 'person_' + hashlib.md5(f'{fid}_{now_ms}_{max_num}'.encode('utf-8')).hexdigest()[:10]
                        un_name = f'Person {max_num}'
                        created_pids.append(new_pid)
                        new_people_rows.append((new_pid, un_name, fid, now_ms))
                        upd_face_rows.append((new_pid, json.dumps(rej), fid))
                        if fid in old_list:
                            old_list.remove(fid)
                        fc['personId'] = new_pid
                        fc['confirmed'] = True
                        self.people_by_id[new_pid] = {
                            'personId': new_pid, 'name': un_name, 'coverFaceId': fid,
                            'categories': [], 'dob': '', 'ignored': False, 'createdAt': now_ms
                        }
                        self.faces_by_person[new_pid] = [fid]
                    with get_db() as conn:
                        conn.executemany(
                            'INSERT INTO people (personId, name, coverFaceId, categories, ignored, createdAt) VALUES (?, ?, ?, "[]", 0, ?)',
                            new_people_rows
                        )
                        conn.executemany(
                            'UPDATE faces SET personId = ?, confirmed = 1, rejectedPids = ? WHERE faceId = ?',
                            upd_face_rows
                        )
                    removed_pre_dob = len(pre_fids)

        undo_lbl = f'Renamed "{old_nm}" → "{p["name"]}"' if new_nm != old_nm else f'Updated "{p["name"]}"'
        if removed_pre_dob:
            undo_lbl += f' & removed {fmt_num(removed_pre_dob)} pre-DOB face(s)'
        self._push_people_undo(
            undo_lbl,
            faces_before=faces_before,
            people_before=people_before,
            created_pids=created_pids,
            lock_before=lock_before
        )
        self.selected_people_pid = pid
        self._refresh_nav_badges()
        if self.current_view == 'people':
            self._render_people_page(reset_scroll=False)
        else:
            self.refresh_view()
        if was_unnamed and is_now_named and not is_ign:
            extra = f' · Removed {fmt_num(removed_pre_dob)} pre-DOB face(s).' if removed_pre_dob else ''
            self.statusBar().showMessage(f'Named "{p["name"]}".{extra} Click "? Suggest More" in the right header to find matching unnamed faces!', 6000)
        else:
            self.statusBar().showMessage(f'{undo_lbl}.', 4500)

    def _on_person_card_menu(self, global_pos, pid):
        is_ign = pid in self.ignored_people_by_id
        menu = QMenu(self)
        menu.addAction('Open in Timeline Grid', lambda: self.set_view('personDetail', person_id=pid))
        menu.addSeparator()
        if is_ign:
            menu.addAction('Restore Person', lambda: self._restore_people([pid]))
            menu.addAction('Rename...', lambda: self._rename_person(pid))
        else:
            menu.addAction('Rename...', lambda: self._rename_person(pid))
            menu.addAction('Merge Into...', lambda: self._open_merge_into_dialog([pid]))
            menu.addAction('Categories...', lambda: self._open_people_categories_dialog([pid]))
            menu.addAction('Find Suggestions...', lambda: self.start_face_suggest(target_pid=pid))
            menu.addSeparator()
            menu.addAction('Ignore Cluster', lambda: self._ignore_people([pid]))
        menu.exec(global_pos)

    def _open_merge_into_dialog(self, source_ids):
        source_ids = [p for p in source_ids if p in self.people_by_id]
        if not source_ids:
            return
        # Fast open: reuse cached active people entries without N separate SQLite embedding queries
        entries = getattr(self, '_people_act_cache', None) or self._active_people_entries(with_centroids=False)
        src_vec = None
        if len(source_ids) == 1:
            title = f'Merge "{self.people_by_id[source_ids[0]]["name"]}" Into...'
        else:
            title = f'Merge {len(source_ids)} Selected People Into...'
        dlg = PersonPickerDialog(
            title,
            'Sorted by most photos on top. Unnamed clusters are hidden by default (click "All" to show them).',
            entries,
            exclude_ids=source_ids,
            source_vec=src_vec,
            confirm_label='Merge Into Selected',
            sort_by='count',
            parent=self
        )
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_pid:
            self._merge_people_into(source_ids, dlg.selected_pid)

    def _merge_people_into(self, source_ids, target_id, new_name=None):
        if target_id not in self.people_by_id:
            return
        others = [p for p in set(source_ids) if p != target_id and p in self.people_by_id]
        if not others:
            return
        target = self.people_by_id[target_id]
        lock_before = self._clone_people_face_lock()
        people_before = [self._snapshot_person(target)] + [self._snapshot_person(self.people_by_id[oid]) for oid in others]
        faces_before = [
            self._snapshot_face(self.faces_by_id[fid])
            for oid in others for fid in self.faces_by_person.get(oid, ())
            if fid in self.faces_by_id
        ]
        merged_cats = set(target.get('categories', []))
        final_dob = (target.get('dob') or '').strip()
        for oid in others:
            merged_cats.update(self.people_by_id[oid].get('categories', []))
            if not final_dob and (self.people_by_id[oid].get('dob') or '').strip():
                final_dob = (self.people_by_id[oid].get('dob') or '').strip()
        final_name = (new_name or '').strip() or target['name']

        with get_db() as conn:
            conn.execute(
                'UPDATE people SET name = ?, categories = ?, dob = ? WHERE personId = ?',
                (final_name, json.dumps(sorted(merged_cats)), final_dob, target_id)
            )
            for oid in others:
                conn.execute('UPDATE faces SET personId = ?, confirmed = 1 WHERE personId = ?', (target_id, oid))
                conn.execute('DELETE FROM people WHERE personId = ?', (oid,))

        target['name'] = final_name
        target['categories'] = sorted(merged_cats)
        target['dob'] = final_dob
        t_list = self.faces_by_person.setdefault(target_id, [])
        for oid in others:
            self.people_by_id.pop(oid, None)
            moved_fids = self.faces_by_person.pop(oid, [])
            for fid in moved_fids:
                fc = self.faces_by_id.get(fid)
                if fc:
                    fc['personId'] = target_id
                    fc['confirmed'] = True
                if fid not in t_list:
                    t_list.append(fid)

        self._push_people_undo(
            f'Merged into "{final_name}"',
            faces_before=faces_before,
            people_before=people_before,
            lock_before=lock_before
        )
        self._people_face_lock = None
        self.selected_people_pid = target_id
        if self.current_view == 'personDetail' and self.active_person_id in others:
            self.active_person_id = target_id
        self._refresh_nav_badges()
        self.refresh_view(reset_scroll=False)
        self.statusBar().showMessage(f'Merged {len(others) + 1} people into "{final_name}".', 5000)

    def _ignore_people(self, pids):
        pids = [p for p in dict.fromkeys(pids) if p in self.people_by_id]
        if not pids:
            return


        lock_before = self._clone_people_face_lock()
        people_before = [self._snapshot_person(self.people_by_id[pid]) for pid in pids]
        faces_before = [
            self._snapshot_face(self.faces_by_id[fid])
            for pid in pids for fid in self.faces_by_person.get(pid, ())
            if fid in self.faces_by_id
        ]
        params = [(pid,) for pid in pids]
        self.db_writer.enqueue([
            ('UPDATE people SET ignored = 1 WHERE personId = ?', params, True),
            ('UPDATE faces SET ignored = 1 WHERE personId = ?', params, True),
        ])

        for pid in pids:
            p = self.people_by_id.pop(pid, None)
            if p:
                p['ignored'] = True
                self.ignored_people_by_id[pid] = p
            fids = self.faces_by_person.pop(pid, [])
            if fids:
                dest_list = self.ignored_faces_by_person.setdefault(pid, [])
                for fid in fids:
                    fc = self.faces_by_id.pop(fid, None)
                    if fc:
                        fc['ignored'] = True
                        self.ignored_faces_by_id[fid] = fc
                        dest_list.append(fid)
                        fl = self.faces_by_file.get(fc['fileId'])
                        if fl and fid in fl:
                            fl.remove(fid)
                            if not fl:
                                self.faces_by_file.pop(fc['fileId'], None)

        if self.selected_people_pid in pids:
            self.selected_people_pid = None
        if self.current_view == 'personDetail':
            self.current_view = 'people'
        self._refresh_nav_badges()
        self.refresh_view(reset_scroll=False)
        lbl = self.ignored_people_by_id[pids[0]]['name'] if len(pids) == 1 else f'{len(pids)} people'
        self._push_people_undo(f'Ignored "{lbl}"', faces_before=faces_before, people_before=people_before, lock_before=lock_before)
        self.statusBar().showMessage(f'Ignored "{lbl}" — view or restore anytime under Ignored.', 4500)

    def _restore_people(self, pids):
        pids = [p for p in dict.fromkeys(pids) if p in self.ignored_people_by_id]
        if not pids:
            return

        lock_before = self._clone_people_face_lock()
        people_before = [self._snapshot_person(self.ignored_people_by_id[pid]) for pid in pids]
        faces_before = [
            self._snapshot_face(self.ignored_faces_by_id[fid])
            for pid in pids for fid in self.ignored_faces_by_person.get(pid, ())
            if fid in self.ignored_faces_by_id
        ]
        params = [(pid,) for pid in pids]
        self.db_writer.enqueue([
            ('UPDATE people SET ignored = 0 WHERE personId = ?', params, True),
            ('UPDATE faces SET ignored = 0 WHERE personId = ?', params, True),
        ])

        for pid in pids:
            p = self.ignored_people_by_id.pop(pid, None)
            if p:
                p['ignored'] = False
                self.people_by_id[pid] = p
            fids = self.ignored_faces_by_person.pop(pid, [])
            if fids:
                dest_list = self.faces_by_person.setdefault(pid, [])
                for fid in fids:
                    fc = self.ignored_faces_by_id.pop(fid, None)
                    if fc:
                        fc['ignored'] = False
                        self.faces_by_id[fid] = fc
                        dest_list.append(fid)
                        fl = self.faces_by_file.setdefault(fc['fileId'], [])
                        if fid not in fl:
                            fl.append(fid)

        if self.selected_people_pid in pids and self.people_filter == 'ignored':
            self.selected_people_pid = None
        self._refresh_nav_badges()
        self.refresh_view(reset_scroll=False)
        lbl = self.people_by_id[pids[0]]['name'] if len(pids) == 1 else f'{len(pids)} people'
        self._push_people_undo(f'Restored "{lbl}"', faces_before=faces_before, people_before=people_before, lock_before=lock_before)
        self.statusBar().showMessage(f'Restored "{lbl}" back to People.', 4500)

    def _render_places_page(self):
        self.lbl_view_title.setText('Places')
        sub = f'Offline GeoNames ready ({fmt_num(GEO_INDEX.city_count)} cities)' if GEO_INDEX.is_loaded() else 'Download offline GeoNames cities DB to resolve EXIF GPS'
        self.lbl_view_sub.setText(sub)

        for grp_k, grp_lbl in [('city', 'Cities'), ('state', 'States'), ('country', 'Countries'), ('map', '🗺 Map')]:
            b = QPushButton(grp_lbl)
            b.setObjectName('chipBtn')
            b.setProperty('active', 'true' if self.place_group_by == grp_k else 'false')
            b.clicked.connect(lambda _=False, k=grp_k: self._set_place_group(k))
            self.hdr_actions.addWidget(b)

        b_dl_map = QPushButton('⬇ Offline Map')
        b_dl_map.setObjectName('tonalBtn')
        b_dl_map.setToolTip('Download map tiles for all areas where your GPS photos were taken')
        b_dl_map.clicked.connect(self.start_offline_map_download)
        self.hdr_actions.addWidget(b_dl_map)

        b_geo = QPushButton('Scan EXIF Places' if GEO_INDEX.is_loaded() else 'Download Cities DB & Scan')
        b_geo.setObjectName('primaryBtn')
        b_geo.clicked.connect(lambda: self.start_place_scan(download_geo=not GEO_INDEX.is_loaded()))
        self.hdr_actions.addWidget(b_geo)

        if self.place_group_by == 'map':
            clusters_map = {}
            for f in self.active_files():
                lat, lon = f.get('lat'), f.get('lon')
                if lat is None or lon is None:
                    continue
                city = f.get('placeCity') or ''
                key = f'city:{city}' if city else f'gps:{lat:.2f},{lon:.2f}'
                cl = clusters_map.get(key)
                if not cl:
                    lbl = ', '.join(x for x in (city, f.get('placeState'), f.get('placeCountry')) if x) or f'{lat:.4f}, {lon:.4f}'
                    cl = {'key': key, 'city': city, 'label': lbl, 'lat_sum': 0.0, 'lon_sum': 0.0, 'photos': []}
                    clusters_map[key] = cl
                cl['lat_sum'] += lat
                cl['lon_sum'] += lon
                cl['photos'].append(f)

            clusters = []
            for cl in clusters_map.values():
                n = len(cl['photos'])
                cl['lat'] = cl['lat_sum'] / n
                cl['lon'] = cl['lon_sum'] / n
                clusters.append(cl)

            if not clusters:
                self.page_layout.addWidget(QLabel("No GPS-tagged photos found yet. Click 'Scan EXIF Places' to read GPS coordinates from your photos."))
                self.page_layout.addStretch(1)
                return

            map_w = PlacesMapWidget(clusters, dark_mode=self.dark_theme)
            map_w.setMinimumHeight(max(480, self.height() - 180))
            map_w.cluster_clicked.connect(self._on_map_cluster_clicked)
            self.page_layout.addWidget(map_w, 1)
            return

        groups = {}
        for f in self.active_files():
            if not f.get('placeCity'):
                continue
            cname = country_full_name(f.get('placeCountry') or '')
            if self.place_group_by == 'country':
                k = cname or 'Unknown'
            elif self.place_group_by == 'state':
                st_nm = f.get('placeState') or ''
                k = f'{st_nm}, {cname}' if (st_nm and cname) else (st_nm or cname or 'Unknown')
            else:
                k = f['placeCity']
            groups.setdefault(k, []).append(f)

        if not groups:
            self.page_layout.addWidget(QLabel("No GPS places resolved yet. Click 'Download Cities DB & Scan' to resolve EXIF GPS coordinates offline."))
            self.page_layout.addStretch(1)
            return

        specs = []
        for k, flist in sorted(groups.items(), key=lambda x: (-len(x[1]), x[0])):
            sample_sub = f'{fmt_num(len(flist))} photo(s)'
            if self.place_group_by == 'city':
                st_nm = flist[0].get('placeState') or ''
                c_nm = country_full_name(flist[0].get('placeCountry') or '')
                extra = ', '.join(x for x in (st_nm, c_nm) if x)
                if extra:
                    sample_sub += f' · {extra}'
            specs.append((
                k, sample_sub, [f['id'] for f in flist[:4]],
                lambda key=k: self.set_view('placeDetail', place_key=key)
            ))
        self._add_collage_card_grid(specs)
        self.page_layout.addStretch(1)

    def _on_map_cluster_clicked(self, cl):
        dlg = QDialog(self)
        dlg.setWindowTitle(cl['label'])
        dlg.resize(400, 290)
        vl = QVBoxLayout(dlg)
        vl.setSpacing(10)
        vl.addWidget(QLabel(f'<b style="font-size:15px;">📍 {cl["label"]}</b>'))
        vl.addWidget(QLabel(f'<span style="color:#98a2b3;">{fmt_num(len(cl["photos"]))} photo(s) · {cl["lat"]:.4f}, {cl["lon"]:.4f}</span>'))

        strip = QHBoxLayout()
        for rec in cl['photos'][:4]:
            lbl = QLabel()
            lbl.setFixedSize(82, 82)
            tp = thumb_path_for(rec['id'])
            if os.path.exists(tp):
                pm = QPixmap(tp).scaled(82, 82, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
                lbl.setPixmap(pm)
            lbl.setStyleSheet('border-radius: 6px; background: #1f242e;')
            strip.addWidget(lbl)
        strip.addStretch(1)
        vl.addLayout(strip)

        btn_row = QHBoxLayout()
        b_open = QPushButton(f'Open All {fmt_num(len(cl["photos"]))} Photo(s)')
        b_open.setObjectName('primaryBtn')
        def _open_cluster():
            dlg.accept()
            if cl.get('city'):
                self.place_group_by = 'city'
                self.set_view('placeDetail', place_key=cl['city'])
            else:
                self.open_inline_viewer(list(cl['photos']), 0, back_label='Places')
        b_open.clicked.connect(_open_cluster)
        b_close = QPushButton('Close')
        b_close.clicked.connect(dlg.reject)
        btn_row.addStretch(1)
        btn_row.addWidget(b_close)
        btn_row.addWidget(b_open)
        vl.addLayout(btn_row)
        dlg.exec()

    def _set_place_group(self, k):
        self.place_group_by = k
        self.refresh_view()

    def _rename_city(self, old_city):
        new_city, ok = QInputDialog.getText(self, 'Rename / Merge City', f'Merge or rename "{old_city}" to:', text=old_city)
        if not ok or not new_city.strip() or new_city.strip() == old_city:
            return
        with get_db() as conn:
            conn.execute('UPDATE files SET placeCity = ? WHERE placeCity = ?', (new_city.strip(), old_city))
        self.active_place_key = new_city.strip()
        self.load_from_db()


    def _render_progress_page(self):
        self._progress_widgets.clear()
        running_cnt = sum(1 for t in self.tasks_state.values() if t.get('status') == 'running')
        self.lbl_view_title.setText('In Progress')
        self.lbl_view_sub.setText(
            f'{running_cnt} active action(s)' if running_cnt else 'No active background tasks'
        )

        if running_cnt:
            b_stop_all = QPushButton('Stop All')
            b_stop_all.setObjectName('dangerBtn')
            b_stop_all.clicked.connect(self.cancel_active_tasks)
            self.hdr_actions.addWidget(b_stop_all)

        if any(t.get('status') != 'running' for t in self.tasks_state.values()):
            b_clr = QPushButton('Clear Completed')
            b_clr.clicked.connect(self._clear_completed_tasks)
            self.hdr_actions.addWidget(b_clr)

        if not self.tasks_state:
            empty = QFrame()
            empty.setObjectName('card')
            el = QVBoxLayout(empty)
            el.setContentsMargins(20, 20, 20, 20)
            el.setSpacing(6)
            el.addWidget(QLabel('<b style="font-size:14px;">All caught up</b>'))
            el.addWidget(QLabel('<span style="color:#98a2b3;">Folder scans, thumbnail caching, Face AI, Things AI, Docs & IDs, OCR, Places, and Duplicate scans will each appear here as separate live cards with image previews and ETAs.</span>'))
            self.page_layout.addWidget(empty)
            self.page_layout.addStretch(1)
            return

        # Sort: running first, then most recently updated
        ordered = sorted(
            self.tasks_state.items(),
            key=lambda kv: (0 if kv[1].get('status') == 'running' else 1, -(kv[1].get('updated_at') or 0))
        )
        for key, st in ordered:
            card = QFrame()
            card.setObjectName('card')
            hl = QHBoxLayout(card)
            hl.setContentsMargins(18, 16, 18, 16)
            hl.setSpacing(18)

            thumb = QLabel()
            thumb.setFixedSize(136, 136)
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            thumb.setStyleSheet('border-radius: 10px; background: #1f242e; color: #98a2b3; font-size: 18px;')
            hl.addWidget(thumb)

            mid = QVBoxLayout()
            mid.setSpacing(8)
            top_r = QHBoxLayout()
            lbl_t = QLabel()
            lbl_t.setStyleSheet('font-weight: 700; font-size: 16.5px;')
            lbl_badge = QLabel()
            lbl_badge.setStyleSheet('font-size: 12px; font-weight: 600; padding: 3px 10px; border-radius: 10px;')
            top_r.addWidget(lbl_t)
            top_r.addWidget(lbl_badge)
            top_r.addStretch(1)
            lbl_eta = QLabel()
            lbl_eta.setStyleSheet('color: #98a2b3; font-size: 13px; font-weight: 500;')
            top_r.addWidget(lbl_eta)
            mid.addLayout(top_r)

            prog = QProgressBar()
            prog.setFixedHeight(11)
            prog.setTextVisible(False)
            mid.addWidget(prog)

            lbl_det = QLabel()
            lbl_det.setStyleSheet('color: #c5ccd8; font-size: 13.5px;')
            lbl_det.setWordWrap(True)
            mid.addWidget(lbl_det)
            hl.addLayout(mid, 1)

            btn_act = QPushButton('Stop')
            btn_act.setFixedWidth(84)
            btn_act.clicked.connect(lambda _=False, k=key: self._on_progress_card_btn(k))
            hl.addWidget(btn_act, 0, Qt.AlignmentFlag.AlignVCenter)

            self._progress_widgets[key] = {
                'thumb': thumb, 'title': lbl_t, 'badge': lbl_badge,
                'eta': lbl_eta, 'prog': prog, 'detail': lbl_det, 'btn': btn_act
            }
            self._sync_progress_card(key)
            self.page_layout.addWidget(card)

        self.page_layout.addStretch(1)

    def _sync_progress_card(self, key):
        w = self._progress_widgets.get(key)
        st = self.tasks_state.get(key)
        if not w or not st:
            return
        w['title'].setText(st.get('title') or key)
        status = st.get('status', 'running')
        done, total = st.get('done', 0), st.get('total', 0)

        if status == 'running':
            w['badge'].setText('Running')
            w['badge'].setStyleSheet('font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 9px; background: rgba(99,145,255,0.18); color: #6391ff;')
            w['btn'].setText('Stop')
            w['btn'].setObjectName('dangerBtn')
            if total > 0:
                pct = min(100, int((done / total) * 100))
                w['prog'].setRange(0, total)
                w['prog'].setValue(done)
                elapsed = max(0.1, time.monotonic() - (st.get('started_at') or time.monotonic()))
                rate = done / elapsed if done > 0 else 0.0
                eta_s = (total - done) / rate if (rate > 0.01 and done >= 2) else None
                eta_txt = f' · ETA {fmt_eta(eta_s)}' if eta_s is not None else ''
                w['eta'].setText(f'{pct}% · {fmt_eta(elapsed)} elapsed{eta_txt}')
            else:
                w['prog'].setRange(0, 0)
                w['eta'].setText('Working...')
        elif status == 'stopped':
            w['badge'].setText('Stopped')
            w['badge'].setStyleSheet('font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 9px; background: rgba(245,176,65,0.18); color: #f5b041;')
            w['prog'].setRange(0, max(1, total))
            w['prog'].setValue(min(done, max(1, total)))
            w['eta'].setText('Stopped')
            w['btn'].setText('Dismiss')
            w['btn'].setObjectName('')
        else:
            w['badge'].setText('Completed')
            w['badge'].setStyleSheet('font-size: 11px; font-weight: 600; padding: 2px 8px; border-radius: 9px; background: rgba(62,207,142,0.18); color: #3ecf8e;')
            w['prog'].setRange(0, 100)
            w['prog'].setValue(100)
            w['eta'].setText('100%')
            w['btn'].setText('Dismiss')
            w['btn'].setObjectName('')

        w['btn'].style().unpolish(w['btn'])
        w['btn'].style().polish(w['btn'])
        w['detail'].setText(st.get('detail') or '')

        tp = st.get('thumb_path') or ''
        if tp and os.path.exists(tp):
            pm = QPixmap(tp)
            if not pm.isNull():
                w['thumb'].setPixmap(pm.scaled(136, 136, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
        elif w['thumb'].pixmap() is None or w['thumb'].pixmap().isNull():
            w['thumb'].setText('⏳' if status == 'running' else ('✓' if status == 'done' else '■'))

    def _on_progress_card_btn(self, key):
        st = self.tasks_state.get(key)
        if not st:
            return
        if st.get('status') == 'running':
            wmap = {
                'scan': self.scan_worker, 'thumbs': self.pregen_worker, 'faces': self.face_worker, 'suggest': self.suggest_worker,
                'things': self.things_worker, 'docs': self.doc_worker, 'ocr': self.ocr_worker,
                'places': self.place_worker, 'map': self.map_worker, 'dups': self.dup_worker
            }
            w = wmap.get(key)
            if w and w.isRunning():
                w.cancel()
        else:
            self.tasks_state.pop(key, None)
            self.refresh_view()

    def _clear_completed_tasks(self):
        for k in [k for k, v in self.tasks_state.items() if v.get('status') != 'running']:
            self.tasks_state.pop(k, None)
        self.refresh_view()

    def _render_folders_page(self):
        self.lbl_view_title.setText('Folders & Sources')
        self.lbl_view_sub.setText(f'{fmt_num(len(self.roots_by_id))} source folder(s) · Hover a card for actions')
        b_add = QPushButton('+ Add Folder')
        b_add.setObjectName('primaryBtn')
        b_add.clicked.connect(self.add_folder)
        self.hdr_actions.addWidget(b_add)

        if not self.roots_by_id:
            self.page_layout.addWidget(QLabel("No folders added yet. Click '+ Add Folder' to index your local photos or external drive."))
            self.page_layout.addStretch(1)
            return

        active = self.active_files()
        by_root = {}
        for f in active:
            by_root.setdefault(f['rootId'], []).append(f)

        wrap = QWidget()
        grid = QGridLayout(wrap)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(14)
        card_w = 310
        cols = max(1, (self.width() - 290) // (card_w + 14))

        for idx, r in enumerate(self.roots_by_id.values()):
            rid = r['rootId']
            files = by_root.get(rid, [])
            vids = sum(1 for f in files if f['type'] == 'video')
            sz = sum(f.get('size') or 0 for f in files)
            fids = [f['id'] for f in files[:4]]

            sel_subs = r.get('selectedSubfolders')
            if sel_subs is None:
                sub_summary = 'All subfolders'
            elif len(sel_subs) == 0:
                sub_summary = '0 subfolders loaded'
            else:
                if r['status'] == 'connected':
                    all_sfs, d_cnt = list_first_level_subfolders(r['path'])
                    tot_slots = len(all_sfs) + (1 if d_cnt > 0 else 0)
                    sub_summary = f'{fmt_num(len(sel_subs))} / {fmt_num(max(tot_slots, len(sel_subs)))} subfolders'
                else:
                    sub_summary = f'{fmt_num(len(sel_subs))} subfolder(s)'

            card = ClickableCard()
            card.setFixedWidth(card_w)
            card.clicked.connect(lambda x=rid: self._filter_by_root(x))

            vl = QVBoxLayout(card)
            vl.setContentsMargins(0, 0, 0, 12)
            vl.setSpacing(6)

            cov = QLabel()
            cov.setFixedSize(card_w - 2, 152)
            self.collage_cache.bind(cov, fids, card_w - 2, 152)
            cov.setStyleSheet('border-top-left-radius: 9px; border-top-right-radius: 9px;')
            vl.addWidget(cov)

            dot_col = '#3ecf8e' if r['status'] == 'connected' else '#f06565'
            st_lbl = 'Connected' if r['status'] == 'connected' else 'Offline'
            title_row = QHBoxLayout()
            title_row.setContentsMargins(12, 2, 12, 0)
            l_nm = QLabel(f'<b style="font-size:14.5px;">{r["name"]}</b>')
            l_st = QLabel(f'<span style="color:{dot_col};font-weight:600;font-size:11.5px;">● {st_lbl}</span>')
            title_row.addWidget(l_nm, 1)
            title_row.addWidget(l_st)
            vl.addLayout(title_row)

            l_path = QLabel(r['path'])
            l_path.setStyleSheet('color:#98a2b3;font-size:11.5px;padding:0 12px;')
            l_path.setToolTip(r['path'])
            fm_p = QFontMetrics(l_path.font())
            l_path.setText(fm_p.elidedText(r['path'], Qt.TextElideMode.ElideMiddle, card_w - 24))
            vl.addWidget(l_path)

            l_meta = QLabel(f'{fmt_num(len(files))} items ({fmt_num(vids)} vid) · {fmt_bytes(sz)} · {sub_summary}')
            l_meta.setStyleSheet('color:#c5ccd8;font-size:11.5px;padding:0 12px;')
            vl.addWidget(l_meta)

            l_scan = QLabel(f'Last scan: {fmt_datetime(r.get("lastScannedAt"))}')
            l_scan.setStyleSheet('color:#7d8798;font-size:11px;padding:0 12px;')
            vl.addWidget(l_scan)

            # Hover-only action bar (hidden until hovering the card)
            act_wrap = QWidget()
            act_wrap.setVisible(False)
            act_wrap.setStyleSheet('background: transparent;')
            act_grid = QGridLayout(act_wrap)
            act_grid.setContentsMargins(10, 4, 10, 0)
            act_grid.setSpacing(5)

            load_primary = (sel_subs is not None and len(sel_subs) == 0)
            btn_specs = [
                ('Subfolders', lambda _=False, x=rid: self.open_folder_load_dialog(root_id=x), 'primaryBtn' if load_primary else 'tonalBtn'),
                ('Scan', lambda _=False, x=rid: self._scan_single_root(x), '' if load_primary else 'primaryBtn'),
                ('Timeline', lambda _=False, x=rid: self._filter_by_root(x), ''),
                ('Explorer', lambda _=False, p=r['path']: open_in_explorer(p), ''),
                ('Relink', lambda _=False, x=rid: self._relink_folder(x), ''),
                ('Remove', lambda _=False, x=rid: self._remove_folder(x), 'dangerBtn'),
            ]
            for b_i, (lbl, fn, obj) in enumerate(btn_specs):
                b = QPushButton(lbl)
                b.setFixedHeight(26)
                b.setStyleSheet('font-size:11px;padding:0 6px;')
                if obj:
                    b.setObjectName(obj)
                b.clicked.connect(fn)
                act_grid.addWidget(b, b_i // 3, b_i % 3)
            vl.addWidget(act_wrap)

            # Keep card height steady by hiding spacer only when hovered
            spacer = QFrame()
            spacer.setFixedHeight(61)
            spacer.setStyleSheet('background: transparent;')
            vl.addWidget(spacer)

            def _on_hover(is_hov, aw=act_wrap, sp=spacer):
                aw.setVisible(is_hov)
                sp.setVisible(not is_hov)

            card.hover_changed.connect(_on_hover)
            grid.addWidget(card, idx // cols, idx % cols, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        grid.setColumnStretch(cols, 1)
        self.page_layout.addWidget(wrap)
        self.page_layout.addStretch(1)

    def _render_duplicates_page(self):
        self.lbl_view_title.setText('Duplicates')
        b_run = QPushButton('Find Duplicates')
        b_run.setObjectName('primaryBtn')
        b_run.clicked.connect(self.start_duplicate_scan)
        self.hdr_actions.addWidget(b_run)

        if self.dup_groups is None:
            self.lbl_view_sub.setText('Exact size + SHA-256 comparison across all connected folders')
            self.page_layout.addWidget(QLabel("Click 'Find Duplicates' to scan for exact duplicate files."))
            self.page_layout.addStretch(1)
            return

        wasted = sum(g['size'] * (len(g['list']) - 1) for g in self.dup_groups)
        self.lbl_view_sub.setText(f'{fmt_num(len(self.dup_groups))} group(s) · {fmt_bytes(wasted)} reclaimable')

        if self.dup_groups:
            b_all = QPushButton('Trash All Extras')
            b_all.setObjectName('dangerBtn')
            b_all.clicked.connect(self._trash_all_dups)
            self.hdr_actions.addWidget(b_all)
        else:
            self.page_layout.addWidget(QLabel('No exact duplicates found.'))
            self.page_layout.addStretch(1)
            return

        for g in self.dup_groups[:150]:
            card = QFrame()
            card.setObjectName('card')
            vl = QVBoxLayout(card)
            vl.setContentsMargins(14, 10, 14, 10)
            top = QHBoxLayout()
            top.addWidget(QLabel(f'<b>{len(g["list"])} identical copies · {fmt_bytes(g["size"])} each</b>'), 1)
            b_tr = QPushButton(f'Trash Extras ({len(g["list"]) - 1})')
            b_tr.setObjectName('dangerBtn')
            b_tr.clicked.connect(lambda _=False, grp=g: self._trash_dup_group(grp))
            top.addWidget(b_tr)
            vl.addLayout(top)
            for i, rec in enumerate(g['list']):
                rname = self.roots_by_id.get(rec['rootId'], {}).get('name', '')
                tag = '<span style="color:#3ecf8e;font-weight:700;">KEEP</span>' if i == 0 else '<span style="color:#f5b041;">EXTRA</span>'
                vl.addWidget(QLabel(f'{tag} &nbsp; {rec["name"]} &nbsp; <span style="color:#98a2b3;">({rname} / {rec["folder"]})</span>'))
            self.page_layout.addWidget(card)
        self.page_layout.addStretch(1)

    def _render_trash_page(self):
        trashed = self._query_files_sql('trashed = 1')
        self.lbl_view_title.setText('Trash (_Trash)')
        self.lbl_view_sub.setText(f'{fmt_num(len(trashed))} item(s)')

        if not trashed:
            self.page_layout.addWidget(QLabel("Trash is empty. Deleted files are safely moved into each source folder's _Trash/ directory."))
            self.page_layout.addStretch(1)
            return

        b_all = QPushButton('Restore All')
        b_all.setObjectName('primaryBtn')
        b_all.clicked.connect(lambda: self.restore_from_trash(trashed))
        self.hdr_actions.addWidget(b_all)

        tbl = QTableWidget(len(trashed), 6)
        tbl.setHorizontalHeaderLabels(['Preview', 'File', 'Source', 'Original Folder', 'Size', ''])
        tbl.verticalHeader().setVisible(False)
        tbl.setColumnWidth(0, 76)
        tbl.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tbl.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        tbl.cellDoubleClicked.connect(lambda r, _c, items=list(trashed): self.open_inline_viewer(items, r, back_label='Trash'))
        for row, rec in enumerate(trashed):
            tbl.setRowHeight(row, 70)
            thumb_lbl = QLabel()
            thumb_lbl.setFixedSize(62, 62)
            thumb_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            thumb_lbl.setStyleSheet('border-radius: 6px; background: #1f242e;')
            tpath = thumb_path_for(rec['id'])
            if not os.path.exists(tpath):
                tpath = ensure_thumb_file(rec['id'], self.full_path_for(rec)) or ''
            if tpath and os.path.exists(tpath):
                pm = QPixmap(tpath)
                if not pm.isNull():
                    thumb_lbl.setPixmap(pm.scaled(62, 62, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation))
            else:
                thumb_lbl.setText('▶' if rec['type'] == 'video' else rec['ext'].upper())
            tw = QWidget()
            tl = QHBoxLayout(tw)
            tl.setContentsMargins(6, 4, 6, 4)
            tl.addWidget(thumb_lbl)
            tbl.setCellWidget(row, 0, tw)

            rname = self.roots_by_id.get(rec['rootId'], {}).get('name', '')
            tbl.setItem(row, 1, QTableWidgetItem(rec['name']))
            tbl.setItem(row, 2, QTableWidgetItem(rname))
            tbl.setItem(row, 3, QTableWidgetItem(rec['folder']))
            tbl.setItem(row, 4, QTableWidgetItem(fmt_bytes(rec['size'])))
            btn = QPushButton('Restore')
            btn.clicked.connect(lambda _=False, r=rec: self.restore_from_trash([r]))
            tbl.setCellWidget(row, 5, btn)
        self.page_layout.addWidget(tbl, 1)

    def _dir_stats(self, folder):
        cnt, total = 0, 0
        if os.path.isdir(folder):
            for root, _, files in os.walk(folder):
                for fn in files:
                    cnt += 1
                    try:
                        total += os.path.getsize(os.path.join(root, fn))
                    except OSError:
                        pass
        return cnt, total

    def _render_settings_page(self):
        self.lbl_view_title.setText('Settings & Backup')
        self.lbl_view_sub.setText('Offline AI models, GeoNames cities DB, cache storage & JSON backup')

        db_sz = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0
        th_cnt, th_sz = self._dir_stats(THUMB_DIR)
        fc_cnt, fc_sz = self._dir_stats(FACE_DIR)
        md_cnt, md_sz = self._dir_stats(MODEL_DIR)
        mp_cnt, mp_sz = self._dir_stats(MAP_TILE_DIR)
        geo_sz = os.path.getsize(CITIES_PATH) if os.path.exists(CITIES_PATH) else 0

        # 1. Appearance Card
        c_app = QFrame()
        c_app.setObjectName('card')
        la = QVBoxLayout(c_app)
        la.setContentsMargins(16, 14, 16, 14)
        la.setSpacing(10)
        la.addWidget(QLabel('<b style="font-size:15px;">Appearance</b>'))
        r_app = QHBoxLayout()
        b_th = QPushButton('Switch to Light Theme' if self.dark_theme else 'Switch to Dark Theme')
        b_th.clicked.connect(lambda: (self._apply_theme(not self.dark_theme), self.refresh_view()))
        r_app.addWidget(b_th)
        r_app.addWidget(QLabel('Default Tile Size:'))
        sl_sz = QSlider(Qt.Orientation.Horizontal)
        sl_sz.setRange(100, 260)
        sl_sz.setValue(self.grid_view.tile_size)
        sl_sz.setFixedWidth(140)
        l_sz = QLabel(f'{self.grid_view.tile_size}px')
        def _save_tile_sz(v):
            l_sz.setText(f'{v}px')
            self.slider_zoom.setValue(v)
            with get_db() as conn:
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('tileSize', str(v)))
        sl_sz.valueChanged.connect(_save_tile_sz)
        r_app.addWidget(sl_sz)
        r_app.addWidget(l_sz)
        r_app.addStretch(1)
        la.addLayout(r_app)
        self.page_layout.addWidget(c_app)

        # 1b. Performance & 1 TB Library Controls Card
        c_perf = QFrame()
        c_perf.setObjectName('card')
        lp = QVBoxLayout(c_perf)
        lp.setContentsMargins(16, 14, 16, 14)
        lp.setSpacing(10)
        lp.addWidget(QLabel('<b style="font-size:15px;">Performance & Large Library (1 TB) Controls</b>'))
        lp.addWidget(QLabel('<span style="color:#98a2b3;">Keep spinning hard drives cool and responsive by serializing reads, scoping AI scans to subfolders, and capping batch sizes per run.</span>'))

        r_hdd = QHBoxLayout()
        b_hdd = QPushButton('HDD-Friendly Reader Mode (1 thread): ON' if self.hdd_mode else 'HDD-Friendly Reader Mode (1 thread): OFF')
        b_hdd.setObjectName('tonalBtn' if self.hdd_mode else '')
        def _toggle_hdd():
            self.hdd_mode = not self.hdd_mode
            set_hdd_mode(self.hdd_mode)
            self.thumb_cache.set_hdd_mode(self.hdd_mode)
            with get_db() as conn:
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('hddMode', '1' if self.hdd_mode else '0'))
            self.refresh_view()
        b_hdd.clicked.connect(_toggle_hdd)
        r_hdd.addWidget(b_hdd)

        b_ocr_docs = QPushButton('OCR Docs/Screenshots/PDFs Only: ON' if self.ocr_docs_only else 'OCR Docs/Screenshots/PDFs Only: OFF (All Photos)')
        b_ocr_docs.setObjectName('tonalBtn' if self.ocr_docs_only else '')
        def _toggle_ocr_docs():
            self.ocr_docs_only = not self.ocr_docs_only
            with get_db() as conn:
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('ocrDocsOnly', '1' if self.ocr_docs_only else '0'))
            self.refresh_view()
        b_ocr_docs.clicked.connect(_toggle_ocr_docs)
        r_hdd.addWidget(b_ocr_docs)
        r_hdd.addStretch(1)
        lp.addLayout(r_hdd)

        r_scope = QHBoxLayout()
        r_scope.addWidget(QLabel('AI Scope Source:'))
        cmb_sc_root = QComboBox()
        cmb_sc_root.addItem('All folders', 'all')
        for r in self.roots_by_id.values():
            cmb_sc_root.addItem(r['name'], r['rootId'])
        cmb_sc_root.setCurrentIndex(max(0, cmb_sc_root.findData(self.ai_scope_root)))
        def _save_sc_root():
            self.ai_scope_root = cmb_sc_root.currentData() or 'all'
            with get_db() as conn:
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('aiScopeRoot', self.ai_scope_root))
        cmb_sc_root.currentIndexChanged.connect(_save_sc_root)
        r_scope.addWidget(cmb_sc_root)

        r_scope.addWidget(QLabel('Subfolder:'))
        inp_sub = QLineEdit(self.ai_scope_subfolder)
        inp_sub.setPlaceholderText('e.g. 2025/Vacation (blank = all)')
        inp_sub.setMinimumWidth(210)
        def _save_sc_sub():
            self.ai_scope_subfolder = inp_sub.text().strip().replace('\\', '/').strip('/')
            with get_db() as conn:
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('aiScopeSubfolder', self.ai_scope_subfolder))
        inp_sub.editingFinished.connect(_save_sc_sub)
        r_scope.addWidget(inp_sub, 1)

        b_pick_sub = QPushButton('Pick...')
        def _pick_sub():
            base_r = self.roots_by_id.get(self.ai_scope_root) if self.ai_scope_root != 'all' else None
            start_dir = base_r['path'] if base_r and os.path.isdir(base_r['path']) else ''
            chosen = QFileDialog.getExistingDirectory(self, 'Choose Subfolder for AI Scans', start_dir)
            if not chosen:
                return
            chosen = os.path.normpath(chosen)
            matched = False
            for rid, rinfo in self.roots_by_id.items():
                rp = os.path.normpath(rinfo['path'])
                if chosen.lower() == rp.lower():
                    self.ai_scope_root = rid
                    self.ai_scope_subfolder = ''
                    matched = True
                    break
                if chosen.lower().startswith(rp.lower().rstrip('\\/') + os.sep):
                    self.ai_scope_root = rid
                    self.ai_scope_subfolder = os.path.relpath(chosen, rp).replace('\\', '/')
                    matched = True
                    break
            if not matched:
                QMessageBox.information(self, 'Outside Added Sources', 'Choose a folder inside one of your added PhotoShelf source folders.')
                return
            with get_db() as conn:
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('aiScopeRoot', self.ai_scope_root))
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('aiScopeSubfolder', self.ai_scope_subfolder))
            self.refresh_view()
        b_pick_sub.clicked.connect(_pick_sub)
        r_scope.addWidget(b_pick_sub)
        lp.addLayout(r_scope)

        r_cap = QHBoxLayout()
        r_cap.addWidget(QLabel('Max Files per AI Run:'))
        cmb_cap = QComboBox()
        for val, lbl in [(0, 'Unlimited'), (500, '500 files'), (1000, '1,000 files'), (2500, '2,500 files'), (5000, '5,000 files'), (10000, '10,000 files')]:
            cmb_cap.addItem(lbl, val)
        cmb_cap.setCurrentIndex(max(0, cmb_cap.findData(self.ai_max_files)))
        def _save_cap():
            self.ai_max_files = int(cmb_cap.currentData() or 0)
            with get_db() as conn:
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('aiMaxFiles', str(self.ai_max_files)))
        cmb_cap.currentIndexChanged.connect(_save_cap)
        r_cap.addWidget(cmb_cap)

        r_cap.addSpacing(12)
        r_cap.addWidget(QLabel('Skip Originals Larger Than:'))
        cmb_mb = QComboBox()
        for val, lbl in [(25, '25 MB'), (50, '50 MB'), (100, '100 MB'), (0, 'No limit')]:
            cmb_mb.addItem(lbl, val)
        cmb_mb.setCurrentIndex(max(0, cmb_mb.findData(self.max_ai_file_mb)))
        def _save_mb():
            self.max_ai_file_mb = int(cmb_mb.currentData() or 0)
            with get_db() as conn:
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('maxAiFileMb', str(self.max_ai_file_mb)))
        cmb_mb.currentIndexChanged.connect(_save_mb)
        r_cap.addWidget(cmb_mb)
        r_cap.addStretch(1)
        lp.addLayout(r_cap)
        self.page_layout.addWidget(c_perf)

        # 2. Face AI & Things AI Card
        c_ai = QFrame()
        c_ai.setObjectName('card')
        lai = QVBoxLayout(c_ai)
        lai.setContentsMargins(16, 14, 16, 14)
        lai.setSpacing(10)
        cv_txt = '<span style="color:#3ecf8e;">Installed</span>' if HAS_CV2 else '<span style="color:#f06565;">Missing (run: pip install opencv-python-headless)</span>'
        lai.addWidget(QLabel(f'<b style="font-size:15px;">Face AI & Things AI</b> &nbsp; · &nbsp; OpenCV: {cv_txt}'))
        lai.addWidget(QLabel(f'<span style="color:#98a2b3;">Cached ONNX/Caffe models: {md_cnt} file(s) ({fmt_bytes(md_sz)}) · Face crops: {fmt_num(fc_cnt)} ({fmt_bytes(fc_sz)})</span>'))
        lai.addWidget(QLabel(f'<span style="color:#6391ff;font-size:12px;">Active AI Scope: <b>{self._ai_scope_label()}</b></span>'))

        r_thr = QHBoxLayout()
        r_thr.addWidget(QLabel('Face Match Threshold:'))
        sl_thr = QSlider(Qt.Orientation.Horizontal)
        sl_thr.setRange(25, 60)
        sl_thr.setValue(int(round(self.face_threshold * 100)))
        sl_thr.setFixedWidth(160)
        l_thr = QLabel(f'{self.face_threshold:.2f}')
        def _save_thr(v):
            self.face_threshold = v / 100.0
            l_thr.setText(f'{self.face_threshold:.2f}')
            with get_db() as conn:
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('faceThreshold', f'{self.face_threshold:.2f}'))
        sl_thr.valueChanged.connect(_save_thr)
        r_thr.addWidget(sl_thr)
        r_thr.addWidget(l_thr)
        r_thr.addStretch(1)
        lai.addLayout(r_thr)

        lbl_thr_hint = QLabel('<span style="color:#98a2b3;font-size:11.5px;">Controls how similar two faces must be (cosine similarity) to auto-group as the same person. Lower (0.32–0.38) groups more angles together; Higher (0.45–0.60) is stricter and splits into more clusters. Recommended: 0.36–0.42.</span>')
        lbl_thr_hint.setWordWrap(True)
        lai.addWidget(lbl_thr_hint)

        r_bg = QHBoxLayout()
        b_bg_toggle = QPushButton('Auto Background Scan (People & Things): ON' if self.auto_bg_ai else 'Auto Background Scan (People & Things): OFF')
        b_bg_toggle.setObjectName('tonalBtn' if self.auto_bg_ai else '')
        def _toggle_bg_ai():
            self.auto_bg_ai = not self.auto_bg_ai
            with get_db() as conn:
                conn.execute('INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)', ('autoBgAi', '1' if self.auto_bg_ai else '0'))
            if self.auto_bg_ai:
                QTimer.singleShot(300, self.maybe_start_bg_ai)
            else:
                self.cancel_active_tasks()
            self.refresh_view()
        b_bg_toggle.clicked.connect(_toggle_bg_ai)
        r_bg.addWidget(b_bg_toggle)
        r_bg.addStretch(1)
        lai.addLayout(r_bg)

        r_ai_btns = QHBoxLayout()
        for lbl, fn, obj in [
            ('Scan Unscanned Faces', lambda: self.start_face_scan(rescan=False), 'primaryBtn'),
            ('Rescan All Faces', lambda: self.start_face_scan(rescan=True), 'tonalBtn'),
            ('Scan Things (AI)', self.start_things_scan, 'tonalBtn'),
            ('Scan Docs & IDs', lambda: self.start_doc_scan(rescan=True), 'tonalBtn'),
            ('Scan Text (OCR)', lambda: self.start_ocr_scan(rescan=False), 'tonalBtn'),
            ('Reset People Data', self._reset_people_data, 'dangerBtn'),
        ]:
            b = QPushButton(lbl)
            if obj:
                b.setObjectName(obj)
            b.clicked.connect(fn)
            r_ai_btns.addWidget(b)
        r_ai_btns.addStretch(1)
        lai.addLayout(r_ai_btns)
        self.page_layout.addWidget(c_ai)

        # 3. Places & GeoNames Card
        c_geo = QFrame()
        c_geo.setObjectName('card')
        lg = QVBoxLayout(c_geo)
        lg.setContentsMargins(16, 14, 16, 14)
        lg.setSpacing(10)
        geo_st = f'Loaded ({fmt_num(GEO_INDEX.city_count)} cities · {fmt_bytes(geo_sz)})' if GEO_INDEX.is_loaded() else 'Not downloaded yet'
        lg.addWidget(QLabel(f'<b style="font-size:15px;">Places & Offline Map</b> &nbsp; · &nbsp; <span style="color:#98a2b3;">Cities DB: {geo_st}</span>'))
        lg.addWidget(QLabel(f'<span style="color:#98a2b3;">Cached offline map tiles: {fmt_num(mp_cnt)} tiles ({fmt_bytes(mp_sz)})</span>'))
        r_geo = QHBoxLayout()
        for lbl, fn, obj in [
            ('Download Cities DB & Scan', lambda: self.start_place_scan(download_geo=True), 'primaryBtn'),
            ('Import Local cities.json', self._import_local_cities, ''),
            ('Scan EXIF Places', lambda: self.start_place_scan(download_geo=False), 'tonalBtn'),
            ('Clear Map Tiles', self._clear_map_tiles, 'dangerBtn'),
        ]:
            b = QPushButton(lbl)
            if obj:
                b.setObjectName(obj)
            b.clicked.connect(fn)
            r_geo.addWidget(b)
        r_geo.addStretch(1)
        lg.addLayout(r_geo)
        self.page_layout.addWidget(c_geo)

        # 4. Storage & Thumbnails Card
        c_st = QFrame()
        c_st.setObjectName('card')
        ls = QVBoxLayout(c_st)
        ls.setContentsMargins(16, 14, 16, 14)
        ls.setSpacing(10)
        is_custom_dir = os.path.normcase(os.path.normpath(DATA_DIR)) != os.path.normcase(DEFAULT_DATA_DIR)
        loc_badge = ' <span style="color:#6391ff;font-size:11.5px;">(Custom)</span>' if is_custom_dir else ' <span style="color:#98a2b3;font-size:11.5px;">(Default)</span>'
        ls.addWidget(QLabel(f'<b style="font-size:15px;">Storage & Data Folder</b>{loc_badge}'))
        lbl_data_info = QLabel(
            f'<span style="color:#98a2b3;">Data directory: <b>{DATA_DIR}</b><br>'
            f'SQLite database: {fmt_bytes(db_sz)} · Thumbnails: {fmt_num(th_cnt)} ({fmt_bytes(th_sz)})<br>'
            f'To move manually: close PhotoShelf, move this folder to your new drive/path, reopen, and click <b>Change / Relink Data Folder...</b></span>'
        )
        lbl_data_info.setWordWrap(True)
        lbl_data_info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ls.addWidget(lbl_data_info)
        r_st = QHBoxLayout()
        st_btns = [
            ('Change / Relink Data Folder...', self._change_or_relink_data_dir, 'primaryBtn'),
            ('Open Data Folder', lambda: open_in_explorer(DATA_DIR), 'tonalBtn'),
        ]
        if is_custom_dir:
            st_btns.append(('Reset to Default', self._reset_data_dir_to_default, ''))
        st_btns.extend([
            ('Rebuild Missing Thumbnails', self.start_thumb_pregen, ''),
            ('Clear Thumbnail Cache', self._clear_thumb_cache, 'dangerBtn'),
        ])
        for lbl, fn, obj in st_btns:
            b = QPushButton(lbl)
            if obj:
                b.setObjectName(obj)
            b.clicked.connect(fn)
            r_st.addWidget(b)
        r_st.addStretch(1)
        ls.addLayout(r_st)
        self.page_layout.addWidget(c_st)

        # 5. JSON Backup & Restore Card
        c_bk = QFrame()
        c_bk.setObjectName('card')
        lb = QVBoxLayout(c_bk)
        lb.setContentsMargins(16, 14, 16, 14)
        lb.setSpacing(10)
        lb.addWidget(QLabel('<b style="font-size:15px;">JSON Metadata Backup & Restore</b>'))
        lb.addWidget(QLabel('<span style="color:#98a2b3;">Export or restore your Albums, Tags, Favourites, Notes, and Places to a portable JSON file.</span>'))
        r_bk = QHBoxLayout()
        b_ex = QPushButton('Export Backup (JSON)')
        b_ex.setObjectName('primaryBtn')
        b_ex.clicked.connect(self._export_json_backup)
        b_im = QPushButton('Import Backup (JSON)')
        b_im.clicked.connect(self._import_json_backup)
        r_bk.addWidget(b_ex)
        r_bk.addWidget(b_im)
        r_bk.addStretch(1)
        lb.addLayout(r_bk)
        self.page_layout.addWidget(c_bk)
        self.page_layout.addStretch(1)

    def _reset_people_data(self):
        ans = QMessageBox.question(
            self, 'Reset All People Data?',
            'Delete all detected faces and person profiles and mark all photos for fresh face scanning?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        with get_db() as conn:
            conn.execute('DELETE FROM faces')
            conn.execute('DELETE FROM people')
            conn.execute('UPDATE files SET faceScanned = 0')
        shutil.rmtree(FACE_DIR, ignore_errors=True)
        os.makedirs(FACE_DIR, exist_ok=True)
        self.face_thumb_cache.reset()
        _AVATAR_CACHE.clear()
        self.selected_people_ids.clear()
        self.selected_people_pid = None
        self._people_face_lock = None
        self._people_undo_stack.clear()
        self._sync_undo_toast(show=False)
        self.load_from_db()
        self.statusBar().showMessage('People data reset.', 4000)

    def _import_local_cities(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Select cities.json', '', 'JSON Files (*.json)')
        if not path:
            return
        shutil.copy2(path, CITIES_PATH)
        if GEO_INDEX.load_from_disk():
            self.statusBar().showMessage(f'Loaded {fmt_num(GEO_INDEX.city_count)} offline cities.', 5000)
            self.refresh_view()
        else:
            QMessageBox.warning(self, 'Invalid File', 'Could not parse that cities.json file.')

    def _change_or_relink_data_dir(self):
        start_dir = os.path.dirname(DATA_DIR) if os.path.isdir(os.path.dirname(DATA_DIR)) else os.path.expanduser('~')
        chosen = QFileDialog.getExistingDirectory(self, 'Select Existing or New PhotoShelf Data Folder', start_dir)
        if not chosen:
            return
        resolved, has_db, used_nested = detect_data_dir_candidate(chosen)
        if used_nested:
            ans_n = QMessageBox.question(
                self, 'Existing Data Folder Found',
                f'Found an existing PhotoShelf database inside:\n\n{resolved}\n\nRelink to that subfolder?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes
            )
            if ans_n != QMessageBox.StandardButton.Yes:
                resolved, has_db = os.path.normpath(chosen), False

        if os.path.normcase(resolved) == os.path.normcase(os.path.normpath(DATA_DIR)):
            self.statusBar().showMessage('Already using that data folder.', 3500)
            return

        if has_db:
            ans = QMessageBox.question(
                self, 'Relink Moved Data Folder?',
                f'Found existing photoshelf.db in:\n\n{resolved}\n\nSwitch PhotoShelf to use this data folder now?',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
        else:
            ans = QMessageBox.question(
                self, 'Use Empty Folder as Data Folder?',
                f'No existing photoshelf.db was found in:\n\n{resolved}\n\n'
                f'Switch PhotoShelf to this location anyway?\n'
                f'(If you want to keep your existing library, close PhotoShelf, manually move your old PhotoShelf_Data folder here first, then relink.)',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

        self.switch_data_dir(resolved)

    def _reset_data_dir_to_default(self):
        if os.path.normcase(os.path.normpath(DATA_DIR)) == os.path.normcase(DEFAULT_DATA_DIR):
            return
        ans = QMessageBox.question(
            self, 'Reset Data Folder to Default?',
            f'Switch data folder back to the default location?\n\n{DEFAULT_DATA_DIR}',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.switch_data_dir(DEFAULT_DATA_DIR)

    def switch_data_dir(self, new_dir):
        self.cancel_active_tasks()
        self._live_scan_refresh_timer.stop()
        self._live_scan_pending = False
        for w in (self.scan_worker, self.pregen_worker, self.face_worker, self.suggest_worker, self.things_worker, self.doc_worker, self.ocr_worker, self.place_worker, self.map_worker, self.dup_worker):
            if w and w.isRunning():
                w.wait(2500)

        if self.stack.currentIndex() == 3:
            self.inline_viewer.clear_pending()
            self.view_header.setVisible(True)
        self.thumb_cache.reset()
        self.face_thumb_cache.reset()
        self.collage_cache.clear()
        _AVATAR_CACHE.clear()
        self.selected_people_pid = None
        self._people_face_lock = None
        self._people_undo_stack.clear()
        self._sync_undo_toast(show=False)

        apply_data_dir(new_dir, create_dirs=True)
        save_configured_data_dir(DATA_DIR)
        init_db()
        GEO_INDEX.load_from_disk()

        self.selected_people_ids.clear()
        self.dup_groups = None
        self.tasks_state.clear()
        self._hide_task_dock(force=True)
        self.source_filter = 'all'
        self.place_filter = 'all'
        self.camera_filter = 'all'
        self.active_album_id = None
        self.active_date_album_id = None
        self.active_tag = None
        self.active_person_id = None
        self.active_place_key = None
        self.active_category = None

        self.load_from_db()
        hint = 'OpenCV active (Video Thumbs + Face AI + Things AI ready)' if HAS_CV2 else 'Install opencv-python-headless for Video Thumbs, Face AI & Things AI'
        self.statusBar().showMessage(
            f'Relinked Data Folder: {DATA_DIR}  ·  Loaded {fmt_num(len(self.files_by_id))} items, {fmt_num(len(self.people_by_id))} people  ·  {hint}',
            8000
        )

    def _clear_thumb_cache(self):
        ans = QMessageBox.question(self, 'Clear Thumbnail Cache?', 'Delete all cached JPEG thumbnails? They will regenerate automatically.', QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if ans != QMessageBox.StandardButton.Yes:
            return
        self.thumb_cache._cache.clear()
        self.collage_cache.clear()
        shutil.rmtree(THUMB_DIR, ignore_errors=True)
        os.makedirs(THUMB_DIR, exist_ok=True)
        self.refresh_view()
        self.statusBar().showMessage('Thumbnail cache cleared.', 4000)

    def _clear_map_tiles(self):
        shutil.rmtree(MAP_TILE_DIR, ignore_errors=True)
        os.makedirs(MAP_TILE_DIR, exist_ok=True)
        self.refresh_view()
        self.statusBar().showMessage('Map tile cache cleared.', 4000)

    def _export_json_backup(self):
        default_name = f'photoshelf-backup-{datetime.now().strftime("%Y%m%d")}.json'
        path, _ = QFileDialog.getSaveFileName(self, 'Export Metadata Backup', default_name, 'JSON Files (*.json)')
        if not path:
            return
        payload = {
            'version': APP_VERSION,
            'exportedAt': int(time.time() * 1000),
            'albums': list(self.albums_by_id.values()),
            'people': {
                pid: {'name': pr['name'], 'categories': pr.get('categories', []), 'dob': pr.get('dob', '')}
                for pid, pr in self.people_by_id.items()
                if not (pr['name'].startswith('Person ') and pr['name'][7:].isdigit()) or pr.get('categories') or pr.get('dob')
            },
            'files': {
                fid: {
                    'fav': f['fav'], 'tags': f['tags'], 'albums': f['albums'],
                    'notes': f.get('notes') or '', 'placeCity': f.get('placeCity') or '',
                    'placeState': f.get('placeState') or '', 'placeCountry': f.get('placeCountry') or ''
                }
                for fid, f in self.files_by_id.items()
                if f['fav'] or f['tags'] or f['albums'] or f.get('notes') or f.get('placeCity')
            }
        }
        with open(path, 'w', encoding='utf-8') as out:
            json.dump(payload, out, indent=2)
        self.statusBar().showMessage(f'Exported backup for {fmt_num(len(payload["files"]))} item(s) to {path}', 6000)

    def _import_json_backup(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Import Metadata Backup', '', 'JSON Files (*.json)')
        if not path:
            return
        try:
            with open(path, 'r', encoding='utf-8') as inp:
                data = json.load(inp)
        except Exception as e:
            return QMessageBox.warning(self, 'Import Failed', f'Could not read JSON: {e}')

        with get_db() as conn:
            for a in data.get('albums', []):
                if isinstance(a, dict) and a.get('albumId') and a.get('name'):
                    conn.execute(
                        'INSERT OR IGNORE INTO albums (albumId, name, createdAt) VALUES (?, ?, ?)',
                        (a['albumId'], a['name'], a.get('createdAt') or int(time.time() * 1000))
                    )
            updates = []
            for fid, meta in (data.get('files') or {}).items():
                if fid in self.files_by_id and isinstance(meta, dict):
                    updates.append((
                        1 if meta.get('fav') else 0,
                        json.dumps(meta.get('tags') or []),
                        json.dumps(meta.get('albums') or []),
                        meta.get('notes') or '',
                        meta.get('placeCity') or '',
                        meta.get('placeState') or '',
                        meta.get('placeCountry') or '',
                        fid
                    ))
            if updates:
                conn.executemany(
                    'UPDATE files SET fav=?, tags=?, albums=?, notes=?, placeCity=?, placeState=?, placeCountry=? WHERE id=?',
                    updates
                )
            p_updates = []
            for pid, pmeta in (data.get('people') or {}).items():
                if pid in self.people_by_id and isinstance(pmeta, dict):
                    p_updates.append((
                        (pmeta.get('name') or self.people_by_id[pid]['name']).strip(),
                        json.dumps(pmeta.get('categories') or []),
                        (pmeta.get('dob') or '').strip(),
                        pid
                    ))
            if p_updates:
                conn.executemany('UPDATE people SET name=?, categories=?, dob=? WHERE personId=?', p_updates)
        self.load_from_db()
        self.statusBar().showMessage(f'Imported metadata for {fmt_num(len(updates))} file(s).', 6000)


    def _on_filter_changed(self):
        if self.current_view in ('timeline', 'favourites', 'documents', 'albumDetail', 'dateAlbumDetail', 'tagDetail', 'personDetail', 'placeDetail'):
            self.refresh_view()

    def _on_source_combo_changed(self):
        self.source_filter = self.cmb_source.currentData() or 'all'
        self._on_filter_changed()

    def _on_place_combo_changed(self):
        self.place_filter = self.cmb_place.currentData() or 'all'
        self._on_filter_changed()

    def _on_camera_combo_changed(self):
        self.camera_filter = self.cmb_camera.currentData() or 'all'
        self._on_filter_changed()

    def _on_sidebar_source_clicked(self, item):
        rid = item.data(Qt.ItemDataRole.UserRole)
        self.source_filter = 'all' if self.source_filter == rid else rid
        self._refresh_combos_and_sidebar()
        if self.current_view not in ('timeline', 'favourites'):
            self.set_view('timeline')
        else:
            self.refresh_view()

    def _on_sidebar_source_menu(self, pos):
        item = self.sources_list.itemAt(pos)
        if not item:
            return
        rid = item.data(Qt.ItemDataRole.UserRole)
        r = self.roots_by_id.get(rid)
        if not r:
            return
        menu = QMenu(self)
        menu.addAction('Load Subfolders...', lambda: self.open_folder_load_dialog(root_id=rid))
        menu.addAction('Scan Loaded Folders', lambda: self._scan_single_root(rid))
        menu.addSeparator()
        menu.addAction('Filter Timeline', lambda: self._filter_by_root(rid))
        menu.addAction('Open in Explorer', lambda: open_in_explorer(r['path']))
        menu.exec(self.sources_list.viewport().mapToGlobal(pos))

    def _on_zoom_changed(self, val):
        self.lbl_zoom.setText(f'{val}px')
        self._pending_zoom_val = val
        if not hasattr(self, '_zoom_timer'):
            self._zoom_timer = QTimer(self)
            self._zoom_timer.setSingleShot(True)
            self._zoom_timer.setInterval(80)
            self._zoom_timer.timeout.connect(self._apply_pending_zoom)
        self._zoom_timer.start()

    def _apply_pending_zoom(self):
        val = getattr(self, '_pending_zoom_val', 168)
        if self.current_view == 'people':
            self.people_faces_view.set_tile_size(val)
        else:
            self.grid_view.set_tile_size(val)

    def _selected_records(self):
        return self.grid_view.selected_records()

    def _sync_bulk_bar(self):
        sel = self._selected_records()
        self.bulk_bar.setVisible(len(sel) > 0 and self.stack.currentIndex() == 0)
        self.btn_bulk_not_person.setVisible(self.current_view == 'personDetail' and len(sel) > 0)
        self.btn_bulk_excl_date.setVisible(self.current_view == 'dateAlbumDetail' and len(sel) > 0)
        self.lbl_sel_cnt.setText(f'{fmt_num(len(sel))} selected')

    def _on_grid_open_idx(self, row_idx):
        if 0 <= row_idx < len(self.grid_view.items):
            self.open_inline_viewer(list(self.grid_view.items), row_idx)

    def _on_grid_context_menu_at(self, global_pos, sel):
        if not sel:
            return
        idx = self.grid_view.id_to_idx.get(sel[0]['id'], 0)
        menu = QMenu(self)
        menu.addAction('Open Viewer', lambda: self._on_grid_open_idx(idx))
        menu.addAction('Copy Full Path', lambda: self.copy_paths_to_clipboard(sel))
        menu.addAction('Show in Explorer', lambda: open_in_explorer(self.full_path_for(sel[0])))
        menu.addSeparator()
        menu.addAction('Add / Remove Albums...', lambda: self.open_albums_dialog(sel))
        menu.addAction('Add / Remove Tags...', lambda: self.open_tags_dialog(sel))
        menu.addAction('Toggle Favourite', lambda: self.toggle_favourite(sel))
        menu.addAction('Edit Location...', lambda: self.edit_photo_location(sel))
        if self.current_view == 'personDetail' and self.active_person_id in self.people_by_id:
            pname = self.people_by_id[self.active_person_id]['name']
            menu.addAction(f'Not "{pname}" (Remove / Reassign)...', lambda: self.remove_person_from_files(self.active_person_id, sel))
        if self.current_view == 'dateAlbumDetail' and self.active_date_album_id in self.date_albums_by_id:
            menu.addAction('Exclude from this Date Album', lambda: self.exclude_from_date_album(self.active_date_album_id, sel))
        all_hid = all(HIDDEN_ALBUM_ID in r['albums'] for r in sel)
        menu.addAction('Unhide from Timeline' if all_hid else 'Hide from Timeline', lambda: self.toggle_hide_photos(sel))
        menu.addAction('Export Selected...', lambda: self.export_files(sel, 'PhotoShelf_Export'))
        menu.addSeparator()
        menu.addAction('Move to _Trash', lambda: self.move_to_trash(sel))
        menu.exec(global_pos)

    def _loaded_subfolder_counts_for_root(self, root_id):
        counts = {}
        for f in self.files_by_id.values():
            if f['rootId'] != root_id or f['trashed']:
                continue
            fld = (f.get('folder') or '').replace('\\', '/').strip('/')
            key = ROOT_FILES_TOKEN if not fld else fld.split('/', 1)[0]
            counts[key] = counts.get(key, 0) + 1
        return counts

    def add_folder(self):
        folder = QFileDialog.getExistingDirectory(self, 'Select Photo Folder')
        if not folder:
            return
        folder = os.path.normpath(folder)
        existing_rid = None
        for rid, r in self.roots_by_id.items():
            if os.path.normcase(os.path.normpath(r['path'])) == os.path.normcase(folder):
                existing_rid = rid
                break
        if existing_rid:
            self.open_folder_load_dialog(root_id=existing_rid)
        else:
            self.open_folder_load_dialog(folder_path=folder)

    def open_folder_load_dialog(self, root_id=None, folder_path=None):
        existing = self.roots_by_id.get(root_id) if root_id else None
        if existing:
            folder = os.path.normpath(existing['path'])
            if not os.path.isdir(folder):
                QMessageBox.warning(self, 'Folder Offline', f'Folder is currently offline or missing:\n\n{folder}')
                return
            is_new_root = False
        else:
            if not folder_path or not os.path.isdir(folder_path):
                return
            folder = os.path.normpath(folder_path)
            root_id = 'root_' + hashlib.md5(folder.lower().encode('utf-8')).hexdigest()[:10]
            existing = self.roots_by_id.get(root_id)
            is_new_root = existing is None

        subfolders, direct_media_count = list_first_level_subfolders(folder)
        loaded_counts = self._loaded_subfolder_counts_for_root(root_id) if existing else {}
        prev_selected = existing.get('selectedSubfolders') if existing else []
        if prev_selected is None:
            loaded_subs = list(loaded_counts.keys())
        else:
            loaded_subs = list(dict.fromkeys(list(prev_selected) + list(loaded_counts.keys())))

        dlg = FolderLoadDialog(
            folder, subfolders, direct_media_count=direct_media_count,
            loaded_subfolders=loaded_subs, loaded_counts=loaded_counts,
            is_new_root=is_new_root, parent=self
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return

        name = os.path.basename(folder) or folder
        now = int(time.time() * 1000)

        if dlg.action == 'save_only':
            with get_db() as conn:
                conn.execute('''
                    INSERT INTO roots (rootId, name, path, addedAt, lastScannedAt, selectedSubfolders)
                    VALUES (?, ?, ?, ?, 0, '[]')
                    ON CONFLICT(rootId) DO UPDATE SET name=excluded.name, path=excluded.path
                ''', (root_id, name, folder, now))
            self.load_from_db()
            self.statusBar().showMessage(f'Added "{name}" without scanning. Click "Load Subfolders..." anytime to load folders.', 6000)
            return

        chosen = list(dlg.selected_keys)
        if not chosen:
            return

        if existing and existing.get('selectedSubfolders') is None:
            # Upgrade legacy root to explicit list preserving all already-indexed subfolders + newly chosen
            merged = sorted(set(loaded_counts.keys()) | set(chosen), key=lambda s: (0 if s == ROOT_FILES_TOKEN else 1, s.lower()))
        else:
            prev_list = list(existing.get('selectedSubfolders') or []) if existing else []
            merged = sorted(set(prev_list) | set(chosen), key=lambda s: (0 if s == ROOT_FILES_TOKEN else 1, s.lower()))

        with get_db() as conn:
            conn.execute('''
                INSERT INTO roots (rootId, name, path, addedAt, lastScannedAt, selectedSubfolders)
                VALUES (?, ?, ?, ?, 0, ?)
                ON CONFLICT(rootId) DO UPDATE SET
                    name=excluded.name,
                    path=excluded.path,
                    selectedSubfolders=excluded.selectedSubfolders
            ''', (root_id, name, folder, now, json.dumps(merged)))
        self.load_from_db()
        self.start_scan([root_id], only_subfolders={root_id: chosen})

    def _scan_single_root(self, root_id):
        r = self.roots_by_id.get(root_id)
        if not r:
            return
        sel = r.get('selectedSubfolders')
        if sel is not None and len(sel) == 0:
            self.open_folder_load_dialog(root_id=root_id)
            return
        self.start_scan([root_id])

    def _filter_by_root(self, root_id):
        self.source_filter = root_id
        self._refresh_combos_and_sidebar()
        self.set_view('timeline')

    def _relink_folder(self, root_id):
        folder = QFileDialog.getExistingDirectory(self, 'Select New Location for Folder')
        if not folder:
            return
        folder = os.path.normpath(folder)
        name = os.path.basename(folder) or folder
        try:
            with get_db() as conn:
                conn.execute('UPDATE roots SET path = ?, name = ? WHERE rootId = ?', (folder, name, root_id))
            self.load_from_db()
            self.statusBar().showMessage(f'Relinked "{name}" -> {folder}', 5000)
        except sqlite3.IntegrityError:
            QMessageBox.warning(self, 'Already Added', 'That folder path is already in your sources list.')

    def _remove_folder(self, root_id):
        r = self.roots_by_id.get(root_id)
        if not r:
            return
        ans = QMessageBox.question(
            self, 'Remove Folder from Index?',
            f'Remove "{r["name"]}" and its cached metadata from PhotoShelf?\n\nYour original files on disk will NOT be deleted.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        with get_db() as conn:
            conn.execute('DELETE FROM files WHERE rootId = ?', (root_id,))
            conn.execute('DELETE FROM roots WHERE rootId = ?', (root_id,))
        if self.source_filter == root_id:
            self.source_filter = 'all'
        self.load_from_db()

    def _any_worker_running(self):
        return any(
            w and w.isRunning()
            for w in (self.scan_worker, self.pregen_worker, self.face_worker, self.things_worker, self.doc_worker, self.ocr_worker, self.place_worker, self.dup_worker)
        )

    def _on_task_progress(self, key, title, detail, done, total, thumb_path):
        now = time.monotonic()
        st = self.tasks_state.get(key)
        is_new = st is None or st.get('status') != 'running'
        if is_new:
            st = {
                'title': title, 'detail': detail, 'done': done, 'total': total,
                'thumb_path': thumb_path, 'status': 'running',
                'started_at': now, 'updated_at': now
            }
            self.tasks_state[key] = st
            self._refresh_nav_badges()
            if self.current_view == 'progress':
                self.refresh_view()
        else:
            st['title'] = title
            st['detail'] = detail
            st['done'] = done
            st['total'] = total
            if thumb_path:
                st['thumb_path'] = thumb_path
            st['updated_at'] = now
            if self.current_view == 'progress':
                if key in self._progress_widgets:
                    self._sync_progress_card(key)
                else:
                    self.refresh_view()

        self._update_sidebar_overall_progress(latest_key=key)
        self.statusBar().showMessage(f'{title}: {detail}')

    def _mark_task_done(self, key, summary, stopped=False):
        st = self.tasks_state.get(key)
        if st:
            st['status'] = 'stopped' if stopped else 'done'
            st['detail'] = summary
            st['updated_at'] = time.monotonic()
            if not stopped and st.get('total', 0) > 0:
                st['done'] = st['total']
        self._refresh_nav_badges()
        self._update_sidebar_overall_progress()
        if self.current_view == 'progress':
            if key in self._progress_widgets:
                self._sync_progress_card(key)
            else:
                self.refresh_view()

    def _update_sidebar_overall_progress(self, latest_key=None):
        running = [(k, s) for k, s in self.tasks_state.items() if s.get('status') == 'running']
        if not running:
            self.task_dock.setVisible(False)
            self.lbl_task_thumb.setVisible(False)
            return

        self.task_dock.setVisible(not self.sidebar_collapsed)
        tot_done = sum(s.get('done', 0) for _, s in running if s.get('total', 0) > 0)
        tot_all = sum(s.get('total', 0) for _, s in running if s.get('total', 0) > 0)

        # Compute overall ETA across running tasks
        eta_sum = 0.0
        has_eta = False
        now = time.monotonic()
        for _, s in running:
            d, t = s.get('done', 0), s.get('total', 0)
            if t > 0 and d >= 2:
                el = max(0.1, now - (s.get('started_at') or now))
                rate = d / el
                if rate > 0.01:
                    eta_sum += max(0.0, (t - d) / rate)
                    has_eta = True

        if tot_all > 0:
            pct = min(100, int((tot_done / tot_all) * 100))
            self.task_prog.setRange(0, tot_all)
            self.task_prog.setValue(tot_done)
            self.lbl_overall_title.setText(f'Overall · {pct}%' + (f' ({len(running)})' if len(running) > 1 else ''))
            self.lbl_overall_eta.setText(f'ETA {fmt_eta(eta_sum)}' if has_eta else 'Estimating...')
        else:
            self.task_prog.setRange(0, 0)
            self.lbl_overall_title.setText(f'Working ({len(running)})')
            self.lbl_overall_eta.setText('')

        cur = self.tasks_state.get(latest_key) if latest_key else None
        if not cur or cur.get('status') != 'running':
            cur = running[-1][1]
        self.lbl_task_title.setText(cur.get('title') or 'Working...')
        self.lbl_task_detail.setText(cur.get('detail') or '')
        tp = cur.get('thumb_path') or ''
        if tp and os.path.exists(tp):
            pm = QPixmap(tp)
            if not pm.isNull():
                self.lbl_task_thumb.setPixmap(pm)
                self.lbl_task_thumb.setVisible(True)

    def _hide_task_dock(self, force=False):
        if force:
            self.task_dock.setVisible(False)
            self.lbl_task_thumb.setVisible(False)
            return
        self._update_sidebar_overall_progress()

    def cancel_active_tasks(self):
        for w in (self.scan_worker, self.pregen_worker, self.face_worker, self.suggest_worker, self.things_worker, self.doc_worker, self.ocr_worker, self.place_worker, self.map_worker, self.dup_worker):
            if w and w.isRunning():
                w.cancel()

    def scan_all_connected(self):
        connected = [r['rootId'] for r in self.roots_by_id.values() if r['status'] == 'connected']
        if not connected:
            return self.add_folder()
        scannable = [
            rid for rid in connected
            if self.roots_by_id[rid].get('selectedSubfolders') is None
            or len(self.roots_by_id[rid].get('selectedSubfolders') or []) > 0
        ]
        if not scannable:
            self.open_folder_load_dialog(root_id=connected[0])
            return
        self.start_scan(scannable)

    def start_scan(self, root_ids, only_subfolders=None):
        if self.scan_worker and self.scan_worker.isRunning():
            QMessageBox.information(
                self, 'Scan Already Running',
                'A folder scan is currently in progress. Please wait for it to finish (or stop it under In Progress) before starting another scan.'
            )
            return
        if self.pregen_worker and self.pregen_worker.isRunning():
            self.pregen_worker.cancel()
            self.pregen_worker.wait(1000)
        self.btn_scan.setEnabled(False)
        self._on_task_progress('scan', 'Folder Scan', 'Scanning disk...', 0, 0, '')
        self.scan_worker = ScanWorker(root_ids, only_subfolders=only_subfolders)
        self.scan_worker.progress.connect(lambda t, d, dn, tot, tp: self._on_task_progress('scan', t, d, dn, tot, tp))
        self.scan_worker.batch_added.connect(self._on_scan_batch_added)
        self.scan_worker.finished_scan.connect(self._on_scan_finished)
        self.scan_worker.start()

    def _ai_scope_label(self):
        parts = []
        if self.ai_scope_root != 'all' and self.ai_scope_root in self.roots_by_id:
            parts.append(self.roots_by_id[self.ai_scope_root]['name'])
        if self.ai_scope_subfolder:
            parts.append(self.ai_scope_subfolder)
        lbl = ' / '.join(parts) if parts else 'All folders'
        if self.ai_max_files > 0:
            lbl += f' · cap {fmt_num(self.ai_max_files)}'
        return lbl

    def _file_in_ai_scope(self, f):
        if self.ai_scope_root != 'all' and f['rootId'] != self.ai_scope_root:
            return False
        sub = self.ai_scope_subfolder
        if sub:
            fld = (f.get('folder') or '').replace('\\', '/').strip('/')
            if fld != sub and not fld.startswith(sub + '/'):
                return False
        return True

    def _on_scan_batch_added(self, new_recs):
        if not new_recs:
            return
        for rec in new_recs:
            self.files_by_id[rec['id']] = rec
        n = len(self.files_by_id)
        if 'timeline' in self.nav_items:
            self.nav_items['timeline'].set_count(fmt_num(sum(1 for f in self.files_by_id.values() if not f['trashed'])))
        if self.current_view in ('timeline', 'documents'):
            if n <= 2000:
                self._refresh_nav_badges()
                self.refresh_view(reset_scroll=False)
            else:
                self._live_scan_pending = True
                if not self._live_scan_refresh_timer.isActive():
                    interval_ms = 5000 if n <= 25000 else 15000
                    self._live_scan_refresh_timer.start(interval_ms)

    def _flush_live_scan_refresh(self):
        if not self._live_scan_pending:
            return
        self._live_scan_pending = False
        self._refresh_nav_badges()
        if self.current_view in ('timeline', 'documents'):
            self.refresh_view(reset_scroll=False)

    def _on_scan_finished(self, summary):
        self._live_scan_refresh_timer.stop()
        self._live_scan_pending = False
        self.btn_scan.setEnabled(True)
        self._mark_task_done('scan', summary, stopped='stopped' in summary.lower())
        self.statusBar().showMessage(summary, 6000)
        self.load_from_db()


    def _sweep_dot_trash_files(self):
        targets = [f for f in self.active_files() if (f.get('name') or '').lower().startswith('.trash')]
        if not targets:
            return
        moved, updates = 0, []
        for rec in targets:
            r = self.roots_by_id.get(rec['rootId'])
            if not r:
                continue
            src_p = os.path.normpath(os.path.join(r['path'], rec['relPath']))
            trash_rel = f"_Trash/{rec['relPath']}"
            dst_p = os.path.normpath(os.path.join(r['path'], '_Trash', rec['relPath']))
            if not os.path.isfile(src_p):
                continue
            try:
                os.makedirs(os.path.dirname(dst_p), exist_ok=True)
                shutil.move(src_p, dst_p)
                rec['trashed'] = True
                rec['trashPath'] = trash_rel
                updates.append((trash_rel, rec['id']))
                moved += 1
            except Exception:
                pass
        if updates:
            with get_db() as conn:
                conn.executemany('UPDATE files SET trashed = 1, trashPath = ? WHERE id = ?', updates)
            self._refresh_combos_and_sidebar()
            self.refresh_view()
            self.statusBar().showMessage(f'Auto-moved {fmt_num(moved)} ".trash*" file(s) to _Trash.', 6000)

    def start_thumb_pregen(self):
        if any(w and w.isRunning() for w in (self.scan_worker, self.pregen_worker, self.face_worker, self.things_worker)):
            return
        self.pregen_worker = ThumbPregenWorker()
        self.pregen_worker.progress.connect(lambda t, d, dn, tot, tp: self._on_task_progress('thumbs', t, d, dn, tot, tp))
        self.pregen_worker.finished_pregen.connect(self._on_pregen_finished)
        self.pregen_worker.start()

    def _on_pregen_finished(self, generated):
        if 'thumbs' in self.tasks_state:
            self._mark_task_done('thumbs', f'Cached {fmt_num(generated)} thumbnail(s).')
        self._hide_task_dock()
        if generated > 0:
            self.statusBar().showMessage(f'Cached {fmt_num(generated)} new photo/video thumbnail(s).', 5000)
            self.grid_view.viewport().update()
        if self.auto_bg_ai:
            QTimer.singleShot(800, self.maybe_start_bg_ai)

    def start_face_scan(self, rescan=False, background=False):
        if self.face_worker and self.face_worker.isRunning():
            return
        if self.pregen_worker and self.pregen_worker.isRunning():
            self.pregen_worker.cancel()
        lbl = 'Auto-Scanning Faces (BG)' if background else 'Starting Face AI'
        delay = 0.04 if (background or self.hdd_mode) else 0.0
        self._on_task_progress('faces', lbl, f'Scope: {self._ai_scope_label()} · Initializing YuNet & SFace...', 0, 0, '')
        self.face_worker = FaceScanWorker(
            threshold=self.face_threshold, rescan=rescan, gentle_delay=delay,
            scope_root=self.ai_scope_root, scope_subfolder=self.ai_scope_subfolder,
            max_files=self.ai_max_files, max_mb=self.max_ai_file_mb
        )
        self.face_worker.progress.connect(lambda t, d, dn, tot, tp: self._on_task_progress('faces', t, d, dn, tot, tp))
        self.face_worker.finished_faces.connect(lambda s: self._on_ai_finished(s, 'faces'))
        self.face_worker.start()

    def start_face_suggest(self, target_pid=None):
        if self.suggest_worker and self.suggest_worker.isRunning():
            return
        self._suggest_popup_pid = target_pid
        self._on_task_progress('suggest', 'Finding Face Suggestions', 'Comparing unnamed faces against named profiles...', 0, 0, '')
        self.suggest_worker = FaceSuggestWorker(threshold=self.face_threshold, target_pid=target_pid)
        self.suggest_worker.progress.connect(lambda t, d, dn, tot, tp: self._on_task_progress('suggest', t, d, dn, tot, tp))
        self.suggest_worker.finished_suggest.connect(lambda s: self._on_ai_finished(s, 'suggest'))
        self.suggest_worker.start()

    def start_things_scan(self, background=False):
        if self.things_worker and self.things_worker.isRunning():
            return
        if self.pregen_worker and self.pregen_worker.isRunning():
            self.pregen_worker.cancel()
        lbl = 'Auto-Scanning Things (BG)' if background else 'Starting Things AI'
        delay = 0.025 if (background or self.hdd_mode) else 0.0
        self._on_task_progress('things', lbl, f'Scope: {self._ai_scope_label()} · Initializing MobileNet-SSD...', 0, 0, '')
        self.things_worker = ThingsScanWorker(
            gentle_delay=delay, scope_root=self.ai_scope_root,
            scope_subfolder=self.ai_scope_subfolder, max_files=self.ai_max_files
        )
        self.things_worker.progress.connect(lambda t, d, dn, tot, tp: self._on_task_progress('things', t, d, dn, tot, tp))
        self.things_worker.finished_things.connect(lambda s: self._on_ai_finished(s, 'things'))
        self.things_worker.start()

    def start_doc_scan(self, rescan=False, background=False):
        if self.doc_worker and self.doc_worker.isRunning():
            return
        if self.pregen_worker and self.pregen_worker.isRunning():
            self.pregen_worker.cancel()
        lbl = 'Auto-Scanning Docs & IDs (BG)' if background else 'Scanning Docs, Screenshots & IDs'
        delay = 0.02 if (background or self.hdd_mode) else 0.0
        self._on_task_progress('docs', lbl, f'Scope: {self._ai_scope_label()} · Analyzing layout & OCR...', 0, 0, '')
        self.doc_worker = DocScanWorker(
            rescan=rescan, gentle_delay=delay, scope_root=self.ai_scope_root,
            scope_subfolder=self.ai_scope_subfolder, max_files=self.ai_max_files
        )
        self.doc_worker.progress.connect(lambda t, d, dn, tot, tp: self._on_task_progress('docs', t, d, dn, tot, tp))
        self.doc_worker.finished_docs.connect(lambda s: self._on_ai_finished(s, 'docs'))
        self.doc_worker.start()

    def _set_doc_filter(self, k):
        self.doc_filter = k
        self.refresh_view(reset_scroll=True)

    def start_ocr_scan(self, rescan=False, background=False):
        if self.ocr_worker and self.ocr_worker.isRunning():
            return
        if self.pregen_worker and self.pregen_worker.isRunning():
            self.pregen_worker.cancel()
        lbl = 'Auto-Indexing Text (OCR BG)' if background else 'Indexing Photo & PDF Text (OCR)'
        delay = 0.03 if (background or self.hdd_mode) else 0.0
        mode_lbl = 'Docs/PDFs only' if self.ocr_docs_only else 'All photos & PDFs'
        self._on_task_progress('ocr', lbl, f'Scope: {self._ai_scope_label()} · {mode_lbl}...', 0, 0, '')
        self.ocr_worker = OcrScanWorker(
            rescan=rescan, gentle_delay=delay, scope_root=self.ai_scope_root,
            scope_subfolder=self.ai_scope_subfolder, max_files=self.ai_max_files,
            docs_only=self.ocr_docs_only, max_mb=self.max_ai_file_mb
        )
        self.ocr_worker.progress.connect(lambda t, d, dn, tot, tp: self._on_task_progress('ocr', t, d, dn, tot, tp))
        self.ocr_worker.finished_ocr.connect(lambda s: self._on_ai_finished(s, 'ocr'))
        self.ocr_worker.start()

    def start_offline_map_download(self):
        if self.map_worker and self.map_worker.isRunning():
            return
        clusters_map = {}
        for f in self.active_files():
            lat, lon = f.get('lat'), f.get('lon')
            if lat is None or lon is None:
                continue
            key = f'{lat:.1f},{lon:.1f}'
            if key not in clusters_map:
                clusters_map[key] = {'lat': lat, 'lon': lon}
        clusters = list(clusters_map.values())
        if not clusters:
            QMessageBox.information(self, 'No GPS Photos', 'No GPS-tagged photos found yet. Run "Scan EXIF Places" first.')
            return
        self._on_task_progress('map', 'Downloading Offline Map', f'Preparing tiles for {len(clusters)} photo area(s)...', 0, 0, '')
        self.map_worker = MapOfflineWorker(clusters, dark_tiles=self.dark_theme)
        self.map_worker.progress.connect(lambda t, d, dn, tot, tp: self._on_task_progress('map', t, d, dn, tot, tp))
        self.map_worker.finished_map.connect(lambda s: self._on_ai_finished(s, 'map'))
        self.map_worker.start()

    def start_place_scan(self, download_geo=False):
        if self.place_worker and self.place_worker.isRunning():
            return
        self._on_task_progress('places', 'EXIF Places Scan', 'Preparing offline GeoNames...', 0, 0, '')
        self.place_worker = PlaceScanWorker(download_geo=download_geo)
        self.place_worker.progress.connect(lambda t, d, dn, tot, tp: self._on_task_progress('places', t, d, dn, tot, tp))
        self.place_worker.finished_places.connect(lambda s: self._on_ai_finished(s, 'places'))
        self.place_worker.start()

    def _on_ai_finished(self, summary, task_key=None):
        if task_key:
            self._mark_task_done(task_key, summary, stopped='stopped' in summary.lower())
        self._hide_task_dock()
        self.statusBar().showMessage(summary, 7000)
        self.load_from_db()
        if task_key == 'suggest' and self._suggest_popup_pid:
            popup_pid = self._suggest_popup_pid
            self._suggest_popup_pid = None
            QTimer.singleShot(120, lambda p=popup_pid: self._open_person_suggestions_popup(p))
        if self.auto_bg_ai and 'stopped' not in summary.lower():
            QTimer.singleShot(1000, self.maybe_start_bg_ai)

    def maybe_start_bg_ai(self):
        if not self.auto_bg_ai or not HAS_CV2 or self._any_worker_running():
            return
        scoped = [f for f in self.active_files() if self._file_in_ai_scope(f)]
        if sum(1 for f in scoped if f['type'] == 'image' and not f.get('faceScanned')) > 0:
            self.start_face_scan(rescan=False, background=True)
            return
        if sum(1 for f in scoped if f['type'] == 'image' and not f.get('thingsScanned')) > 0:
            self.start_things_scan(background=True)
            return
        if sum(1 for f in scoped if f['type'] == 'image' and not f.get('docScanned')) > 0:
            self.start_doc_scan(rescan=False, background=True)
            return
        if HAS_OCR or HAS_PYPDF:
            if self.ocr_docs_only:
                unscanned_ocr = sum(
                    1 for f in scoped if not f.get('ocrScanned') and (
                        f['type'] == 'pdf' or any(t in ('document', 'screenshot', 'id_document') for t in f['tags'])
                    )
                )
            else:
                unscanned_ocr = sum(1 for f in scoped if f['type'] in ('image', 'pdf') and not f.get('ocrScanned'))
            if unscanned_ocr > 0:
                self.start_ocr_scan(rescan=False, background=True)

    def start_duplicate_scan(self):
        if self.dup_worker and self.dup_worker.isRunning():
            return
        self._on_task_progress('dups', 'Finding Duplicates', 'Comparing file sizes...', 0, 0, '')
        self.dup_worker = DuplicateWorker(self.active_files(), self.roots_by_id)
        self.dup_worker.progress.connect(lambda t, d, dn, tot, tp: self._on_task_progress('dups', t, d, dn, tot, tp))
        self.dup_worker.finished_dups.connect(self._on_dups_finished)
        self.dup_worker.start()

    def _on_dups_finished(self, groups):
        self._mark_task_done('dups', f'Found {fmt_num(len(groups))} duplicate group(s).')
        self._hide_task_dock()
        self.dup_groups = groups
        self._refresh_combos_and_sidebar()
        self.refresh_view()

    def toggle_favourite(self, recs):
        if not recs:
            return
        new_val = not all(r.get('fav') for r in recs)
        with get_db() as conn:
            conn.executemany('UPDATE files SET fav = ? WHERE id = ?', [(1 if new_val else 0, r['id']) for r in recs])
        for r in recs:
            r['fav'] = new_val
            self.grid_view.viewport().update()
        self._refresh_nav_badges()


    def _photos_for_date_album(self, da):
        sm, sd = int(da['startMonth']), int(da['startDay'])
        em, ed = int(da['endMonth']), int(da['endDay'])
        every_yr = bool(da.get('everyYear', 1))
        yf, yt = int(da.get('yearFrom') or 0), int(da.get('yearTo') or 0)
        excl = da.get('excludedIds') or set()
        s_md = sm * 100 + sd
        e_md = em * 100 + ed
        wraps = s_md > e_md
        clauses = ['trashed = 0', 'mmdd > 0']
        params = []
        if not wraps:
            clauses.append('mmdd >= ? AND mmdd <= ?')
            params.extend([s_md, e_md])
        else:
            clauses.append('(mmdd >= ? OR mmdd <= ?)')
            params.extend([s_md, e_md])
        if not every_yr and yf and yt:
            clauses.append('yr >= ? AND yr <= ?')
            params.extend([yf, yt])
        rows = self._query_files_sql(' AND '.join(clauses), params)
        if excl:
            rows = [f for f in rows if f['id'] not in excl]
        return rows

    def _create_date_album_prompt(self):
        dlg = DateAlbumDialog(parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        d = dlg.result_dict()
        did = f'datealb_{int(time.time() * 1000)}'
        now = int(time.time() * 1000)
        with get_db() as conn:
            conn.execute('''
                INSERT INTO date_albums (id, name, startMonth, startDay, endMonth, endDay, everyYear, yearFrom, yearTo, excludedIds, createdAt)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?)
            ''', (did, d['name'], d['startMonth'], d['startDay'], d['endMonth'], d['endDay'], d['everyYear'], d['yearFrom'], d['yearTo'], now))
        d['id'] = did
        d['excludedIds'] = set()
        d['createdAt'] = now
        self.date_albums_by_id[did] = d
        self._refresh_nav_badges()
        self.set_view('dateAlbumDetail', date_album_id=did)

    def _edit_date_album(self, did):
        da = self.date_albums_by_id.get(did)
        if not da:
            return
        dlg = DateAlbumDialog(existing=da, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        d = dlg.result_dict()
        with get_db() as conn:
            conn.execute('''
                UPDATE date_albums
                SET name=?, startMonth=?, startDay=?, endMonth=?, endDay=?, everyYear=?, yearFrom=?, yearTo=?
                WHERE id=?
            ''', (d['name'], d['startMonth'], d['startDay'], d['endMonth'], d['endDay'], d['everyYear'], d['yearFrom'], d['yearTo'], did))
        da.update(d)
        self.refresh_view()

    def _delete_date_album(self, did):
        da = self.date_albums_by_id.get(did)
        if not da:
            return
        ans = QMessageBox.question(
            self, 'Delete Date Auto-Album?',
            f'Delete Date Auto-Album "{da["name"]}"?\nOriginal photos on disk are untouched.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        with get_db() as conn:
            conn.execute('DELETE FROM date_albums WHERE id = ?', (did,))
        self.date_albums_by_id.pop(did, None)
        self.set_view('albums')

    def _bulk_exclude_from_date_album(self):
        if self.current_view == 'dateAlbumDetail' and self.active_date_album_id:
            self.exclude_from_date_album(self.active_date_album_id, self._selected_records())

    def exclude_from_date_album(self, did, recs):
        da = self.date_albums_by_id.get(did)
        if not da or not recs:
            return
        excl = da.setdefault('excludedIds', set())
        for r in recs:
            excl.add(r['id'])
        with get_db() as conn:
            conn.execute('UPDATE date_albums SET excludedIds = ? WHERE id = ?', (json.dumps(sorted(excl)), did))
        self.grid_view.clear_selection()
        self.refresh_view()
        self.statusBar().showMessage(f'Excluded {fmt_num(len(recs))} item(s) from "{da["name"]}".', 4000)

    def _restore_date_album_excluded(self, did):
        da = self.date_albums_by_id.get(did)
        if not da:
            return
        cnt = len(da.get('excludedIds') or ())
        if not cnt:
            return
        ans = QMessageBox.question(
            self, 'Restore Excluded Photos?',
            f'Restore all {fmt_num(cnt)} manually excluded item(s) back into "{da["name"]}"?',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        da['excludedIds'] = set()
        with get_db() as conn:
            conn.execute("UPDATE date_albums SET excludedIds = '[]' WHERE id = ?", (did,))
        self.refresh_view()
        self.statusBar().showMessage(f'Restored {fmt_num(cnt)} excluded item(s).', 4000)

    def _create_album_prompt(self):
        name, ok = QInputDialog.getText(self, 'New Album', 'Album name:')
        if not ok or not name.strip():
            return
        aid = f'alb_{int(time.time() * 1000)}'
        with get_db() as conn:
            conn.execute('INSERT INTO albums (albumId, name, createdAt) VALUES (?, ?, ?)', (aid, name.strip(), int(time.time() * 1000)))
        self.albums_by_id[aid] = {'albumId': aid, 'name': name.strip(), 'createdAt': int(time.time() * 1000)}
        self._refresh_nav_badges()
        self.refresh_view()

    def _rename_album(self, album_id):
        alb = self.albums_by_id.get(album_id)
        if not alb:
            return
        name, ok = QInputDialog.getText(self, 'Rename Album', 'New album name:', text=alb['name'])
        if not ok or not name.strip():
            return
        alb['name'] = name.strip()
        with get_db() as conn:
            conn.execute('UPDATE albums SET name = ? WHERE albumId = ?', (alb['name'], album_id))
        self.refresh_view()

    def _delete_album(self, album_id):
        alb = self.albums_by_id.get(album_id)
        if not alb:
            return
        ans = QMessageBox.question(
            self, 'Delete Album?',
            f'Delete virtual album "{alb["name"]}"?\nOriginal photos on disk are untouched.',
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        updates = []
        for f in self.files_by_id.values():
            if album_id in f['albums']:
                f['albums'] = [a for a in f['albums'] if a != album_id]
                updates.append((json.dumps(f['albums']), f['id']))
        with get_db() as conn:
            if updates:
                conn.executemany('UPDATE files SET albums = ? WHERE id = ?', updates)
            conn.executemany('DELETE FROM file_albums WHERE fileId = ?', [(r['id'],) for r in recs])
            fa_ins = [(r['id'], aid) for r in recs for aid in r['albums']]
            if fa_ins:
                conn.executemany('INSERT OR IGNORE INTO file_albums (fileId, albumId) VALUES (?, ?)', fa_ins)
            conn.execute('DELETE FROM albums WHERE albumId = ?', (album_id,))
        self.albums_by_id.pop(album_id, None)
        self.set_view('albums')

    def open_albums_dialog(self, recs):
        if not recs:
            return
        alb_thumb = {}
        alb_cnt = {}
        with get_db() as conn:
            for row in conn.execute("SELECT id, albums FROM files WHERE trashed = 0 AND albums IS NOT NULL AND albums != '[]'").fetchall():
                for aid in parse_json_list(row['albums']):
                    alb_cnt[aid] = alb_cnt.get(aid, 0) + 1
                    if aid not in alb_thumb:
                        tp = thumb_path_for(row['id'])
                        if os.path.exists(tp):
                            alb_thumb[aid] = tp
        all_items = [
            (a['albumId'], a['name'], alb_cnt.get(a['albumId'], 0), alb_thumb.get(a['albumId'], ''))
            for a in self.albums_by_id.values()
        ]
        applied = {
            a['albumId']: sum(1 for r in recs if a['albumId'] in r['albums'])
            for a in self.albums_by_id.values()
        }
        dlg = TagAlbumDialog(f'Albums ({len(recs)} selected)', all_items, applied, len(recs), 'Search or type new album name...', self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        new_map = {}
        with get_db() as conn:
            for name in dlg.created:
                aid = f'alb_{int(time.time() * 1000)}_{len(new_map)}'
                conn.execute('INSERT INTO albums (albumId, name, createdAt) VALUES (?, ?, ?)', (aid, name, int(time.time() * 1000)))
                self.albums_by_id[aid] = {'albumId': aid, 'name': name, 'createdAt': int(time.time() * 1000)}
                new_map[f'__new__:{name}'] = aid
            updates = []
            for r in recs:
                s = set(r['albums'])
                for k, add in dlg.changes.items():
                    real_id = new_map.get(k, k)
                    if add:
                        s.add(real_id)
                    else:
                        s.discard(real_id)
                r['albums'] = sorted(s)
                updates.append((json.dumps(r['albums']), r['id']))
            conn.executemany('UPDATE files SET albums = ? WHERE id = ?', updates)
        if 'albums' in self.nav_items:
            self.nav_items['albums'].set_count(fmt_num(len(self.albums_by_id) + len(self.date_albums_by_id)))
        self.statusBar().showMessage(f'Updated albums for {fmt_num(len(recs))} item(s).', 3500)

    def open_tags_dialog(self, recs):
        if not recs:
            return
        counts = {}
        tag_thumb = {}
        for f in self.active_files():
            for t in f['tags']:
                counts[t] = counts.get(t, 0) + 1
                if t not in tag_thumb:
                    tp = thumb_path_for(f['id'])
                    if os.path.exists(tp):
                        tag_thumb[t] = tp
        all_items = [(t, f'#{t}', c, tag_thumb.get(t, '')) for t, c in counts.items()]
        applied = {t: sum(1 for r in recs if t in r['tags']) for t in counts}
        dlg = TagAlbumDialog(f'Tags ({len(recs)} selected)', all_items, applied, len(recs), 'Search or type new tag...', self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        updates = []
        for r in recs:
            s = set(r['tags'])
            for k, add in dlg.changes.items():
                tag = k.replace('__new__:', '', 1).lstrip('#').strip()
                if not tag:
                    continue
                if add:
                    s.add(tag)
                else:
                    s.discard(tag)
            r['tags'] = sorted(s)
            updates.append((json.dumps(r['tags']), r['id']))
        with get_db() as conn:
            conn.executemany('UPDATE files SET tags = ? WHERE id = ?', updates)
            conn.executemany('DELETE FROM file_tags WHERE fileId = ?', [(r['id'],) for r in recs])
            ft_ins = [(r['id'], tg) for r in recs for tg in r['tags']]
            if ft_ins:
                conn.executemany('INSERT OR IGNORE INTO file_tags (fileId, tag) VALUES (?, ?)', ft_ins)
            sync_fts_for_ids(conn, [r['id'] for r in recs])
        self._refresh_nav_badges()
        self.statusBar().showMessage(f'Updated tags for {fmt_num(len(recs))} item(s).', 3500)

    def move_to_trash(self, recs, refresh=True):
        targets = [r for r in recs if not r['trashed']]
        if not targets:
            return False
        ans = QMessageBox.question(
            self, 'Move to _Trash?',
            f"Move {fmt_num(len(targets))} file(s) into their source folder's _Trash/ directory?\nYou can restore them anytime from the Trash tab.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if ans != QMessageBox.StandardButton.Yes:
            return False
        moved, failed, updates = 0, 0, []
        for rec in targets:
            r = self.roots_by_id.get(rec['rootId'])
            if not r:
                failed += 1
                continue
            src = os.path.normpath(os.path.join(r['path'], rec['relPath']))
            trash_rel, dst = safe_trash_dest(r['path'], rec['relPath'])
            if not os.path.isfile(src):
                failed += 1
                continue
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(src, dst)
                rec['trashed'] = True
                rec['trashPath'] = trash_rel
                updates.append((trash_rel, rec['id']))
                moved += 1
            except Exception:
                failed += 1
        if updates:
            with get_db() as conn:
                conn.executemany('UPDATE files SET trashed = 1, trashPath = ? WHERE id = ?', updates)
        self.grid_view.clear_selection()
        self._refresh_combos_and_sidebar()
        if refresh:
            self.refresh_view()
        self.statusBar().showMessage(f'Moved {fmt_num(moved)} item(s) to _Trash' + (f' ({failed} failed)' if failed else ''), 5000)
        return moved > 0

    def restore_from_trash(self, recs):
        ok_cnt, updates = 0, []
        for rec in recs:
            if not rec.get('trashed'):
                continue
            r = self.roots_by_id.get(rec['rootId'])
            if not r:
                continue
            trash_rel = rec.get('trashPath') or f"_Trash/{rec['relPath']}"
            src = os.path.normpath(os.path.join(r['path'], trash_rel))
            dst = os.path.normpath(os.path.join(r['path'], rec['relPath']))
            if not os.path.isfile(src):
                continue
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(src, dst)
                rec['trashed'] = False
                rec['trashPath'] = None
                updates.append((rec['id'],))
                ok_cnt += 1
            except Exception:
                pass
        if updates:
            with get_db() as conn:
                conn.executemany('UPDATE files SET trashed = 0, trashPath = NULL WHERE id = ?', updates)
        self._refresh_combos_and_sidebar()
        self.refresh_view()
        self.statusBar().showMessage(f'Restored {fmt_num(ok_cnt)} item(s) from _Trash.', 4500)

    def export_files(self, recs, folder_label):
        if not recs:
            return
        dest_root = QFileDialog.getExistingDirectory(self, 'Choose Export Destination Folder')
        if not dest_root:
            return
        safe = ''.join(c if c not in '\\/:*?"<>|' else '_' for c in folder_label).strip() or 'Export'
        out_dir = os.path.join(dest_root, safe)
        os.makedirs(out_dir, exist_ok=True)
        copied, skipped = 0, 0
        for rec in recs:
            src = self.full_path_for(rec)
            if not src or not os.path.isfile(src):
                continue
            dst = os.path.join(out_dir, rec['name'])
            if os.path.exists(dst) and os.path.getsize(dst) == os.path.getsize(src):
                skipped += 1
                continue
            if os.path.exists(dst):
                base, ext = os.path.splitext(rec['name'])
                dst = os.path.join(out_dir, f'{base}_{copied}{ext}')
            try:
                shutil.copy2(src, dst)
                copied += 1
            except Exception:
                pass
        self.statusBar().showMessage(f'Exported {fmt_num(copied)} file(s) to "{out_dir}" ({skipped} skipped).', 6000)
        open_in_explorer(out_dir)


    def _toggle_timeline_sort(self):
        self.timeline_sort_asc = not self.timeline_sort_asc
        self.refresh_view(reset_scroll=True)

    def _toggle_album_sort(self):
        self.album_sort_asc = not self.album_sort_asc
        self.refresh_view(reset_scroll=True)

    def _set_timeline_group(self, k):
        self.timeline_group_by = k
        self.refresh_view()

    def _set_cat_match_mode(self, m):
        self.cat_match_mode = m
        self.refresh_view()

    def _bulk_hide(self):
        self.toggle_hide_photos(self._selected_records())

    def toggle_hide_photos(self, recs, refresh=True):
        if not recs:
            return
        should_hide = not all(HIDDEN_ALBUM_ID in r['albums'] for r in recs)
        with get_db() as conn:
            if should_hide and HIDDEN_ALBUM_ID not in self.albums_by_id:
                now = int(time.time() * 1000)
                conn.execute('INSERT OR IGNORE INTO albums (albumId, name, createdAt) VALUES (?, ?, ?)', (HIDDEN_ALBUM_ID, 'Hidden', now))
                self.albums_by_id[HIDDEN_ALBUM_ID] = {'albumId': HIDDEN_ALBUM_ID, 'name': 'Hidden', 'createdAt': now}
            updates = []
            for r in recs:
                s = set(r['albums'])
                if should_hide:
                    s.add(HIDDEN_ALBUM_ID)
                else:
                    s.discard(HIDDEN_ALBUM_ID)
                r['albums'] = sorted(s)
                updates.append((json.dumps(r['albums']), r['id']))
            conn.executemany('UPDATE files SET albums = ? WHERE id = ?', updates)
        self.grid_view.clear_selection()
        self._refresh_nav_badges()
        if refresh:
            self.refresh_view()
        self.statusBar().showMessage(
            f'{"Hidden" if should_hide else "Unhidden"} {fmt_num(len(recs))} item(s) (see Albums → 🔒 Hidden).', 4500
        )

    def _open_people_categories_dialog(self, pids):
        people = [self.people_by_id[p] for p in pids if p in self.people_by_id]
        if not people:
            return
        all_cats = self._all_people_categories()
        all_items = [(c, c, sum(1 for p in self.people_by_id.values() if c in p.get('categories', []))) for c in all_cats]
        applied = {c: sum(1 for p in people if c in p.get('categories', [])) for c in all_cats}
        dlg = TagAlbumDialog(f'People Categories ({len(people)} selected)', all_items, applied, len(people), 'Search or create category (Family, Friends...)...', self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        lock_before = self._clone_people_face_lock()
        people_before = [self._snapshot_person(p) for p in people]
        updates = []
        for p in people:
            s = set(p.get('categories', []))
            for k, add in dlg.changes.items():
                cat = k.replace('__new__:', '', 1).strip()
                if not cat:
                    continue
                if add:
                    s.add(cat)
                else:
                    s.discard(cat)
            p['categories'] = sorted(s)
            updates.append((json.dumps(p['categories']), p['personId']))
        with get_db() as conn:
            conn.executemany('UPDATE people SET categories = ? WHERE personId = ?', updates)
        self._push_people_undo(f'Updated categories for {len(people)} person(s)', people_before=people_before, lock_before=lock_before)
        self.selected_people_ids.clear()
        self._refresh_nav_badges()
        self.refresh_view()
        self.statusBar().showMessage(f'Updated categories for {len(people)} person(s).', 3500)


    def _bulk_not_this_person(self):
        if self.current_view == 'personDetail' and self.active_person_id:
            self.remove_person_from_files(self.active_person_id, self._selected_records())

    def remove_person_from_files(self, person_id, recs, direct_action=None):
        if not recs or person_id not in self.people_by_id:
            return
        p_name = self.people_by_id[person_id]['name']
        file_ids = {r['id'] for r in recs}
        target_faces = [
            fc for fc in self.faces_by_id.values()
            if fc.get('personId') == person_id and fc.get('fileId') in file_ids
        ]
        if not target_faces:
            return

        if direct_action:
            act = direct_action
        else:
            dlg = QDialog(self)
            dlg.setWindowTitle(f'Not "{p_name}"')
            dlg.resize(410, 175)
            vl = QVBoxLayout(dlg)
            vl.setSpacing(10)
            lbl = QLabel(f'Remove <b>{fmt_num(len(target_faces))}</b> face(s) in <b>{fmt_num(len(file_ids))}</b> photo(s) from <b>{p_name}</b>?')
            lbl.setWordWrap(True)
            vl.addWidget(lbl)
            vl.addWidget(QLabel('<span style="color:#98a2b3;">Choose what to do with the removed face(s):</span>'))

            choice = {'action': None}
            row = QHBoxLayout()
            b_re = QPushButton('Reassign Person...')
            b_re.setObjectName('primaryBtn')
            b_re.clicked.connect(lambda: (choice.update(action='reassign'), dlg.accept()))
            b_new = QPushButton('Move to New Person')
            b_new.setObjectName('tonalBtn')
            b_new.clicked.connect(lambda: (choice.update(action='new'), dlg.accept()))
            b_ign = QPushButton('Ignore Face')
            b_ign.setObjectName('dangerBtn')
            b_ign.clicked.connect(lambda: (choice.update(action='ignore'), dlg.accept()))
            b_can = QPushButton('Cancel')
            b_can.clicked.connect(dlg.reject)
            for b in (b_re, b_new, b_ign, b_can):
                row.addWidget(b)
            vl.addLayout(row)

            if dlg.exec() != QDialog.DialogCode.Accepted or not choice['action']:
                return

            act = choice['action']
        face_ids = [fc['faceId'] for fc in target_faces]

        if act == 'ignore':
            with get_db() as conn:
                conn.executemany('UPDATE faces SET ignored = 1, personId = NULL WHERE faceId = ?', [(fid,) for fid in face_ids])
            msg = f'Ignored {fmt_num(len(face_ids))} face(s) removed from "{p_name}".'
        elif act == 'reassign':
            entries = self._active_people_entries(with_centroids=True)
            src_vec = None
            if np is not None:
                try:
                    with get_db() as _emb_conn:
                        erow = _emb_conn.execute(
                            'SELECT embedding FROM faces WHERE faceId = ? AND embedding IS NOT NULL',
                            (target_faces[0]['faceId'],)
                        ).fetchone()
                    if erow and erow['embedding']:
                        src_vec = np.array(json.loads(erow['embedding']), dtype=np.float32)
                except Exception:
                    src_vec = None
            pdlg = PersonPickerDialog(
                'Reassign Face(s) To...',
                'Choose the correct person for the removed face(s). Sorted by most photos on top.',
                entries,
                exclude_ids=[person_id],
                source_vec=src_vec,
                confirm_label='Assign To Selected',
                sort_by='count',
                parent=self
            )
            if pdlg.exec() != QDialog.DialogCode.Accepted or not pdlg.selected_pid:
                return
            new_pid = pdlg.selected_pid
            with get_db() as conn:
                conn.executemany('UPDATE faces SET personId = ? WHERE faceId = ?', [(new_pid, fid) for fid in face_ids])
            msg = f'Reassigned {fmt_num(len(face_ids))} face(s) to "{self.people_by_id[new_pid]["name"]}".'
        else:
            max_num = 0
            for p in self.people_by_id.values():
                nm = p['name'] or ''
                if nm.startswith('Person ') and nm[7:].isdigit():
                    max_num = max(max_num, int(nm[7:]))
            new_pid = 'person_' + hashlib.md5(f'{face_ids[0]}_{time.time()}'.encode('utf-8')).hexdigest()[:10]
            new_name = f'Person {max_num + 1}'
            with get_db() as conn:
                conn.execute(
                    'INSERT INTO people (personId, name, coverFaceId, categories, ignored, createdAt) VALUES (?, ?, ?, "[]", 0, ?)',
                    (new_pid, new_name, face_ids[0], int(time.time() * 1000))
                )
                conn.executemany('UPDATE faces SET personId = ? WHERE faceId = ?', [(new_pid, fid) for fid in face_ids])
            msg = f'Moved {fmt_num(len(face_ids))} face(s) to new cluster "{new_name}".'

        self.grid_view.clear_selection()
        keep_lock = (self.current_view == 'people' and person_id == self.selected_people_pid)
        self.load_from_db(preserve_people_lock=keep_lock)
        self.statusBar().showMessage(msg, 5000)

    def edit_photo_location(self, recs, refresh=True):
        '''Update placeCity, placeState, placeCountry, and optional lat/lon in SQLite without touching file mtime/ctime.'''
        items = [r for r in (recs or []) if r and r.get('id') in self.files_by_id]
        if not items:
            return False
        dlg = EditLocationDialog(items, parent=self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        vals = dlg.result_values()
        city, state, country = vals['city'], vals['state'], vals['country']
        has_gps, lat, lon = vals['has_gps'], vals['lat'], vals['lon']

        db_rows = []
        for r in items:
            rec = self.files_by_id[r['id']]
            rec['placeCity'] = city
            rec['placeState'] = state
            rec['placeCountry'] = country
            if has_gps:
                rec['lat'] = lat
                rec['lon'] = lon
                db_rows.append((city, state, country, lat, lon, rec['id']))
            else:
                db_rows.append((city, state, country, rec['id']))

        with get_db() as conn:
            if has_gps:
                conn.executemany(
                    'UPDATE files SET placeCity = ?, placeState = ?, placeCountry = ?, lat = ?, lon = ? WHERE id = ?',
                    db_rows
                )
            else:
                conn.executemany(
                    'UPDATE files SET placeCity = ?, placeState = ?, placeCountry = ? WHERE id = ?',
                    db_rows
                )

        self._refresh_combos_and_sidebar()
        if refresh:
            self.refresh_view(reset_scroll=False)
        lbl = city or 'Cleared'
        self.statusBar().showMessage(f'Updated location to "{lbl}" for {fmt_num(len(items))} item(s) (original file dates unchanged).', 4500)
        return True

    def _bulk_albums(self): self.open_albums_dialog(self._selected_records())
    def _bulk_tags(self): self.open_tags_dialog(self._selected_records())
    def _bulk_location(self): self.edit_photo_location(self._selected_records())
    def _bulk_fav(self): self.toggle_favourite(self._selected_records())
    def _bulk_export(self): self.export_files(self._selected_records(), 'PhotoShelf_Selection')
    def _bulk_trash(self): self.move_to_trash(self._selected_records())
    def copy_paths_to_clipboard(self, recs):
        paths = [self.full_path_for(r) for r in (recs or []) if self.full_path_for(r)]
        if not paths:
            return
        QApplication.clipboard().setText('\n'.join(paths))
        if len(paths) == 1:
            self.statusBar().showMessage(f'Copied path: {paths[0]}', 3500)
        else:
            self.statusBar().showMessage(f'Copied {fmt_num(len(paths))} file path(s) to clipboard.', 3500)

    def _bulk_copy_path(self):
        self.copy_paths_to_clipboard(self._selected_records())

    def _bulk_explorer(self):
        sel = self._selected_records()
        if sel:
            open_in_explorer(self.full_path_for(sel[0]))

    def _trash_dup_group(self, grp):
        if self.move_to_trash(grp['list'][1:]):
            self.dup_groups = [g for g in self.dup_groups if g is not grp]
            self._refresh_combos_and_sidebar()
            self.refresh_view()

    def _trash_all_dups(self):
        extras = [r for g in (self.dup_groups or []) for r in g['list'][1:]]
        if self.move_to_trash(extras):
            self.dup_groups = []
            self._refresh_combos_and_sidebar()
            self.refresh_view()

    def closeEvent(self, event):
        if hasattr(self, 'db_writer'):
            self.db_writer.shutdown()
        self.cancel_active_tasks()
        for w in (self.scan_worker, self.pregen_worker, self.face_worker, self.suggest_worker, self.things_worker, self.doc_worker, self.ocr_worker, self.place_worker, self.map_worker, self.dup_worker):
            if w and w.isRunning():
                w.wait(1500)
        self.thumb_cache.clear_pending()
        self.inline_viewer.clear_pending()
        _VIDEO_WORKER_CLIENT.shutdown()
        super().closeEvent(event)


def _ensure_startup_data_dir():
    target_dir, is_custom = get_configured_data_dir()
    if is_custom and not os.path.isdir(target_dir):
        box = QMessageBox()
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle('PhotoShelf Data Folder Not Found')
        box.setText(f'Configured data folder was not found:\n\n{target_dir}')
        box.setInformativeText('If you moved your data folder to a new drive or location, click Relink to point PhotoShelf to its new path.')
        b_rel = box.addButton('Relink / Locate Folder...', QMessageBox.ButtonRole.AcceptRole)
        b_def = box.addButton('Use Default Location', QMessageBox.ButtonRole.DestructiveRole)
        b_new = box.addButton('Create Here', QMessageBox.ButtonRole.ActionRole)
        b_exit = box.addButton('Exit', QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked == b_exit or clicked is None:
            return False
        if clicked == b_rel:
            chosen = QFileDialog.getExistingDirectory(None, 'Locate Moved PhotoShelf Data Folder', os.path.expanduser('~'))
            if not chosen:
                return False
            resolved, _, _ = detect_data_dir_candidate(chosen)
            target_dir = resolved
            save_configured_data_dir(target_dir)
        elif clicked == b_def:
            target_dir = DEFAULT_DATA_DIR
            save_configured_data_dir(target_dir)
        elif clicked == b_new:
            pass
    apply_data_dir(target_dir, create_dirs=True)
    return True


_CRASH_LOG_FH = None


def _enable_crash_logging():
    global _CRASH_LOG_FH
    try:
        log_path = os.path.join(DATA_DIR, 'crash.log')
        _CRASH_LOG_FH = open(log_path, 'a', encoding='utf-8')
        faulthandler.enable(file=_CRASH_LOG_FH, all_threads=True)
    except Exception:
        try:
            faulthandler.enable(all_threads=True)
        except Exception:
            pass


def main():
    app = QApplication(sys.argv)
    app.setApplicationName('PhotoShelf')
    if not _ensure_startup_data_dir():
        sys.exit(0)
    _enable_crash_logging()
    init_db()
    win = PhotoShelfWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == '__main__':
    main()
