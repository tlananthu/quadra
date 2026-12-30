#!/usr/bin/env python3
'''
PhotoShelf LAN Face-Tagging Server (v1.0)
- Connects directly to the same SQLite database & thumbs/faces cache as PhotoShelf Desktop (photoshelf_qt.py).
- Strict LAN-only access (rejects non-private/non-loopback IPs with 403 Forbidden) + 6-digit PIN authentication.
- Paginated API designed for huge libraries (300,000+ photos, thousands of people).
- Background Face Suggestions job + instant Confirm / Reject / Reassign / Create New Person / Rename / Merge / Ignore / Undo.
- Zero extra dependencies beyond Python stdlib (+ opencv-python-headless / Pillow / numpy already used by PhotoShelf).

Usage:
    python photoshelf_server.py [--port 8765] [--pin 123456] [--data-dir PATH]
'''
import os
import sys
import json
import time
import hmac
import socket
import secrets
import hashlib
import sqlite3
import argparse
import ipaddress
import threading
import mimetypes
import urllib.parse
from datetime import datetime, timedelta
from http import HTTPStatus
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

try:
    import numpy as np
    HAS_NP = True
except ImportError:
    np = None
    HAS_NP = False

APP_VERSION = 'v1.0 LAN'
DEFAULT_DATA_DIR = os.path.normpath(os.path.join(os.path.expanduser('~'), 'Documents', 'PhotoShelf_Data'))
CONFIG_PATH = os.path.join(os.path.expanduser('~'), '.photoshelf_config.json')
CLIENT_HTML_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'photoshelf_client.html')


def resolve_data_dir(cli_dir=''):
    if cli_dir:
        return os.path.normpath(os.path.expanduser(cli_dir))
    env_dir = (os.environ.get('PHOTOSHELF_DATA_DIR') or '').strip()
    if env_dir:
        return os.path.normpath(os.path.expanduser(env_dir))
    try:
        if os.path.isfile(CONFIG_PATH):
            with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
                cfg = json.load(f)
            if isinstance(cfg, dict) and (cfg.get('dataDir') or '').strip():
                return os.path.normpath(os.path.expanduser(cfg['dataDir'].strip()))
    except Exception:
        pass
    return DEFAULT_DATA_DIR


