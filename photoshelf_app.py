import os
import sys
import time
import shutil
import sqlite3
import hashlib
import mimetypes
import subprocess
import threading
from urllib.parse import urlparse, parse_qs
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from PIL import Image, ImageOps
import webview

PORT = 8765
IMAGE_EXTS = {'jpg', 'jpeg', 'png', 'webp', 'gif', 'bmp', 'avif', 'heic', 'heif', 'tif', 'tiff'}
VIDEO_EXTS = {'mp4', 'mov', 'm4v', 'webm', 'mkv', 'avi', '3gp', 'mts', 'm2ts'}
IGNORED_DIRS = {'_trash', '$recycle.bin', 'system volume information', '.thumbnails', '.trashes', '@eadir'}

THUMB_SEM = threading.Semaphore(4)  # Limit simultaneous Pillow jobs on older laptops
_pregen_lock = threading.Lock()
_pregen_running = False
_pregen_rerun = False


def get_base_dir():
    return sys._MEIPASS if getattr(sys, 'frozen', False) else os.path.dirname(os.path.abspath(__file__))


BASE_DIR = get_base_dir()
DATA_DIR = os.path.join(os.path.expanduser('~'), 'Documents', 'PhotoShelf_Data')
THUMB_DIR = os.path.join(DATA_DIR, 'thumbs')
DB_PATH = os.path.join(DATA_DIR, 'photoshelf.db')
HTML_PATH = os.path.join(BASE_DIR, 'photoshelf.html')

os.makedirs(THUMB_DIR, exist_ok=True)


# ---------------- SQLITE SETUP ----------------
def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL;')
    conn.execute('PRAGMA synchronous=NORMAL;')
    return conn


def init_db():
    with get_db() as conn:
        conn.executescript('''
            CREATE TABLE IF NOT EXISTS roots (
                rootId TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                path TEXT NOT NULL UNIQUE,
                addedAt INTEGER,
                lastScannedAt INTEGER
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
                trashed INTEGER DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS idx_files_root ON files(rootId);
            CREATE INDEX IF NOT EXISTS idx_files_date ON files(dateTaken DESC);
        ''')


def get_full_path_for_id(file_id):
    if '::' not in file_id:
        return None
    root_id, rel_path = file_id.split('::', 1)
    with get_db() as conn:
        row = conn.execute('SELECT path FROM roots WHERE rootId = ?', (root_id,)).fetchone()
    if not row:
        return None
    return os.path.normpath(os.path.join(row['path'], rel_path))


def make_thumb_from_path(file_id, full_path):
    h = hashlib.md5(file_id.encode('utf-8')).hexdigest()
    thumb_path = os.path.join(THUMB_DIR, f'{h}.jpg')
    if os.path.exists(thumb_path):
        return thumb_path

    if not full_path or not os.path.isfile(full_path):
        return None
    ext = os.path.splitext(full_path)[1].lstrip('.').lower()
    if ext not in IMAGE_EXTS:
        return None

    tmp_path = f'{thumb_path}.{threading.get_ident()}.tmp'
    try:
        with THUMB_SEM:
            if os.path.exists(thumb_path):
                return thumb_path
            with Image.open(full_path) as img:
                img = ImageOps.exif_transpose(img)
                img.thumbnail((320, 320))
                if img.mode not in ('RGB', 'L'):
                    img = img.convert('RGB')
                img.save(tmp_path, 'JPEG', quality=78, optimize=True)
            os.replace(tmp_path, thumb_path)
        return thumb_path
    except Exception as e:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        print('THUMB ERROR:', file_id, e)
        return None


def ensure_thumb(file_id):
    h = hashlib.md5(file_id.encode('utf-8')).hexdigest()
    thumb_path = os.path.join(THUMB_DIR, f'{h}.jpg')
    if os.path.exists(thumb_path):
        return thumb_path
    full_path = get_full_path_for_id(file_id)
    if not full_path or not os.path.isfile(full_path):
        print('THUMB MISSING FILE:', file_id, '->', full_path)
        return None
    return make_thumb_from_path(file_id, full_path)