def get_lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(('8.8.8.8', 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return '127.0.0.1'


TAILSCALE_NET = ipaddress.ip_network('100.64.0.0/10')


def is_lan_or_vpn_ip(ip_str):
    '''Allow loopback, private LAN (RFC1918/4193), link-local, and Tailscale VPN (100.64.0.0/10).'''
    try:
        ip_obj = ipaddress.ip_address(ip_str)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
            ip_obj = ip_obj.ipv4_mapped
        if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in TAILSCALE_NET:
            return True
        return bool(ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local)
    except Exception:
        return False


def parse_json_list(val):
    if isinstance(val, list):
        return val
    if not val:
        return []
    try:
        out = json.loads(val)
        return out if isinstance(out, list) else []
    except Exception:
        return []


def dob_to_ymd(dob_str):
    s = (dob_str or '').strip()
    if len(s) >= 10 and s[4] == '-' and s[7] == '-':
        try:
            y, m, d = int(s[0:4]), int(s[5:7]), int(s[8:10])
            if 1900 <= y <= 2100 and 1 <= m <= 12 and 1 <= d <= 31:
                return (y, m, d)
        except ValueError:
            pass
    return None


def ts_ms_to_ymd(ts_ms):
    if not ts_ms:
        return None
    try:
        dt = datetime(1970, 1, 1) + timedelta(milliseconds=int(ts_ms))
        return (dt.year, dt.month, dt.day)
    except Exception:
        return None


class PhotoShelfBackend:
    def __init__(self, data_dir, pin, allow_remote=False):
        self.data_dir = os.path.normpath(data_dir)
        self.db_path = os.path.join(self.data_dir, 'photoshelf.db')
        self.thumb_dir = os.path.join(self.data_dir, 'thumbs')
        self.face_dir = os.path.join(self.data_dir, 'faces')

        self.pin = str(pin)
        self.allow_remote = bool(allow_remote)
        self.sessions = set()
        self.failed_logins = {}  # ip -> (count, lock_until_monotonic)
        self.undo_stack = []
        self.lock = threading.RLock()
        self.write_lock = threading.Lock()

        self.job_lock = threading.Lock()
        self.job = {
            'running': False,
            'kind': '',
            'title': '',
            'detail': '',
            'done': 0,
            'total': 0,
            'cancel': False,
        }

        if not os.path.isfile(self.db_path):
            raise FileNotFoundError(
                f'PhotoShelf database not found at:\n  {self.db_path}\n'
                f'Run photoshelf_qt.py first or pass --data-dir to point to your PhotoShelf_Data folder.'
            )

        # In-memory caches for instant (<5ms) responses on 300K+ libraries
        self._cache_lock = threading.RLock()
        self._stats_cache = None
        self._people_cache = {}  # key: 0 (active) or 1 (ignored) -> (items_list, counts_dict)
        self._ensure_indexes()
        threading.Thread(target=self._warmup_caches, daemon=True).start()

    def _ensure_indexes(self):
        try:
            with self.db() as conn:
                conn.executescript('''
                    CREATE INDEX IF NOT EXISTS idx_faces_pid_ign_conf ON faces(personId, ignored, confirmed);
                    CREATE INDEX IF NOT EXISTS idx_files_trashed_type ON files(trashed, type);
                ''')
        except Exception:
            pass

    def _invalidate_caches(self):
        with self._cache_lock:
            self._stats_cache = None
            self._people_cache.clear()

    def _warmup_caches(self):
        try:
            self.get_stats()
            self._get_people_cached(0)
        except Exception:
            pass

    def db(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA journal_mode=WAL;')
        conn.execute('PRAGMA synchronous=NORMAL;')
        conn.execute('PRAGMA cache_size=-65536;')
        conn.execute('PRAGMA temp_store=MEMORY;')
        return conn

    def thumb_path_for(self, file_id):
        h = hashlib.md5(file_id.encode('utf-8')).hexdigest()
        return os.path.join(self.thumb_dir, f'{h}.jpg')

    def face_thumb_path_for(self, face_id, stored_path=''):
        if face_id:
            cand = os.path.join(self.face_dir, f'{face_id}.jpg')
            if os.path.isfile(cand):
                return cand
        if stored_path:
            b = os.path.basename(str(stored_path))
            if b:
                cand2 = os.path.join(self.face_dir, b)
                if os.path.isfile(cand2):
                    return cand2
            if os.path.isfile(stored_path):
                return stored_path
        return ''

    def _next_unnamed_number(self, conn):
        rows = conn.execute("SELECT name FROM people WHERE name LIKE 'Person %'").fetchall()
        mx = 0
        for r in rows:
            nm = r['name'] or ''
            if nm.startswith('Person ') and nm[7:].isdigit():
                mx = max(mx, int(nm[7:]))
        return mx + 1

    def _push_undo(self, label, faces_before=None, people_before=None, created_pids=None):
        with self.lock:
            self.undo_stack.append({
                'label': label,
                'faces_before': list(faces_before or []),
                'people_before': list(people_before or []),
                'created_pids': list(created_pids or []),
            })
            if len(self.undo_stack) > 40:
                self.undo_stack.pop(0)

    def get_stats(self):
        with self._cache_lock:
            cached = self._stats_cache
        if cached is None:
            with self.db() as conn:
                frow = conn.execute('''
                    SELECT
                        COUNT(*) AS totalFiles,
                        SUM(CASE WHEN type = 'image' THEN 1 ELSE 0 END) AS totalImages,
                        SUM(CASE WHEN type = 'image' AND COALESCE(faceScanned, 0) = 0 THEN 1 ELSE 0 END) AS unscannedImages
                    FROM files WHERE trashed = 0
                ''').fetchone()
                fcrow = conn.execute('''
                    SELECT
                        COUNT(*) AS totalFaces,
                        SUM(CASE WHEN COALESCE(confirmed, 1) = 0 THEN 1 ELSE 0 END) AS suggestedFaces,
                        COUNT(DISTINCT personId) AS peopleCount
                    FROM faces WHERE ignored = 0 AND personId IS NOT NULL
                ''').fetchone()
                ign_cnt = conn.execute('SELECT COUNT(*) FROM people WHERE ignored = 1').fetchone()[0]
            cached = {
                'totalFiles': int(frow['totalFiles'] or 0),
                'totalImages': int(frow['totalImages'] or 0),
                'unscannedImages': int(frow['unscannedImages'] or 0),
                'totalFaces': int(fcrow['totalFaces'] or 0),
                'suggestedFaces': int(fcrow['suggestedFaces'] or 0),
                'peopleCount': int(fcrow['peopleCount'] or 0),
                'ignoredCount': int(ign_cnt or 0),
            }
            with self._cache_lock:
                self._stats_cache = cached
        with self.job_lock:
            job_snap = {k: v for k, v in self.job.items() if k != 'cancel'}
        return {
            'version': APP_VERSION,
            **cached,
            'hasNumpy': HAS_NP,
            'undoDepth': len(self.undo_stack),
            'undoLabel': self.undo_stack[-1]['label'] if self.undo_stack else '',
            'job': job_snap,
        }

    def _get_people_cached(self, viewing_ignored):
        with self._cache_lock:
            hit = self._people_cache.get(viewing_ignored)
            if hit is not None:
                return hit
        with self.db() as conn:
            # Aggregate directly on faces + people (indexed), avoiding 300K files JOIN
            rows = conn.execute('''
                SELECT
                    p.personId, p.name, p.coverFaceId, COALESCE(p.categories, '[]') AS categories,
                    COALESCE(p.dob, '') AS dob, p.ignored,
                    agg.photoCount, agg.faceCount, agg.confirmedCount, agg.suggestedCount, agg.fallbackFaceId
                FROM people p
                JOIN (
                    SELECT
                        personId,
                        COUNT(DISTINCT fileId) AS photoCount,
                        COUNT(faceId) AS faceCount,
                        SUM(CASE WHEN COALESCE(confirmed, 1) = 1 THEN 1 ELSE 0 END) AS confirmedCount,
                        SUM(CASE WHEN COALESCE(confirmed, 1) = 0 THEN 1 ELSE 0 END) AS suggestedCount,
                        MIN(faceId) AS fallbackFaceId
                    FROM faces
                    WHERE personId IS NOT NULL AND (? = 1 OR ignored = 0)
                    GROUP BY personId
                ) agg ON agg.personId = p.personId
                WHERE p.ignored = ?
            ''', (viewing_ignored, viewing_ignored)).fetchall()

        all_items = []
        counts = {'all': 0, 'named': 0, 'unnamed': 0, 'suggested': 0}
        for r in rows:
            nm = r['name'] or ''
            is_named = not (nm.startswith('Person ') and nm[7:].isdigit())
            sug_cnt = int(r['suggestedCount'] or 0)
            cats = parse_json_list(r['categories'])
            counts['all'] += 1
            if is_named:
                counts['named'] += 1
            else:
                counts['unnamed'] += 1
            if sug_cnt > 0:
                counts['suggested'] += 1
            cov_fid = r['coverFaceId'] or r['fallbackFaceId'] or ''
            all_items.append({
                'personId': r['personId'],
                'name': nm,
                'named': is_named,
                'coverFaceId': cov_fid,
                'categories': cats,
                'dob': r['dob'] or '',
                'ignored': bool(r['ignored']),
                'photoCount': int(r['photoCount'] or 0),
                'faceCount': int(r['faceCount'] or 0),
                'confirmedCount': int(r['confirmedCount'] or 0),
                'suggestedCount': sug_cnt,
            })
        result = (all_items, counts)
        with self._cache_lock:
            self._people_cache[viewing_ignored] = result
        return result

    def list_people(self, filter_mode='all', sort_by='count', q='', page=1, limit=80):
        page = max(1, int(page))
        limit = max(1, min(300, int(limit)))
        viewing_ignored = 1 if filter_mode == 'ignored' else 0
        q_low = (q or '').strip().lower()

        all_items, counts = self._get_people_cached(viewing_ignored)
        items = []
        for it in all_items:
            if not viewing_ignored:
                if filter_mode == 'named' and not it['named']:
                    continue
                if filter_mode == 'unnamed' and it['named']:
                    continue
                if filter_mode == 'suggested' and it['suggestedCount'] <= 0:
                    continue
                if filter_mode.startswith('cat:') and filter_mode[4:] not in it['categories']:
                    continue
            if q_low:
                if q_low not in it['name'].lower() and q_low not in ' '.join(it['categories']).lower():
                    continue
            items.append(it)

        if sort_by == 'name':
            items.sort(key=lambda x: (0 if x['named'] else 1, x['name'].lower(), -x['photoCount']))
        else:
            items.sort(key=lambda x: (0 if x['named'] else 1, -x['photoCount'], x['name'].lower()))

        total = len(items)
        start = (page - 1) * limit
        return {
            'items': items[start:start + limit],
            'total': total,
            'page': page,
            'limit': limit,
            'hasMore': (start + limit) < total,
            'counts': counts,
        }

    def list_person_faces(self, pid, mode='all', page=1, limit=120):
        page = max(1, int(page))
        limit = max(1, min(300, int(limit)))
        with self.db() as conn:
            prow = conn.execute('SELECT * FROM people WHERE personId = ?', (pid,)).fetchone()
            if not prow:
                return None
            is_ign = bool(prow['ignored'])
            cnt_row = conn.execute('''
                SELECT
                    SUM(CASE WHEN COALESCE(confirmed, 1) = 1 THEN 1 ELSE 0 END) AS confCnt,
                    SUM(CASE WHEN COALESCE(confirmed, 1) = 0 THEN 1 ELSE 0 END) AS sugCnt
                FROM faces WHERE personId = ? AND (? = 1 OR ignored = 0)
            ''', (pid, 1 if is_ign else 0)).fetchone()
            conf_cnt = int(cnt_row['confCnt'] or 0)
            sug_cnt = int(cnt_row['sugCnt'] or 0)

            mode_clause = 'AND COALESCE(fc.confirmed, 1) = 0' if mode == 'suggested' else ''
            frows = conn.execute(f'''
                SELECT
                    fc.faceId, fc.fileId, fc.personId, fc.score,
                    COALESCE(fc.confirmed, 1) AS confirmed,
                    fl.name AS fileName, fl.dateTaken, fl.folder, fl.placeCity
                FROM faces fc
                JOIN files fl ON fl.id = fc.fileId AND fl.trashed = 0
                WHERE fc.personId = ? AND (? = 1 OR fc.ignored = 0) {mode_clause}
            ''', (pid, 1 if is_ign else 0)).fetchall()

            cent = None
            vecs = {}
            if np is not None and frows and len(frows) <= 600:
                ref_rows = conn.execute('''
                    SELECT embedding FROM faces
                    WHERE personId = ? AND (? = 1 OR ignored = 0) AND COALESCE(confirmed, 1) = 1 AND embedding IS NOT NULL
                    LIMIT 50
                ''', (pid, 1 if is_ign else 0)).fetchall()
                ref_vecs = []
                for rr in ref_rows:
                    try:
                        v = np.array(json.loads(rr['embedding']), dtype=np.float32)
                        nrm = float(np.linalg.norm(v))
                        if nrm > 0:
                            ref_vecs.append(v / nrm)
                    except Exception:
                        pass
                if ref_vecs:
                    c = np.mean(ref_vecs, axis=0)
                    cn = float(np.linalg.norm(c))
                    if cn > 0:
                        cent = c / cn
                        fids_q = [r['faceId'] for r in frows]
                        qm = ','.join('?' for _ in fids_q)
                        for er in conn.execute(f'SELECT faceId, embedding FROM faces WHERE faceId IN ({qm}) AND embedding IS NOT NULL', fids_q):
                            try:
                                v = np.array(json.loads(er['embedding']), dtype=np.float32)
                                nrm = float(np.linalg.norm(v))
                                if nrm > 0:
                                    vecs[er['faceId']] = v / nrm
                            except Exception:
                                pass

        scored = []
        for r in frows:
            is_conf = bool(r['confirmed'])
            m_score = float(r['score'] or 0.5)
            if cent is not None and r['faceId'] in vecs:
                m_score = max(0.0, min(1.0, float(np.dot(vecs[r['faceId']], cent))))
            scored.append({
                'faceId': r['faceId'],
                'fileId': r['fileId'],
                'personId': r['personId'],
                'confirmed': is_conf,
                'matchScore': round(m_score, 4),
                'fileName': r['fileName'],
                'dateTaken': r['dateTaken'],
                'folder': r['folder'],
                'placeCity': r['placeCity'] or '',
            })

        scored.sort(key=lambda x: (-x['matchScore'], -(x['dateTaken'] or 0), x['faceId']))
        total = len(scored)
        start = (page - 1) * limit
        return {
            'person': {
                'personId': prow['personId'],
                'name': prow['name'],
                'coverFaceId': prow['coverFaceId'] or (scored[0]['faceId'] if scored else ''),
                'categories': parse_json_list(prow['categories']),
                'dob': (prow['dob'] or '').strip(),
                'ignored': is_ign,
                'confirmedCount': conf_cnt,
                'suggestedCount': sug_cnt,
                'totalFaces': conf_cnt + sug_cnt,
            },
            'items': scored[start:start + limit],
            'total': total,
            'page': page,
            'limit': limit,
            'hasMore': (start + limit) < total,
        }

    def get_photo_info(self, file_id):
        with self.db() as conn:
            fl = conn.execute('''
                SELECT f.*, r.name AS rootName, r.path AS rootPath
                FROM files f
                JOIN roots r ON r.rootId = f.rootId
                WHERE f.id = ?
            ''', (file_id,)).fetchone()
            if not fl:
                return None
            faces = conn.execute('''
                SELECT fc.faceId, fc.personId, COALESCE(fc.confirmed, 1) AS confirmed, p.name AS personName
                FROM faces fc
                JOIN people p ON p.personId = fc.personId
                WHERE fc.fileId = ? AND fc.ignored = 0 AND p.ignored = 0
            ''', (file_id,)).fetchall()
        full_path = os.path.normpath(os.path.join(fl['rootPath'], fl['relPath']))
        return {
            'id': fl['id'],
            'name': fl['name'],
            'folder': fl['folder'],
            'rootName': fl['rootName'],
            'dateTaken': fl['dateTaken'],
            'placeCity': fl['placeCity'] or '',
            'placeState': fl['placeState'] or '',
            'placeCountry': fl['placeCountry'] or '',
            'camera': fl['camera'] or '',
            'size': fl['size'] or 0,
            'online': os.path.isfile(full_path),
            'faces': [
                {'faceId': r['faceId'], 'personId': r['personId'], 'personName': r['personName'], 'confirmed': bool(r['confirmed'])}
                for r in faces
            ],
        }

    def confirm_faces(self, face_ids):
        fids = [f for f in dict.fromkeys(face_ids or []) if f]
        if not fids:
            return {'ok': True, 'count': 0}
        with self.db() as conn:
            qmarks = ','.join('?' for _ in fids)
            before = conn.execute(
                f"SELECT faceId, personId, COALESCE(confirmed,1) AS confirmed, ignored, COALESCE(rejectedPids,'[]') AS rejectedPids FROM faces WHERE faceId IN ({qmarks})",
                fids
            ).fetchall()
            faces_before = [(r['faceId'], r['personId'], int(r['confirmed']), int(r['ignored']), parse_json_list(r['rejectedPids'])) for r in before]
            conn.executemany('UPDATE faces SET confirmed = 1 WHERE faceId = ?', [(f,) for f in fids])
        self._invalidate_caches()
        self._push_undo(f'Confirmed {len(fids)} face(s)', faces_before=faces_before)
        return {'ok': True, 'count': len(fids)}

    def reject_faces(self, face_ids, from_pid=None):
        fids = [f for f in dict.fromkeys(face_ids or []) if f]
        if not fids:
            return {'ok': True, 'count': 0}
        now_ms = int(time.time() * 1000)
        created_pids = []
        with self.db() as conn:
            qmarks = ','.join('?' for _ in fids)
            before = conn.execute(
                f"SELECT faceId, personId, COALESCE(confirmed,1) AS confirmed, ignored, COALESCE(rejectedPids,'[]') AS rejectedPids FROM faces WHERE faceId IN ({qmarks})",
                fids
            ).fetchall()
            faces_before = [(r['faceId'], r['personId'], int(r['confirmed']), int(r['ignored']), parse_json_list(r['rejectedPids'])) for r in before]
            nxt_num = self._next_unnamed_number(conn)
            new_people = []
            upd_faces = []
            for r in before:
                old_pid = from_pid or r['personId']
                rej = sorted(set(parse_json_list(r['rejectedPids'])) | ({old_pid} if old_pid else set()))
                new_pid = 'person_' + hashlib.md5(f"{r['faceId']}_{now_ms}_{nxt_num}".encode('utf-8')).hexdigest()[:10]
                new_name = f'Person {nxt_num}'
                nxt_num += 1
                created_pids.append(new_pid)
                new_people.append((new_pid, new_name, r['faceId'], now_ms))
                upd_faces.append((new_pid, json.dumps(rej), r['faceId']))
            conn.executemany(
                'INSERT INTO people (personId, name, coverFaceId, categories, dob, ignored, createdAt) VALUES (?, ?, ?, "[]", "", 0, ?)',
                new_people
            )
            conn.executemany(
                'UPDATE faces SET personId = ?, confirmed = 1, rejectedPids = ? WHERE faceId = ?',
                upd_faces
            )
        self._invalidate_caches()
        self._push_undo(f'Removed {len(upd_faces)} face(s)', faces_before=faces_before, created_pids=created_pids)
        return {'ok': True, 'count': len(upd_faces)}

    def reassign_faces(self, face_ids, target_pid=None, new_person_name=''):
        fids = [f for f in dict.fromkeys(face_ids or []) if f]
        if not fids:
            return {'ok': False, 'error': 'No faces selected'}
        created_pids = []
        now_ms = int(time.time() * 1000)
        with self.db() as conn:
            if new_person_name and new_person_name.strip():
                nm = new_person_name.strip()
                ex = conn.execute('SELECT personId FROM people WHERE lower(name) = lower(?) AND ignored = 0', (nm,)).fetchone()
                if ex:
                    target_pid = ex['personId']
                else:
                    target_pid = 'person_' + hashlib.md5(f'{fids[0]}_{nm}_{now_ms}'.encode('utf-8')).hexdigest()[:10]
                    conn.execute(
                        'INSERT INTO people (personId, name, coverFaceId, categories, dob, ignored, createdAt) VALUES (?, ?, ?, "[]", "", 0, ?)',
                        (target_pid, nm, fids[0], now_ms)
                    )
                    created_pids.append(target_pid)
            prow = conn.execute('SELECT personId, name FROM people WHERE personId = ?', (target_pid,)).fetchone()
            if not prow:
                return {'ok': False, 'error': 'Target person not found'}
            qmarks = ','.join('?' for _ in fids)
            before = conn.execute(
                f"SELECT faceId, personId, COALESCE(confirmed,1) AS confirmed, ignored, COALESCE(rejectedPids,'[]') AS rejectedPids FROM faces WHERE faceId IN ({qmarks})",
                fids
            ).fetchall()
            faces_before = [(r['faceId'], r['personId'], int(r['confirmed']), int(r['ignored']), parse_json_list(r['rejectedPids'])) for r in before]
            upd = []
            for r in before:
                old_pid = r['personId']
                rej = sorted(set(parse_json_list(r['rejectedPids'])) | ({old_pid} if (old_pid and old_pid != target_pid) else set()))
                upd.append((target_pid, json.dumps(rej), r['faceId']))
            conn.executemany(
                'UPDATE faces SET personId = ?, confirmed = 1, ignored = 0, rejectedPids = ? WHERE faceId = ?',
                upd
            )
            t_name = prow['name']
        self._invalidate_caches()
        self._push_undo(f'Assigned {len(upd)} face(s) to "{t_name}"', faces_before=faces_before, created_pids=created_pids)
        return {'ok': True, 'count': len(upd), 'targetPid': target_pid, 'targetName': t_name}

    def rename_person(self, pid, new_name, dob=None):
        nm = (new_name or '').strip()
        if not nm:
            return {'ok': False, 'error': 'Name cannot be empty'}
        with self.db() as conn:
            p = conn.execute('SELECT * FROM people WHERE personId = ?', (pid,)).fetchone()
            if not p:
                return {'ok': False, 'error': 'Person not found'}
            p_before = [dict(p)]
            new_dob = p['dob'] if dob is None else (dob or '').strip()
            conn.execute('UPDATE people SET name = ?, dob = ? WHERE personId = ?', (nm, new_dob, pid))
        self._invalidate_caches()
        self._push_undo(f'Renamed "{p["name"]}" → "{nm}"', people_before=p_before)
        return {'ok': True, 'personId': pid, 'name': nm}

    def merge_people(self, source_pid, target_pid):
        if not source_pid or not target_pid or source_pid == target_pid:
            return {'ok': False, 'error': 'Select two different people'}
        with self.db() as conn:
            sp = conn.execute('SELECT * FROM people WHERE personId = ?', (source_pid,)).fetchone()
            tp = conn.execute('SELECT * FROM people WHERE personId = ?', (target_pid,)).fetchone()
            if not sp or not tp:
                return {'ok': False, 'error': 'Person not found'}
            people_before = [dict(tp), dict(sp)]
            frows = conn.execute(
                "SELECT faceId, personId, COALESCE(confirmed,1) AS confirmed, ignored, COALESCE(rejectedPids,'[]') AS rejectedPids FROM faces WHERE personId = ?",
                (source_pid,)
            ).fetchall()
            faces_before = [(r['faceId'], r['personId'], int(r['confirmed']), int(r['ignored']), parse_json_list(r['rejectedPids'])) for r in frows]
            conn.execute('UPDATE faces SET personId = ?, confirmed = 1 WHERE personId = ?', (target_pid, source_pid))
            conn.execute('DELETE FROM people WHERE personId = ?', (source_pid,))
        self._invalidate_caches()
        self._push_undo(f'Merged "{sp["name"]}" into "{tp["name"]}"', faces_before=faces_before, people_before=people_before)
        return {'ok': True, 'targetPid': target_pid}

    def set_person_ignored(self, pid, ignored=True):
        val = 1 if ignored else 0
        with self.db() as conn:
            p = conn.execute('SELECT * FROM people WHERE personId = ?', (pid,)).fetchone()
            if not p:
                return {'ok': False, 'error': 'Person not found'}
            conn.execute('UPDATE people SET ignored = ? WHERE personId = ?', (val, pid))
            conn.execute('UPDATE faces SET ignored = ? WHERE personId = ?', (val, pid))
        self._invalidate_caches()
        self._push_undo(f'{"Ignored" if val else "Restored"} "{p["name"]}"', people_before=[dict(p)])
        return {'ok': True}

    def undo(self):
        with self.lock:
            if not self.undo_stack:
                return {'ok': False, 'error': 'Nothing to undo'}
            entry = self.undo_stack.pop()
        with self.db() as conn:
            if entry['people_before']:
                conn.executemany(
                    '''INSERT INTO people (personId, name, coverFaceId, categories, dob, ignored, createdAt)
                       VALUES (?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT(personId) DO UPDATE SET
                           name=excluded.name, coverFaceId=excluded.coverFaceId,
                           categories=excluded.categories, dob=excluded.dob, ignored=excluded.ignored''',
                    [
                        (
                            p['personId'], p['name'], p.get('coverFaceId'),
                            p.get('categories') if isinstance(p.get('categories'), str) else json.dumps(p.get('categories') or []),
                            p.get('dob') or '', int(p.get('ignored') or 0), int(p.get('createdAt') or int(time.time() * 1000))
                        )
                        for p in entry['people_before']
                    ]
                )
            if entry['faces_before']:
                conn.executemany(
                    'UPDATE faces SET personId = ?, confirmed = ?, ignored = ?, rejectedPids = ? WHERE faceId = ?',
                    [(pid, conf, ign, json.dumps(rej), fid) for (fid, pid, conf, ign, rej) in entry['faces_before']]
                )
            if entry['created_pids']:
                conn.executemany('DELETE FROM people WHERE personId = ?', [(pid,) for pid in entry['created_pids']])
        self._invalidate_caches()
        return {'ok': True, 'undid': entry['label']}

    def execute_action(self, op, payload):
        p = payload or {}
        if op == 'confirm':
            return self.confirm_faces(p.get('faceIds') or [])
        if op == 'reject':
            return self.reject_faces(p.get('faceIds') or [], from_pid=p.get('fromPid'))
        if op == 'reassign':
            return self.reassign_faces(
                p.get('faceIds') or [],
                target_pid=p.get('targetPid'),
                new_person_name=p.get('newPersonName') or '',
            )
        if op == 'rename':
            return self.rename_person(p.get('personId'), p.get('name'), p.get('dob'))
        if op == 'merge':
            return self.merge_people(p.get('sourcePid'), p.get('targetPid'))
        if op == 'ignore':
            return self.set_person_ignored(p.get('personId'), ignored=bool(p.get('ignored', True)))
        return {'ok': False, 'error': f'Unknown action op: {op}'}

    def execute_action_batch(self, actions):
        results = []
        with self.write_lock:
            for act in (actions or []):
                op = (act or {}).get('op') or ''
                payload = (act or {}).get('payload') or {}
                try:
                    res = self.execute_action(op, payload)
                except Exception as e:
                    res = {'ok': False, 'error': str(e)}
                results.append({'id': (act or {}).get('id'), 'op': op, **res})
        return {'ok': True, 'results': results, 'stats': self.get_stats()}

    def start_suggest_job(self, target_pid=None, threshold=0.38):
        if np is None:
            return {'ok': False, 'error': 'numpy is required for face suggestions'}
        with self.job_lock:
            if self.job['running']:
                return {'ok': False, 'error': f'Job already running: {self.job["title"]}'}
            self.job.update({'running': True, 'kind': 'suggest', 'title': 'Finding Face Suggestions', 'detail': 'Loading embeddings...', 'done': 0, 'total': 0, 'cancel': False})
        t = threading.Thread(target=self._run_suggest_job, args=(target_pid, threshold), daemon=True)
        t.start()
        return {'ok': True}

    def _run_suggest_job(self, target_pid, threshold):
        try:
            suggest_thr = max(float(threshold) - 0.04, 0.31)
            with self.db() as conn:
                people = conn.execute('SELECT personId, name, COALESCE(dob, "") AS dob FROM people WHERE ignored = 0').fetchall()
                faces = conn.execute('''
                    SELECT fc.faceId, fc.personId, fc.embedding, COALESCE(fc.confirmed, 1) AS confirmed,
                           COALESCE(fc.rejectedPids, "[]") AS rejectedPids, fl.dateTaken
                    FROM faces fc LEFT JOIN files fl ON fl.id = fc.fileId
                    WHERE fc.ignored = 0 AND fc.embedding IS NOT NULL
                ''').fetchall()
            named_pids, unnamed_pids, dob_map = set(), set(), {}
            for p in people:
                pid, nm = p['personId'], p['name'] or ''
                dob_map[pid] = dob_to_ymd(p['dob'])
                if nm.startswith('Person ') and nm[7:].isdigit():
                    unnamed_pids.add(pid)
                else:
                    named_pids.add(pid)
            target_set = {target_pid} if target_pid else named_pids
            vecs_by_pid, candidates = {}, []
            for fc in faces:
                try:
                    v = np.array(json.loads(fc['embedding']), dtype=np.float32)
                    nrm = float(np.linalg.norm(v))
                    if nrm <= 0:
                        continue
                    v = v / nrm
                except Exception:
                    continue
                if fc['personId'] in target_set and fc['confirmed']:
                    vecs_by_pid.setdefault(fc['personId'], []).append(v)
                elif fc['personId'] in unnamed_pids or fc['personId'] is None:
                    candidates.append((fc['faceId'], fc['personId'], v, set(parse_json_list(fc['rejectedPids'])), ts_ms_to_ymd(fc['dateTaken'])))

            profiles = []
            for pid in target_set:
                vl = vecs_by_pid.get(pid, [])
                if not vl:
                    continue
                c = np.mean(vl, axis=0)
                cn = float(np.linalg.norm(c))
                if cn > 0:
                    c = c / cn
                ex = [vl[0]]
                for v in vl[1:]:
                    if len(ex) >= 12:
                        break
                    if max(float(np.dot(v, e)) for e in ex) < 0.82:
                        ex.append(v)
                profiles.append((pid, c, np.stack(ex, axis=0), dob_map.get(pid)))

            total = len(candidates)
            updates = []
            for idx, (fid, old_pid, vec, rej, photo_ymd) in enumerate(candidates, 1):
                with self.job_lock:
                    if self.job['cancel']:
                        break
                best_pid, best_sim = None, 0.0
                for pid, cent, ex_mat, dob_ymd in profiles:
                    if pid == old_pid or pid in rej:
                        continue
                    if photo_ymd is not None and dob_ymd is not None and photo_ymd < dob_ymd:
                        continue
                    sim = max(float(np.dot(vec, cent)), float(np.max(ex_mat @ vec)) * 0.96)
                    if sim >= suggest_thr and sim > best_sim:
                        best_sim, best_pid = sim, pid
                if best_pid:
                    updates.append((best_pid, fid))
                if idx == 1 or idx == total or idx % 100 == 0:
                    with self.job_lock:
                        self.job.update({'done': idx, 'total': total, 'detail': f'Checked {idx:,} / {total:,} faces · {len(updates):,} suggested'})
            if updates:
                with self.db() as conn:
                    conn.executemany('UPDATE faces SET personId = ?, confirmed = 0 WHERE faceId = ?', updates)
            with self.job_lock:
                self.job.update({'detail': f'Done: {len(updates):,} new suggestion(s).'})
        finally:
            with self.job_lock:
                self.job['running'] = False
            self._invalidate_caches()


def make_handler(backend):
    class PhotoShelfHandler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, fmt, *args):
            pass

        def _send_json(self, data, status=200, extra_headers=None):
            raw = json.dumps(data).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(raw)))
            self.send_header('Cache-Control', 'no-store')
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self.wfile.write(raw)

        def _send_file(self, fpath, ctype=None, cache_sec=3600):
            if not fpath or not os.path.isfile(fpath):
                self.send_error(HTTPStatus.NOT_FOUND, 'Not Found')
                return
            try:
                with open(fpath, 'rb') as f:
                    data = f.read()
            except OSError:
                self.send_error(HTTPStatus.NOT_FOUND, 'Not Found')
                return
            if not ctype:
                ctype = mimetypes.guess_type(fpath)[0] or 'application/octet-stream'
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(data)))
            self.send_header('Cache-Control', f'private, max-age={cache_sec}')
            self.end_headers()
            self.wfile.write(data)

        def _client_ip(self):
            fwd = (self.headers.get('X-Forwarded-For') or '').split(',')[0].strip()
            return fwd if (backend.allow_remote and fwd) else self.client_address[0]

        def _check_lan(self):
            if backend.allow_remote:
                return True
            client_ip = self.client_address[0]
            if not is_lan_or_vpn_ip(client_ip):
                self._send_json({'ok': False, 'error': 'Forbidden: LAN or Tailscale VPN access only'}, status=403)
                return False
            return True

        def _is_authed(self):
            tok = (self.headers.get('X-PhotoShelf-Token') or '').strip()
            if tok and tok in backend.sessions:
                return True
            cookie_hdr = self.headers.get('Cookie') or ''
            for part in cookie_hdr.split(';'):
                part = part.strip()
                if part.startswith('ps_token=') and part[9:].strip() in backend.sessions:
                    return True
            return False

        def _read_json_body(self):
            length = int(self.headers.get('Content-Length') or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 2 * 1024 * 1024))
            try:
                return json.loads(raw.decode('utf-8'))
            except Exception:
                return {}

        def do_GET(self):
            if not self._check_lan():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ('/', '/index.html', '/photoshelf_client.html'):
                return self._send_file(CLIENT_HTML_PATH, 'text/html; charset=utf-8', cache_sec=0)

            if path == '/api/auth/status':
                return self._send_json({'authenticated': self._is_authed(), 'version': APP_VERSION})

            if not self._is_authed():
                return self._send_json({'ok': False, 'error': 'Unauthorized'}, status=401)

            if path == '/api/stats':
                return self._send_json(backend.get_stats())

            if path == '/api/people':
                return self._send_json(backend.list_people(
                    filter_mode=(qs.get('filter') or ['all'])[0],
                    sort_by=(qs.get('sort') or ['count'])[0],
                    q=(qs.get('q') or [''])[0],
                    page=int((qs.get('page') or ['1'])[0]),
                    limit=int((qs.get('limit') or ['80'])[0]),
                ))

            if path.startswith('/api/people/') and path.endswith('/faces'):
                pid = urllib.parse.unquote(path[len('/api/people/'):-len('/faces')])
                res = backend.list_person_faces(
                    pid,
                    mode=(qs.get('mode') or ['all'])[0],
                    page=int((qs.get('page') or ['1'])[0]),
                    limit=int((qs.get('limit') or ['120'])[0]),
                )
                if res is None:
                    return self._send_json({'ok': False, 'error': 'Person not found'}, status=404)
                return self._send_json(res)

            if path.startswith('/api/photo/'):
                fid = urllib.parse.unquote(path[len('/api/photo/'):])
                info = backend.get_photo_info(fid)
                if info is None:
                    return self._send_json({'ok': False, 'error': 'Photo not found'}, status=404)
                return self._send_json(info)

            if path.startswith('/media/face/'):
                face_id = urllib.parse.unquote(path[len('/media/face/'):])
                return self._send_file(backend.face_thumb_path_for(face_id), 'image/jpeg', cache_sec=86400)

            if path.startswith('/media/thumb/'):
                file_id = urllib.parse.unquote(path[len('/media/thumb/'):])
                return self._send_file(backend.thumb_path_for(file_id), 'image/jpeg', cache_sec=86400)

            if path.startswith('/media/full/'):
                file_id = urllib.parse.unquote(path[len('/media/full/'):])
                with backend.db() as conn:
                    r = conn.execute('''
                        SELECT f.relPath, r.path AS rootPath
                        FROM files f JOIN roots r ON r.rootId = f.rootId
                        WHERE f.id = ?
                    ''', (file_id,)).fetchone()
                if r:
                    fp = os.path.normpath(os.path.join(r['rootPath'], r['relPath']))
                    if os.path.isfile(fp):
                        return self._send_file(fp, cache_sec=3600)
                return self._send_file(backend.thumb_path_for(file_id), 'image/jpeg', cache_sec=3600)

            self.send_error(HTTPStatus.NOT_FOUND, 'Not Found')

        def do_POST(self):
            if not self._check_lan():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            body = self._read_json_body()

            if path == '/api/auth/login':
                cip = self._client_ip()
                now_m = time.monotonic()
                fails, lock_until = backend.failed_logins.get(cip, (0, 0.0))
                if now_m < lock_until:
                    wait_s = int(lock_until - now_m) + 1
                    return self._send_json({'ok': False, 'error': f'Too many attempts. Try again in {wait_s}s.'}, status=429)
                pin_in = str(body.get('pin') or '').strip()
                if hmac.compare_digest(pin_in, backend.pin):
                    backend.failed_logins.pop(cip, None)
                    tok = secrets.token_urlsafe(32)
                    backend.sessions.add(tok)
                    is_https = (self.headers.get('X-Forwarded-Proto') or '').lower() == 'https'
                    sec_flag = '; Secure' if is_https else ''
                    return self._send_json(
                        {'ok': True, 'token': tok},
                        extra_headers={'Set-Cookie': f'ps_token={tok}; Path=/; HttpOnly; SameSite=Strict{sec_flag}'}
                    )
                fails += 1
                if fails >= 5:
                    backend.failed_logins[cip] = (0, now_m + 300.0)
                    return self._send_json({'ok': False, 'error': 'Too many failed attempts. Locked for 5 minutes.'}, status=429)
                backend.failed_logins[cip] = (fails, 0.0)
                return self._send_json({'ok': False, 'error': f'Invalid PIN ({5 - fails} attempt(s) left)'}, status=401)

            if not self._is_authed():
                return self._send_json({'ok': False, 'error': 'Unauthorized'}, status=401)

            if path == '/api/actions/batch':
                return self._send_json(backend.execute_action_batch(body.get('actions') or []))
            if path == '/api/faces/confirm':
                with backend.write_lock:
                    return self._send_json(backend.confirm_faces(body.get('faceIds') or []))
            if path == '/api/faces/reject':
                with backend.write_lock:
                    return self._send_json(backend.reject_faces(body.get('faceIds') or [], from_pid=body.get('fromPid')))
            if path == '/api/faces/reassign':
                with backend.write_lock:
                    return self._send_json(backend.reassign_faces(
                        body.get('faceIds') or [],
                        target_pid=body.get('targetPid'),
                        new_person_name=body.get('newPersonName') or '',
                    ))
            if path == '/api/people/rename':
                with backend.write_lock:
                    return self._send_json(backend.rename_person(body.get('personId'), body.get('name'), body.get('dob')))
            if path == '/api/people/merge':
                with backend.write_lock:
                    return self._send_json(backend.merge_people(body.get('sourcePid'), body.get('targetPid')))
            if path == '/api/people/ignore':
                with backend.write_lock:
                    return self._send_json(backend.set_person_ignored(body.get('personId'), ignored=bool(body.get('ignored', True))))
            if path == '/api/undo':
                with backend.write_lock:
                    return self._send_json(backend.undo())
            if path == '/api/jobs/suggest':
                return self._send_json(backend.start_suggest_job(target_pid=body.get('targetPid')))
            if path == '/api/jobs/cancel':
                with backend.job_lock:
                    backend.job['cancel'] = True
                return self._send_json({'ok': True})

            self.send_error(HTTPStatus.NOT_FOUND, 'Not Found')

    return PhotoShelfHandler


def main():
    parser = argparse.ArgumentParser(description='PhotoShelf LAN Face-Tagging Server')
    parser.add_argument('--port', type=int, default=8765, help='Port to listen on (default: 8765)')
    parser.add_argument('--pin', type=str, default='', help='Access PIN or passphrase (random 6-digit if omitted)')
    parser.add_argument('--data-dir', type=str, default='', help='Path to PhotoShelf_Data folder')
    parser.add_argument('--allow-remote', action='store_true', help='Allow non-LAN IPs (ONLY use behind HTTPS tunnel/proxy + strong passphrase)')
    args = parser.parse_args()

    data_dir = resolve_data_dir(args.data_dir)
    pin = args.pin.strip() or f'{secrets.randbelow(900000) + 100000}'
    backend = PhotoShelfBackend(data_dir, pin, allow_remote=args.allow_remote)
    lan_ip = get_lan_ip()

    class QuietThreadingHTTPServer(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            exc = sys.exc_info()[1]
            if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
                return
            super().handle_error(request, client_address)

    server = QuietThreadingHTTPServer(('0.0.0.0', args.port), make_handler(backend))
    print('=' * 64)
    print(f'  PhotoShelf LAN Face-Tagging Server ({APP_VERSION})')
    print(f'  Database  : {backend.db_path}')
    print(f'  Local URL : http://127.0.0.1:{args.port}/')
    print(f'  LAN URL   : http://{lan_ip}:{args.port}/')
    print(f'  Access PIN: {pin}')
    print('  Security  : Remote IPs allowed (use HTTPS + strong passphrase!)' if args.allow_remote else '  Security  : LAN + Tailscale VPN only + PIN (5-try rate limit)')
    print('=' * 64)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('\nShutting down PhotoShelf LAN server...')
        server.shutdown()


if __name__ == '__main__':
    main()