def _thumb_pregen_worker():
    global _pregen_running, _pregen_rerun
    while True:
        with get_db() as conn:
            rows = conn.execute('''
                SELECT f.id, r.path AS rootPath, f.relPath
                FROM files f
                JOIN roots r ON r.rootId = f.rootId
                WHERE f.trashed = 0 AND f.type = 'image'
                ORDER BY f.dateTaken DESC
            ''').fetchall()

        total = len(rows)
        generated = 0
        for row in rows:
            fid = row['id']
            h = hashlib.md5(fid.encode('utf-8')).hexdigest()
            thumb_path = os.path.join(THUMB_DIR, f'{h}.jpg')
            if os.path.exists(thumb_path):
                continue
            full_path = os.path.normpath(os.path.join(row['rootPath'], row['relPath']))
            if make_thumb_from_path(fid, full_path):
                generated += 1
                if generated % 100 == 0:
                    print(f'[Thumb Pregen] Generated {generated} new thumbnails (out of {total} images)...')
            time.sleep(0.02)  # Gentle yield so UI stays responsive on older laptops

        if generated:
            print(f'[Thumb Pregen] Done: generated {generated} new thumbnails.')

        with _pregen_lock:
            if _pregen_rerun:
                _pregen_rerun = False
                continue
            _pregen_running = False
            break


def start_thumb_pregen():
    global _pregen_running, _pregen_rerun
    with _pregen_lock:
        if _pregen_running:
            _pregen_rerun = True
            return
        _pregen_running = True
    threading.Thread(target=_thumb_pregen_worker, daemon=True).start()


# ---------------- LOCAL HTTP SERVER ----------------
class PhotoShelfServer(ThreadingHTTPServer):
    request_queue_size = 128
    allow_reuse_address = True


class PhotoShelfHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # Keep console silent

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ('/', '/photoshelf.html'):
            self._serve_file(HTML_PATH, 'text/html; charset=utf-8')
        elif parsed.path == '/favicon.ico':
            self.send_response(204)
            self.end_headers()
        elif parsed.path == '/thumb':
            fid = parse_qs(parsed.query).get('id', [''])[0]
            tpath = ensure_thumb(fid)
            if tpath:
                self._serve_file(tpath, 'image/jpeg')
            else:
                self.send_error(404)
        elif parsed.path == '/media':
            fid = parse_qs(parsed.query).get('id', [''])[0]
            fpath = get_full_path_for_id(fid)
            if fpath and os.path.isfile(fpath):
                mime, _ = mimetypes.guess_type(fpath)
                self._serve_file(fpath, mime or 'application/octet-stream')
            else:
                self.send_error(404)
        else:
            self.send_error(404)

    def _serve_file(self, path, content_type):
        try:
            size = os.path.getsize(path)
            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(size))
            self.send_header('Cache-Control', 'public, max-age=86400')
            self.end_headers()
            with open(path, 'rb') as f:
                shutil.copyfileobj(f, self.wfile, length=64 * 1024)
        except Exception as e:
            print('SERVE ERROR:', path, e)


def start_http_server():
    server = PhotoShelfServer(('127.0.0.1', PORT), PhotoShelfHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


# ---------------- PYTHON JS API ----------------
class PhotoShelfAPI:
    def pick_and_add_folder(self):
        """Opens native Windows folder dialog (no browser permission prompts)."""
        result = webview.windows[0].create_file_dialog(webview.FOLDER_DIALOG)
        if not result:
            return None
        folder_path = os.path.normpath(result[0])
        name = os.path.basename(folder_path) or folder_path
        root_id = 'root_' + hashlib.md5(folder_path.lower().encode('utf-8')).hexdigest()[:10]
        now = int(time.time() * 1000)

        with get_db() as conn:
            conn.execute('''
                INSERT INTO roots (rootId, name, path, addedAt, lastScannedAt)
                VALUES (?, ?, ?, ?, 0)
                ON CONFLICT(rootId) DO UPDATE SET name=excluded.name, path=excluded.path
            ''', (root_id, name, folder_path, now))
        return {'rootId': root_id, 'name': name, 'path': folder_path, 'addedAt': now}

    def get_roots(self):
        with get_db() as conn:
            rows = conn.execute('SELECT * FROM roots ORDER BY addedAt ASC').fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d['status'] = 'connected' if os.path.isdir(d['path']) else 'missing'
            out.append(d)
        return out

    def scan_root(self, root_id):
        """Fast C-level os.scandir() recursive scan into SQLite."""
        with get_db() as conn:
            row = conn.execute('SELECT * FROM roots WHERE rootId = ?', (root_id,)).fetchone()
        if not row or not os.path.isdir(row['path']):
            return {'error': 'Folder not connected'}

        root_path = row['path']
        batch = []
        added = 0

        def flush_batch():
            if not batch:
                return
            with get_db() as conn:
                conn.executemany('''
                    INSERT OR IGNORE INTO files
                    (id, rootId, relPath, name, folder, ext, type, size, lastModified, dateTaken, camera, width, height, trashed)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', batch)
            batch.clear()

        def walk(current_dir, rel_prefix):
            nonlocal added
            try:
                with os.scandir(current_dir) as it:
                    for entry in it:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name.lower() in IGNORED_DIRS or entry.name.startswith('.'):
                                continue
                            sub_rel = f'{rel_prefix}/{entry.name}' if rel_prefix else entry.name
                            walk(entry.path, sub_rel)
                        elif entry.is_file(follow_symlinks=False):
                            ext = os.path.splitext(entry.name)[1].lstrip('.').lower()
                            if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
                                continue
                            st = entry.stat()
                            rel_path = f'{rel_prefix}/{entry.name}' if rel_prefix else entry.name
                            fid = f'{root_id}::{rel_path}'
                            ftype = 'video' if ext in VIDEO_EXTS else 'image'
                            mtime_ms = int(st.st_mtime * 1000)
                            batch.append((
                                fid, root_id, rel_path, entry.name, rel_prefix or '/',
                                ext, ftype, st.st_size, mtime_ms, mtime_ms, None, 0, 0, 0
                            ))
                            added += 1
                            if len(batch) >= 1000:
                                flush_batch()
            except PermissionError:
                pass

        walk(root_path, '')
        flush_batch()
        with get_db() as conn:
            conn.execute('UPDATE roots SET lastScannedAt = ? WHERE rootId = ?', (int(time.time() * 1000), root_id))
        start_thumb_pregen()
        return {'rootId': root_id, 'scanned': added}

    def get_files_page(self, limit=400, offset=0, root_id='all'):
        """Fetches paginated files from SQLite in milliseconds."""
        with get_db() as conn:
            if root_id and root_id != 'all':
                rows = conn.execute(
                    'SELECT * FROM files WHERE trashed = 0 AND rootId = ? ORDER BY dateTaken DESC LIMIT ? OFFSET ?',
                    (root_id, limit, offset)
                ).fetchall()
            else:
                rows = conn.execute(
                    'SELECT * FROM files WHERE trashed = 0 ORDER BY dateTaken DESC LIMIT ? OFFSET ?',
                    (limit, offset)
                ).fetchall()
        return [dict(r) for r in rows]

    def open_in_explorer(self, file_id):
        full_path = get_full_path_for_id(file_id)
        if full_path and os.path.isfile(full_path):
            subprocess.Popen(['explorer', '/select,', full_path])
            return True
        return False

    def move_to_local_trash(self, file_id):
        """Preserves your _Trash folder design."""
        if '::' not in file_id:
            return False
        root_id, rel_path = file_id.split('::', 1)
        with get_db() as conn:
            row = conn.execute('SELECT path FROM roots WHERE rootId = ?', (root_id,)).fetchone()
        if not row:
            return False
        src = os.path.normpath(os.path.join(row['path'], rel_path))
        dst = os.path.normpath(os.path.join(row['path'], '_Trash', rel_path))
        if not os.path.isfile(src):
            return False
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        with get_db() as conn:
            conn.execute('UPDATE files SET trashed = 1 WHERE id = ?', (file_id,))
        return True


if __name__ == '__main__':
    init_db()
    start_http_server()
    start_thumb_pregen()

    api = PhotoShelfAPI()
    webview.create_window(
        title='PhotoShelf',
        url=f'http://127.0.0.1:{PORT}/',
        js_api=api,
        width=1280,
        height=820,
        min_size=(900, 600),
    )
    webview.start(
        private_mode=False,
        storage_path=DATA_DIR,
        gui='edgechromium',
        debug=True,
    )